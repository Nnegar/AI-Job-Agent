#!/usr/bin/env python3
"""
Master End-of-Day Pipeline Runner.

Executes the autonomous AI Job Agent end-to-end pipeline:
1. Stage 1: Job-only relevance filtering (on new jobs).
2. Stage 2: Candidate-to-job matching & deep scoring.
3. Stage 3: Final application decisions & shortlisting.
4. Personalization: CV selection, story injection, and cover letter generation.
5. Market Intelligence: Skill demand tracking & candidate gap indexing.
6. Reporting: Generates interactive HTML and Markdown daily digests.
7. (Optional) Starts the interactive dashboard server.

Usage:
    python scripts/run_daily_pipeline.py [--serve] [--report-only]
"""

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from analyzer.market.market_analyzer import MarketAnalyzer
from database.application_repository import ApplicationRepository
from database.cover_letter_repository import CoverLetterRepository
from database.stage3_repository import Stage3Repository
from reports.daily_report_generator import generate_daily_reports


class PersonalizationResult(int):
    """Integer-compatible personalization summary that exposes generated/failed counts."""
    def __new__(cls, generated: int = 0, failed: int = 0, pending: int = 0):
        obj = super().__new__(cls, generated)
        obj.generated = int(generated)
        obj.failed = int(failed)
        obj.pending = int(pending)
        return obj

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


def run_stage3_evaluations(limit: int = None) -> int:
    from analyzer.stage3.decision_engine import evaluate_stage3_decision
    repo = Stage3Repository(str(PROJECT_ROOT / "database" / "jobs.db"))
    app_repo = ApplicationRepository(str(PROJECT_ROOT / "database" / "jobs.db"))
    unanalyzed = repo.get_stage2_jobs_for_filtering(only_unanalyzed=True, limit=limit)
    if not unanalyzed:
        repo.close()
        app_repo.close()
        return 0

    count = 0
    for job in unanalyzed:
        decision = evaluate_stage3_decision(job)
        repo.save_decision(decision)
        if decision.get('decision') == 'apply':
            try:
                app_repo.upsert_application(
                    job_id=job["id"],
                    status="prepared",
                    application_url=job.get("url"),
                    notes=f"Track: {job.get('primary_track', 'general')} | Priority: {decision.get('priority', 'medium').upper()} | Score: {float(decision.get('final_score', 0)):.1f}",
                )
            except Exception as e:
                print(f"[run_stage3_evaluations] Error adding job {job['id']} to Action Plan: {e}")
        count += 1
    repo.close()
    app_repo.close()
    return count


def run_personalization(limit: int = None, db_path=None):
    from scripts.generate_shortlist_letters import fetch_shortlisted_jobs, build_candidate_header
    from analyzer.llm.openrouter_client import OpenRouterClient
    from analyzer.personalization.cv_selector import CVSelector
    from analyzer.personalization.resume_loader import load_resume
    from analyzer.personalization.story_selector import select_personal_context

    db_path = Path(db_path or PROJECT_ROOT / 'database' / 'jobs.db')
    cover_repo = CoverLetterRepository(str(db_path))
    app_repo = ApplicationRepository(str(db_path))
    jobs = fetch_shortlisted_jobs(db_path=db_path)
    cv_selector = CVSelector()
    llm_client = None

    generated = 0
    failed = 0
    pending = 0

    for job in jobs:
        job_id = job["id"]
        # Invariant: Any Stage 3 approved job must exist in Action Plan with status='prepared'
        try:
            app_repo.upsert_application(
                job_id=job_id,
                status="prepared",
                application_url=job.get("url"),
                notes=f"CV: {job.get('recommended_cv', 'Default')} | Track: {job.get('primary_track', 'general')} | Priority: {str(job.get('priority', 'medium')).upper()} | Score: {float(job.get('final_score', 0)):.1f}",
            )
        except Exception as e:
            print(f"[run_personalization] Warning: Failed to ensure job {job_id} in applications table: {e}")

        existing = cover_repo.get_draft_by_job_id(job_id)
        if existing:
            continue

        if limit and generated >= limit:
            pending += 1
            continue

        try:
            if llm_client is None:
                llm_client = OpenRouterClient()

            track = job.get("primary_track") or "general"
            cv_match = cv_selector.select(job_text=job.get("description", ""), category=track)
            recommended_cv = cv_match["recommended_cv"]
            category = cv_match["category"]

            resume_text = load_resume(recommended_cv)
            context = select_personal_context(category)

            raw_letter = llm_client.generate_cover_letter(
                job={
                    "title": job["title"],
                    "company": job["company"],
                    "description": job.get("description", ""),
                },
                resume=resume_text,
                personal_story=context["stories"],
                candidate_name=context["name"],
            )

            header = build_candidate_header(context)
            final_letter = f"{header}\n\n{raw_letter.strip()}"

            cover_repo.save_draft(
                job_id=job_id,
                recommended_cv=recommended_cv,
                letter_text=final_letter,
                review_status="draft",
            )

            app_repo.upsert_application(
                job_id=job_id,
                status="prepared",
                application_url=job.get("url"),
                notes=f"CV: {recommended_cv} | Track: {category} | Priority: {str(job.get('priority', 'medium')).upper()} | Score: {float(job.get('final_score', 0)):.1f}",
            )
            generated += 1
        except Exception as cl_err:
            print(f"[run_personalization] Error generating cover letter for job {job_id}: {cl_err}")
            failed += 1

    cover_repo.close()
    app_repo.close()
    return PersonalizationResult(generated=generated, failed=failed, pending=pending)


