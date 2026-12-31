"""
Master Pipeline Runner Engine.

Executes the full end-to-end autonomous pipeline:
1. Multi-source collection (Greenhouse, Lever, Ashby, Arbeitnow) with capped 7-day lookback.
2. Cross-source deduplication.
3. Stage 1 Relevance Screening.
4. Stage 2 Candidate Profile Matching.
5. Stage 3 Shortlisting Decisions.
6. Personalization & Cover Letter Generation.
7. Market Intelligence & Skill Gap Indexing.
8. Persistent Run Logging & Report Generation.
"""

import datetime
import json
from contextlib import closing
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from analyzer.language.language_evaluator import evaluate_language_compatibility
from analyzer.profile_loader import get_accepted_languages
from analyzer.market.market_analyzer import MarketAnalyzer
from analyzer.stage1.job_intelligence import analyze_job_intelligence
from analyzer.stage2.candidate_analysis import analyze_candidate_job, load_career_profile
from analyzer.stage2.processing import process_candidate
from analyzer.stage3.decision_engine import evaluate_stage3_decision
from collector.unified_collector import UnifiedCollector
from database.application_repository import ApplicationRepository
from database.candidate_job_repository import CandidateJobRepository
from database.cover_letter_repository import CoverLetterRepository
from database.job_ai_repository import JobAIRepository
from database.job_repository import JobRepository
from database.pipeline_run_repository import PipelineRunRepository
from database.stage3_repository import Stage3Repository
from database.sync_repository import SyncRepository
from reports.daily_report_generator import generate_daily_reports


import os

# Canonical Pipeline Batch Configuration
# These govern how many jobs are evaluated per run across each pipeline stage.
# None = process all currently eligible pending jobs until the queue is exhausted.
# Set an integer (or via env/CLI) for controlled testing/safety caps.
DEFAULT_LOOKBACK_DAYS = int(os.getenv("PIPELINE_LOOKBACK_DAYS", "7"))
STAGE1_BATCH_SIZE = int(os.getenv("STAGE1_BATCH_SIZE")) if os.getenv("STAGE1_BATCH_SIZE") else None
STAGE2_BATCH_SIZE = int(os.getenv("STAGE2_BATCH_SIZE")) if os.getenv("STAGE2_BATCH_SIZE") else None
STAGE3_BATCH_SIZE = int(os.getenv("STAGE3_BATCH_SIZE")) if os.getenv("STAGE3_BATCH_SIZE") else None

TRACK_DISPLAY_NAMES = {
    "telecom_ai": "Telecom AI",
    "quality_engineering": "Quality Engineering",
    "cybersecurity": "Cybersecurity",
    "embedded_iot": "Embedded IoT",
    "applied_ai": "Applied AI",
    "sre_cloud": "SRE / Cloud",
    "general": "General",
}


