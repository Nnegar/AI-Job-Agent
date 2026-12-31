"""
Application Repository.
Manages application state transitions and tracking in SQLite database.
Lifecycle: discovered -> shortlisted -> prepared -> applied -> screening -> interview -> offered / rejected / withdrawn
"""

import datetime
import json
import math
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from collector.deduplicator import normalize_url
from analyzer.profile_loader import get_market_priority

DEFAULT_DB_PATH = (
    PROJECT_ROOT
    / "database"
    / "jobs.db"
)

VALID_STATUSES = {
    "discovered",
    "shortlisted",
    "prepared",
    "applied",
    "screening",
    "interview",
    "interviewing",
    "offered",
    "offer",
    "rejected",
    "withdrawn",
    "archived",
}

PROTECTED_APPLICATION_STATUSES = {
    "applied",
    "screening",
    "interview",
    "interviewing",
    "offered",
    "offer",
    "rejected",
    "withdrawn",
}


def normalize_status(status: str) -> str:
    s = (status or "").strip().lower()
    if s in ("interviewing", "interview"):
        return "interview"
    if s in ("offer", "offered"):
        return "offered"
    if s in ("needs_review", "needs_verification", "review", "verification"):
        return "needs_review"
    return s


class ApplicationRepository:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = str(db_path or DEFAULT_DB_PATH)
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        from database.qualification_repository import SCHEMA
        self.connection.executescript(SCHEMA)
        self._ensure_manual_columns()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def _ensure_manual_columns(self):
        """
        Idempotently migrate applications table to add manual application columns:
        - origin TEXT DEFAULT 'pipeline'
        - manual_track TEXT
        - cv_used TEXT
        Also idempotently ensure job_ai_analysis has rejection_category and source_verification_reason.
        """
        cursor = self.connection.cursor()
        cursor.execute("PRAGMA table_info(applications)")
        rows = cursor.fetchall()
        if rows:
            existing_cols = {row["name"] if isinstance(row, sqlite3.Row) else row[1] for row in rows}

            if "origin" not in existing_cols:
                cursor.execute("ALTER TABLE applications ADD COLUMN origin TEXT DEFAULT 'pipeline'")
            if "manual_track" not in existing_cols:
                cursor.execute("ALTER TABLE applications ADD COLUMN manual_track TEXT")
            if "cv_used" not in existing_cols:
                cursor.execute("ALTER TABLE applications ADD COLUMN cv_used TEXT")

        cursor.execute("PRAGMA table_info(job_ai_analysis)")
        s1_rows = cursor.fetchall()
        if s1_rows:
            s1_cols = {row["name"] if isinstance(row, sqlite3.Row) else row[1] for row in s1_rows}
            if "rejection_category" not in s1_cols:
                cursor.execute("ALTER TABLE job_ai_analysis ADD COLUMN rejection_category TEXT")
            if "source_verification_reason" not in s1_cols:
                cursor.execute("ALTER TABLE job_ai_analysis ADD COLUMN source_verification_reason TEXT")

        self.connection.commit()

    def upsert_application(
        self,
        job_id: int,
        status: str = "discovered",
        application_url: Optional[str] = None,
        notes: Optional[str] = None,
        applied_date: Optional[str] = None,
    ) -> int:
        norm_status = normalize_status(status)
        if norm_status not in VALID_STATUSES and status not in VALID_STATUSES:
            raise ValueError(f"Invalid application status: '{status}'. Valid statuses: {VALID_STATUSES}")

        # If transitioning to applied/screening/interview and applied_date is not set, set it to today
        if norm_status in ("applied", "screening", "interview", "offered") and not applied_date:
            applied_date = datetime.date.today().isoformat()

        cursor = self.connection.cursor()
        cursor.execute(
            """
            INSERT INTO applications (
                job_id,
                status,
                application_url,
                notes,
                applied_date,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(job_id) DO UPDATE SET
                status = CASE
                    WHEN applications.status IN ('applied', 'screening', 'interview', 'interviewing', 'offered', 'offer', 'rejected', 'withdrawn')
                         AND excluded.status = 'prepared'
                    THEN applications.status
                    ELSE excluded.status
                END,
                application_url = COALESCE(excluded.application_url, applications.application_url),
                notes = COALESCE(excluded.notes, applications.notes),
                applied_date = COALESCE(excluded.applied_date, applications.applied_date)
            """,
            (job_id, norm_status, application_url, notes, applied_date),
        )
        self.connection.commit()
        return cursor.lastrowid

    def update_status(
        self,
        job_id: int,
        status: str,
        notes: Optional[str] = None,
        applied_date: Optional[str] = None,
    ) -> bool:
        norm_status = normalize_status(status)
        if norm_status not in VALID_STATUSES and status not in VALID_STATUSES:
            raise ValueError(f"Invalid application status: '{status}'. Valid statuses: {VALID_STATUSES}")

        if norm_status in ("applied", "screening", "interview", "offered") and not applied_date:
            applied_date = datetime.date.today().isoformat()

        cursor = self.connection.cursor()
        cursor.execute(
            """
            UPDATE applications
            SET status = ?,
                notes = COALESCE(?, notes),
                applied_date = COALESCE(?, applied_date)
            WHERE job_id = ?
            """,
            (norm_status, notes, applied_date, job_id),
        )
        self.connection.commit()
        return cursor.rowcount > 0

    def update_notes(self, job_id: int, notes: str) -> bool:
        cursor = self.connection.cursor()
        cursor.execute(
            """
            UPDATE applications
            SET notes = ?
            WHERE job_id = ?
            """,
            (notes, job_id),
        )
        self.connection.commit()
        return cursor.rowcount > 0

    def create_or_link_manual_application(
        self,
        job_data: Dict[str, Any],
        app_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Creates or links a manual application directly to the Application Pipeline:
        - Checks existing jobs via exact and normalized URLs (authoritative deduplication).
        - Reuses existing job record if found, preserving original source, and only enriching missing fields.
        - Does NOT merge ambiguously on company + title alone.
        - If new, creates a job record with source='manual', source_job_id='manual_<uuid>'.
        - Upserts application record with status='applied', origin='manual_entry'.
        - Preserves later stages (screening, interview, offered) if job was already applied/advanced.
        - NEVER creates records in job_ai_analysis, candidate_job_analysis, or job_stage3_analysis.
        """
        raw_url = (job_data.get("url") or "").strip()
        norm_url = normalize_url(raw_url) if raw_url else ""
        lookup_url = norm_url or raw_url

        with self.connection:
            cursor = self.connection.cursor()
            existing_job = None

            # 1. Exact match on raw URL
            if raw_url:
                cursor.execute("SELECT * FROM jobs WHERE url = ?", (raw_url,))
                row = cursor.fetchone()
                if row:
                    existing_job = dict(row)

            # 2. Match on normalized URL directly
            if not existing_job and norm_url:
                cursor.execute("SELECT * FROM jobs WHERE url = ?", (norm_url,))
                row = cursor.fetchone()
                if row:
                    existing_job = dict(row)

            # 3. Check existing jobs whose stored URLs normalize to norm_url
            if not existing_job and norm_url:
                cursor.execute("SELECT id, source, source_job_id, company, title, location, url, description, requirements, posted_at FROM jobs WHERE url IS NOT NULL AND url != ''")
                for r in cursor.fetchall():
                    if normalize_url(r["url"]) == norm_url:
                        existing_job = dict(r)
                        break

            is_existing_job = existing_job is not None

            if is_existing_job:
                job_id = existing_job["id"]
                # Enrich missing fields only (never overwrite existing non-empty values)
                update_fields = []
                update_params = []
                if (not existing_job.get("description") or not str(existing_job.get("description")).strip()) and job_data.get("description"):
                    update_fields.append("description = ?")
                    update_params.append(str(job_data.get("description")).strip())
                if (not existing_job.get("location") or not str(existing_job.get("location")).strip()) and job_data.get("location"):
                    update_fields.append("location = ?")
                    update_params.append(str(job_data.get("location")).strip())
                if (not existing_job.get("requirements") or not str(existing_job.get("requirements")).strip()) and job_data.get("requirements"):
                    update_fields.append("requirements = ?")
                    update_params.append(str(job_data.get("requirements")).strip())
                if update_fields:
                    update_params.append(job_id)
                    cursor.execute(f"UPDATE jobs SET {', '.join(update_fields)} WHERE id = ?", update_params)
            else:
                source_job_id = f"manual_{uuid.uuid4().hex[:12]}"
                cursor.execute(
                    """
                    INSERT INTO jobs (
                        source,
                        source_job_id,
                        company,
                        title,
                        location,
                        url,
                        description,
                        requirements,
                        posted_at,
                        collected_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    """,
                    (
                        "manual",
                        source_job_id,
                        str(job_data.get("company", "")).strip(),
                        str(job_data.get("title", "")).strip(),
                        str(job_data.get("location", "")).strip(),
                        lookup_url,
                        job_data.get("description") or "",
                        job_data.get("requirements") or "",
                        job_data.get("posted_at"),
                    ),
                )
                job_id = cursor.lastrowid

            # Check application record
            cursor.execute("SELECT * FROM applications WHERE job_id = ?", (job_id,))
            existing_app = cursor.fetchone()

            manual_track = (app_data.get("manual_track") or app_data.get("track") or "").strip() or None
            cv_used = (app_data.get("cv_used") or "").strip() or None
            notes = (app_data.get("notes") or "").strip() or None
            applied_date = (app_data.get("applied_date") or "").strip() or None

            if existing_app:
                curr_status = normalize_status(existing_app["status"])
                if curr_status in ("discovered", "prepared", "shortlisted"):
                    final_status = "applied"
                elif curr_status in ("screening", "interview", "offered", "rejected", "withdrawn"):
                    final_status = curr_status
                else:
                    final_status = "applied"

                if not applied_date:
                    applied_date = existing_app["applied_date"] or datetime.date.today().isoformat()

                cursor.execute(
                    """
                    UPDATE applications
                    SET status = ?,
                        origin = 'manual_entry',
                        manual_track = COALESCE(?, manual_track),
                        cv_used = COALESCE(?, cv_used),
                        notes = COALESCE(?, notes),
                        applied_date = COALESCE(?, applied_date)
                    WHERE job_id = ?
                    """,
                    (final_status, manual_track, cv_used, notes, applied_date, job_id),
                )
            else:
                final_status = normalize_status(app_data.get("status") or "applied")
                if not applied_date:
                    applied_date = datetime.date.today().isoformat()

                cursor.execute(
                    """
                    INSERT INTO applications (
                        job_id,
                        status,
                        origin,
                        manual_track,
                        cv_used,
                        application_url,
                        applied_date,
                        notes,
                        created_at
                    )
                    VALUES (?, ?, 'manual_entry', ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    """,
                    (
                        job_id,
                        final_status,
                        manual_track,
                        cv_used,
                        raw_url or lookup_url,
                        applied_date,
                        notes,
                    ),
                )

        company_name = str(job_data.get("company", "")).strip() or (existing_job.get("company") if existing_job else "Unknown")
        title_name = str(job_data.get("title", "")).strip() or (existing_job.get("title") if existing_job else "Role")
        return {
            "success": True,
            "job_id": job_id,
            "is_existing_job": is_existing_job,
            "status": final_status,
            "origin": "manual_entry",
            "message": f"Application for '{title_name}' at '{company_name}' successfully recorded",
        }

    def insert_manual_application(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Convenience alias for create_or_link_manual_application with combined dictionary."""
        job_data = {
            "company": data.get("company", ""),
            "title": data.get("title", ""),
            "location": data.get("location", ""),
            "url": data.get("url", ""),
            "description": data.get("description", ""),
            "requirements": data.get("requirements", ""),
            "posted_at": data.get("posted_at"),
        }
        app_data = {
            "applied_date": data.get("applied_date"),
            "manual_track": data.get("manual_track"),
            "notes": data.get("notes"),
            "cv_used": data.get("cv_used"),
        }
        return self.create_or_link_manual_application(job_data, app_data)

    def get_by_job_id(self, job_id: int) -> Optional[Dict[str, Any]]:
        cursor = self.connection.cursor()
        cursor.execute(
            """
            SELECT
                a.id,
                a.job_id,
                a.status,
                a.application_url,
                a.applied_date,
                a.notes,
                a.created_at,
                j.company,
                j.title,
                j.location
            FROM applications a
            JOIN jobs j ON j.id = a.job_id
            WHERE a.job_id = ?
            """,
            (job_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None

    def get_all(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        cursor = self.connection.cursor()
        if status:
            cursor.execute(
                """
                SELECT
                    a.id,
                    a.job_id,
                    a.status,
                    a.application_url,
                    a.applied_date,
                    a.notes,
                    a.created_at,
                    j.company,
                    j.title,
                    j.location
                FROM applications a
                JOIN jobs j ON j.id = a.job_id
                WHERE a.status = ?
                ORDER BY a.created_at DESC
                """,
                (normalize_status(status),),
            )
        else:
            cursor.execute(
                """
                SELECT
                    a.id,
                    a.job_id,
                    a.status,
                    a.application_url,
                    a.applied_date,
                    a.notes,
                    a.created_at,
                    j.company,
                    j.title,
                    j.location
                FROM applications a
                JOIN jobs j ON j.id = a.job_id
                ORDER BY a.created_at DESC
                """
            )
        return [dict(row) for row in cursor.fetchall()]

    def get_status_counts(self) -> Dict[str, int]:
        cursor = self.connection.cursor()
        cursor.execute("SELECT status, COUNT(*) FROM applications GROUP BY status")
        counts: Dict[str, int] = {}
        for row in cursor.fetchall():
            s = normalize_status(row[0])
            counts[s] = counts.get(s, 0) + row[1]
        return counts

    def get_action_queue_summary(self) -> Dict[str, int]:
        """
        Returns action queue metrics:
        total prepared applications awaiting user action, and counts by priority (high, medium).
        """
        cursor = self.connection.cursor()
        query = """
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN LOWER(s3.priority) = 'high' THEN 1 ELSE 0 END) as high,
                SUM(CASE WHEN LOWER(s3.priority) = 'medium' THEN 1 ELSE 0 END) as medium
            FROM jobs j
            JOIN job_stage3_analysis s3 ON j.id = s3.job_id
            LEFT JOIN applications a ON j.id = a.job_id
            WHERE s3.decision = 'apply'
              AND (a.status IS NULL OR a.status = 'prepared')
        """
        cursor.execute(query)
        row = cursor.fetchone()
        if row:
            total = int(row[0] or 0)
            high = int(row[1] or 0)
            med = int(row[2] or 0)
        else:
            total, high, med = 0, 0, 0
        return {
            "total": total,
            "high": high,
            "medium": med,
        }

    def get_pipeline_summary(self) -> Dict[str, int]:
        """
        Returns active pipeline metrics:
        applied, screening, interview, offered, rejected, withdrawn, prepared,
        and action queue counts (action_queue_total, action_queue_high, action_queue_medium).
        """
        counts = self.get_status_counts()
        applied = counts.get("applied", 0)
        screening = counts.get("screening", 0)
        interview = counts.get("interview", 0) + counts.get("interviewing", 0)
        offered = counts.get("offered", 0) + counts.get("offer", 0)
        rejected = counts.get("rejected", 0)
        withdrawn = counts.get("withdrawn", 0)
        prepared = counts.get("prepared", 0)

        all_active = applied + screening + interview + offered
        total_pipeline = all_active + rejected + withdrawn
        aq_summary = self.get_action_queue_summary()

        needs_review_jobs = self.get_needs_review_jobs()
        source_verif_count = sum(1 for j in needs_review_jobs if j.get("queue_type") == "needs_source_verification")
        manual_check_count = sum(1 for j in needs_review_jobs if j.get("queue_type") == "manual_candidate_check")
        lang_review_count = sum(1 for j in needs_review_jobs if j.get("queue_type") == "language_review")
        needs_review = len(needs_review_jobs)

        return {
            "all_active": all_active,
            "applied": applied,
            "screening": screening,
            "interview": interview,
            "offered": offered,
            "rejected": rejected,
            "withdrawn": withdrawn,
            "prepared": prepared,
            "total_pipeline": total_pipeline,
            "action_queue_total": aq_summary["total"],
            "action_queue_high": aq_summary["high"],
            "action_queue_medium": aq_summary["medium"],
            "needs_review": needs_review,
            "source_verification": source_verif_count,
            "manual_candidate_check": manual_check_count,
            "language_review": lang_review_count,
        }

    @staticmethod
    def sort_action_queue_jobs(jobs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Orders actionable jobs by:
        1. Actionability / Priority Tier: High (1) -> Medium (2) -> Low (3)
        2. Strategic Market Priority Tier: Primary (Netherlands, 1) -> Secondary (2) -> Conditional (3) -> Other (4)
        3. Score: Final score (or match score) descending.
        Ensures Netherlands jobs appear ahead of equivalent secondary-market jobs,
        without allowing a mediocre Netherlands job to beat a higher priority tier job.
        """
        priority_order = {"high": 1, "medium": 2, "low": 3}
        market_order = {"primary": 1, "secondary": 2, "conditional": 3, "other": 4}

        return sorted(
            jobs,
            key=lambda j: (
                priority_order.get(str(j.get("priority", "")).lower(), 99),
                market_order.get(j.get("market_priority", {}).get("tier", "other") if isinstance(j.get("market_priority"), dict) else "other", 99),
                -float(j.get("final_score") or j.get("match_score") or 0.0),
            )
        )

    def get_action_queue(self) -> List[Dict[str, Any]]:
        """
        Returns actionable jobs that currently require candidate action.
        Only jobs where Stage 3 decided 'apply' and status is 'prepared'.
        Once marked as 'applied', the job vanishes from this list.
        Enriched with strategic market priority and sorted Netherlands-first within priority tiers.
        """
        cursor = self.connection.cursor()
        query = """
            SELECT
                j.id,
                j.company,
                j.title,
                j.location,
                j.url,
                j.posted_at,
                j.collected_at,
                s3.decision,
                s3.priority,
                s3.final_score,
                s3.application_method,
                s3.readiness,
                s3.decision_reasons,
                s2.primary_track,
                s2.match_score,
                s2.technical_fit_score,
                s2.career_growth_score,
                s2.strengths,
                s2.skill_gaps,
                s2.reasoning,
                c.recommended_cv,
                c.letter_text,
                c.review_status,
                COALESCE(a.status, 'prepared') AS app_status,
                a.applied_date,
                a.notes
            FROM jobs j
            JOIN job_stage3_analysis s3 ON j.id = s3.job_id
            LEFT JOIN candidate_job_analysis s2 ON j.id = s2.job_id
            LEFT JOIN cover_letter_drafts c ON j.id = c.job_id
            LEFT JOIN applications a ON j.id = a.job_id
            WHERE s3.decision = 'apply'
              AND (a.status IS NULL OR a.status = 'prepared')
            ORDER BY
                CASE s3.priority WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                s3.final_score DESC
        """
        cursor.execute(query)
        jobs = []
        for r in cursor.fetchall():
            row_dict = dict(r)
            row_dict["market_priority"] = get_market_priority(row_dict.get("location"))
            jobs.append(row_dict)

        return self.sort_action_queue_jobs(jobs)

    # Alias for Section 17 Action Plan semantics
    get_action_plan_jobs = get_action_queue

    def get_pipeline_jobs(self, stage: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Returns all jobs currently active or tracked in the application pipeline:
        applied, screening, interview, offered, rejected, withdrawn.
        """
        cursor = self.connection.cursor()
        query = """
            SELECT
                j.id,
                j.company,
                j.title,
                j.location,
                j.url,
                j.posted_at,
                j.description,
                j.collected_at,
                s3.decision,
                s3.priority,
                s3.final_score,
                COALESCE(s2.primary_track, a.manual_track, 'general') AS primary_track,
                s2.match_score,
                s2.strengths,
                s2.skill_gaps,
                COALESCE(c.recommended_cv, a.cv_used, 'General_CV') AS recommended_cv,
                c.letter_text,
                a.status AS app_status,
                a.applied_date,
                a.notes,
                a.created_at AS application_created_at,
                a.origin,
                a.manual_track,
                a.cv_used
            FROM applications a
            JOIN jobs j ON j.id = a.job_id
            LEFT JOIN job_stage3_analysis s3 ON j.id = s3.job_id
            LEFT JOIN candidate_job_analysis s2 ON j.id = s2.job_id
            LEFT JOIN cover_letter_drafts c ON j.id = c.job_id
            WHERE a.status IN ('applied', 'screening', 'interview', 'interviewing', 'offered', 'offer', 'rejected', 'withdrawn')
        """
        params: List[Any] = []
        if stage:
            norm_stage = normalize_status(stage)
            if norm_stage == "interview":
                query += " AND a.status IN ('interview', 'interviewing')"
            elif norm_stage == "offered":
                query += " AND a.status IN ('offered', 'offer')"
            else:
                query += " AND a.status = ?"
                params.append(norm_stage)

        query += """
            ORDER BY
                CASE a.status
                    WHEN 'interview' THEN 1
                    WHEN 'interviewing' THEN 1
                    WHEN 'screening' THEN 2
                    WHEN 'applied' THEN 3
                    WHEN 'offered' THEN 4
                    WHEN 'offer' THEN 4
                    WHEN 'rejected' THEN 5
                    ELSE 6
                END,
                a.applied_date DESC,
                a.created_at DESC
        """
        cursor.execute(query, params)
        return [dict(r) for r in cursor.fetchall()]

    def get_needs_review_jobs(self) -> List[Dict[str, Any]]:
        """
        Returns all jobs awaiting manual review:
        - Jobs where qualification status is 'needs_verification' or 'needs_review'
          or Stage 3 decision is 'manual_review'.
        - Excludes jobs that have already been applied, rejected, or are already prepared in the Action Queue.
        - Enriched with Stage 2 match data, qualification checks (with flagged issues), and market priority.
        """
        cursor = self.connection.cursor()
        query = """
            SELECT
                j.id,
                j.company,
                j.title,
                j.location,
                j.url,
                j.source,
                j.posted_at,
                j.collected_at,
                j.description,
                s1.relevance_score,
                s1.career_tracks,
                s1.role_category,
                s1.summary,
                s1.why_relevant,
                s1.concerns,
                s1.recommendation AS stage1_recommendation,
                s1.source_verification_reason,
                s1.language_status,
                s1.language_reason,
                COALESCE(s2.primary_track, a.manual_track, 'quality_engineering') AS primary_track,
                s2.match_score,
                s2.technical_fit_score,
                s2.career_growth_score,
                s2.seniority_fit,
                s2.location_fit,
                s2.strengths,
                s2.skill_gaps,
                s2.reasoning,
                s3.decision AS stage3_decision,
                s3.priority AS stage3_priority,
                s3.final_score AS stage3_final_score,
                s3.readiness AS stage3_readiness,
                s3.decision_reasons AS stage3_reasons,
                jq.status AS qualification_status,
                jq.checks_json AS qualification_checks,
                a.status AS app_status
            FROM jobs j
            LEFT JOIN job_qualifications jq ON j.id = jq.job_id
            LEFT JOIN job_stage3_analysis s3 ON j.id = s3.job_id
            LEFT JOIN candidate_job_analysis s2 ON j.id = s2.job_id
            LEFT JOIN job_ai_analysis s1 ON j.id = s1.job_id
            LEFT JOIN applications a ON j.id = a.job_id
            WHERE (
                jq.status IN ('needs_verification', 'needs_review')
                OR s3.decision IN ('manual_review', 'manual_check')
                OR s1.recommendation = 'needs_source_verification'
            )
            AND (a.status IS NULL OR a.status NOT IN ('prepared', 'applied', 'screening', 'interview', 'interviewing', 'offered', 'offer', 'rejected', 'withdrawn'))
            ORDER BY j.id DESC
        """
        cursor.execute(query)
        jobs = []
        for r in cursor.fetchall():
            row_dict = dict(r)
            row_dict["market_priority"] = get_market_priority(row_dict.get("location"))
            # Parse JSON checks
            raw_checks = row_dict.get("qualification_checks")
            if raw_checks:
                try:
                    checks = json.loads(raw_checks) if isinstance(raw_checks, str) else raw_checks
                    row_dict["checks"] = checks
                    row_dict["flagged_checks"] = [c for c in checks if c.get("status") in ("uncertain", "fail")]
                    row_dict["passed_checks"] = [c for c in checks if c.get("status") == "pass"]
                except Exception:
                    row_dict["checks"] = []
                    row_dict["flagged_checks"] = []
                    row_dict["passed_checks"] = []
            else:
                row_dict["checks"] = []
                row_dict["flagged_checks"] = []
                row_dict["passed_checks"] = []

            # Parse strengths and skill_gaps if available
            if row_dict.get("strengths") and isinstance(row_dict["strengths"], str):
                try:
                    row_dict["strengths_list"] = json.loads(row_dict["strengths"])
                except Exception:
                    row_dict["strengths_list"] = []
            else:
                row_dict["strengths_list"] = []

            if row_dict.get("skill_gaps") and isinstance(row_dict["skill_gaps"], str):
                try:
                    row_dict["skill_gaps_list"] = json.loads(row_dict["skill_gaps"])
                except Exception:
                    row_dict["skill_gaps_list"] = []
            else:
                row_dict["skill_gaps_list"] = []

            # Determine distinct review queue via deterministic precedence:
            # 1. Source Verification -> 2. Language Review -> 3. Manual Candidate Check
            row_dict["queue_type"] = self.classify_review_queue(row_dict)

            # Build Section 14 Manual Candidate Check record
            uncertain_reqs = [c.get("reason", "") for c in row_dict.get("flagged_checks", []) if c.get("reason")]
            req_uncertainty = "; ".join(uncertain_reqs[:3]) or "Candidate qualification match requires verification"
            missing_ev = "; ".join(r for r in uncertain_reqs if any(w in r.lower() for w in ("not", "missing", "unconfirmed", "no evidence"))) or "Specific requirement not explicitly proven in profile"
            candidate_ev = "; ".join(row_dict.get("strengths_list", [])[:2]) or "Engineering technical background and track capabilities"
            m_score = float(row_dict.get("match_score") or 0)

            all_txt = (req_uncertainty + " " + missing_ev).lower()
            if any(k in all_txt for k in ("ccna", "cisco", "certification", "certificate")):
                h_q = "Determine whether candidate holds CCNA or equivalent Cisco certification, or if adjacent networking experience is acceptable."
            elif any(k in all_txt for k in ("license", "driver", "driving")):
                h_q = "Confirm whether candidate has a valid EU driver's license."
            elif any(k in all_txt for k in ("shift", "shifts")):
                h_q = "Confirm candidate availability and willingness for rotating shift work."
            elif any(k in all_txt for k in ("authorization", "visa", "sponsorship")):
                h_q = "Confirm candidate work authorization timing and sponsorship eligibility."
            elif m_score < 85:
                h_q = f"Determine whether previous technical background is sufficiently transferable for this role (match score {m_score:.0f})."
            else:
                h_q = "Determine whether candidate's background satisfies this requirement."

            rev_reason = (
                f"Role is technically relevant (score {m_score:.0f}), but requires human confirmation on {len(row_dict.get('flagged_checks', []))} item(s)."
                if row_dict.get("flagged_checks")
                else f"Candidate match is borderline (score {m_score:.0f}); transferable background requires human assessment."
            )

            row_dict["manual_check_record"] = {
                "job_id": row_dict["id"],
                "company": row_dict["company"],
                "title": row_dict["title"],
                "source": row_dict["source"],
                "country": row_dict.get("location"),
                "job_url": row_dict["url"],
                "stage1_result": {
                    "relevance_score": row_dict.get("relevance_score"),
                    "career_tracks": row_dict.get("career_tracks"),
                    "role_category": row_dict.get("role_category"),
                    "summary": row_dict.get("summary"),
                    "why_relevant": row_dict.get("why_relevant"),
                    "concerns": row_dict.get("concerns"),
                },
                "stage2_result": {
                    "match_score": row_dict.get("match_score"),
                    "technical_fit_score": row_dict.get("technical_fit_score"),
                    "seniority_fit": row_dict.get("seniority_fit"),
                    "location_fit": row_dict.get("location_fit"),
                    "primary_track": row_dict.get("primary_track"),
                    "strengths": row_dict.get("strengths_list"),
                    "skill_gaps": row_dict.get("skill_gaps_list"),
                    "reasoning": row_dict.get("reasoning"),
                },
                "stage3_result": {
                    "decision": row_dict.get("stage3_decision"),
                    "priority": row_dict.get("stage3_priority"),
                    "final_score": row_dict.get("stage3_final_score"),
                    "readiness": row_dict.get("stage3_readiness"),
                    "decision_reasons": row_dict.get("stage3_reasons"),
                },
                "reason_for_manual_review": rev_reason,
                "requirement_causing_uncertainty": req_uncertainty,
                "candidate_evidence_available": candidate_ev,
                "missing_evidence": missing_ev,
                "suggested_human_verification_question": h_q,
            }

            jobs.append(row_dict)
        return jobs

    @staticmethod
    def classify_review_queue(row_dict: Dict[str, Any]) -> str:
        """
        Classifies a pending review job into one of three mutually exclusive review queues:
        1. First: Source Verification ('needs_source_verification')
           - Vacancy source/description is incomplete or missing (< 200 chars)
             unless explicitly advanced to manual_review with known employer.
           - Employer is Unknown, anonymous, or unverified.
           - Stage 1 recommendation explicitly flagged 'needs_source_verification'.
           - Vacancy-level admission check status is 'uncertain' or 'fail'.
        2. Second: Language Review ('language_review')
           - Vacancy source is complete and employer verified.
           - Working language is unknown / language admission check is 'uncertain'
             (e.g. Dutch posting with no explicit mandatory language requirement under Rule E).
        3. Third: Manual Candidate Check ('manual_candidate_check')
           - Vacancy source is complete and employer verified.
           - Language requirement is established / passed.
           - Candidate-specific technical fit, seniority, or requirements require human verification.
        """
        desc = str(row_dict.get("description") or "").strip()
        company = str(row_dict.get("company") or "").strip().lower()
        source = str(row_dict.get("source") or "").strip().lower()
        s1_rec = row_dict.get("stage1_recommendation")
        s3_dec = row_dict.get("stage3_decision")
        checks = row_dict.get("checks") or []

        is_unknown_employer = (
            company in ("unknown employer", "unknown", "")
            or ("eures" in source and "unknown" in company)
        )
        vac_chk = next((c for c in checks if c.get("condition") == "vacancy"), {})
        source_chk = next((c for c in checks if c.get("condition") == "source_verification"), {})

        # Precedence 1: Source Verification
        is_source_incomplete = (
            s1_rec == "needs_source_verification"
            or is_unknown_employer
            or vac_chk.get("status") in ("uncertain", "fail")
            or source_chk.get("status") in ("uncertain", "fail")
            or (
                (not desc or len(desc) < 200)
                and s3_dec not in ("manual_review", "manual_check")
            )
        )
        if is_source_incomplete:
            return "needs_source_verification"

        # Precedence 2: Language Review
        lang_chk = next((c for c in checks if c.get("condition") == "language"), {})
        if lang_chk.get("status") == "uncertain":
            return "language_review"

        # Precedence 3: Manual Candidate Check
        return "manual_candidate_check"

    def get_source_verification_jobs(self) -> List[Dict[str, Any]]:
        """Queue A: jobs where source/posting data is incomplete or employer is unverified."""
        return [j for j in self.get_needs_review_jobs() if j.get("queue_type") == "needs_source_verification"]

    def get_manual_candidate_check_jobs(self) -> List[Dict[str, Any]]:
        """Queue B: jobs where vacancy and employer are verified, but candidate match is uncertain."""
        return [j for j in self.get_needs_review_jobs() if j.get("queue_type") == "manual_candidate_check"]

    def get_language_review_jobs(self) -> List[Dict[str, Any]]:
        """Queue C: jobs where vacancy and employer are verified, but working language is unknown under Rule E."""
        return [j for j in self.get_needs_review_jobs() if j.get("queue_type") == "language_review"]

    def approve_to_action_plan(self, job_id: int, generate_cover_letter: bool = False) -> Dict[str, Any]:
        """
        Approves a job from Needs Review directly into the Action Plan (Action Queue):
        - Sets job_stage3_analysis.decision = 'apply', priority = 'high', final_score = COALESCE(match_score, 85.0)
        - Sets job_qualifications.status = 'qualified'
        - Upserts applications record with status = 'prepared'
        - Action Plan + No Cover Letter is valid by default; cover letters are strictly optional.
        """
        cursor = self.connection.cursor()
        job = cursor.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job:
            raise ValueError(f"Job #{job_id} not found")

        s2 = cursor.execute("SELECT * FROM candidate_job_analysis WHERE job_id = ?", (job_id,)).fetchone()
        match_score = float(s2["match_score"]) if (s2 and s2["match_score"] is not None) else 85.0
        primary_track = s2["primary_track"] if s2 and s2["primary_track"] else "quality_engineering"

        with self.connection:
            # 1. Update/insert Stage 3 decision
            reasons = json.dumps(["Approved by user from Needs Review queue into Action Plan."])
            cursor.execute(
                """
                INSERT OR REPLACE INTO job_stage3_analysis
                (job_id, decision, priority, final_score, application_method, readiness, decision_reasons)
                VALUES (?, 'apply', 'high', ?, 'manual', 'ready', ?)
                """,
                (job_id, match_score, reasons),
            )

            # 2. Update job_qualifications to qualified
            cursor.execute(
                """
                UPDATE job_qualifications
                SET status = 'qualified', evaluated_at = CURRENT_TIMESTAMP
                WHERE job_id = ?
                """,
                (job_id,),
            )

            # 3. Upsert application with status = 'prepared'
            cursor.execute("SELECT id FROM applications WHERE job_id = ?", (job_id,))
            existing_app = cursor.fetchone()
            if existing_app:
                cursor.execute(
                    """
                    UPDATE applications
                    SET status = 'prepared', notes = 'Approved from Needs Review into Action Queue'
                    WHERE job_id = ?
                    """,
                    (job_id,),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO applications (job_id, status, origin, notes, created_at)
                    VALUES (?, 'prepared', 'needs_review_approval', 'Approved from Needs Review into Action Queue', CURRENT_TIMESTAMP)
                    """,
                    (job_id,),
                )

            # 4. Optional cover letter draft (Section 8: Cover letters are strictly optional)
            if generate_cover_letter:
                cursor.execute("SELECT id FROM cover_letter_drafts WHERE job_id = ?", (job_id,))
                existing_cl = cursor.fetchone()
                if not existing_cl:
                    track_cv_map = {
                        "telecom_ai": "Telecom_AI_CV.md",
                        "cybersecurity": "Cybersecurity_Engineering_CV.md",
                        "quality_engineering": "Quality_Engineering_CV.md",
                        "applied_ai": "Applied_AI_CV.md",
                        "embedded_iot": "Embedded_IoT_CV.md",
                    }
                    cv_file = track_cv_map.get(primary_track, "Quality_Engineering_CV.md")
                    letter_text = (
                        f"Dear Hiring Team at {job['company']},\n\n"
                        f"I am writing to express my strong interest in the {job['title']} position in {job['location'] or 'the Netherlands'}. "
                        f"With my technical background in engineering and proven capabilities in {primary_track.replace('_', ' ').title()}, "
                        f"I am eager to contribute effectively to your team.\n\n"
                        f"Sincerely,\nCandidate"
                    )
                    cursor.execute(
                        """
                        INSERT INTO cover_letter_drafts
                        (job_id, recommended_cv, letter_text, review_status, created_at, updated_at)
                        VALUES (?, ?, ?, 'draft', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                        """,
                        (job_id, cv_file, letter_text),
                    )

        return {
            "success": True,
            "job_id": job_id,
            "company": job["company"],
            "title": job["title"],
            "message": f"Job #{job_id} ({job['title']} at {job['company']}) successfully approved and added to Action Plan!",
        }

    approve_from_manual_check = approve_to_action_plan

    def reject_from_needs_review(self, job_id: int, reason: Optional[str] = None) -> Dict[str, Any]:
        """
        Rejects a job from Needs Review:
        - Sets job_qualifications.status = 'rejected'
        - Upserts applications with status = 'rejected'
        - Sets job_stage3_analysis.decision = 'skip', priority = 'none'
        """
        cursor = self.connection.cursor()
        job = cursor.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job:
            raise ValueError(f"Job #{job_id} not found")

        reject_reason = reason or "Rejected by user from Needs Review"
        with self.connection:
            cursor.execute(
                """
                UPDATE job_qualifications
                SET status = 'rejected', evaluated_at = CURRENT_TIMESTAMP
                WHERE job_id = ?
                """,
                (job_id,),
            )
            reasons = json.dumps([reject_reason])
            cursor.execute(
                """
                INSERT OR REPLACE INTO job_stage3_analysis
                (job_id, decision, priority, final_score, application_method, readiness, decision_reasons)
                VALUES (?, 'skip', 'none', 0.0, 'manual', 'needs_preparation', ?)
                """,
                (job_id, reasons),
            )
            cursor.execute("SELECT id FROM applications WHERE job_id = ?", (job_id,))
            existing_app = cursor.fetchone()
            if existing_app:
                cursor.execute(
                    """
                    UPDATE applications
                    SET status = 'rejected', notes = ?
                    WHERE job_id = ?
                    """,
                    (reject_reason, job_id),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO applications (job_id, status, origin, notes, created_at)
                    VALUES (?, 'rejected', 'needs_review_rejection', ?, CURRENT_TIMESTAMP)
                    """,
                    (job_id, reject_reason),
                )

        return {
            "success": True,
            "job_id": job_id,
            "company": job["company"],
            "title": job["title"],
            "message": f"Job #{job_id} ({job['title']} at {job['company']}) rejected.",
        }

    reject_from_review = reject_from_needs_review
    reject_from_manual_check = reject_from_needs_review

    def get_database_jobs(
        self,
        search: Optional[str] = None,
        company: Optional[str] = None,
        track: Optional[str] = None,
        priority: Optional[str] = None,
        status: Optional[str] = None,
        source: Optional[str] = None,
        location: Optional[str] = None,
        page: int = 1,
        limit: int = 50,
    ) -> Dict[str, Any]:
        """
        Full historical database query with multi-field filtering and pagination.
        """
        page = max(1, page)
        limit = max(1, min(10000, limit))
        offset = (page - 1) * limit

        where_clauses: List[str] = []
        params: List[Any] = []

        if search:
            s_clean = f"%{search.strip().lower()}%"
            where_clauses.append("(LOWER(j.company) LIKE ? OR LOWER(j.title) LIKE ? OR LOWER(COALESCE(j.location, '')) LIKE ? OR LOWER(COALESCE(s2.primary_track, a.manual_track, '')) LIKE ?)")
            params.extend([s_clean, s_clean, s_clean, s_clean])

        if company and company.lower() != "all":
            where_clauses.append("LOWER(j.company) = ?")
            params.append(company.strip().lower())

        if track and track.lower() != "all":
            where_clauses.append("LOWER(COALESCE(s2.primary_track, a.manual_track, '')) = ?")
            params.append(track.strip().lower())

        if priority and priority.lower() != "all":
            where_clauses.append("LOWER(COALESCE(s3.priority, 'none')) = ?")
            params.append(priority.strip().lower())

        if source and source.lower() != "all":
            where_clauses.append("LOWER(j.source) = ?")
            params.append(source.strip().lower())

        if location and location.lower() != "all":
            where_clauses.append("LOWER(COALESCE(j.location, '')) LIKE ?")
            params.append(f"%{location.strip().lower()}%")

        if status and status.lower() != "all":
            norm_st = normalize_status(status)
            if norm_st in ("needs_review", "needs_verification"):
                where_clauses.append("jq.status = 'needs_verification'")
            elif norm_st == "prepared":
                where_clauses.append("(a.status = 'prepared' OR (s3.decision = 'apply' AND a.status IS NULL))")
            elif norm_st == "discovered":
                where_clauses.append("(a.status = 'discovered' OR (a.status IS NULL AND (s3.decision IS NULL OR s3.decision != 'apply')))")
            elif norm_st == "interview":
                where_clauses.append("a.status IN ('interview', 'interviewing')")
            elif norm_st == "offered":
                where_clauses.append("a.status IN ('offered', 'offer')")
            else:
                where_clauses.append("a.status = ?")
                params.append(norm_st)

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

        count_sql = f"""
            SELECT COUNT(*)
            FROM jobs j
            LEFT JOIN job_stage3_analysis s3 ON j.id = s3.job_id
            LEFT JOIN candidate_job_analysis s2 ON j.id = s2.job_id
            LEFT JOIN job_ai_analysis s1 ON j.id = s1.job_id
            LEFT JOIN applications a ON j.id = a.job_id
            LEFT JOIN job_qualifications jq ON j.id = jq.job_id
            {where_sql}
        """

        cursor = self.connection.cursor()
        cursor.execute(count_sql, params)
        total = cursor.fetchone()[0]

        total_pages = max(1, math.ceil(total / limit))

        data_sql = f"""
            SELECT
                j.id,
                j.source,
                j.company,
                j.title,
                j.location,
                j.url,
                j.posted_at,
                j.collected_at,
                COALESCE(s3.decision, 'unfiltered') AS stage3_decision,
                COALESCE(s3.priority, 'none') AS priority,
                COALESCE(s3.final_score, s2.match_score, 0) AS match_score,
                COALESCE(s2.primary_track, a.manual_track, 'general') AS primary_track,
                COALESCE(a.status, CASE WHEN s3.decision = 'apply' THEN 'prepared' WHEN jq.status = 'needs_verification' THEN 'needs_review' ELSE 'discovered' END) AS app_status,
                a.applied_date,
                a.notes,
                a.origin,
                a.manual_track,
                a.cv_used,
                COALESCE(s1.language_status, 'compatible') AS language_status,
                s1.language_reason,
                s1.required_languages,
                COALESCE(jq.status, 'none') AS qualification_status,
                jq.checks_json AS qualification_checks
            FROM jobs j
            LEFT JOIN job_stage3_analysis s3 ON j.id = s3.job_id
            LEFT JOIN candidate_job_analysis s2 ON j.id = s2.job_id
            LEFT JOIN job_ai_analysis s1 ON j.id = s1.job_id
            LEFT JOIN applications a ON j.id = a.job_id
            LEFT JOIN job_qualifications jq ON j.id = jq.job_id
            {where_sql}
            ORDER BY
                CASE COALESCE(s3.priority, 'none')
                    WHEN 'high' THEN 1
                    WHEN 'medium' THEN 2
                    WHEN 'low' THEN 3
                    ELSE 4
                END,
                j.id DESC
            LIMIT ? OFFSET ?
        """
        cursor.execute(data_sql, params + [limit, offset])
        items = [dict(r) for r in cursor.fetchall()]

        return {
            "items": items,
            "total": total,
            "page": page,
            "limit": limit,
            "total_pages": total_pages,
        }

    def get_filter_options(self) -> Dict[str, List[str]]:
        cursor = self.connection.cursor()

        cursor.execute("SELECT DISTINCT company FROM jobs WHERE company IS NOT NULL AND company != '' ORDER BY company")
        companies = [r[0] for r in cursor.fetchall()]

        cursor.execute("SELECT DISTINCT source FROM jobs WHERE source IS NOT NULL AND source != '' ORDER BY source")
        sources = [r[0] for r in cursor.fetchall()]

        cursor.execute("SELECT DISTINCT primary_track FROM candidate_job_analysis WHERE primary_track IS NOT NULL UNION SELECT DISTINCT manual_track FROM applications WHERE manual_track IS NOT NULL ORDER BY 1")
        tracks = [r[0] for r in cursor.fetchall() if r[0]]

        statuses = ["prepared", "needs_review", "applied", "screening", "interview", "offered", "rejected", "withdrawn", "discovered"]
        priorities = ["high", "medium", "low", "none"]

        return {
            "companies": companies,
            "sources": sources,
            "tracks": tracks,
            "statuses": statuses,
            "priorities": priorities,
        }

    def delete_job(self, job_id: int, force_delete_applied: bool = False) -> Dict[str, Any]:
        """
        Atomically delete a job and all its derived/dependent records:
        - job_market_skills
        - cover_letter_drafts
        - job_stage3_analysis
        - candidate_job_analysis
        - job_ai_analysis
        - applications
        - jobs

        Guards against accidental deletion of genuinely applied/pipeline jobs
        unless force_delete_applied=True.
        """
        cursor = self.connection.cursor()

        # 1. Check if job exists
        cursor.execute("SELECT * FROM jobs WHERE id = ?", (job_id,))
        job = cursor.fetchone()
        if not job:
            raise ValueError(f"Job #{job_id} does not exist.")

        company = job["company"] if isinstance(job, sqlite3.Row) else job[3]
        title = job["title"] if isinstance(job, sqlite3.Row) else job[4]

        # 2. Check application status
        cursor.execute("SELECT * FROM applications WHERE job_id = ?", (job_id,))
        app = cursor.fetchone()
        app_status = None
        if app:
            app_status = app["status"] if isinstance(app, sqlite3.Row) else app[2]
            norm_app_status = normalize_status(app_status)
            if norm_app_status in PROTECTED_APPLICATION_STATUSES and not force_delete_applied:
                raise ValueError(
                    f"Cannot delete job #{job_id} ('{company}' - '{title}'): "
                    f"has an active or historical application with status '{app_status}'. "
                    f"Accidental deletion is prevented. Set force_delete_applied=True to confirm deletion."
                )

        # 3. Perform atomic deletion in transaction
        counts = {}
        with self.connection:
            cursor.execute("DELETE FROM job_market_skills WHERE job_id = ?", (job_id,))
            counts["skills"] = cursor.rowcount

            cursor.execute("DELETE FROM cover_letter_drafts WHERE job_id = ?", (job_id,))
            counts["cover_letter"] = cursor.rowcount

            cursor.execute("DELETE FROM job_stage3_analysis WHERE job_id = ?", (job_id,))
            counts["stage3"] = cursor.rowcount
            cursor.execute("DELETE FROM job_qualifications WHERE job_id = ?", (job_id,))
            cursor.execute("DELETE FROM job_verifications WHERE job_id = ?", (job_id,))

            cursor.execute("DELETE FROM candidate_job_analysis WHERE job_id = ?", (job_id,))
            counts["stage2"] = cursor.rowcount

            cursor.execute("DELETE FROM job_ai_analysis WHERE job_id = ?", (job_id,))
            counts["stage1"] = cursor.rowcount

            cursor.execute("DELETE FROM applications WHERE job_id = ?", (job_id,))
            counts["applications"] = cursor.rowcount

            cursor.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            counts["jobs"] = cursor.rowcount

        return {
            "success": True,
            "job_id": job_id,
            "company": company,
            "title": title,
            "deleted_application_status": app_status,
            "counts": counts,
        }

    def close(self):
        self.connection.close()
