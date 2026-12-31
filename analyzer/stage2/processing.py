"""Shared Stage 2 admission path for the dashboard and command-line runner."""
from analyzer.qualification.engine import evaluate, verification_current


def process_candidate(job, profile, verifier, verification_repo, candidate_repo, analyze):
    verification = verification_repo.verification(job['id'])
    policy = profile.get('qualification_policy', {})
    # Expired source facts cannot permanently reject a job before refresh.
    current = verification_current(verification, policy)
    checks = evaluate(job, profile, verification=verification if current else {})
    gates = {'vacancy', 'experience', 'location', 'location_assessment', 'authorization', 'language'}

    def rejected(result):
        return any(c['condition'] in gates and c['status'] == 'fail' for c in result['checks'])

    def outcome(status, reason, analysis=None):
        return {'job_id': job['id'], 'outcome': status, 'reason': reason,
                'verification_error': verification.get('error_reason') or verification.get('error'),
                'analysis': analysis}

    if rejected(checks):
        verification_repo.save(checks)
        return outcome('rejected', '; '.join(c['reason'] for c in checks['checks'] if c['status'] == 'fail' and c['condition'] in gates))

    if not verification_current(verification, policy):
        if verifier.remaining > 0:
            verification = verifier.verify(job)
            verification_repo.save_verification(job['id'], verification)
        elif job.get('description') and len(job.get('description')) >= 200:
            import datetime as dt
            from bs4 import BeautifulSoup
            from analyzer.qualification.verification import language_clauses
            fluent_level = profile.get('qualification_policy', {}).get('fluent_language_minimum_level', 'C1')
            raw = job.get('description')
            desc = BeautifulSoup(raw, 'html.parser').get_text('\n', strip=True) if '<' in raw else raw.strip()
            emp = job.get('company') or ''
            if len(desc) >= 200 and emp.strip().lower() not in {'', 'unknown', 'unknown employer'}:
                verification = {
                    'status': 'verified',
                    'source_url': job.get('url', ''),
                    'verified_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                    'description': desc,
                    'full_description': True,
                    'employer': emp,
                    'location': job.get('location', ''),
                    'language_requirements': language_clauses(desc, fluent_level),
                    'deadline': None,
                }
                verification_repo.save_verification(job['id'], verification)

    current = verification_current(verification, policy)
    checks = evaluate(job, profile, verification=verification if current or verification.get('status') == 'closed' else {})
    verification_repo.save(checks)
    if rejected(checks):
        return outcome('rejected', '; '.join(c['reason'] for c in checks['checks'] if c['status'] == 'fail' and c['condition'] in gates))

    employer = str(verification.get('employer') or job.get('company') or '').strip().lower()
    if (not verification_current(verification, policy)
            or verification.get('full_description') is not True
            or employer in {'', 'unknown', 'unknown employer'}):
        reason = verification.get('error_reason') or verification.get('error')
        if not reason:
            reason = 'Verification budget exhausted; retry in a later run' if verifier.remaining <= 0 else 'Fresh full vacancy and known employer required'
        return outcome('pending_verification', reason)

    verified_job = dict(job, verification=verification, description=verification['description'],
                        company=verification.get('employer') or job.get('company'),
                        location=verification.get('location') or job.get('location'))
    try:
        result = analyze(job=verified_job, stage1_analysis=job, career_profile=profile)
        candidate_repo.save_analysis(result)
    except Exception as error:
        # Operational failures remain retryable, never a candidate rejection.
        return outcome('analysis_failed', type(error).__name__)
    return outcome('evaluated', 'Candidate analysis saved', result)
