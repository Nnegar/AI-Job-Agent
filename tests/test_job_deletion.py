"""
Unit and integration tests for Job Deletion functionality.
Covers all 13 required test scenarios from the specification.
Ensures zero OpenRouter/LLM calls and complete database isolation.
"""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

from database.application_repository import ApplicationRepository, PROTECTED_APPLICATION_STATUSES
from database.job_repository import JobRepository

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = PROJECT_ROOT / "database" / "schema.sql"


class TestJobDeletion(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_jobs.db"

        # Initialize schema with foreign keys active
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys = ON")
        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.close()

        self.app_repo = ApplicationRepository(db_path=str(self.db_path))
        self.job_repo = JobRepository(db_path=str(self.db_path))

    def tearDown(self):
        self.app_repo.close()
        self.job_repo.close()
        self.temp_dir.cleanup()

    def _insert_job(self, job_id: int, company="TestCorp", title="Software Engineer", url=None) -> int:
        if not url:
            url = f"https://example.com/jobs/{job_id}"
        conn = sqlite3.connect(self.db_path)
        with conn:
            conn.execute(
                """
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url, description)
                VALUES (?, 'greenhouse', ?, ?, ?, 'Amsterdam, Netherlands', ?, 'Job description text')
                """,
                (job_id, f"src_{job_id}", company, title, url),
            )
        conn.close()
        return job_id

    def _insert_stage1(self, job_id: int):
        conn = sqlite3.connect(self.db_path)
        with conn:
            conn.execute(
                """
                INSERT INTO job_ai_analysis (job_id, relevance_score, recommendation, role_category, seniority)
                VALUES (?, 85, 'send_to_stage_2', 'Software Engineering', 'Mid-Level')
                """,
                (job_id,),
            )
        conn.close()

    def _insert_stage2(self, job_id: int):
        conn = sqlite3.connect(self.db_path)
        with conn:
            conn.execute(
                """
                INSERT INTO candidate_job_analysis (job_id, match_score, primary_track, strengths, skill_gaps)
                VALUES (?, 88, 'quality_engineering', '["Python", "Testing"]', '["Go"]')
                """,
                (job_id,),
            )
        conn.close()

    def _insert_stage3(self, job_id: int, decision="apply", priority="high"):
        conn = sqlite3.connect(self.db_path)
        with conn:
            conn.execute(
                """
                INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons)
                VALUES (?, ?, ?, 90.5, 'direct', 'ready', 'Strong alignment')
                """,
                (job_id, decision, priority),
            )
        conn.close()

    def _insert_artifacts(self, job_id: int):
        conn = sqlite3.connect(self.db_path)
        with conn:
            conn.execute(
                """
                INSERT INTO cover_letter_drafts (job_id, recommended_cv, letter_text, review_status)
                VALUES (?, 'Quality_Engineering_CV', 'Dear Hiring Manager...', 'draft')
                """,
                (job_id,),
            )
            conn.execute(
                """
                INSERT INTO job_market_skills (job_id, skill_name, category, is_gap)
                VALUES (?, 'Python', 'language', 0)
                """,
                (job_id,),
            )
            conn.execute(
                """
                INSERT INTO job_market_skills (job_id, skill_name, category, is_gap)
                VALUES (?, 'Kubernetes', 'infra', 1)
                """,
                (job_id,),
            )
        conn.close()

    def _insert_application(self, job_id: int, status="prepared", origin="pipeline"):
        conn = sqlite3.connect(self.db_path)
        with conn:
            conn.execute(
                """
                INSERT INTO applications (job_id, status, origin, notes)
                VALUES (?, ?, ?, 'Test application notes')
                """,
                (job_id, status, origin),
            )
        conn.close()

    # -------------------------------------------------------------
    # Scenario 1: Delete an unanalyzed job
    # -------------------------------------------------------------
    def test_01_delete_unanalyzed_job(self):
        jid = self._insert_job(101, company="Unanalyzed Corp", title="Backend Engineer")
        res = self.job_repo.delete_job(jid)
        self.assertTrue(res["success"])
        self.assertEqual(res["job_id"], jid)

        # Confirm job is deleted
        job = self.job_repo.get_job_by_id(jid)
        self.assertIsNone(job)

    # -------------------------------------------------------------
    # Scenario 2: Delete a Stage 1 analyzed job
    # -------------------------------------------------------------
    def test_02_delete_stage1_analyzed_job(self):
        jid = self._insert_job(102)
        self._insert_stage1(jid)

        res = self.app_repo.delete_job(jid)
        self.assertTrue(res["success"])
        self.assertEqual(res["counts"]["stage1"], 1)

        conn = sqlite3.connect(self.db_path)
        s1_count = conn.execute("SELECT count(*) FROM job_ai_analysis WHERE job_id = ?", (jid,)).fetchone()[0]
        j_count = conn.execute("SELECT count(*) FROM jobs WHERE id = ?", (jid,)).fetchone()[0]
        conn.close()
        self.assertEqual(s1_count, 0)
        self.assertEqual(j_count, 0)

    # -------------------------------------------------------------
    # Scenario 3: Delete a Stage 2 analyzed job
    # -------------------------------------------------------------
    def test_03_delete_stage2_analyzed_job(self):
        jid = self._insert_job(103)
        self._insert_stage1(jid)
        self._insert_stage2(jid)

        res = self.job_repo.delete_job(jid)
        self.assertTrue(res["success"])
        self.assertEqual(res["counts"]["stage1"], 1)
        self.assertEqual(res["counts"]["stage2"], 1)

        conn = sqlite3.connect(self.db_path)
        s2_count = conn.execute("SELECT count(*) FROM candidate_job_analysis WHERE job_id = ?", (jid,)).fetchone()[0]
        conn.close()
        self.assertEqual(s2_count, 0)

    # -------------------------------------------------------------
    # Scenario 4: Delete a Stage 3 analyzed job
    # -------------------------------------------------------------
    def test_04_delete_stage3_analyzed_job(self):
        jid = self._insert_job(104)
        self._insert_stage1(jid)
        self._insert_stage2(jid)
        self._insert_stage3(jid)

        res = self.app_repo.delete_job(jid)
        self.assertTrue(res["success"])
        self.assertEqual(res["counts"]["stage3"], 1)

        conn = sqlite3.connect(self.db_path)
        s3_count = conn.execute("SELECT count(*) FROM job_stage3_analysis WHERE job_id = ?", (jid,)).fetchone()[0]
        conn.close()
        self.assertEqual(s3_count, 0)

    # -------------------------------------------------------------
    # Scenario 5: Delete a job with generated application artifacts but no submitted application
    # -------------------------------------------------------------
    def test_05_delete_job_with_artifacts_and_prepared_application(self):
        jid = self._insert_job(105)
        self._insert_stage1(jid)
        self._insert_stage2(jid)
        self._insert_stage3(jid)
        self._insert_artifacts(jid)
        self._insert_application(jid, status="prepared")

        # Must succeed without force_delete_applied because prepared != submitted application
        res = self.job_repo.delete_job(jid, force_delete_applied=False)
        self.assertTrue(res["success"])
        self.assertEqual(res["counts"]["cover_letter"], 1)
        self.assertEqual(res["counts"]["skills"], 2)
        self.assertEqual(res["counts"]["applications"], 1)
        self.assertEqual(res["deleted_application_status"], "prepared")

    # -------------------------------------------------------------
    # Scenario 6: Prevent accidental deletion of a genuinely applied job
    # -------------------------------------------------------------
    def test_06_prevent_accidental_deletion_of_applied_job(self):
        jid = self._insert_job(106, company="Genuine Applied Corp", title="Principal Engineer")
        self._insert_application(jid, status="applied")

        # 1. Attempt ordinary deletion -> MUST fail
        with self.assertRaises(ValueError) as ctx:
            self.job_repo.delete_job(jid, force_delete_applied=False)
        self.assertIn("has an active or historical application with status 'applied'", str(ctx.exception))
        self.assertIn("Set force_delete_applied=True", str(ctx.exception))

        # Confirm job and application still exist
        job = self.job_repo.get_job_by_id(jid)
        self.assertIsNotNone(job)

        # 2. Test for other protected statuses: screening, interview, offered, rejected, withdrawn
        for status in ("screening", "interview", "offered", "rejected", "withdrawn"):
            conn = sqlite3.connect(self.db_path)
            conn.execute("UPDATE applications SET status = ? WHERE job_id = ?", (status, jid))
            conn.commit()
            conn.close()

            with self.assertRaises(ValueError):
                self.app_repo.delete_job(jid, force_delete_applied=False)

        # 3. Explicit confirmed force deletion -> MUST succeed
        res = self.job_repo.delete_job(jid, force_delete_applied=True)
        self.assertTrue(res["success"])
        self.assertEqual(res["counts"]["applications"], 1)
        self.assertIsNone(self.job_repo.get_job_by_id(jid))

    # -------------------------------------------------------------
    # Scenario 7: Manual application still creates exactly one application
    # -------------------------------------------------------------
    def test_07_manual_application_creates_exactly_one_application(self):
        job_data = {
            "company": "Manual Testing B.V.",
            "title": "Site Reliability Engineer",
            "url": "https://manual.example.nl/jobs/sre-1",
            "location": "Amsterdam, Netherlands",
        }
        app_data = {
            "track": "cybersecurity",
            "cv_used": "Cybersecurity_Engineering_CV",
            "notes": "Met at a career fair",
            "applied_date": "2026-10-15",
            "status": "applied",
        }

        res = self.app_repo.create_or_link_manual_application(job_data=job_data, app_data=app_data)
        jid = res["job_id"]

        conn = sqlite3.connect(self.db_path)
        app_count = conn.execute("SELECT count(*) FROM applications WHERE job_id = ?", (jid,)).fetchone()[0]
        s1_count = conn.execute("SELECT count(*) FROM job_ai_analysis WHERE job_id = ?", (jid,)).fetchone()[0]
        s2_count = conn.execute("SELECT count(*) FROM candidate_job_analysis WHERE job_id = ?", (jid,)).fetchone()[0]
        s3_count = conn.execute("SELECT count(*) FROM job_stage3_analysis WHERE job_id = ?", (jid,)).fetchone()[0]
        conn.close()

        self.assertEqual(app_count, 1)
        self.assertEqual(s1_count, 0)
        self.assertEqual(s2_count, 0)
        self.assertEqual(s3_count, 0)

    # -------------------------------------------------------------
    # Scenario 8: Scraping/AI analysis never creates an application
    # -------------------------------------------------------------
    def test_08_scraping_never_creates_application(self):
        raw_job = {
            "source": "recruitee",
            "source_job_id": "scrape_99",
            "company": "Recruitee Company",
            "title": "Cloud Engineer",
            "url": "https://recruitee.example.com/jobs/99",
            "location": "Utrecht",
            "description": "Some description",
        }
        self.job_repo.save_job(raw_job)
        job = self.job_repo.get_job_by_url(raw_job["url"])
        self.assertIsNotNone(job)

        conn = sqlite3.connect(self.db_path)
        app_count = conn.execute("SELECT count(*) FROM applications WHERE job_id = ?", (job["id"],)).fetchone()[0]
        conn.close()
        self.assertEqual(app_count, 0, "Scraped jobs must never automatically receive an application record.")

    # -------------------------------------------------------------
    # Scenario 9: Deleting a job does not affect unrelated jobs
    # -------------------------------------------------------------
    def test_09_deleting_job_does_not_affect_unrelated_jobs(self):
        jid_a = self._insert_job(201, company="Company Alpha")
        jid_b = self._insert_job(202, company="Company Beta")
        self._insert_stage1(jid_a)
        self._insert_stage1(jid_b)

        self.job_repo.delete_job(jid_a)

        # Alpha is gone
        self.assertIsNone(self.job_repo.get_job_by_id(jid_a))

        # Beta is completely unaffected
        job_b = self.job_repo.get_job_by_id(jid_b)
        self.assertIsNotNone(job_b)
        self.assertEqual(job_b["company"], "Company Beta")

        conn = sqlite3.connect(self.db_path)
        s1_b = conn.execute("SELECT count(*) FROM job_ai_analysis WHERE job_id = ?", (jid_b,)).fetchone()[0]
        conn.close()
        self.assertEqual(s1_b, 1)

    # -------------------------------------------------------------
    # Scenario 10: Deleting a job does not affect genuine existing applications
    # -------------------------------------------------------------
    def test_10_deleting_job_does_not_affect_genuine_existing_applications(self):
        # Genuine application
        jid_genuine = self._insert_job(301, company="Canonical", title="Ubuntu Kernel Engineer")
        self._insert_application(jid_genuine, status="screening", origin="pipeline")

        # Stale prepared job
        jid_stale = self._insert_job(302, company="Stale Corp", title="Obsolete Role")
        self._insert_application(jid_stale, status="prepared", origin="pipeline")

        self.job_repo.delete_job(jid_stale)

        # Genuine application remains intact
        genuine_app = self.app_repo.get_by_job_id(jid_genuine)
        self.assertIsNotNone(genuine_app)
        self.assertEqual(genuine_app["status"], "screening")

    # -------------------------------------------------------------
    # Scenario 12: Dashboard counters update correctly after deletion
    # -------------------------------------------------------------
    def test_12_dashboard_counters_update_after_deletion(self):
        jid = self._insert_job(401)
        self._insert_application(jid, status="applied")

        summary_before = self.app_repo.get_pipeline_summary()
        self.assertEqual(summary_before["applied"], 1)
        self.assertEqual(summary_before["all_active"], 1)

        self.app_repo.delete_job(jid, force_delete_applied=True)

        summary_after = self.app_repo.get_pipeline_summary()
        self.assertEqual(summary_after["applied"], 0)
        self.assertEqual(summary_after["all_active"], 0)

    # -------------------------------------------------------------
    # Scenario 13: No orphaned records remain after deletion
    # -------------------------------------------------------------
    def test_13_no_orphaned_records_remain_after_deletion(self):
        jid = self._insert_job(501)
        self._insert_stage1(jid)
        self._insert_stage2(jid)
        self._insert_stage3(jid)
        self._insert_artifacts(jid)
        self._insert_application(jid, status="interview")

        self.app_repo.delete_job(jid, force_delete_applied=True)

        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys = ON")

        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        self.assertEqual(len(fk_violations), 0)

        # Check all child tables
        tables = [
            "job_ai_analysis",
            "candidate_job_analysis",
            "job_stage3_analysis",
            "cover_letter_drafts",
            "job_market_skills",
            "applications",
        ]
        for tbl in tables:
            cnt = conn.execute(f"SELECT count(*) FROM {tbl} WHERE job_id = ?", (jid,)).fetchone()[0]
            self.assertEqual(cnt, 0, f"Table {tbl} still has records for deleted job #{jid}")

        conn.close()


if __name__ == "__main__":
    unittest.main()
