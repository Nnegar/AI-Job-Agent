"""Evidence-based admission gates. Ranking cannot override a failed/unknown gate."""
import datetime as dt
import json
import re
from urllib.parse import urlparse

from analyzer.candidate_profile import build_candidate_profile, fingerprint
from collector.location_normalizer import normalize_location

LEVELS = {level: i for i, level in enumerate(['A1','A2','B1','B2','C1','C2'])}
LANGUAGES = {'en': 'english', 'eng': 'english', 'it': 'italian', 'ita': 'italian', 'nl': 'dutch', 'nld': 'dutch', 'de': 'german', 'deu': 'german', 'fr': 'french', 'fra': 'french', 'sv': 'swedish', 'da': 'danish'}


def language_name(value):
    value = str(value or '').strip().lower()
    return LANGUAGES.get(value, value)


def vacancy_fingerprint(details):
    return fingerprint({key:details.get(key) for key in ('description','employer','location','language_requirements','deadline','sponsorship')})


def verification_current(details, policy, now=None):
    try:
        verified=dt.datetime.fromisoformat(details['verified_at'])
        age=((now or dt.datetime.now(dt.timezone.utc))-verified).total_seconds()/3600
        return details.get('status')=='verified' and 0<=age<=policy.get('verification_max_age_hours',72)
    except (KeyError,TypeError,ValueError):return False