class PipelineRunner:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path or (PROJECT_ROOT / "database" / "jobs.db"))
        self.run_repo = PipelineRunRepository(str(self.db_path))

    def close(self):
        """Closes the run history connection."""
        self.run_repo.close()

    def run_full_pipeline(
        self,
        max_lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        max_stage1_batch: Optional[int] = None,
        max_stage2_batch: Optional[int] = None,
        max_stage3_batch: Optional[int] = None,
        event_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
        collect_jobs: bool = True,
        enable_layer2: bool = True,
        layer2_batch_size: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Executes the entire end-to-end pipeline:
        Phase 1: Layer 1 Broad-Market Collection, Deduplication, Stage 1, Stage 2, Stage 3.
        Company Registry: Qualification evidence extraction and persistent registry updates.
        Phase 2: Persistent Company Monitoring (Layer 2) across selected active companies.
        Phase 2 AI: Layer 2 jobs evaluated through Stage 1, Stage 2, Stage 3.
        Personalization & Market Intelligence: Combined opportunities processed into Action Plan and Needs Review.
        """
        s1_batch = max_stage1_batch if max_stage1_batch is not None else STAGE1_BATCH_SIZE
        s2_batch = max_stage2_batch if max_stage2_batch is not None else STAGE2_BATCH_SIZE
        s3_batch = max_stage3_batch if max_stage3_batch is not None else STAGE3_BATCH_SIZE

        run_id = self.run_repo.start_run()
        started_at = datetime.datetime.now(datetime.timezone.utc)

        def emit(event: Dict[str, Any]):
            if "pipeline_run_id" not in event:
                event["pipeline_run_id"] = run_id
            if event_callback:
                try:
                    event_callback(event)
                except Exception as e:
                    print(f"[PipelineRunner] Error in event callback: {e}")

        # Pre-initialize stage metrics for failure tracking
        total_fetched = 0
        dupes_skipped = 0
        new_jobs_saved = 0
        stage1_processed = 0
        stage1_passed = 0
        stage1_rejected = 0
        stage2_processed = 0
        stage2_strong = 0
        stage2_borderline = 0
        s3_count = 0
        shortlisted_ids = []
        stage2_rejected = 0
        stage2_pending_verification = 0
        stage2_outcomes = []
        stage2_failed = 0
        stage2_new_evaluated = 0
        stage2_new_rejected = 0
        stage2_new_pending = 0
        stage2_backlog_evaluated = 0
        stage2_backlog_rejected = 0
        stage2_backlog_pending = 0
        run_completed = False

        try:
            # -------------------------------------------------------------
            # Phase 0: Initialization
            # -------------------------------------------------------------
            emit({
                "stage": "init",
                "percent": 5,
                "callout": "Connecting to European source APIs...",
            })

            # Capture queue count before run
            app_repo = ApplicationRepository(str(self.db_path))
            summary_before = app_repo.get_pipeline_summary()
            queue_before = summary_before.get("prepared", 0)
            app_repo.close()

            # -------------------------------------------------------------
            # Phase 1: Multi-Source Collection
            # -------------------------------------------------------------
            emit({
                "stage": "collect",
                "percent": 15,
                "callout": "Connecting to Layer 1 Broad Market Discovery (EURES, Arbeitnow)...",
                "data": {
                    "total": 0,
                    "sources_summary": {},
                },
            })

            pending_repo = JobRepository(str(self.db_path))
            try:
                existing_stage1_backlog = len(pending_repo.get_unanalyzed_jobs())
            finally:
                pending_repo.close()
            with closing(sqlite3.connect(self.db_path)) as initial_connection, initial_connection:
                initial_max_job_id = initial_connection.execute('SELECT COALESCE(MAX(id), 0) FROM jobs').fetchone()[0]
            collector = UnifiedCollector(self.db_path) if collect_jobs else None

            def on_collect_progress(p: Dict[str, Any]):
                # SAFE CANCELLATION CHECKPOINT 1: between individual source collector iterations
                source = p.get("source") or p.get("company") or p.get("phase") or "collector"
                fetched = p.get("fetched", 0)
                saved = p.get("saved", 0)
                dupes = p.get("duplicates", 0)
                filtered = p.get("filtered", 0)
                errors = p.get("errors", 0)
                total = p.get("total_fetched") or p.get("total") or 0
                sources_summary = p.get("sources_summary", {})

                if p.get("stage") == "company_selection":
                    callout = f"Layer 2: Selected {p.get('companies_selected', 0)} active companies for monitoring"
                else:
                    callout = f"Fetched {fetched} postings from {source} ({saved} new, {dupes} dupes)"

                emit({
                    "stage": "collect",
                    "percent": 15 + min(20, int((len(sources_summary) / 10) * 20)),
                    "callout": callout,
                    "data": {
                        "source": source,
                        "fetched": fetched,
                        "saved": saved,
                        "duplicates": dupes,
                        "filtered": filtered,
                        "errors": errors,
                        "total": total,
                        "sources_summary": sources_summary,
                        **p,
                    },
                })

            try:
                collect_stats = collector.collect_from_all_sources(
                    max_lookback_days=max_lookback_days,
                    progress_callback=on_collect_progress,
                ) if collector else {'total_fetched': 0, 'duplicates_skipped': 0, 'new_jobs_saved': 0, 'sources_summary': {}}
            except Exception as e:
                print(f"[PipelineRunner] Collection error: {e}")
                collect_stats = {
                    "total_fetched": 0,
                    "duplicates_skipped": 0,
                    "new_jobs_saved": 0,
                    "sources_summary": {},
                }
            finally:
                if collector:
                    collector.close()

            total_fetched = collect_stats.get("total_fetched", 0)
            dupes_skipped = collect_stats.get("duplicates_skipped", 0)
            new_jobs_saved = collect_stats.get("new_jobs_saved", 0)
            collection_filtered = max(0, total_fetched - collect_stats.get(
                'passed_hybrid_filter', dupes_skipped + new_jobs_saved))
            sources_summary = collect_stats.get("sources_summary", {})

            emit({
                "stage": "collect",
                "percent": 38,
                "callout": f"Collection complete: {total_fetched} postings fetched across Layer 1 target markets",
                "data": {
                    "total": total_fetched,
                    "sources_summary": sources_summary,
                },
            })

            # SAFE CANCELLATION CHECKPOINT 2: after collection & deduplication, before Stage 1
            # -------------------------------------------------------------
            # Phase 2: Deduplication
            # -------------------------------------------------------------
            if new_jobs_saved == 0:
                dedupe_callout = f"Deduplicated: {dupes_skipped} duplicates skipped. Database up to date (0 new postings)."
            else:
                dedupe_callout = f"Deduplicated: {dupes_skipped} duplicates skipped, {new_jobs_saved} new unique jobs saved"

            emit({
                "stage": "dedupe",
                "percent": 45,
                "callout": dedupe_callout,
                "data": {
                    "collected": total_fetched,
                    "duplicates": dupes_skipped,
                    "new_jobs": new_jobs_saved,
                },
            })

            # SAFE CANCELLATION CHECKPOINT 3: before Stage 1 batch evaluation
            # -------------------------------------------------------------
            # Phase 3: Stage 1 Relevance Screening
            # -------------------------------------------------------------
            job_repo = JobRepository(str(self.db_path))
            ai_repo = JobAIRepository(str(self.db_path))
            unanalyzed = job_repo.get_unanalyzed_jobs(limit=s1_batch)

            stage1_processed = 0
            stage1_passed = 0
            stage1_rejected = 0
            stage1_strong = 0
            stage1_borderline = 0
            stage1_source_verification = 0
            stage1_rejection_reasons: Dict[str, int] = {}
            stage1_infrastructure_failures = 0
            stage1_infrastructure_errors: Dict[str, int] = {}

            target_s1_jobs = unanalyzed
            total_s1_target = len(target_s1_jobs)

            callout_s1_init = (
                f"Stage 1: Evaluating test batch of {total_s1_target} unanalyzed jobs (limit={s1_batch})..."
                if s1_batch
                else (
                    f"Stage 1: Evaluating all {total_s1_target} pending jobs in database queue..."
                    if total_s1_target > 0
                    else "Stage 1: Database queue is already up to date (0 pending jobs)."
                )
            )

            emit({
                "stage": "stage1",
                "percent": 50,
                "callout": callout_s1_init + f" Existing backlog before collection: {existing_stage1_backlog}; current collection: {new_jobs_saved} new jobs.",
                "data": {
                    "current": 0,
                    "total": total_s1_target or 1,
                    "existing_backlog": existing_stage1_backlog,
                    "current_collection_new": new_jobs_saved,
                    "passed": 0,
                    "rejected": 0,
                },
            })

            for idx, job in enumerate(target_s1_jobs, start=1):
                # SAFE CANCELLATION CHECKPOINT 4: between Stage 1 individual job model requests
                title = job.get("title", "")
                company = job.get("company", "")
                emit({
                    "stage": "stage1",
                    "percent": 50 + int((idx / (total_s1_target or 1)) * 18),
                    "callout": f"Stage 1 analyzing [{idx}/{total_s1_target}]: {title[:32]} at {company}",
                    "data": {
                        "current": idx,
                        "total": total_s1_target,
                        "passed": stage1_passed,
                        "rejected": stage1_rejected,
                    },
                })

                try:
                    result = analyze_job_intelligence(job)
                    result["job_id"] = job["id"]

                    # Deterministic Language Compatibility Gate
                    lang_compat = evaluate_language_compatibility(
                        required_languages=result.get("required_languages", []),
                        preferred_languages=result.get("preferred_languages", []),
                        accepted_languages=get_accepted_languages(),
                    )
                    result["language_status"] = lang_compat["status"]
                    result["language_reason"] = lang_compat["reason"]

                    ai_repo.save_analysis(result)
                    stage1_processed += 1

                    rec = result.get("recommendation")
                    if rec == "send_to_stage_2" and lang_compat["status"] == "compatible":
                        stage1_passed += 1
                        if result.get("relevance_level") == "strong" or result.get("relevance_score", 0) >= 60:
                            stage1_strong += 1
                        else:
                            stage1_borderline += 1
                    elif rec == "needs_source_verification":
                        stage1_source_verification += 1
                        with closing(sqlite3.connect(self.db_path)) as s1_conn, s1_conn:
                            s1_conn.execute("""
                                INSERT OR REPLACE INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                                VALUES (?, 'needs_verification', ?, '', CURRENT_TIMESTAMP)
                            """, (job["id"], json.dumps([{"condition": "source_verification", "status": "uncertain", "reason": result.get("source_verification_reason") or "Incomplete source vacancy"}], ensure_ascii=False)))
                    else:
                        stage1_rejected += 1
                        rej_cat = result.get("rejection_category")
                        if lang_compat["status"] != "compatible":
                            rej_cat = "language_mismatch"
                        if not rej_cat:
                            rej_cat = "clearly_unrelated"
                        stage1_rejection_reasons[rej_cat] = stage1_rejection_reasons.get(rej_cat, 0) + 1
                except Exception as err:
                    print(f"[PipelineRunner] Stage 1 error on job {job['id']}: {err}")
                    # Do not manufacture a successful relevance record or reject on infrastructure failure.
                    # The vacancy stays pending for a later retry.
                    stage1_infrastructure_failures += 1
                    err_type = type(err).__name__
                    stage1_infrastructure_errors[err_type] = stage1_infrastructure_errors.get(err_type, 0) + 1

            job_repo.connection.close()
            ai_repo.connection.close()

            callout_s1_done = f"Stage 1 completed: {stage1_passed} passed to Stage 2 ({stage1_strong} strong, {stage1_borderline} borderline), {stage1_rejected} rejected, {stage1_source_verification} source verification"
            if stage1_infrastructure_failures > 0:
                callout_s1_done += f", {stage1_infrastructure_failures} infrastructure errors (retained for retry)"

            emit({
                "stage": "stage1",
                "percent": 68,
                "callout": callout_s1_done,
                "data": {
                    "current": total_s1_target,
                    "total": total_s1_target or 1,
                    "existing_backlog": existing_stage1_backlog,
                    "current_collection_new": new_jobs_saved,
                    "passed": stage1_passed,
                    "strong": stage1_strong,
                    "borderline": stage1_borderline,
                    "rejected": stage1_rejected,
                    "rejection_reasons": stage1_rejection_reasons,
                    "source_verification": stage1_source_verification,
                    "infrastructure_failures": stage1_infrastructure_failures,
                    "infrastructure_errors": stage1_infrastructure_errors,
                    "pending_retryable": stage1_infrastructure_failures,
                },
            })

            # SAFE CANCELLATION CHECKPOINT 5: before Stage 2 batch evaluation
            # -------------------------------------------------------------
            # Phase 4: Stage 2 Candidate Matching
            # -------------------------------------------------------------
            cand_repo = CandidateJobRepository(str(self.db_path))
            eligible_s2 = cand_repo.get_eligible_stage2_jobs(limit=s2_batch)
            profile = load_career_profile()
            from analyzer.qualification.verification import VacancyVerifier
            from database.qualification_repository import QualificationRepository
            verifier=VacancyVerifier(budget=profile.get('qualification_policy',{}).get('verification_requests_per_run',20), fluent_level=profile.get('qualification_policy',{}).get('fluent_language_minimum_level','C1'))
            verification_repo=QualificationRepository(str(self.db_path))

            stage2_processed = 0
            stage2_strong = 0
            stage2_borderline = 0
            stage2_rejected = 0
            stage2_pending_verification = 0
            stage2_failed = 0
            stage2_new_evaluated = 0
            stage2_new_rejected = 0
            stage2_new_pending = 0
            stage2_backlog_evaluated = 0
            stage2_backlog_rejected = 0
            stage2_backlog_pending = 0
            total_s2_target = len(eligible_s2)

            callout_s2_init = (
                f"Stage 2: Evaluating test batch of {total_s2_target} eligible vacancies (limit={s2_batch})..."
                if s2_batch
                else (
                    f"Stage 2: Evaluating candidate match for all {total_s2_target} eligible vacancies in queue..."
                    if total_s2_target > 0
                    else "Stage 2: Queue is already up to date (0 pending vacancies)."
                )
            )

            emit({
                "stage": "stage2",
                "percent": 70,
                "callout": callout_s2_init,
                "data": {
                    "current": 0,
                    "total": total_s2_target or 1,
                    "strong": 0,
                    "borderline": 0,
                },
            })

            for s2_idx, job in enumerate(eligible_s2, start=1):
                # SAFE CANCELLATION CHECKPOINT 6: between Stage 2 individual job model requests
                emit({
                    "stage": "stage2",
                    "percent": 70 + int((s2_idx / (total_s2_target or 1)) * 14),
                    "callout": f"Stage 2 matching [{s2_idx}/{total_s2_target}]: {job.get('title', '')[:30]} at {job.get('company', '')}",
                    "data": {
                        "current": s2_idx,
                        "total": total_s2_target,
                        "strong": stage2_strong,
                        "borderline": stage2_borderline,
                    },
                })

                try:
                    outcome = process_candidate(job, profile, verifier, verification_repo, cand_repo, analyze_candidate_job)
                except Exception as err:
                    outcome = {'job_id': job['id'], 'outcome': 'analysis_failed', 'reason': type(err).__name__}
                analysis = outcome.pop('analysis', None)
                is_new = job['id'] > initial_max_job_id
                outcome['newly_collected'] = is_new
                stage2_outcomes.append(outcome)
                if outcome['outcome'] == 'evaluated':
                    stage2_processed += 1
                    if is_new:
                        stage2_new_evaluated += 1
                    else:
                        stage2_backlog_evaluated += 1
                    if analysis.get('match_score', 0) >= 75:
                        stage2_strong += 1
                    else:
                        stage2_borderline += 1
                elif outcome['outcome'] == 'rejected':
                    stage2_rejected += 1
                    if is_new:
                        stage2_new_rejected += 1
                    else:
                        stage2_backlog_rejected += 1
                elif outcome['outcome'] == 'pending_verification':
                    stage2_pending_verification += 1
                    if is_new:
                        stage2_new_pending += 1
                    else:
                        stage2_backlog_pending += 1
                else:
                    stage2_failed += 1
                print(f"[Stage2] Job {job['id']}: {outcome['outcome']} ({outcome['reason']})")

            cand_repo.close()
            verification_repo.close()

            emit({
                "stage": "stage2",
                "percent": 85,
                "callout": f"Stage 2 completed: {stage2_processed} evaluated, {stage2_rejected} rejected by profile checks, {stage2_pending_verification} awaiting source verification, {stage2_failed} analysis errors",
                "data": {
                    "current": total_s2_target,
                    "total": total_s2_target or 1,
                    "strong": stage2_strong,
                    "borderline": stage2_borderline,
                    "rejected": stage2_rejected,
                    "pending_verification": stage2_pending_verification,
                    "new_evaluated": stage2_new_evaluated,
                    "new_rejected": stage2_new_rejected,
                    "new_pending": stage2_new_pending,
                    "backlog_evaluated": stage2_backlog_evaluated,
                    "backlog_rejected": stage2_backlog_rejected,
                    "backlog_pending": stage2_backlog_pending,
                },
            })

            # SAFE CANCELLATION CHECKPOINT 7: before Stage 3 batch decision processing
            # -------------------------------------------------------------
            # Phase 5: Stage 3 Decisions & Shortlisting
            # -------------------------------------------------------------
            stage3_repo = Stage3Repository(str(self.db_path))
            s3_unanalyzed = stage3_repo.get_stage2_jobs_for_filtering(only_unanalyzed=True, limit=s3_batch)
            total_s3_target = len(s3_unanalyzed)

            callout_s3_init = (
                f"Stage 3: Calculating application decisions for test batch of {total_s3_target} matches (limit={s3_batch})..."
                if s3_batch
                else (
                    f"Stage 3: Calculating application decisions for all {total_s3_target} candidate matches in queue..."
                    if total_s3_target > 0
                    else "Stage 3: Decisions queue is already up to date (0 pending matches)."
                )
            )

            emit({
                "stage": "final",
                "percent": 88,
                "callout": callout_s3_init,
                "data": {"db": False, "queue": False, "market": False},
            })

            s3_count = 0
            p1_shortlisted_ids = []
            p1_s3_entered = 0
            p1_s3_approved = 0
            p1_s3_rejected = 0
            p1_s3_needs_review = 0
            p1_s3_rejection_reasons = {}

            with ApplicationRepository(str(self.db_path)) as p1_app_repo:
                for s3_job in s3_unanalyzed:
                    # SAFE CANCELLATION CHECKPOINT 8: between Stage 3 individual rule evaluations
                    p1_s3_entered += 1
                    decision = evaluate_stage3_decision(s3_job)
                    stage3_repo.save_decision(decision)
                    dec_val = decision.get('decision')
                    if dec_val == 'apply':
                        shortlisted_ids.append(s3_job['id'])
                        p1_shortlisted_ids.append(s3_job['id'])
                        p1_s3_approved += 1
                        try:
                            p1_app_repo.upsert_application(
                                job_id=s3_job['id'],
                                status='prepared',
                                application_url=s3_job.get('url'),
                                notes=f"Track: {s3_job.get('primary_track', 'general')} | Priority: {str(decision.get('priority', 'medium')).upper()} | Score: {float(decision.get('final_score', 0)):.1f}",
                            )
                        except Exception as app_err:
                            print(f"[PipelineRunner] Error adding job {s3_job['id']} to Action Plan: {app_err}")
                    elif dec_val == 'manual_review':
                        p1_s3_needs_review += 1
                    else:
                        p1_s3_rejected += 1
                        for r in decision.get('decision_reasons', []):
                            if r and r != 'All admission gates passed; score ranks fit and is not an interview probability.':
                                clean_r = r.strip()
                                p1_s3_rejection_reasons[clean_r] = p1_s3_rejection_reasons.get(clean_r, 0) + 1
                    s3_count += 1
            stage3_repo.close()

            # -------------------------------------------------------------
            # Phase 1.5: Company Discovery / Registry Update
            # -------------------------------------------------------------
            comp_eval_count = 0
            new_companies_count = 0
            newly_activated_count = 0
            already_active_count = 0
            queued_count = 0

            emit({
                "stage": "company_discovery",
                "phase": "registry",
                "percent": 80,
                "callout": "Evaluating employer qualification evidence for Company Registry...",
                "data": {"status": "evaluating"},
            })

            try:
                from collector.company_discovery import CompanyDiscoveryEngine
                from database.company_repository import CompanyRepository
                with CompanyRepository(str(self.db_path)) as comp_repo:
                    engine = CompanyDiscoveryEngine(comp_repo, max_active=40)
                    with closing(sqlite3.connect(self.db_path)) as c_conn, c_conn:
                        c_conn.row_factory = sqlite3.Row
                        cur = c_conn.cursor()
                        columns = {r[1] for r in cur.execute("PRAGMA table_info(jobs)")}
                        country_col = "j.country" if "country" in columns else "NULL as country"
                        eval_rows = cur.execute(f"""
                            SELECT
                                j.id, j.company, j.title, j.location, {country_col}, j.url,
                                s1.relevance_score, s1.language_status, s1.language_reason,
                                s2.match_score, s2.reasoning,
                                s3.decision
                            FROM jobs j
                            LEFT JOIN job_ai_analysis s1 ON j.id = s1.job_id
                            LEFT JOIN candidate_job_analysis s2 ON j.id = s2.job_id
                            LEFT JOIN job_stage3_analysis s3 ON j.id = s3.job_id
                            WHERE s1.id IS NOT NULL
                            ORDER BY j.id DESC
                            LIMIT 150
                        """).fetchall()

                        for row in eval_rows:
                            j_dict = {
                                "id": row["id"],
                                "company": row["company"],
                                "title": row["title"],
                                "location": row["location"],
                                "country": row["country"],
                                "url": row["url"],
                            }
                            s1_dict = {
                                "relevance_score": row["relevance_score"],
                                "language_status": row["language_status"],
                                "language_reason": row["language_reason"],
                            }
                            s2_dict = {
                                "match_score": row["match_score"],
                                "reasoning": row["reasoning"],
                            } if row["match_score"] is not None else None
                            s3_dict = {
                                "decision": row["decision"],
                            } if row["decision"] is not None else None

                            qual_res = engine.evaluate_job(j_dict, s1_dict, s2_dict, s3_dict, auto_probe_ats=True)
                            if qual_res:
                                comp_eval_count += 1
                                if qual_res.get("is_new_company"):
                                    new_companies_count += 1
                                if qual_res.get("newly_activated"):
                                    newly_activated_count += 1

                    already_active_count = comp_repo.count_active_companies()
                    queued_count = comp_repo.get_stats().get("by_status", {}).get("monitoring_candidate", 0)

            except Exception as cd_err:
                print(f"[PipelineRunner] Company discovery evaluation error: {cd_err}")

            emit({
                "stage": "company_discovery",
                "phase": "registry",
                "percent": 83,
                "callout": f"Company Registry: {new_companies_count} new companies discovered, {newly_activated_count} newly activated ({already_active_count} active / {queued_count} queued)",
                "data": {
                    "companies_discovered": comp_eval_count,
                    "new_companies": new_companies_count,
                    "newly_activated": newly_activated_count,
                    "already_active": already_active_count,
                    "queued": queued_count,
                },
            })

            # -------------------------------------------------------------
            # Phase 2: Persistent Company Monitoring (Layer 2)
            # -------------------------------------------------------------
            p2_selected_count = 0
            p2_monitored_count = 0
            p2_failed_count = 0
            p2_skipped_count = 0
            p2_fetched = 0
            p2_dupes = 0
            p2_saved = 0
            p2_saved_job_ids = []
            p2_companies_summary = {}

            p2_s1_processed = 0
            p2_s1_passed = 0
            p2_s1_rejected = 0
            p2_s1_infrastructure_failures = 0
            p2_s1_infrastructure_errors = {}

            p2_s2_input = 0
            p2_s2_processed = 0
            p2_s2_strong = 0
            p2_s2_borderline = 0
            p2_s2_sent_to_stage3 = 0
            p2_s2_manual_candidate_check = 0
            p2_s2_rejected = 0
            p2_s2_pending_verification = 0
            p2_s2_failed = 0

            p2_s3_processed = 0
            p2_s3_entered = 0
            p2_s3_approved = 0
            p2_s3_rejected = 0
            p2_s3_needs_review = 0
            p2_s3_rejection_reasons = {}
            p2_shortlisted_ids = []

            if enable_layer2:
                from collector.layer2_monitor import Layer2Monitor
                l2_batch = layer2_batch_size if layer2_batch_size is not None else 40
                l2_monitor = Layer2Monitor(self.db_path)

                selected_companies = l2_monitor.select_companies_for_monitoring(max_companies=l2_batch)
                p2_selected_count = len(selected_companies)

                emit({
                    "stage": "layer2_select",
                    "phase": "phase2",
                    "percent": 84,
                    "callout": f"Phase 2: Selected {p2_selected_count} active companies from persistent monitoring pool",
                    "data": {
                        "selected_count": p2_selected_count,
                        "companies": [c["name"] for c in selected_companies],
                    },
                })

                def on_l2_progress(p: Dict[str, Any]):
                    emit({
                        "stage": "layer2_collect",
                        "phase": "phase2",
                        "percent": 84 + min(6, int((p.get("company_index", 1) / max(1, p.get("company_total", 1))) * 6)),
                        "callout": f"Monitoring [{p.get('company_index', 1)}/{p.get('company_total', 1)}]: {p.get('company')} ({p.get('ats')}) — {p.get('saved', 0)} new, {p.get('duplicates', 0)} dup",
                        "data": p,
                    })

                try:
                    l2_stats = l2_monitor.run_monitoring_batch(
                        companies=selected_companies,
                        progress_callback=on_l2_progress,
                    )
                    p2_monitored_count = l2_stats.get("companies_monitored", 0)
                    p2_failed_count = l2_stats.get("companies_failed", 0)
                    p2_skipped_count = l2_stats.get("companies_skipped", 0)
                    p2_fetched = l2_stats.get("total_fetched", 0)
                    p2_dupes = l2_stats.get("duplicates_skipped", 0)
                    p2_saved = l2_stats.get("new_jobs_saved", 0)
                    p2_saved_job_ids = l2_stats.get("saved_job_ids", [])
                    p2_companies_summary = l2_stats.get("companies_summary", {})
                except Exception as l2_err:
                    print(f"[PipelineRunner] Layer 2 batch monitoring error: {l2_err}")
                finally:
                    l2_monitor.close()

                emit({
                    "stage": "layer2_collect",
                    "phase": "phase2",
                    "percent": 90,
                    "callout": f"Phase 2 Collection complete: {p2_fetched} postings fetched, {p2_saved} new jobs saved across {p2_monitored_count} companies",
                    "data": {
                        "companies_monitored": p2_monitored_count,
                        "fetched": p2_fetched,
                        "saved": p2_saved,
                        "duplicates": p2_dupes,
                    },
                })

                # -------------------------------------------------------------
                # Phase 2 AI Pipeline: Stage 1, 2, 3 for New Layer 2 Jobs
                # -------------------------------------------------------------
                if p2_saved_job_ids:
                    l2_job_repo = JobRepository(str(self.db_path))
                    l2_ai_repo = JobAIRepository(str(self.db_path))
                    l2_cand_repo = CandidateJobRepository(str(self.db_path))
                    l2_s3_repo = Stage3Repository(str(self.db_path))
                    l2_verifier = VacancyVerifier(budget=20, fluent_level=profile.get('qualification_policy', {}).get('fluent_language_minimum_level', 'C1'))
                    l2_verification_repo = QualificationRepository(str(self.db_path))

                    try:
                        # Retrieve newly saved Layer 2 jobs
                        placeholders = ",".join("?" for _ in p2_saved_job_ids)
                        with closing(sqlite3.connect(self.db_path)) as conn, conn:
                            conn.row_factory = sqlite3.Row
                            l2_jobs = [dict(r) for r in conn.execute(f"SELECT * FROM jobs WHERE id IN ({placeholders})", p2_saved_job_ids).fetchall()]

                        # Stage 1 for Layer 2 jobs
                        p2_eligible_s2_jobs = []
                        for l2_idx, l2_job in enumerate(l2_jobs, start=1):
                            emit({
                                "stage": "layer2_stage1",
                                "phase": "phase2",
                                "percent": 90 + min(2, int((l2_idx / max(1, len(l2_jobs))) * 2)),
                                "callout": f"Layer 2 Stage 1 [{l2_idx}/{len(l2_jobs)}]: {l2_job.get('title', '')[:30]} at {l2_job.get('company', '')}",
                                "data": {"current": l2_idx, "total": len(l2_jobs)},
                            })
                            try:
                                res1 = analyze_job_intelligence(l2_job)
                                res1["job_id"] = l2_job["id"]
                                lang1 = evaluate_language_compatibility(
                                    required_languages=res1.get("required_languages", []),
                                    preferred_languages=res1.get("preferred_languages", []),
                                    accepted_languages=get_accepted_languages(),
                                )
                                res1["language_status"] = lang1["status"]
                                res1["language_reason"] = lang1["reason"]
                                l2_ai_repo.save_analysis(res1)
                                p2_s1_processed += 1
                                if res1.get("recommendation") == "send_to_stage_2" and lang1["status"] == "compatible":
                                    p2_s1_passed += 1
                                    p2_eligible_s2_jobs.append(l2_job)
                                else:
                                    p2_s1_rejected += 1
                            except Exception as e1:
                                print(f"[PipelineRunner] Layer 2 Stage 1 error on job {l2_job['id']}: {e1}")
                                p2_s1_infrastructure_failures += 1
                                err_type = type(e1).__name__
                                p2_s1_infrastructure_errors[err_type] = p2_s1_infrastructure_errors.get(err_type, 0) + 1

                        # Stage 2 for Layer 2 jobs
                        p2_s2_input = len(p2_eligible_s2_jobs)
                        p2_s2_sent_to_stage3 = 0
                        p2_s2_manual_candidate_check = 0
                        p2_eligible_s3_jobs = []
                        for l2_s2_idx, l2_s2_job in enumerate(p2_eligible_s2_jobs, start=1):
                            emit({
                                "stage": "layer2_stage2",
                                "phase": "phase2",
                                "percent": 92 + min(2, int((l2_s2_idx / max(1, len(p2_eligible_s2_jobs))) * 2)),
                                "callout": f"Layer 2 Stage 2 [{l2_s2_idx}/{len(p2_eligible_s2_jobs)}]: {l2_s2_job.get('title', '')[:30]} at {l2_s2_job.get('company', '')}",
                                "data": {"current": l2_s2_idx, "total": len(p2_eligible_s2_jobs)},
                            })
                            try:
                                outcome = process_candidate(l2_s2_job, profile, l2_verifier, l2_verification_repo, l2_cand_repo, analyze_candidate_job)
                                analysis = outcome.pop('analysis', None)
                                outcome['newly_collected'] = True
                                stage2_outcomes.append(outcome)

                                if outcome['outcome'] == 'evaluated':
                                    p2_s2_processed += 1
                                    p2_s2_sent_to_stage3 += 1
                                    if analysis and analysis.get('match_score', 0) >= 75:
                                        p2_s2_strong += 1
                                    else:
                                        p2_s2_borderline += 1
                                    p2_eligible_s3_jobs.append(l2_s2_job)
                                elif outcome['outcome'] == 'rejected':
                                    p2_s2_rejected += 1
                                elif outcome['outcome'] == 'pending_verification':
                                    p2_s2_pending_verification += 1
                                else:
                                    p2_s2_failed += 1
                            except Exception as e2:
                                print(f"[PipelineRunner] Layer 2 Stage 2 error on job {l2_s2_job['id']}: {e2}")
                                p2_s2_failed += 1

                        # Stage 3 for Layer 2 jobs
                        with ApplicationRepository(str(self.db_path)) as l2_app_repo:
                            for l2_s3_job in p2_eligible_s3_jobs:
                                try:
                                    p2_s3_entered += 1
                                    decision = evaluate_stage3_decision(l2_s3_job)
                                    if "job_id" not in decision:
                                        decision["job_id"] = l2_s3_job["id"]
                                    l2_s3_repo.save_decision(decision)
                                    p2_s3_processed += 1
                                    dec_val = decision.get('decision')
                                    if dec_val == 'apply':
                                        shortlisted_ids.append(l2_s3_job['id'])
                                        p2_shortlisted_ids.append(l2_s3_job['id'])
                                        p2_s3_approved += 1
                                        try:
                                            l2_app_repo.upsert_application(
                                                job_id=l2_s3_job['id'],
                                                status='prepared',
                                                application_url=l2_s3_job.get('url'),
                                                notes=f"Track: {l2_s3_job.get('primary_track', 'general')} | Priority: {str(decision.get('priority', 'medium')).upper()} | Score: {float(decision.get('final_score', 0)):.1f}",
                                            )
                                        except Exception as app_err:
                                            print(f"[PipelineRunner] Layer 2 error adding job {l2_s3_job['id']} to Action Plan: {app_err}")
                                    elif dec_val == 'manual_review':
                                        p2_s3_needs_review += 1
                                    else:
                                        p2_s3_rejected += 1
                                        for r in decision.get('decision_reasons', []):
                                            if r and r != 'All admission gates passed; score ranks fit and is not an interview probability.':
                                                clean_r = r.strip()
                                                p2_s3_rejection_reasons[clean_r] = p2_s3_rejection_reasons.get(clean_r, 0) + 1
                                except Exception as e3:
                                    print(f"[PipelineRunner] Layer 2 Stage 3 error on job {l2_s3_job['id']}: {e3}")

                        # Update Layer 2 Company Evidence (One-Way, Non-Recursive)
                        try:
                            with CompanyRepository(str(self.db_path)) as l2_comp_repo:
                                l2_engine = CompanyDiscoveryEngine(l2_comp_repo, max_active=40)
                                for l2_ev_job in l2_jobs:
                                    s1_row = l2_ai_repo.get_analysis_by_job_id(l2_ev_job["id"])
                                    s2_row = l2_cand_repo.get_analysis_by_job_id(l2_ev_job["id"])
                                    s3_row = l2_s3_repo.get_decision_by_job_id(l2_ev_job["id"])
                                    if s1_row:
                                        l2_engine.evaluate_job(l2_ev_job, s1_row, s2_row, s3_row, auto_probe_ats=False)
                        except Exception as l2_ev_err:
                            print(f"[PipelineRunner] Layer 2 company evidence update error: {l2_ev_err}")

                    finally:
                        l2_job_repo.close()
                        l2_ai_repo.close()
                        l2_cand_repo.close()
                        l2_s3_repo.close()
                        l2_verification_repo.close()

            # -------------------------------------------------------------
            # Phase 6: Personalization & Cover Letters
            # -------------------------------------------------------------
            emit({
                "stage": "final",
                "phase": "final",
                "percent": 94,
                "callout": "Personalization: Generating tailored CV selections & application packages...",
                "data": {"db": True, "queue": False, "market": False},
            })

            from scripts.run_daily_pipeline import run_personalization
            try:
                new_letters = run_personalization(db_path=self.db_path)
            except Exception as e:
                print(f"[PipelineRunner] Personalization error: {e}")
                new_letters = 0

            # Calculate reconciled Stage 3 and Cover Letter metrics
            total_s3_entered = p1_s3_entered + p2_s3_entered
            total_s3_approved = p1_s3_approved + p2_s3_approved
            total_s3_rejected = p1_s3_rejected + p2_s3_rejected
            total_s3_needs_review = p1_s3_needs_review + p2_s3_needs_review

            total_s3_rejection_reasons = {}
            for r, c in p1_s3_rejection_reasons.items():
                total_s3_rejection_reasons[r] = total_s3_rejection_reasons.get(r, 0) + c
            for r, c in p2_s3_rejection_reasons.items():
                total_s3_rejection_reasons[r] = total_s3_rejection_reasons.get(r, 0) + c

            with CoverLetterRepository(str(self.db_path)) as cl_repo:
                total_cl_generated = sum(1 for jid in shortlisted_ids if cl_repo.get_draft_by_job_id(jid) is not None)
                total_cl_pending = max(0, len(shortlisted_ids) - total_cl_generated)
                total_cl_failed = getattr(new_letters, 'failed', 0) if hasattr(new_letters, 'failed') else 0

            # -------------------------------------------------------------
            # Phase 7: Market Intelligence & Report Generation
            # -------------------------------------------------------------
            emit({
                "stage": "final",
                "phase": "final",
                "percent": 97,
                "callout": "Indexing European market skills and compiling daily digest reports...",
                "data": {"db": True, "queue": True, "market": True},
            })

            market_analyzer = MarketAnalyzer(self.db_path)
            try:
                market_analyzer.index_all_analyzed_jobs()
            except Exception as e:
                print(f"[PipelineRunner] Market analyzer error: {e}")
            finally:
                market_analyzer.close()

            # Update sync state
            sync_repo = SyncRepository(str(self.db_path))
            sync_repo.update_sync_state("unified", "all", jobs_collected=new_jobs_saved + p2_saved)
            sync_repo.close()

            # Check queue count after run
            app_repo = ApplicationRepository(str(self.db_path))
            summary_after = app_repo.get_pipeline_summary()
            queue_after = summary_after.get("prepared", 0)
            app_repo.close()

            # Completion metrics describe decisions made in this run, not tracker history.
            domains_count = {}
            with closing(sqlite3.connect(self.db_path)) as conn, conn:
                database_total = conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
                if shortlisted_ids:
                    placeholders = ','.join('?' for _ in shortlisted_ids)
                    rows = conn.execute(
                        'SELECT primary_track, COUNT(*) FROM candidate_job_analysis '
                        f'WHERE job_id IN ({placeholders}) GROUP BY primary_track',
                        shortlisted_ids,
                    ).fetchall()
                    for track_raw, cnt in rows:
                        track_raw = track_raw or 'general'
                        clean_name = TRACK_DISPLAY_NAMES.get(track_raw, track_raw.replace('_', ' ').title())
                        domains_count[clean_name] = cnt
            total_shortlisted = len(shortlisted_ids)

            # -------------------------------------------------------------
            # Phase 8: Record Completion in Database & Regenerate Reports
            # -------------------------------------------------------------
            total_new_jobs = new_jobs_saved + p2_saved
            total_needs_review = stage2_pending_verification + p2_s2_pending_verification
            total_rejected = stage1_rejected + stage2_rejected + p2_s1_rejected + p2_s2_rejected

            summary = {
                "pipeline_run_id": run_id,
                # Phase 1 Metrics
                "phase1": {
                    "sources_queried": len(sources_summary),
                    "jobs_fetched": total_fetched,
                    "new_jobs": new_jobs_saved,
                    "duplicates": dupes_skipped,
                    "filtered": collection_filtered,
                    "sources_summary": sources_summary,
                    "stage1_evaluated": stage1_processed,
                    "stage1_passed": stage1_passed,
                    "stage1_rejected": stage1_rejected,
                    "stage1_infrastructure_failures": stage1_infrastructure_failures,
                    "stage2_evaluated": stage2_processed,
                    "stage2_passed": stage2_strong + stage2_borderline,
                    "stage2_rejected": stage2_rejected,
                    "needs_review": stage2_pending_verification,
                    "stage3_entered": p1_s3_entered,
                    "stage3_approved": p1_s3_approved,
                    "stage3_rejected": p1_s3_rejected,
                    "stage3_needs_review": p1_s3_needs_review,
                    "action_plan": p1_s3_approved,
                },
                # Company Registry Metrics
                "company_registry": {
                    "companies_discovered": comp_eval_count,
                    "new_companies": new_companies_count,
                    "newly_activated": newly_activated_count,
                    "already_active": already_active_count,
                    "queued": queued_count,
                    "monitoring_capacity": 40,
                },
                # Phase 2 Metrics
                "phase2": {
                    "companies_selected": p2_selected_count,
                    "companies_monitored": p2_monitored_count,
                    "companies_skipped": p2_skipped_count,
                    "companies_failed": p2_failed_count,
                    "jobs_fetched": p2_fetched,
                    "new_jobs": p2_saved,
                    "duplicates": p2_dupes,
                    "stage1_evaluated": p2_s1_processed,
                    "stage1_passed": p2_s1_passed,
                    "stage1_rejected": p2_s1_rejected,
                    "stage1_infrastructure_failures": p2_s1_infrastructure_failures,
                    "stage2_input": p2_s2_input,
                    "stage2_evaluated": p2_s2_processed,
                    "stage2_passed": p2_s2_sent_to_stage3,
                    "stage2_sent_to_stage3": p2_s2_sent_to_stage3,
                    "stage2_manual_candidate_check": p2_s2_manual_candidate_check,
                    "stage2_source_verification": p2_s2_pending_verification,
                    "stage2_rejected": p2_s2_rejected,
                    "stage2_failed": p2_s2_failed,
                    "needs_review": p2_s2_pending_verification,
                    "stage3_entered": p2_s3_entered,
                    "stage3_approved": p2_s3_approved,
                    "stage3_action_plan": p2_s3_approved,
                    "stage3_rejected": p2_s3_rejected,
                    "stage3_needs_review": p2_s3_needs_review,
                    "stage3_manual_check": p2_s3_needs_review,
                    "action_plan": p2_s3_approved,
                    "run_action_plan": p2_s3_approved,
                    "run_manual_candidate_check": p2_s2_manual_candidate_check + p2_s3_needs_review,
                    "run_source_verification": p2_s2_pending_verification,
                    "run_rejected": p2_s1_rejected + p2_s2_rejected + p2_s3_rejected,
                    "companies_summary": p2_companies_summary,
                },
                # Stage 3 Final Decision & Application Preparation
                "stage3": {
                    "entered": total_s3_entered,
                    "approved": total_s3_approved,
                    "action_plan": total_s3_approved,
                    "rejected": total_s3_rejected,
                    "needs_review": total_s3_needs_review,
                    "rejection_reasons": total_s3_rejection_reasons,
                    "cover_letters_generated": total_cl_generated,
                    "cover_letters_pending": total_cl_pending,
                    "cover_letters_failed": total_cl_failed,
                },
                # Final Combined Metrics
                "final": {
                    "total_new_jobs": total_new_jobs,
                    "total_action_plan": total_s3_approved,
                    "total_needs_review": total_needs_review + total_s3_needs_review,
                    "total_rejected": total_rejected + total_s3_rejected,
                },
                # Backwards-compatible root keys
                "collected": total_fetched + p2_fetched,
                "duplicates": dupes_skipped + p2_dupes,
                "new_jobs": total_new_jobs,
                "stage1_evaluated": stage1_processed + p2_s1_processed,
                "stage1_infrastructure_failures": stage1_infrastructure_failures + p2_s1_infrastructure_failures,
                "stage1_pending_retryable": stage1_infrastructure_failures + p2_s1_infrastructure_failures,
                "stage2_evaluated": stage2_processed + p2_s2_processed,
                "stage2_rejected": stage2_rejected + p2_s2_rejected,
                "stage2_new_evaluated": stage2_new_evaluated,
                "stage2_new_rejected": stage2_new_rejected,
                "stage2_new_pending": stage2_new_pending,
                "stage2_backlog_evaluated": stage2_backlog_evaluated,
                "stage2_backlog_rejected": stage2_backlog_rejected,
                "stage2_backlog_pending": stage2_backlog_pending,
                "filtered": collection_filtered,
                "sources_summary": sources_summary,
                "stage2_pending_verification": total_needs_review,
                "stage2_failed": stage2_failed + p2_s2_failed,
                "stage2_candidates": total_s2_target + len(p2_saved_job_ids),
                "stage2_outcomes": stage2_outcomes,
                "stage3_entered": total_s3_entered,
                "stage3_approved": total_s3_approved,
                "stage3_action_plan": total_s3_approved,
                "stage3_rejected": total_s3_rejected,
                "stage3_needs_review": total_s3_needs_review,
                "stage3_rejection_reasons": total_s3_rejection_reasons,
                "cover_letters_generated": total_cl_generated,
                "cover_letters_pending": total_cl_pending,
                "cover_letters_failed": total_cl_failed,
                "database_total": database_total,
                "shortlisted": total_s3_approved,
                "domains": domains_count,
                "queue_before": queue_before,
                "queue_after": queue_after,
            }

            self.run_repo.complete_run(run_id, summary)
            run_completed = True

            # Regenerate report with the new completion time!
            generate_daily_reports(db_path=self.db_path)
            last_run_str = self.run_repo.get_last_run_display()

            # Emit final completed event
            emit({
                "stage": "complete",
                "percent": 100,
                "callout": f"Pipeline completed! {new_jobs_saved} new jobs processed.",
                "last_run": last_run_str,
                "summary": summary,
            })

            return summary
        except Exception as exc:
            if not run_completed:
                partial_summary = {
                    "collected": total_fetched,
                    "duplicates": dupes_skipped,
                    "new_jobs": new_jobs_saved,
                    "stage1_evaluated": stage1_processed,
                    "stage2_evaluated": stage2_processed,
                    "stage2_strong": stage2_strong,
                    "stage2_borderline": stage2_borderline,
                    "shortlisted": s3_count,
                }
                try:
                    self.run_repo.fail_run(
                        run_id,
                        error_message=str(exc),
                        partial_summary=partial_summary,
                    )
                except Exception as repo_err:
                    print(f"[PipelineRunner] Error recording run failure: {repo_err}")
            raise

    def run_layer2_pipeline(
        self,
        layer2_batch_size: Optional[int] = None,
        event_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Executes dedicated Layer 2 Company Monitoring and AI evaluation:
        Phase 1: Company Selection (auditing active, eligible, pending, unmonitorable).
        Phase 2: Company Monitoring across all active employers (up to 40-company pool cap).
        Phase 3: AI Pipeline (Stage 1, Stage 2, Stage 3) on newly saved vacancies.
        Phase 4: Summary Completion reporting.
        """
        run_id = self.run_repo.start_run()
        started_at = datetime.datetime.now(datetime.timezone.utc)

        def emit(event: Dict[str, Any]):
            if "pipeline_run_id" not in event:
                event["pipeline_run_id"] = run_id
            if event_callback:
                try:
                    event_callback(event)
                except Exception as e:
                    print(f"[PipelineRunner] Error in Layer 2 event callback: {e}")

        l2_batch = layer2_batch_size if layer2_batch_size is not None else 40
        from collector.layer2_monitor import Layer2Monitor
        from analyzer.qualification.verification import VacancyVerifier
        from database.qualification_repository import QualificationRepository

        profile = load_career_profile()
        l2_monitor = Layer2Monitor(self.db_path)

        def on_l2_progress(p: Dict[str, Any]):
            emit(p)

        try:
            l2_stats = l2_monitor.run_monitoring_batch(
                max_companies=l2_batch,
                run_id=f"run_{run_id}",
                progress_callback=on_l2_progress,
            )
        finally:
            l2_monitor.close()

        p2_monitored_count = l2_stats.get("companies_monitored", 0)
        p2_failed_count = l2_stats.get("companies_failed", 0)
        p2_skipped_count = l2_stats.get("companies_skipped", 0)
        p2_fetched = l2_stats.get("total_fetched", 0)
        p2_dupes = l2_stats.get("duplicates_skipped", 0)
        p2_saved = l2_stats.get("new_jobs_saved", 0)
        p2_saved_job_ids = l2_stats.get("saved_job_ids", [])
        p2_companies_summary = l2_stats.get("companies_summary", {})

        p2_s1_processed = 0
        p2_s1_passed = 0
        p2_s1_rejected = 0
        p2_s1_strong = 0
        p2_s1_borderline = 0
        p2_s1_source_verification = 0
        p2_s1_rejection_reasons: Dict[str, int] = {}
        p2_s1_infrastructure_failures = 0
        p2_s1_infrastructure_errors: Dict[str, int] = {}
        p2_s2_input = 0
        p2_s2_processed = 0
        p2_s2_strong = 0
        p2_s2_borderline = 0
        p2_s2_sent_to_stage3 = 0
        p2_s2_manual_candidate_check = 0
        p2_s2_rejected = 0
        p2_s2_pending_verification = 0
        p2_s2_failed = 0
        p2_s3_processed = 0
        p2_s3_entered = 0
        p2_s3_approved = 0
        p2_s3_rejected = 0
        p2_s3_needs_review = 0
        p2_s3_rejection_reasons = {}
        p2_shortlisted_ids = []

        # Phase 3 AI Pipeline for newly saved Layer 2 jobs
        if p2_saved_job_ids:
            l2_ai_repo = JobAIRepository(str(self.db_path))
            l2_cand_repo = CandidateJobRepository(str(self.db_path))
            l2_s3_repo = Stage3Repository(str(self.db_path))
            l2_verifier = VacancyVerifier(budget=20, fluent_level=profile.get('qualification_policy', {}).get('fluent_language_minimum_level', 'C1'))
            l2_verification_repo = QualificationRepository(str(self.db_path))

            placeholders = ",".join("?" for _ in p2_saved_job_ids)
            with closing(sqlite3.connect(self.db_path)) as conn, conn:
                conn.row_factory = sqlite3.Row
                l2_jobs = [dict(r) for r in conn.execute(f"SELECT * FROM jobs WHERE id IN ({placeholders})", p2_saved_job_ids).fetchall()]

            p2_eligible_s2_jobs = []
            for l2_idx, l2_job in enumerate(l2_jobs, start=1):
                emit({
                    "pipeline_run_id": run_id,
                    "phase": "layer2",
                    "stage": "job_processing",
                    "substage": "stage1",
                    "status": "running",
                    "current": l2_idx,
                    "total": len(l2_jobs),
                    "job_title": l2_job.get("title", ""),
                    "company": l2_job.get("company", ""),
                })
                try:
                    res1 = analyze_job_intelligence(l2_job)
                    res1["job_id"] = l2_job["id"]
                    lang1 = evaluate_language_compatibility(
                        required_languages=res1.get("required_languages", []),
                        preferred_languages=res1.get("preferred_languages", []),
                        accepted_languages=get_accepted_languages(),
                    )
                    res1["language_status"] = lang1["status"]
                    res1["language_reason"] = lang1["reason"]
                    l2_ai_repo.save_analysis(res1)
                    p2_s1_processed += 1

                    rec1 = res1.get("recommendation")
                    if rec1 == "send_to_stage_2" and lang1["status"] == "compatible":
                        p2_s1_passed += 1
                        if res1.get("relevance_level") == "strong" or res1.get("relevance_score", 0) >= 60:
                            p2_s1_strong += 1
                        else:
                            p2_s1_borderline += 1
                        p2_eligible_s2_jobs.append(l2_job)
                    elif rec1 == "needs_source_verification":
                        p2_s1_source_verification += 1
                        with closing(sqlite3.connect(self.db_path)) as s1_conn, s1_conn:
                            s1_conn.execute("""
                                INSERT OR REPLACE INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                                VALUES (?, 'needs_verification', ?, '', CURRENT_TIMESTAMP)
                            """, (l2_job["id"], json.dumps([{"condition": "source_verification", "status": "uncertain", "reason": res1.get("source_verification_reason") or "Incomplete source vacancy"}], ensure_ascii=False)))
                    else:
                        p2_s1_rejected += 1
                        rej_cat1 = res1.get("rejection_category")
                        if lang1["status"] != "compatible":
                            rej_cat1 = "language_mismatch"
                        if not rej_cat1:
                            rej_cat1 = "clearly_unrelated"
                        p2_s1_rejection_reasons[rej_cat1] = p2_s1_rejection_reasons.get(rej_cat1, 0) + 1
                except Exception as e1:
                    print(f"[PipelineRunner] Layer 2 Stage 1 error on job {l2_job['id']}: {e1}")
                    p2_s1_infrastructure_failures += 1
                    err_type = type(e1).__name__
                    p2_s1_infrastructure_errors[err_type] = p2_s1_infrastructure_errors.get(err_type, 0) + 1

            p2_s2_input = len(p2_eligible_s2_jobs)
            p2_s2_sent_to_stage3 = 0
            p2_s2_manual_candidate_check = 0
            p2_eligible_s3_jobs = []
            for l2_s2_idx, l2_s2_job in enumerate(p2_eligible_s2_jobs, start=1):
                emit({
                    "pipeline_run_id": run_id,
                    "phase": "layer2",
                    "stage": "job_processing",
                    "substage": "stage2",
                    "status": "running",
                    "current": l2_s2_idx,
                    "total": len(p2_eligible_s2_jobs),
                    "job_title": l2_s2_job.get("title", ""),
                    "company": l2_s2_job.get("company", ""),
                })
                try:
                    outcome = process_candidate(l2_s2_job, profile, l2_verifier, l2_verification_repo, l2_cand_repo, analyze_candidate_job)
                    analysis = outcome.pop('analysis', None)
                    if outcome['outcome'] == 'evaluated':
                        p2_s2_processed += 1
                        p2_s2_sent_to_stage3 += 1
                        if analysis and analysis.get('match_score', 0) >= 75:
                            p2_s2_strong += 1
                        else:
                            p2_s2_borderline += 1
                        p2_eligible_s3_jobs.append(l2_s2_job)
                    elif outcome['outcome'] == 'rejected':
                        p2_s2_rejected += 1
                    elif outcome['outcome'] == 'pending_verification':
                        p2_s2_pending_verification += 1
                        with closing(sqlite3.connect(self.db_path)) as s2_conn, s2_conn:
                            s2_conn.execute("""
                                INSERT OR REPLACE INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                                VALUES (?, 'needs_verification', ?, '', CURRENT_TIMESTAMP)
                            """, (l2_s2_job["id"], json.dumps([{"condition": "source_verification", "status": "uncertain", "reason": outcome.get("reason") or "Incomplete source description"}], ensure_ascii=False)))
                    else:
                        p2_s2_failed += 1
                except Exception as e2:
                    print(f"[PipelineRunner] Layer 2 Stage 2 error on job {l2_s2_job['id']}: {e2}")
                    p2_s2_failed += 1

            with ApplicationRepository(str(self.db_path)) as l2_app_repo:
                for l2_s3_job in p2_eligible_s3_jobs:
                    try:
                        p2_s3_entered += 1
                        decision = evaluate_stage3_decision(l2_s3_job)
                        if "job_id" not in decision:
                            decision["job_id"] = l2_s3_job["id"]
                        l2_s3_repo.save_decision(decision)
                        p2_s3_processed += 1
                        dec_val = decision.get('decision')
                        if dec_val == 'apply':
                            p2_shortlisted_ids.append(l2_s3_job['id'])
                            p2_s3_approved += 1
                            try:
                                l2_app_repo.upsert_application(
                                    job_id=l2_s3_job['id'],
                                    status='prepared',
                                    application_url=l2_s3_job.get('url'),
                                    notes=f"Track: {l2_s3_job.get('primary_track', 'general')} | Priority: {str(decision.get('priority', 'medium')).upper()} | Score: {float(decision.get('final_score', 0)):.1f}",
                                )
                            except Exception as app_err:
                                print(f"[PipelineRunner] Layer 2 error adding job {l2_s3_job['id']} to Action Plan: {app_err}")
                        elif dec_val == 'manual_review':
                            p2_s3_needs_review += 1
                        else:
                            p2_s3_rejected += 1
                            for r in decision.get('decision_reasons', []):
                                if r and r != 'All admission gates passed; score ranks fit and is not an interview probability.':
                                    clean_r = r.strip()
                                    p2_s3_rejection_reasons[clean_r] = p2_s3_rejection_reasons.get(clean_r, 0) + 1
                    except Exception as e3:
                        print(f"[PipelineRunner] Layer 2 Stage 3 error on job {l2_s3_job['id']}: {e3}")

        # Check Cover Letters for shortlisted Layer 2 jobs
        with CoverLetterRepository(str(self.db_path)) as cl_repo:
            l2_cl_generated = sum(1 for jid in p2_shortlisted_ids if cl_repo.get_draft_by_job_id(jid) is not None)
            l2_cl_pending = max(0, len(p2_shortlisted_ids) - l2_cl_generated)
            l2_cl_failed = 0

        # Index newly analyzed skills into market intelligence
        try:
            from analyzer.market.market_analyzer import MarketAnalyzer
            ma = MarketAnalyzer(self.db_path)
            ma.index_all_analyzed_jobs()
            ma.close()
        except Exception as ma_err:
            print(f"[PipelineRunner] Layer 2 Market analyzer error: {ma_err}")

        # Funnel summary breakdown matching Sections 17 & 18
        funnel_data = {
            "new_jobs_saved": p2_saved,
            "stage1": {
                "evaluated": p2_s1_processed,
                "sent_to_stage2": p2_s1_passed,
                "strong": p2_s1_strong,
                "borderline": p2_s1_borderline,
                "rejected": p2_s1_rejected,
                "rejection_breakdown": p2_s1_rejection_reasons,
                "source_verification": p2_s1_source_verification,
                "infrastructure_failures": p2_s1_infrastructure_failures,
                "infrastructure_errors": p2_s1_infrastructure_errors,
                "pending_retryable": p2_s1_infrastructure_failures,
            },
            "stage2": {
                "input": p2_s2_input,
                "evaluated": p2_s2_processed,
                "sent_to_stage3": p2_s2_sent_to_stage3,
                "manual_candidate_check": p2_s2_manual_candidate_check,
                "source_verification": p2_s2_pending_verification,
                "rejected": p2_s2_rejected,
                "errors": p2_s2_failed,
            },
            "stage3": {
                "entered": p2_s3_entered,
                "approved": p2_s3_approved,
                "manual_candidate_check": p2_s3_needs_review,
                "rejected": p2_s3_rejected,
                "rejection_reasons": p2_s3_rejection_reasons,
            },
            "action_plan": {
                "added": p2_s3_approved,
            },
            "cover_letters": {
                "generated": l2_cl_generated,
                "pending": l2_cl_pending,
            },
        }

        # Completion Event
        completion_event = {
            "pipeline_run_id": run_id,
            "phase": "layer2",
            "stage": "complete",
            "status": "completed",
            "active_count": l2_stats.get("active_count", 0),
            "max_active_pool": 40,
            "eligible_count": l2_stats.get("eligible_count", 0),
            "monitorable_count": l2_stats.get("eligible_count", 0),
            "companies_selected": l2_stats.get("companies_selected", 0),
            "companies_monitored": p2_monitored_count,
            "companies_failed": p2_failed_count,
            "companies_skipped": p2_skipped_count,
            "unmonitorable_count": p2_skipped_count,
            "pending_activation_count": l2_stats.get("pending_activation_count", 0),
            "deferred_count": 0,
            "jobs_fetched": p2_fetched,
            "new_jobs": p2_saved,
            "duplicates": p2_dupes,
            "stage1_evaluated": p2_s1_processed,
            "stage1_passed": p2_s1_passed,
            "stage1_strong": p2_s1_strong,
            "stage1_borderline": p2_s1_borderline,
            "stage1_rejected": p2_s1_rejected,
            "stage1_source_verification": p2_s1_source_verification,
            "stage1_rejection_reasons": p2_s1_rejection_reasons,
            "stage1_infrastructure_failures": p2_s1_infrastructure_failures,
            "stage1_pending_retryable": p2_s1_infrastructure_failures,
            "stage2_input": p2_s2_input,
            "stage2_evaluated": p2_s2_processed,
            "stage2_passed": p2_s2_sent_to_stage3,
            "stage2_sent_to_stage3": p2_s2_sent_to_stage3,
            "stage2_manual_candidate_check": p2_s2_manual_candidate_check,
            "stage2_needs_review": p2_s2_manual_candidate_check,
            "stage2_source_verification": p2_s2_pending_verification,
            "stage2_rejected": p2_s2_rejected,
            "stage2_failed": p2_s2_failed,
            "stage3_entered": p2_s3_entered,
            "stage3_approved": p2_s3_approved,
            "stage3_action_plan": p2_s3_approved,
            "stage3_needs_review": p2_s3_needs_review,
            "stage3_manual_check": p2_s3_needs_review,
            "stage3_rejected": p2_s3_rejected,
            "stage3_rejection_reasons": p2_s3_rejection_reasons,
            "cover_letters_generated": l2_cl_generated,
            "cover_letters_pending": l2_cl_pending,
            "cover_letters_failed": l2_cl_failed,
            "action_plan": p2_s3_approved,
            "run_action_plan": p2_s3_approved,
            "run_manual_candidate_check": p2_s2_manual_candidate_check + p2_s3_needs_review,
            "run_source_verification": p2_s1_source_verification + p2_s2_pending_verification,
            "run_rejected": p2_s1_rejected + p2_s2_rejected + p2_s3_rejected,
            "needs_review": p2_s2_pending_verification + p2_s2_manual_candidate_check + p2_s3_needs_review,
            "source_verification": p2_s1_source_verification + p2_s2_pending_verification,
            "manual_candidate_check": p2_s2_manual_candidate_check + p2_s3_needs_review,
            "funnel": funnel_data,
        }
        emit(completion_event)

        summary = {
            "pipeline_run_id": run_id,
            "started_at": started_at.isoformat(),
            "completed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "phase2": {
                "active_count": l2_stats.get("active_count", 0),
                "eligible_count": l2_stats.get("eligible_count", 0),
                "companies_selected": l2_stats.get("companies_selected", 0),
                "companies_monitored": p2_monitored_count,
                "companies_failed": p2_failed_count,
                "companies_skipped": p2_skipped_count,
                "total_fetched": p2_fetched,
                "duplicates_skipped": p2_dupes,
                "new_jobs": p2_saved,
                "saved_job_ids": p2_saved_job_ids,
                "stage1_evaluated": p2_s1_processed,
                "stage1_passed": p2_s1_passed,
                "stage1_strong": p2_s1_strong,
                "stage1_borderline": p2_s1_borderline,
                "stage1_rejected": p2_s1_rejected,
                "stage1_source_verification": p2_s1_source_verification,
                "stage1_rejection_reasons": p2_s1_rejection_reasons,
                "stage1_infrastructure_failures": p2_s1_infrastructure_failures,
                "stage1_pending_retryable": p2_s1_infrastructure_failures,
                "stage2_input": p2_s2_input,
                "stage2_evaluated": p2_s2_processed,
                "stage2_sent_to_stage3": p2_s2_sent_to_stage3,
                "stage2_manual_candidate_check": p2_s2_manual_candidate_check,
                "stage2_strong": p2_s2_strong,
                "stage2_borderline": p2_s2_borderline,
                "stage2_rejected": p2_s2_rejected,
                "stage2_needs_verification": p2_s2_pending_verification,
                "stage2_source_verification": p2_s2_pending_verification,
                "stage2_failed": p2_s2_failed,
                "stage3_entered": p2_s3_entered,
                "stage3_approved": p2_s3_approved,
                "stage3_action_plan": p2_s3_approved,
                "stage3_rejected": p2_s3_rejected,
                "stage3_needs_review": p2_s3_needs_review,
                "stage3_manual_check": p2_s3_needs_review,
                "stage3_rejection_reasons": p2_s3_rejection_reasons,
                "cover_letters_generated": l2_cl_generated,
                "cover_letters_pending": l2_cl_pending,
                "cover_letters_failed": l2_cl_failed,
                "action_plan": p2_s3_approved,
                "run_action_plan": p2_s3_approved,
                "run_manual_candidate_check": p2_s2_manual_candidate_check + p2_s3_needs_review,
                "run_source_verification": p2_s1_source_verification + p2_s2_pending_verification,
                "run_rejected": p2_s1_rejected + p2_s2_rejected + p2_s3_rejected,
                "needs_review": p2_s2_pending_verification + p2_s2_manual_candidate_check + p2_s3_needs_review,
                "source_verification": p2_s1_source_verification + p2_s2_pending_verification,
                "manual_candidate_check": p2_s2_manual_candidate_check + p2_s3_needs_review,
                "funnel": funnel_data,
                "companies_summary": p2_companies_summary,
            },
        }
        self.run_repo.complete_run(run_id, summary)
        return summary


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Execute master autonomous AI Job Agent pipeline.")
    parser.add_argument("--lookback", type=int, default=DEFAULT_LOOKBACK_DAYS, help="Max collection lookback days (default: 7)")
    parser.add_argument("--stage1-limit", type=int, default=None, help="Optional test cap on Stage 1 jobs (default: None, process all)")
    parser.add_argument("--stage2-limit", type=int, default=None, help="Optional test cap on Stage 2 jobs (default: None, process all)")
    parser.add_argument("--stage3-limit", type=int, default=None, help="Optional test cap on Stage 3 jobs (default: None, process all)")
    args = parser.parse_args()

    runner = PipelineRunner()
    res = runner.run_full_pipeline(
        max_lookback_days=args.lookback,
        max_stage1_batch=args.stage1_limit,
        max_stage2_batch=args.stage2_limit,
        max_stage3_batch=args.stage3_limit,
    )
    print("\nPipeline Execution Completed:\n", json.dumps(res, indent=2))