def main():
    parser = argparse.ArgumentParser(description="Run autonomous AI Job Agent daily pipeline.")
    parser.add_argument("--collect", action="store_true", help="Run multi-source collection before evaluation")
    parser.add_argument("--lookback", type=int, default=7, help="Max lookback window in days (default: 7)")
    parser.add_argument("--stage1-limit", type=int, default=None, help="Optional test cap on Stage 1 jobs (default: None, process all)")
    parser.add_argument("--stage2-limit", type=int, default=None, help="Optional test cap on Stage 2 jobs (default: None, process all)")
    parser.add_argument("--stage3-limit", type=int, default=None, help="Optional test cap on Stage 3 jobs (default: None, process all)")
    parser.add_argument("--serve", action="store_true", help="Launch interactive dashboard server after completion")
    parser.add_argument("--port", type=int, default=8080, help="Dashboard port (default: 8080)")
    parser.add_argument("--report-only", action="store_true", help="Only refresh reports and market intelligence without running LLM stages")
    args = parser.parse_args()

    print("\n========================================================")
    print("   AI JOB AGENT — DAILY AUTONOMOUS PIPELINE EXECUTION   ")
    print("========================================================")

    if not args.report_only:
        from analyzer.pipeline_runner import PipelineRunner
        runner = PipelineRunner()
        try:
            summary = runner.run_full_pipeline(
                max_lookback_days=args.lookback,
                max_stage1_batch=args.stage1_limit,
                max_stage2_batch=args.stage2_limit,
                max_stage3_batch=args.stage3_limit,
                collect_jobs=args.collect,
            )
            print(summary)
        finally:
            runner.close()
        if args.serve:
            from scripts.serve_dashboard import run_server
            run_server(port=args.port)
        return

    # 3. Market Intelligence Tracking
    print("\n[Step 3/4] Indexing Market Intelligence & Skill Demand...")
    market_analyzer = MarketAnalyzer()
    indexed_jobs = market_analyzer.index_all_analyzed_jobs()
    market_analyzer.close()
    print(f"       -> Synced skill demand and candidate gaps across {indexed_jobs} jobs.")

    # 4. Generate Reports
    print("\n[Step 4/4] Compiling Daily Reports & Interactive HTML Dashboard...")
    report_res = generate_daily_reports()
    print(f"       -> Generated Markdown digest: {report_res['md_path']}")
    print(f"       -> Generated HTML dashboard:  {report_res['html_path']}")
    print(f"       -> Latest view available at:  {report_res['latest_html']}")

    print("\n========================================================")
    print("               PIPELINE RUN COMPLETE                    ")
    print(f"Actionable Shortlist: {report_res.get('action_jobs_count', report_res.get('jobs_count', 0))} opportunities ready for application.")
    print("========================================================\n")

    if args.serve:
        from scripts.serve_dashboard import run_server
        run_server(port=args.port)
    else:
        print("To launch the interactive dashboard with live status buttons, run:")
        print("    python scripts/serve_dashboard.py\n")


if __name__ == "__main__":
    main()