def evaluate(job, profile, candidate=None, verification=None, now=None):
    if candidate and 'fingerprint' not in candidate:
        candidate = build_candidate_profile(candidate)
    else:
        candidate = candidate or build_candidate_profile(profile)
    policy = profile.get('qualification_policy', {})
    verification = verification or {}
    now = now or dt.datetime.now(dt.timezone.utc)
    checks = []
    def add(key, status, reason, evidence=None):
        checks.append({'condition': key, 'status': status, 'reason': reason, 'evidence': evidence or []})
    add('profile', 'pass' if candidate.get('resume_files') and candidate.get('evidence') and candidate.get('languages') else 'uncertain',
        'Configured CV evidence and candidate language profile.' if candidate.get('evidence') else 'Candidate profile is incomplete; no candidate-specific defaults are assumed.')
    description = verification.get('description') or job.get('description') or ''
    if verification.get('status') == 'closed':
        add('vacancy', 'fail', 'Source confirms the vacancy is closed.', [verification.get('source_url', '')])
    else:
        try:
            verified = dt.datetime.fromisoformat(verification['verified_at'])
            age = (now - verified).total_seconds()/3600
            fresh = verified.tzinfo is not None and 0 <= age <= policy.get('verification_max_age_hours', 72)
        except (KeyError, TypeError, ValueError):
            fresh = False
        company = verification.get('employer') or job.get('company') or ''
        valid_employer = company.lower().strip() not in {'', 'unknown', 'unknown employer'}
        source_url = verification.get('source_url') or ''
        valid_url = urlparse(source_url).scheme == 'https' and bool(urlparse(source_url).hostname)
        deadline = verification.get('deadline')
        expired = False
        if deadline:
            try:
                expired = dt.datetime.fromisoformat(str(deadline).replace('Z','+00:00')).date() < now.date()
            except ValueError:
                pass
        if expired:
            add('vacancy', 'fail', 'The source application deadline has passed.', [str(deadline)])
        else:
            ready = verification.get('status') == 'verified' and fresh and verification.get('full_description') is True and valid_employer and valid_url
            add('vacancy', 'pass' if ready else 'uncertain',
                'Current full vacancy and employer verified at the source.' if ready else 'Full vacancy, employer, current availability or verification freshness needs checking.', [source_url])
    location = verification.get('location') or job.get('location') or ''
    from analyzer.profile_loader import detect_country_from_text
    country = normalize_location(location).country or detect_country_from_text(location)
    targets = candidate.get('target_countries', [])
    add('location', 'pass' if country and country in targets else ('fail' if country and country != 'Unknown' and targets else 'uncertain'),
        f'Employment location: {location}; target countries come from this candidate profile.', [location])
    if job.get('location_fit')=='mismatch':add('location_assessment','fail','Candidate analysis identifies an explicit location mismatch.')
    languages = {language_name(k): v for k, v in candidate.get('languages', {}).items()}
    required = verification.get('language_requirements', [])
    # Explicit working-language fields are job facts and outrank an LLM guess.
    if not required:
        add('language', 'uncertain', 'No verified evidence establishes a suitable working language.')
    else:
        statuses=[]
        for clause in required:
            options = clause.get('any_of', [])
            outcomes=[]
            for option in options:
                ability = languages.get(language_name(option.get('language')))
                if not ability or not ability.get('can_work'):
                    outcomes.append('fail'); continue
                minimum = option.get('minimum_level')
                level = ability.get('level')
                if minimum and (minimum not in LEVELS or level not in LEVELS):
                    outcomes.append('uncertain')
                elif minimum and LEVELS[level] < LEVELS[minimum]:
                    if ability.get('consider_fluency_gap') and option.get('fluency_requested'):
                        outcomes.append('pass')
                        add('language_exception', 'pass', ability.get('fluency_exception_reason','Candidate explicitly accepts this fluency gap; actual proficiency is lower.'), [f'Actual {level}; requested {minimum}'])
                    else:
                        outcomes.append('fail')
                else:
                    outcomes.append('pass')
            statuses.append('pass' if 'pass' in outcomes else ('uncertain' if 'uncertain' in outcomes or not outcomes else 'fail'))
        state = 'fail' if 'fail' in statuses else ('uncertain' if 'uncertain' in statuses else 'pass')
        add('language', state, 'Mandatory working-language clauses compared with candidate proficiency; alternatives are OR, separate clauses are AND.', required)
    auth = candidate.get('work_authorization', {}).get(country, {})
    if auth.get('authorized') is True:
        add('authorization', 'pass', 'Candidate explicitly confirms authorization for this country.')
    elif auth.get('status') and auth.get('consider_planned') is True:
        add('authorization', 'pass', 'Candidate explicitly requests consideration based on PLANNED authorization, not current work rights. Confirm availability and timing before any commitment.', [auth])
    elif auth.get('requires_sponsorship') is True and verification.get('sponsorship') == 'available':
        add('authorization', 'pass', 'Source explicitly offers sponsorship needed by this candidate.')
    elif auth.get('requires_sponsorship') is True and verification.get('sponsorship') == 'unavailable':
        add('authorization', 'fail', 'Candidate needs sponsorship; source explicitly excludes it.')
    else:
        add('authorization', 'uncertain', 'Country-specific work authorization/sponsorship is unconfirmed.')
    seniority = str(job.get('seniority_fit') or '').lower()
    title = str(job.get('title') or '')
    levels = candidate.get('seniority', {})
    forbidden = levels.get('excluded_title_patterns', [])
    senior_title = any(re.search(pattern, title, re.I) for pattern in forbidden)
    patterns = levels.get('excluded_responsibility_patterns', [])
    senior_scope = [m.group(0) for pattern in patterns for m in re.finditer(pattern, description, re.I)]
    years = []
    for match in re.finditer(r'(?:at least|minimum(?: of)?|min\.?|requires?|must have)\s+(\d+)\s*\+?\s*years?\b', description, re.I):
        years.append((int(match[1]), match.group(0)))
    confirmed_years = candidate.get('professional_years_confirmed')
    if senior_title or senior_scope or (seniority == 'stretch' and not levels.get('allow_stretch', False)):
        add('experience', 'fail', 'The role demands senior scope outside this candidate profile.', [title] + senior_scope)
    elif years and confirmed_years is not None and any(year > confirmed_years for year, _ in years):
        add('experience', 'fail', 'Explicit minimum professional experience exceeds confirmed candidate experience.', [quote for _, quote in years])
    elif years and confirmed_years is None:
        add('experience', 'uncertain', 'Exact relevant professional duration must be confirmed; do not sum CV variants or academic projects.', [quote for _, quote in years])
    elif seniority in levels.get('accepted_assessments', []):
        add('experience', 'pass', 'Individual-contributor scope is consistent with configured experience preferences.')
    else:
        add('experience', 'uncertain', 'Evidence of seniority fit is missing.')
    evidence = {item['id']: item for item in candidate.get('evidence', [])}
    assessments = job.get('mandatory_requirements', [])
    if isinstance(assessments, str):
        try: assessments=json.loads(assessments)
        except ValueError: assessments=[]
    if not assessments or job.get('requirements_complete') not in (True, 1):
        add('requirements', 'uncertain', 'Complete source-quoted mandatory requirement assessment is missing; legacy scores cannot qualify a job.')
    else:
        for item in assessments:
            quote = item.get('source_quote', '')
            ids = item.get('candidate_evidence_ids', [])
            outcome = item.get('outcome', 'uncertain')
            valid_quote = bool(quote.strip()) and ' '.join(quote.split()).casefold() in ' '.join(description.split()).casefold()
            valid_evidence = bool(ids) and all(identity in evidence for identity in ids)
            # Academic projects cannot establish mandatory professional tenure or leadership.
            if item.get('category') == 'experience' and valid_evidence:
                valid_evidence = all(evidence[identity]['kind'] == 'professional' for identity in ids)
            if item.get('category') == 'technical' and valid_evidence:
                valid_evidence = all(evidence[identity]['kind'] not in {'candidate_fact','education'} for identity in ids)
            exception = item.get('category')=='language' and any(
                language in quote.lower() and ability.get('consider_fluency_gap') and re.search(r'fluent|fluency',quote,re.I)
                for language,ability in languages.items())
            if exception and outcome=='not_met':
                outcome='met'
                valid_evidence=True
                item=dict(item,explanation='Candidate-approved fluency gap; actual proficiency is unchanged: '+item.get('explanation',''))
            if not valid_quote or (outcome == 'met' and not valid_evidence):
                outcome = 'uncertain'
            elif outcome == 'not_met':
                expl = (item.get('explanation') or '').lower()
                q_lower = quote.lower()
                uncertain_patterns = [
                    'ccna', 'cisco', 'certification', 'certificate', 'driver', 'license', 'driving',
                    'passport', 'nationality', 'citizenship', 'clearance', 'shift', 'shifts',
                    'travel', 'willingness', 'availability', 'no evidence', 'not mentioned',
                    'does not mention', 'profile does not', 'unconfirmed', 'not confirmed'
                ]
                if any(p in expl or p in q_lower for p in uncertain_patterns):
                    outcome = 'uncertain'
            add('mandatory_requirement', {'met':'pass','not_met':'fail'}.get(outcome,'uncertain'), item.get('explanation', 'Requirement assessment'), [quote] + [evidence[i] for i in ids if i in evidence])
        categories = {x.get('category') for x in assessments}
        if not categories.intersection({'technical','experience'}):
            add('requirements', 'uncertain', 'Assessment must cover core technical or experience requirements, not only generic eligibility.')
    if job.get('analysis_vacancy_fingerprint') != vacancy_fingerprint(verification):
        add('analysis_vacancy', 'uncertain', 'Candidate analysis must cover the currently verified vacancy content, not an older description.')
    model = str(job.get('stage2_model') or job.get('model') or '')
    score = job.get('match_score')
    technical = job.get('technical_fit_score')
    strong = isinstance(score,(int,float)) and isinstance(technical,(int,float)) and score >= policy.get('minimum_match_score',85) and technical >= policy.get('minimum_technical_fit',80)
    borderline = isinstance(score,(int,float)) and isinstance(technical,(int,float)) and score >= 65 and technical >= 55
    if job.get('analysis_profile_fingerprint') != candidate['fingerprint']:
        add('analysis_profile', 'uncertain', 'Candidate analysis must be rerun against the current profile revision.')
    if not model or any(word in model.lower() for word in ['heuristic','fallback','unavailable']):
        add('analysis', 'uncertain', 'A successful evidence-grounded candidate analysis is required; no fabricated fallback scores.')
    else:
        add('analysis', 'pass' if strong else ('uncertain' if borderline else 'fail'), 'Ranking scores meet profile thresholds.' if strong else ('Candidate match is borderline; suitable for manual candidate review.' if borderline else 'Candidate match does not meet profile thresholds; eligibility cannot be compensated by growth or market bonuses.'))
    overall = 'rejected' if any(c['status']=='fail' for c in checks) else ('needs_verification' if any(c['status']=='uncertain' for c in checks) else 'qualified')
    return {'job_id':job['id'], 'status':overall, 'checks':checks, 'profile_fingerprint':candidate['fingerprint'], 'evaluated_at':now.isoformat()}
