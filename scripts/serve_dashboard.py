#!/usr/bin/env python3
"""
Interactive Dashboard Local Server.
Serves the daily intelligence report and provides REST API endpoints to:
1. Update application status (e.g. mark as 'applied', 'screening', 'interview', 'offered', 'rejected', 'withdrawn') directly in jobs.db.
2. Query live application statuses, pipeline metrics, and paginated historical database jobs.
3. Automatically re-render static report snapshots on status transitions.

Run via:
    python scripts/serve_dashboard.py [--port 8080]
"""

import argparse
from contextlib import closing
import datetime
import json
import mimetypes
import re
import socket
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.application_repository import ApplicationRepository, normalize_status
from reports.daily_report_generator import generate_daily_reports

REPORTS_DIR = PROJECT_ROOT / "reports"

# Local only: the dashboard has no login.
HOST = "127.0.0.1"
LOCAL_HOSTNAMES = {"127.0.0.1", "localhost"}

# Global Layer 2 Concurrency Lock
_layer2_lock = threading.Lock()

VALID_CANONICAL_TRACKS = {
    "telecom_ai",
    "cybersecurity",
    "quality_engineering",
    "applied_ai",
    "embedded_iot",
    "general",
}


class DashboardHandler(BaseHTTPRequestHandler):
    db_path: Optional[str] = None  # Class-level override for test isolation

    def parse_request(self) -> bool:
        """Rejects requests that another website sends through the user's browser."""
        if not super().parse_request():
            return False
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        urls = [url for url in (origin, host and f"//{host}") if url]
        if any(urllib.parse.urlsplit(url).hostname not in LOCAL_HOSTNAMES for url in urls):
            self.send_error(403, "Only local requests are allowed")
            return False
        return True

    def _get_app_repo(self) -> ApplicationRepository:
        return ApplicationRepository(db_path=self.db_path)

    def _generate_reports(self):
        if self.db_path:
            generate_daily_reports(db_path=Path(self.db_path))
        else:
            generate_daily_reports()

    def do_GET(self):
        parsed_url = urllib.parse.urlparse(self.path)
        url_path = parsed_url.path
        query_params = urllib.parse.parse_qs(parsed_url.query)

        # 1. API: List Applications
        if url_path == "/api/applications":
            app_repo = self._get_app_repo()
            apps = app_repo.get_all()
            app_repo.close()
            self._send_json({"applications": apps})
            return

        # 2. API: Pipeline Summary & Jobs
        if url_path == "/api/pipeline":
            app_repo = self._get_app_repo()
            summary = app_repo.get_pipeline_summary()
            jobs = app_repo.get_pipeline_jobs()
            app_repo.close()
            self._send_json({
                "summary": summary,
                "jobs": jobs,
            })
            return

        # API: Latest Career Strategy Analysis (Read-Only)
        if url_path == "/api/market/career-strategy/latest":
            from database.career_strategy_repository import CareerStrategyRepository
            strat_repo = CareerStrategyRepository(str(self.db_path) if self.db_path else None)
            latest = strat_repo.get_latest_analysis()
            strat_repo.close()
            self._send_json({"latest_analysis": latest})
            return

        # API: Historical Career Strategy Analyses (Read-Only)
        if url_path == "/api/market/career-strategy/history":
            from database.career_strategy_repository import CareerStrategyRepository
            strat_repo = CareerStrategyRepository(str(self.db_path) if self.db_path else None)
            history = strat_repo.get_history(limit=25)
            strat_repo.close()
            self._send_json({"history": history})
            return

        # API: Specific Career Strategy Analysis by ID (Read-Only)
        match_strat_id = re.match(r"^/api/market/career-strategy/(\d+)$", url_path)
        if match_strat_id:
            analysis_id = int(match_strat_id.group(1))
            from database.career_strategy_repository import CareerStrategyRepository
            strat_repo = CareerStrategyRepository(str(self.db_path) if self.db_path else None)
            record = strat_repo.get_analysis_by_id(analysis_id)
            strat_repo.close()
            if record:
                self._send_json({"analysis_record": record})
            else:
                self._send_json({"error": "Analysis record not found"}, status_code=404)
            return

        # API: Run Pipeline Real-Time Event Stream (SSE)
        if url_path == "/api/pipeline/run-stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform, must-revalidate")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            from analyzer.pipeline_runner import PipelineRunner

            def emit_sse(step_data):
                msg = f"data: {json.dumps(step_data)}\n\n"
                try:
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass

            s1_param = query_params.get("stage1_limit", [None])[0]
            s2_param = query_params.get("stage2_limit", [None])[0]
            s3_param = query_params.get("stage3_limit", [None])[0]
            l2_param = query_params.get("layer2_limit", [None])[0] or query_params.get("layer2_batch_size", [None])[0]
            enable_l2_param = query_params.get("enable_layer2", ["true"])[0]
            max_s1 = int(s1_param) if s1_param and s1_param.isdigit() else None
            max_s2 = int(s2_param) if s2_param and s2_param.isdigit() else None
            max_s3 = int(s3_param) if s3_param and s3_param.isdigit() else None
            l2_batch = int(l2_param) if l2_param and l2_param.isdigit() else None
            enable_l2 = enable_l2_param.lower() not in ("false", "0", "no")

            try:
                emit_sse({"stage": "init", "percent": 2, "callout": "Connected to pipeline runner..."})
                with closing(PipelineRunner(db_path=Path(self.db_path) if self.db_path else None)) as runner:
                    runner.run_full_pipeline(
                        max_stage1_batch=max_s1,
                        max_stage2_batch=max_s2,
                        max_stage3_batch=max_s3,
                        enable_layer2=enable_l2,
                        layer2_batch_size=l2_batch,
                        event_callback=emit_sse,
                    )
            except Exception as e:
                import traceback
                traceback.print_exc()
                emit_sse({
                    "stage": "error",
                    "status": "failed",
                    "callout": f"Pipeline execution error: {str(e)}",
                    "error": str(e),
                })
            return

        # API: Layer 2 Company Monitoring Real-Time Event Stream (SSE)
        if url_path == "/api/companies/run-layer2-stream":
            if not _layer2_lock.acquire(blocking=False):
                self.send_response(409)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-transform, must-revalidate")
                self.end_headers()
                err_event = {
                    "pipeline_run_id": "none",
                    "phase": "layer2",
                    "status": "already_running",
                    "error": "already_running",
                    "callout": "Layer 2 company monitoring is already in progress.",
                }
                try:
                    self.wfile.write(f"data: {json.dumps(err_event)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except Exception:
                    pass
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform, must-revalidate")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            from analyzer.pipeline_runner import PipelineRunner

            def emit_l2_sse(step_data):
                msg = f"data: {json.dumps(step_data)}\n\n"
                try:
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass

            l2_param = query_params.get("batch_size", [None])[0] or query_params.get("limit", [None])[0]
            l2_batch = int(l2_param) if l2_param and l2_param.isdigit() else 40

            try:
                emit_l2_sse({"pipeline_run_id": "init", "phase": "layer2", "stage": "init", "status": "running", "callout": "Connected to Layer 2 orchestrator..."})
                with closing(PipelineRunner(db_path=Path(self.db_path) if self.db_path else None)) as runner:
                    runner.run_layer2_pipeline(
                        layer2_batch_size=l2_batch,
                        event_callback=emit_l2_sse,
                    )
                self._generate_reports()
            except Exception as e:
                import traceback
                traceback.print_exc()
                emit_l2_sse({
                    "pipeline_run_id": "error",
                    "phase": "layer2",
                    "stage": "error",
                    "status": "failed",
                    "callout": f"Layer 2 execution error: {str(e)}",
                    "error": str(e),
                })
            finally:
                _layer2_lock.release()
            return

        # API: Layer 2 Company Status Summary
        if url_path == "/api/companies/status-summary":
            from database.company_repository import CompanyRepository
            db_file = str(self.db_path or (PROJECT_ROOT / "database" / "jobs.db"))
            comp_repo = CompanyRepository(db_file)
            try:
                summary = comp_repo.get_monitoring_status_summary()
                comp_repo.close()
                self._send_json(summary)
            except Exception as e:
                comp_repo.close()
                self._send_json({"error": str(e)}, status_code=500)
            return

        # 3. API: Database Historical Query (Paginated)
        if url_path == "/api/database/jobs":
            search = query_params.get("search", [None])[0]
            company = query_params.get("company", [None])[0]
            track = query_params.get("track", [None])[0]
            priority = query_params.get("priority", [None])[0]
            status = query_params.get("status", [None])[0]
            source = query_params.get("source", [None])[0]
            location = query_params.get("location", [None])[0]

            try:
                page = int(query_params.get("page", ["1"])[0])
            except ValueError:
                page = 1

            try:
                limit = int(query_params.get("limit", ["25"])[0])
            except ValueError:
                limit = 25

            app_repo = self._get_app_repo()
            result = app_repo.get_database_jobs(
                search=search,
                company=company,
                track=track,
                priority=priority,
                status=status,
                source=source,
                location=location,
                page=page,
                limit=limit,
            )
            filters = app_repo.get_filter_options()
            app_repo.close()

            result["filters"] = filters
            self._send_json(result)
            return

        # API: Layer 2 Companies List & Query
        if url_path == "/api/companies":
            status_f = query_params.get("status", [None])[0]
            category_f = query_params.get("category", [None])[0]
            country_f = query_params.get("country", [None])[0]
            search_f = query_params.get("search", [None])[0]
            try:
                page_f = int(query_params.get("page", ["1"])[0])
            except ValueError:
                page_f = 1
            try:
                limit_f = int(query_params.get("limit", ["40"])[0])
            except ValueError:
                limit_f = 40
            offset = max(0, (page_f - 1) * limit_f)

            from database.company_repository import CompanyRepository
            comp_repo = CompanyRepository(str(self.db_path or (PROJECT_ROOT / "database" / "jobs.db")))
            companies, total = comp_repo.get_companies(
                status=status_f,
                category=category_f,
                country=country_f,
                search=search_f,
                limit=limit_f,
                offset=offset,
            )
            stats = comp_repo.get_stats()
            comp_repo.close()
            self._send_json({
                "companies": companies,
                "total": total,
                "page": page_f,
                "limit": limit_f,
                "stats": stats,
            })
            return

        # API: Layer 2 Companies Summary Stats
        if url_path == "/api/companies/stats":
            from database.company_repository import CompanyRepository
            comp_repo = CompanyRepository(str(self.db_path or (PROJECT_ROOT / "database" / "jobs.db")))
            stats = comp_repo.get_stats()
            comp_repo.close()
            self._send_json(stats)
            return

        # API: Layer 2 Company Evidence
        match_ev = re.match(r"^/api/companies/(\d+)/evidence$", url_path)
        if match_ev:
            cid = int(match_ev.group(1))
            from database.company_repository import CompanyRepository
            comp_repo = CompanyRepository(str(self.db_path or (PROJECT_ROOT / "database" / "jobs.db")))
            company = comp_repo.get_company_by_id(cid)
            evidence = comp_repo.get_company_evidence(cid)
            comp_repo.close()
            if not company:
                self._send_json({"error": "Company not found"}, status_code=404)
                return
            self._send_json({
                "company": company,
                "evidence": evidence,
            })
            return

        # API: Needs Review / Queue A, B, C Endpoints
        if url_path in ("/api/needs-review", "/api/source-verification", "/api/manual-candidate-check", "/api/language-review"):
            app_repo = self._get_app_repo()
            all_review = app_repo.get_needs_review_jobs()
            sv_jobs = app_repo.get_source_verification_jobs()
            mc_jobs = app_repo.get_manual_candidate_check_jobs()
            lr_jobs = app_repo.get_language_review_jobs()
            summary = app_repo.get_pipeline_summary()
            app_repo.close()

            # Determine filtered subset based on path or query parameter
            query_str = urllib.parse.urlparse(self.path).query
            query_params = urllib.parse.parse_qs(query_str)
            queue_param = (query_params.get("queue", [""])[0]).lower().strip()

            target_queue = None
            if url_path == "/api/source-verification" or queue_param in ("source_verification", "needs_source_verification", "source-verification", "source"):
                target_queue = "needs_source_verification"
                returned_jobs = sv_jobs
            elif url_path == "/api/manual-candidate-check" or queue_param in ("manual_candidate_check", "manual_check", "manual-candidate-check", "candidate"):
                target_queue = "manual_candidate_check"
                returned_jobs = mc_jobs
            elif url_path == "/api/language-review" or queue_param in ("language_review", "language-review", "language"):
                target_queue = "language_review"
                returned_jobs = lr_jobs
            else:
                returned_jobs = all_review

            self._send_json({
                "jobs": returned_jobs,
                "total": len(returned_jobs),
                "queue": target_queue or "all",
                "source_verification_total": len(sv_jobs),
                "manual_candidate_check_total": len(mc_jobs),
                "language_review_total": len(lr_jobs),
                "all_needs_review_total": len(all_review),
                "summary": summary,
            })
            return

        # API: Action Queue / Action Plan Jobs
        if url_path in ("/api/action-queue", "/api/action-plan"):
            app_repo = self._get_app_repo()
            raw_jobs = app_repo.get_action_queue()
            aq_summary = app_repo.get_action_queue_summary()
            summary = app_repo.get_pipeline_summary()
            app_repo.close()

            from reports.daily_report_generator import classify_gaps, format_freshness
            jobs = []
            for r in raw_jobs:
                r_dict = dict(r)
                try:
                    r_dict["strengths_list"] = json.loads(r_dict["strengths"]) if r_dict.get("strengths") else []
                except Exception:
                    r_dict["strengths_list"] = []

                try:
                    raw_gaps = json.loads(r_dict["skill_gaps"]) if r_dict.get("skill_gaps") else []
                except Exception:
                    raw_gaps = []

                r_dict["skill_gaps_classified"] = classify_gaps(raw_gaps)
                r_dict["freshness"] = format_freshness(r_dict.get("posted_at"), r_dict.get("collected_at"))
                jobs.append(r_dict)

            self._send_json({
                "jobs": jobs,
                "total": len(jobs),
                "high": aq_summary.get("high", 0),
                "medium": aq_summary.get("medium", 0),
                "summary": summary,
            })
            return

        # 4. Serve Latest Daily Report
        if url_path in ("/", "/index.html", "/report"):
            report_file = REPORTS_DIR / "latest_report.html"
            if not report_file.exists():
                self._generate_reports()

            self._serve_file(report_file, "text/html")
            return

        # 5. Serve Other Files in Reports Directory
        safe_rel_path = url_path.lstrip("/")
        candidate_file = (REPORTS_DIR / safe_rel_path).resolve()
        if candidate_file.is_file() and candidate_file.is_relative_to(REPORTS_DIR):
            mime, _ = mimetypes.guess_type(str(candidate_file))
            self._serve_file(candidate_file, mime or "text/plain")
            return

        self.send_error(404, f"File or endpoint not found: {url_path}")

    def do_POST(self):
        url_path = self.path.split("?")[0]

        # API: Manual Application Entry
        if url_path == "/api/applications/manual":
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0:
                self._send_json({"error": "Request body cannot be empty"}, status_code=400)
                return

            try:
                body = self.rfile.read(length).decode("utf-8")
                data = json.loads(body)
            except Exception:
                self._send_json({"error": "Invalid JSON in request body"}, status_code=400)
                return

            # Validate required fields
            for field in ("company", "title", "url", "location"):
                val = data.get(field)
                if not val or not str(val).strip():
                    self._send_json({"error": f"Field '{field}' is required and cannot be empty"}, status_code=400)
                    return

            applied_date = data.get("applied_date")
            if applied_date:
                applied_date = str(applied_date).strip()
                try:
                    datetime.date.fromisoformat(applied_date)
                except ValueError:
                    self._send_json({"error": "Invalid applied_date format. Expected YYYY-MM-DD"}, status_code=400)
                    return
            else:
                applied_date = datetime.date.today().isoformat()

            raw_track = data.get("track")
            track = None
            if raw_track and str(raw_track).strip():
                norm_track = str(raw_track).strip().lower()
                if norm_track not in VALID_CANONICAL_TRACKS:
                    self._send_json({
                        "error": f"Invalid track '{raw_track}'. Valid canonical tracks: {sorted(list(VALID_CANONICAL_TRACKS))}"
                    }, status_code=400)
                    return
                track = norm_track
            else:
                track = "general"

            try:
                job_data = {
                    "company": str(data["company"]).strip(),
                    "title": str(data["title"]).strip(),
                    "url": str(data["url"]).strip(),
                    "location": str(data["location"]).strip(),
                    "description": data.get("description"),
                    "requirements": data.get("requirements"),
                    "posted_at": data.get("posted_at"),
                }
                app_data = {
                    "track": track,
                    "cv_used": data.get("cv_used"),
                    "notes": data.get("notes"),
                    "applied_date": applied_date,
                    "status": data.get("status") or "applied",
                }

                app_repo = self._get_app_repo()
                res = app_repo.create_or_link_manual_application(job_data=job_data, app_data=app_data)
                summary = app_repo.get_pipeline_summary()
                app_repo.close()

                # Regenerate daily reports to reflect the new application in static files
                self._generate_reports()

                self._send_json({
                    "success": True,
                    "job_id": res["job_id"],
                    "is_existing_job": res["is_existing_job"],
                    "status": res["status"],
                    "origin": res["origin"],
                    "message": res["message"],
                    "summary": summary,
                }, status_code=200)
            except Exception as err:
                import traceback
                traceback.print_exc()
                self._send_json({"error": str(err)}, status_code=500)
            return

        # API: Delete Job (and associated application/analysis records)
        match_del = re.match(r"^/api/jobs/(\d+)/delete$", url_path)
        if match_del:
            job_id = int(match_del.group(1))
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            try:
                data = json.loads(body) if body.strip() else {}
            except Exception:
                data = {}

            force_delete_applied = bool(data.get("force_delete_applied", False))

            app_repo = self._get_app_repo()
            try:
                res = app_repo.delete_job(job_id=job_id, force_delete_applied=force_delete_applied)
                summary = app_repo.get_pipeline_summary()
                app_repo.close()

                self._generate_reports()

                self._send_json({
                    "success": True,
                    "job_id": job_id,
                    "company": res.get("company"),
                    "title": res.get("title"),
                    "deleted_application_status": res.get("deleted_application_status"),
                    "counts": res.get("counts"),
                    "summary": summary,
                    "message": f"Job #{job_id} successfully deleted",
                }, status_code=200)
            except ValueError as val_err:
                app_repo.close()
                err_msg = str(val_err)
                if "active or historical application" in err_msg or "force_delete_applied" in err_msg:
                    self._send_json({"error": err_msg, "protected": True}, status_code=409)
                elif "not exist" in err_msg or "not found" in err_msg:
                    self._send_json({"error": err_msg}, status_code=404)
                else:
                    self._send_json({"error": err_msg}, status_code=400)
            except Exception as err:
                app_repo.close()
                import traceback
                traceback.print_exc()
                self._send_json({"error": str(err)}, status_code=500)
            return

        # API: Approve Job to Action Plan from Needs Review
        match_appr = re.match(r"^/api/jobs/(\d+)/approve-to-action-plan$", url_path)
        if match_appr:
            job_id = int(match_appr.group(1))
            app_repo = self._get_app_repo()
            try:
                res = app_repo.approve_to_action_plan(job_id)
                aq_summary = app_repo.get_action_queue_summary()
                summary = app_repo.get_pipeline_summary()
                app_repo.close()

                self._generate_reports()

                self._send_json({
                    "success": True,
                    "job_id": job_id,
                    "company": res.get("company"),
                    "title": res.get("title"),
                    "action_plan_total": aq_summary.get("total", 0),
                    "action_plan_high": aq_summary.get("high", 0),
                    "action_plan_medium": aq_summary.get("medium", 0),
                    "needs_review_total": summary.get("needs_review", 0),
                    "summary": summary,
                    "message": res.get("message"),
                }, status_code=200)
            except ValueError as val_err:
                app_repo.close()
                self._send_json({"error": str(val_err)}, status_code=404)
            except Exception as err:
                app_repo.close()
                import traceback
                traceback.print_exc()
                self._send_json({"error": str(err)}, status_code=500)
            return

        # API: Reject Job from Needs Review
        match_rej = re.match(r"^/api/jobs/(\d+)/reject-from-review$", url_path)
        if match_rej:
            job_id = int(match_rej.group(1))
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            try:
                data = json.loads(body) if body.strip() else {}
            except Exception:
                data = {}
            reason = data.get("reason") or "Rejected by user from Needs Review"

            app_repo = self._get_app_repo()
            try:
                res = app_repo.reject_from_needs_review(job_id, reason=reason)
                aq_summary = app_repo.get_action_queue_summary()
                summary = app_repo.get_pipeline_summary()
                app_repo.close()

                self._generate_reports()

                self._send_json({
                    "success": True,
                    "job_id": job_id,
                    "company": res.get("company"),
                    "title": res.get("title"),
                    "action_plan_total": aq_summary.get("total", 0),
                    "action_plan_high": aq_summary.get("high", 0),
                    "action_plan_medium": aq_summary.get("medium", 0),
                    "needs_review_total": summary.get("needs_review", 0),
                    "summary": summary,
                    "message": res.get("message"),
                }, status_code=200)
            except ValueError as val_err:
                app_repo.close()
                self._send_json({"error": str(val_err)}, status_code=404)
            except Exception as err:
                app_repo.close()
                import traceback
                traceback.print_exc()
                self._send_json({"error": str(err)}, status_code=500)
            return

        # 1. API: Update Application Status
        match = re.match(r"^/api/applications/(\d+)/status$", url_path)
        if match:
            job_id = int(match.group(1))
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"

            try:
                data = json.loads(body)
                raw_status = data.get("status")
                notes = data.get("notes")
                applied_date = data.get("applied_date")

                app_repo = self._get_app_repo()
                if raw_status:
                    status = normalize_status(raw_status)
                    app_repo.upsert_application(
                        job_id=job_id,
                        status=status,
                        notes=notes,
                        applied_date=applied_date,
                    )
                elif notes is not None:
                    app_repo.update_notes(job_id=job_id, notes=notes)
                    existing = app_repo.get_by_job_id(job_id)
                    status = existing["status"] if existing else "applied"
                else:
                    status = "applied"
                    app_repo.upsert_application(
                        job_id=job_id,
                        status=status,
                    )
                pipeline_summary = app_repo.get_pipeline_summary()
                app_repo.close()

                # Regenerate static report asynchronously / immediately
                self._generate_reports()

                self._send_json({
                    "success": True,
                    "job_id": job_id,
                    "status": status,
                    "summary": pipeline_summary,
                    "message": f"Job #{job_id} successfully marked as {status.upper()}",
                })
            except Exception as err:
                import traceback
                traceback.print_exc()
                self._send_json({"error": str(err)}, status_code=400)
            return

        # 2. API: Regenerate Report
        if url_path == "/api/regenerate":
            res = self._generate_reports()
            self._send_json({"success": True, "details": str(res)})
            return

        # 3. API: Refresh AI Career Strategy Analysis
        if url_path == "/api/market/career-strategy/refresh":
            try:
                from analyzer.market.career_analyst import AICareerAnalyst
                analyst = AICareerAnalyst(db_path=Path(self.db_path) if self.db_path else None)
                res = analyst.generate_strategic_analysis()
                analyst.close()

                # Re-render static report snapshot with the new analysis
                self._generate_reports()

                self._send_json({
                    "success": True,
                    "id": res["id"],
                    "generated_at": res["generated_at"],
                    "model": res["model"],
                    "analysis": res["analysis"],
                    "message": "AI Career Strategy Analysis successfully refreshed",
                })
            except Exception as err:
                import traceback
                traceback.print_exc()
                self._send_json({"error": str(err)}, status_code=500)
            return

        # 3. API: Run Pipeline (Direct JSON response)
        if url_path == "/api/pipeline/run":
            try:
                content_len = int(self.headers.get("Content-Length", 0))
                body_data = {}
                if content_len > 0:
                    try:
                        body_data = json.loads(self.rfile.read(content_len).decode("utf-8"))
                    except Exception:
                        pass
                max_s1 = body_data.get("stage1_limit")
                max_s2 = body_data.get("stage2_limit")
                max_s3 = body_data.get("stage3_limit")
                l2_batch = body_data.get("layer2_batch_size") or body_data.get("layer2_limit")
                enable_l2 = body_data.get("enable_layer2", True)

                from analyzer.pipeline_runner import PipelineRunner
                with closing(PipelineRunner(db_path=Path(self.db_path) if self.db_path else None)) as runner:
                    summary = runner.run_full_pipeline(
                        max_stage1_batch=max_s1,
                        max_stage2_batch=max_s2,
                        max_stage3_batch=max_s3,
                        enable_layer2=enable_l2,
                        layer2_batch_size=l2_batch,
                    )
                    last_run_str = runner.run_repo.get_last_run_display()
                    self._send_json({
                        "success": True,
                        "stage": "complete",
                        "last_run": last_run_str,
                        "summary": summary,
                    })
            except Exception as err:
                import traceback
                traceback.print_exc()
                self._send_json({"error": str(err)}, status_code=500)
            return

        # API: Update Company Monitoring Status
        match_comp_status = re.match(r"^/api/companies/(\d+)/status$", url_path)
        if match_comp_status:
            cid = int(match_comp_status.group(1))
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            try:
                data = json.loads(body)
            except Exception:
                self._send_json({"error": "Invalid JSON"}, status_code=400)
                return

            new_status = data.get("status")
            if not new_status:
                self._send_json({"error": "Field 'status' is required"}, status_code=400)
                return

            from database.company_repository import CompanyRepository
            comp_repo = CompanyRepository(str(self.db_path or (PROJECT_ROOT / "database" / "jobs.db")))
            try:
                success = comp_repo.update_monitoring_status(
                    company_id=cid,
                    new_status=new_status,
                    reason=data.get("reason"),
                    ats_provider=data.get("ats_provider"),
                    ats_identifier=data.get("ats_identifier"),
                )
                stats = comp_repo.get_stats()
                comp = comp_repo.get_company_by_id(cid)
                comp_repo.close()
                if success:
                    self._send_json({"success": True, "company": comp, "stats": stats})
                else:
                    self._send_json({"error": "Company not found"}, status_code=404)
            except ValueError as ve:
                comp_repo.close()
                self._send_json({"error": str(ve)}, status_code=400)
            except Exception as e:
                comp_repo.close()
                self._send_json({"error": str(e)}, status_code=500)
            return

        # API: Bulk Update Company Monitoring Status
        if url_path == "/api/companies/bulk-status":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            try:
                data = json.loads(body)
            except Exception:
                self._send_json({"error": "Invalid JSON"}, status_code=400)
                return

            cids = data.get("company_ids", [])
            new_status = data.get("status")
            if not isinstance(cids, list) or not cids:
                self._send_json({"error": "Field 'company_ids' must be a non-empty list of IDs"}, status_code=400)
                return
            if not new_status:
                self._send_json({"error": "Field 'status' is required"}, status_code=400)
                return

            from database.company_repository import CompanyRepository
            comp_repo = CompanyRepository(str(self.db_path or (PROJECT_ROOT / "database" / "jobs.db")))
            try:
                result = comp_repo.update_bulk_monitoring_status(company_ids=cids, new_status=new_status, max_active=40)
                stats = comp_repo.get_stats()
                comp_repo.close()
                result["stats"] = stats
                self._send_json(result)
            except ValueError as ve:
                comp_repo.close()
                self._send_json({"error": str(ve)}, status_code=400)
            except Exception as e:
                comp_repo.close()
                self._send_json({"error": str(e)}, status_code=500)
            return

        # API: Manual Company Entry
        if url_path == "/api/companies/manual":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            try:
                data = json.loads(body)
            except Exception:
                self._send_json({"error": "Invalid JSON"}, status_code=400)
                return

            name = (data.get("name") or "").strip()
            if not name:
                self._send_json({"error": "Field 'name' is required"}, status_code=400)
                return

            country = data.get("country") or "Netherlands"
            ats_provider = data.get("ats_provider")
            ats_identifier = data.get("ats_identifier")

            from collector.company_normalizer import CompanyNormalizer
            from database.company_repository import CompanyRepository
            norm_name = CompanyNormalizer.normalize_name(name)
            slug = CompanyNormalizer.to_slug(name)

            comp_repo = CompanyRepository(str(self.db_path or (PROJECT_ROOT / "database" / "jobs.db")))
            try:
                cid = comp_repo.upsert_company(
                    name=name,
                    normalized_name=norm_name,
                    slug=slug,
                    primary_country=country,
                    website_url=data.get("website_url"),
                    career_page_url=data.get("career_page_url"),
                    ats_provider=ats_provider,
                    ats_identifier=ats_identifier,
                    monitoring_status=data.get("status") or ("active_monitoring" if ats_provider and ats_identifier else "monitoring_candidate"),
                    qualification_category=data.get("category") or "A",
                    qualification_reason=data.get("reason") or "Manual user entry into registry",
                    monitoring_priority=int(data.get("priority", 80)),
                    discovery_source="manual",
                )
                comp = comp_repo.get_company_by_id(cid)
                stats = comp_repo.get_stats()
                comp_repo.close()
                self._send_json({"success": True, "company": comp, "stats": stats})
            except Exception as e:
                comp_repo.close()
                self._send_json({"error": str(e)}, status_code=500)
            return

        # API: Run Layer 2 Monitoring On Demand (Direct Pipeline Execution)
        if url_path == "/api/companies/run-layer2":
            if not _layer2_lock.acquire(blocking=False):
                self._send_json({"error": "already_running", "message": "Layer 2 company monitoring is already in progress"}, status_code=409)
                return
            try:
                from analyzer.pipeline_runner import PipelineRunner
                with closing(PipelineRunner(db_path=Path(self.db_path) if self.db_path else None)) as runner:
                    summary = runner.run_layer2_pipeline()
                self._generate_reports()
                p2 = summary.get("phase2", {})
                res = {
                    "active_count": p2.get("active_count", 0),
                    "eligible_count": p2.get("eligible_count", 0),
                    "companies_selected": p2.get("companies_selected", 0),
                    "companies_monitored": p2.get("companies_monitored", 0),
                    "companies_failed": p2.get("companies_failed", 0),
                    "companies_skipped": p2.get("companies_skipped", 0),
                    "total_fetched": p2.get("total_fetched", 0),
                    "new_jobs_saved": p2.get("new_jobs", 0),
                    "duplicates_skipped": p2.get("duplicates_skipped", 0),
                    "stage1_evaluated": p2.get("stage1_evaluated", 0),
                    "stage1_passed": p2.get("stage1_passed", 0),
                    "stage1_rejected": p2.get("stage1_rejected", 0),
                    "stage1_infrastructure_failures": p2.get("stage1_infrastructure_failures", 0),
                    "stage1_pending_retryable": p2.get("stage1_pending_retryable", 0),
                    "stage2_evaluated": p2.get("stage2_evaluated", 0),
                    "action_plan": p2.get("action_plan", 0),
                    "needs_review": p2.get("stage2_needs_verification", 0),
                }
                self._send_json({"success": True, "result": res, "summary": summary})
            except Exception as e:
                import traceback
                traceback.print_exc()
                self._send_json({"error": str(e)}, status_code=500)
            finally:
                _layer2_lock.release()
            return

        self.send_error(404, f"Endpoint not found: {url_path}")

    def _serve_file(self, file_path: Path, mime_type: str):
        content = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", f"{mime_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, payload: Dict[str, Any], status_code: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        # Clean terminal logging
        print(f"[HTTP {self.command}] {args[0]} -> {args[1]}")


def find_free_port(start_port: int = 8080, max_attempts: int = 20) -> int:
    for port in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start_port


def run_server(port: int = 8080):
    # Ensure fresh report is ready
    generate_daily_reports()

    active_port = find_free_port(port)
    server_address = (HOST, active_port)
    httpd = ThreadingHTTPServer(server_address, DashboardHandler)

    print("==================================================")
    print("AI JOB AGENT — INTERACTIVE DASHBOARD SERVER")
    print("==================================================")
    print(f"Server running at:  http://localhost:{active_port}")
    print("Endpoints:")
    print(f"  • Web Dashboard:     http://localhost:{active_port}/")
    print(f"  • Pipeline API:      http://localhost:{active_port}/api/pipeline")
    print(f"  • Database Jobs API: http://localhost:{active_port}/api/database/jobs")
    print("Press Ctrl+C to stop.")
    print("==================================================")

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
        httpd.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Serve the AI Job Agent interactive dashboard.")
    parser.add_argument("--port", type=int, default=8080, help="Port to serve on (default: 8080)")
    args = parser.parse_args()

    run_server(port=args.port)
