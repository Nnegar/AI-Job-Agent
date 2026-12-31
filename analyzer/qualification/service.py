"""Re-evaluate pending opportunities without changing jobs or application rows."""
import json
from collections import Counter
from analyzer.candidate_profile import build_candidate_profile
from analyzer.qualification.engine import evaluate
from database.qualification_repository import QualificationRepository


def requalify(db_path, profile, refresh=False, budget=None, verifier=None):
    from database.candidate_job_repository import CandidateJobRepository
    migrated=CandidateJobRepository(str(db_path))
    migrated.close()
    repo=QualificationRepository(db_path)
    candidate=build_candidate_profile(profile)
    if refresh and verifier is None:
        from analyzer.qualification.verification import VacancyVerifier
        policy=profile.get('qualification_policy',{})
        verifier=VacancyVerifier(budget=budget if budget is not None else policy.get('verification_requests_per_run',20), fluent_level=policy.get('fluent_language_minimum_level','C1'))
    counts=Counter()
    results=[]
    try:
        from database.pipeline_scope import preserved_through
        boundary=preserved_through(repo.connection)
        rows=repo.connection.execute('''SELECT j.*, c.match_score,c.technical_fit_score,c.seniority_fit,c.model AS stage2_model,
          c.mandatory_requirements, c.requirements_complete, c.analysis_profile_fingerprint, c.analysis_vacancy_fingerprint FROM jobs j
          JOIN candidate_job_analysis c ON j.id=c.job_id
          LEFT JOIN applications a ON a.job_id=j.id
          WHERE (a.status IS NULL OR a.status='prepared') AND j.source != 'manual' AND j.id > ? ORDER BY j.id''',(boundary,)).fetchall()
        for row in rows:
            job=dict(row)
            verification=repo.verification(job['id'])
            # Fresh source details also feed a future Stage 2 reanalysis.
            from analyzer.qualification.engine import verification_current
            if refresh and verifier.remaining>0 and not verification_current(verification,profile.get('qualification_policy',{})) and verification.get('status')!='closed':
                verification=verifier.verify(job)
                repo.save_verification(job['id'],verification)
            result=evaluate(job,profile,candidate,verification)
            repo.save(result)
            counts[result['status']]+=1
            results.append(result)
        return {'counts':dict(counts),'profile_fingerprint':candidate['fingerprint'],'conflicts':candidate['conflicts'],'results':results}
    finally:repo.close()
