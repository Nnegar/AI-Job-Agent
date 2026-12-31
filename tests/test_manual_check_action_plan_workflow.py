#!/usr/bin/env python3
"""
Unit and Integration Tests for Manual Check -> Action Plan Workflow.

Verifies:
1. test_manual_reject_does_not_increment_action_plan
2. test_manual_reject_removes_job_from_manual_check
3. test_manual_send_to_action_plan_persists_state
4. test_manual_send_to_action_plan_appears_in_action_plan
5. test_action_plan_count_matches_action_plan_query
6. test_action_plan_job_survives_refresh
7. test_action_plan_job_does_not_require_cover_letter
8. test_manual_action_plan_job_can_enter_apply_pipeline
9. test_rejected_manual_job_never_appears_in_action_plan
10. test_action_plan_list_contains_exactly_jobs_in_action_plan_state
"""

import json
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path

from database.application_repository import ApplicationRepository
from database.cover_letter_repository import CoverLetterRepository
from database.job_repository import JobRepository
from database.stage3_repository import Stage3Repository

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestManualCheckActionPlanWorkflow(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "test_jobs.db")
        conn = sqlite3.connect(self.db_path)
        schema_path = PROJECT_ROOT / "database" / "schema.sql"
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _seed_job(
        self,
        job_id: int,
        company: str = "Test Corp",
        title: str = "Systems Engineer",
        location: str = "Amsterdam, Netherlands",
        url: str = None,
        match_score: int = 85,
        primary_track: str = "telecom_ai",
        qualification_status: str = "none",
        stage3_decision: str = None,
        application_status: str = None,
    ):
        if url is None:
            url = f"https://example.com/job_{job_id}"
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(
                """
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url, description, posted_at)
                VALUES (?, 'greenhouse', ?, ?, ?, ?, ?, 'Job description for testing', '2026-10-23')
                """,
                (job_id, f"src_{job_id}", company, title, location, url),
            )
            conn.execute(
                """
                INSERT INTO candidate_job_analysis (job_id, match_score, technical_fit_score, primary_track, strengths, skill_gaps)
                VALUES (?, ?, 80, ?, '["Strong networking background"]', '[{"skill": "Dutch", "tier": "Manageable in Role", "description": "Dutch preferred"}]')
                """,
                (job_id, match_score, primary_track),
            )
            if qualification_status != "none":
                conn.execute(
                    """
                    INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                    VALUES (?, ?, '[{"condition": "language", "status": "uncertain", "reason": "Dutch preferred"}]', 'fp_1', CURRENT_TIMESTAMP)
                    """,
                    (job_id, qualification_status),
                )
            if stage3_decision:
                conn.execute(
                    """
                    INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons)
                    VALUES (?, ?, 'high', ?, 'manual', 'ready', '["Good match"]')
                    """,
                    (job_id, stage3_decision, float(match_score)),
                )
            if application_status:
                conn.execute(
                    """
                    INSERT INTO applications (job_id, status, origin, notes, created_at)
                    VALUES (?, ?, 'pipeline', 'Initial note', CURRENT_TIMESTAMP)
                    """,
                    (job_id, application_status),
                )

    def test_1_manual_reject_does_not_increment_action_plan(self):
        """
        Test 1: Rejecting a job in manual check must NEVER increment Action Plan count.
        """
        # Seed 1 existing Action Plan job and 1 Needs Review job
        self._seed_job(job_id=1, company="Action Corp", stage3_decision="apply", application_status="prepared")
        self._seed_job(job_id=2, company="Review Corp", qualification_status="needs_verification")

        with ApplicationRepository(self.db_path) as app_repo:
            initial_aq = app_repo.get_action_queue()
            initial_count = len(initial_aq)
            self.assertEqual(initial_count, 1)
            initial_summary = app_repo.get_pipeline_summary()
            self.assertEqual(initial_summary["action_queue_total"], 1)

            # Reject job #2 from review
            res = app_repo.reject_from_needs_review(job_id=2, reason="Not interested in role")
            self.assertTrue(res["success"])

            # Verify action plan count remains exactly 1 (NOT incremented!)
            after_aq = app_repo.get_action_queue()
            self.assertEqual(len(after_aq), initial_count)
            after_summary = app_repo.get_pipeline_summary()
            self.assertEqual(after_summary["action_queue_total"], initial_count)
            self.assertEqual(after_summary["rejected"], 1)

    def test_2_manual_reject_removes_job_from_manual_check(self):
        """
        Test 2: Rejecting a job from manual check removes it from the manual check queue.
        """
        self._seed_job(job_id=10, company="Review Corp", qualification_status="needs_verification")

        with ApplicationRepository(self.db_path) as app_repo:
            review_jobs = app_repo.get_needs_review_jobs()
            self.assertEqual(len(review_jobs), 1)
            self.assertEqual(review_jobs[0]["id"], 10)

            app_repo.reject_from_needs_review(job_id=10, reason="Skills gap too wide")

            remaining_review = app_repo.get_needs_review_jobs()
            self.assertEqual(len(remaining_review), 0)

            # Check database tables directly
            app = app_repo.get_by_job_id(10)
            self.assertIsNotNone(app)
            self.assertEqual(app["status"], "rejected")

            cursor = app_repo.connection.cursor()
            cursor.execute("SELECT status FROM job_qualifications WHERE job_id = ?", (10,))
            self.assertEqual(cursor.fetchone()[0], "rejected")
            cursor.execute("SELECT decision FROM job_stage3_analysis WHERE job_id = ?", (10,))
            self.assertEqual(cursor.fetchone()[0], "skip")

    def test_3_manual_send_to_action_plan_persists_state(self):
        """
        Test 3: Approving a manual check job persists full Action Plan state atomically in SQLite.
        """
        self._seed_job(job_id=20, company="Target BV", qualification_status="needs_verification", match_score=88)

        with ApplicationRepository(self.db_path) as app_repo:
            res = app_repo.approve_to_action_plan(job_id=20)
            self.assertTrue(res["success"])

            cursor = app_repo.connection.cursor()
            # 1. job_stage3_analysis
            cursor.execute("SELECT decision, priority, final_score FROM job_stage3_analysis WHERE job_id = ?", (20,))
            s3_row = cursor.fetchone()
            self.assertIsNotNone(s3_row)
            self.assertEqual(s3_row[0], "apply")
            self.assertEqual(s3_row[1], "high")
            self.assertEqual(s3_row[2], 88.0)

            # 2. job_qualifications
            cursor.execute("SELECT status FROM job_qualifications WHERE job_id = ?", (20,))
            jq_row = cursor.fetchone()
            self.assertEqual(jq_row[0], "qualified")

            # 3. applications
            cursor.execute("SELECT status, origin FROM applications WHERE job_id = ?", (20,))
            app_row = cursor.fetchone()
            self.assertEqual(app_row[0], "prepared")

    def test_4_manual_send_to_action_plan_appears_in_action_plan(self):
        """
        Test 4: Approving a manual check job makes it appear immediately in the Action Plan query.
        """
        self._seed_job(job_id=30, company="Fintech NL", title="Senior Security Specialist", location="Utrecht", qualification_status="needs_verification")

        with ApplicationRepository(self.db_path) as app_repo:
            # Not in action plan initially
            self.assertEqual(len(app_repo.get_action_queue()), 0)

            app_repo.approve_to_action_plan(job_id=30)

            action_jobs = app_repo.get_action_queue()
            self.assertEqual(len(action_jobs), 1)
            job = action_jobs[0]
            self.assertEqual(job["id"], 30)
            self.assertEqual(job["company"], "Fintech NL")
            self.assertEqual(job["title"], "Senior Security Specialist")
            self.assertEqual(job["location"], "Utrecht")
            self.assertEqual(job["decision"], "apply")
            self.assertEqual(job["priority"], "high")

    def test_5_action_plan_count_matches_action_plan_query(self):
        """
        Test 5: The Action Plan count MUST equal the exact length of the Action Plan query.
        """
        self._seed_job(job_id=41, stage3_decision="apply", application_status="prepared")
        self._seed_job(job_id=42, stage3_decision="apply", application_status="prepared")
        self._seed_job(job_id=43, qualification_status="needs_verification")
        self._seed_job(job_id=44, stage3_decision="skip", application_status="rejected")

        with ApplicationRepository(self.db_path) as app_repo:
            jobs = app_repo.get_action_queue()
            aq_summary = app_repo.get_action_queue_summary()
            pipe_summary = app_repo.get_pipeline_summary()

            self.assertEqual(len(jobs), 2)
            self.assertEqual(aq_summary["total"], len(jobs))
            self.assertEqual(pipe_summary["action_queue_total"], len(jobs))

            # Approve job 43 from manual check
            app_repo.approve_to_action_plan(43)

            jobs_after = app_repo.get_action_queue()
            aq_summary_after = app_repo.get_action_queue_summary()
            pipe_summary_after = app_repo.get_pipeline_summary()

            self.assertEqual(len(jobs_after), 3)
            self.assertEqual(aq_summary_after["total"], 3)
            self.assertEqual(pipe_summary_after["action_queue_total"], 3)
            self.assertEqual(aq_summary_after["total"], len(jobs_after))

    def test_6_action_plan_job_survives_refresh(self):
        """
        Test 6: Approved Action Plan jobs survive database reconnection and server reload.
        """
        self._seed_job(job_id=50, company="Persistent BV", qualification_status="needs_verification")

        with ApplicationRepository(self.db_path) as repo1:
            repo1.approve_to_action_plan(50)
            self.assertEqual(len(repo1.get_action_queue()), 1)

        # Fresh connection / reload
        with ApplicationRepository(self.db_path) as repo2:
            fresh_jobs = repo2.get_action_queue()
            self.assertEqual(len(fresh_jobs), 1)
            self.assertEqual(fresh_jobs[0]["id"], 50)
            self.assertEqual(fresh_jobs[0]["company"], "Persistent BV")
            self.assertEqual(repo2.get_action_queue_summary()["total"], 1)

    def test_7_action_plan_job_does_not_require_cover_letter(self):
        """
        Test 7: Cover letter generation is completely independent and optional.
        Action Plan + No Cover Letter is a fully valid state.
        """
        self._seed_job(job_id=60, company="No Letter BV", qualification_status="needs_verification")

        with ApplicationRepository(self.db_path) as app_repo:
            app_repo.approve_to_action_plan(60, generate_cover_letter=False)

            # Confirm no record in cover_letter_drafts
            cursor = app_repo.connection.cursor()
            cursor.execute("SELECT COUNT(*) FROM cover_letter_drafts WHERE job_id = ?", (60,))
            self.assertEqual(cursor.fetchone()[0], 0)

            # Confirm job is still fully valid in Action Plan
            action_jobs = app_repo.get_action_queue()
            self.assertEqual(len(action_jobs), 1)
            self.assertEqual(action_jobs[0]["id"], 60)
            self.assertIsNone(action_jobs[0]["letter_text"])

    def test_8_manual_action_plan_job_can_enter_apply_pipeline(self):
        """
        Test 8: An approved Action Plan job transitions cleanly into the Application Pipeline ('applied'),
        leaving Action Plan and maintaining the exact same job ID.
        """
        self._seed_job(job_id=70, company="Cloud Tech", qualification_status="needs_verification")

        with ApplicationRepository(self.db_path) as app_repo:
            app_repo.approve_to_action_plan(70)
            self.assertEqual(len(app_repo.get_action_queue()), 1)

            # User marks job as Applied
            app_repo.upsert_application(
                job_id=70,
                status="applied",
                applied_date="2026-10-23",
                notes="Submitted via company ATS portal",
            )

            # Job must vanish from Action Plan
            action_jobs = app_repo.get_action_queue()
            self.assertEqual(len(action_jobs), 0)

            # Job must appear in Application Pipeline tracker
            pipe_jobs = app_repo.get_pipeline_jobs()
            self.assertEqual(len(pipe_jobs), 1)
            self.assertEqual(pipe_jobs[0]["id"], 70)
            self.assertEqual(pipe_jobs[0]["company"], "Cloud Tech")
            self.assertEqual(pipe_jobs[0]["app_status"], "applied")

            app_record = app_repo.get_by_job_id(70)
            self.assertIsNotNone(app_record)
            self.assertEqual(app_record["status"], "applied")

    def test_9_rejected_manual_job_never_appears_in_action_plan(self):
        """
        Test 9: A rejected manual check job never appears in the Action Plan queue.
        """
        self._seed_job(job_id=80, company="Reject Corp", qualification_status="needs_verification")

        with ApplicationRepository(self.db_path) as app_repo:
            app_repo.reject_from_needs_review(80, reason="Outside target domain")

            action_jobs = app_repo.get_action_queue()
            matching = [j for j in action_jobs if j["id"] == 80]
            self.assertEqual(len(matching), 0)

            summary = app_repo.get_action_queue_summary()
            self.assertEqual(summary["total"], 0)

    def test_10_action_plan_list_contains_exactly_jobs_in_action_plan_state(self):
        """
        Test 10: Action Plan query contains ONLY jobs in the Action Plan state
        (Stage 3 apply and application status NULL or prepared).
        """
        # 2 Action Plan jobs
        self._seed_job(job_id=101, company="AP 1", stage3_decision="apply", application_status="prepared")
        self._seed_job(job_id=102, company="AP 2", stage3_decision="apply", application_status="prepared")

        # 2 Manual Check jobs
        self._seed_job(job_id=103, company="Review 1", qualification_status="needs_verification")
        self._seed_job(job_id=104, company="Review 2", qualification_status="needs_review")

        # 2 Rejected jobs
        self._seed_job(job_id=105, company="Rej 1", stage3_decision="skip", application_status="rejected")
        self._seed_job(job_id=106, company="Rej 2", stage3_decision="skip", application_status="rejected")

        # 2 Applied jobs
        self._seed_job(job_id=107, company="Applied 1", stage3_decision="apply", application_status="applied")
        self._seed_job(job_id=108, company="Applied 2", stage3_decision="apply", application_status="applied")

        # 2 Discovered jobs (unscreened)
        self._seed_job(job_id=109, company="Disc 1", application_status="discovered")
        self._seed_job(job_id=110, company="Disc 2", application_status="discovered")

        with ApplicationRepository(self.db_path) as app_repo:
            action_jobs = app_repo.get_action_queue()
            self.assertEqual(len(action_jobs), 2)
            action_ids = {j["id"] for j in action_jobs}
            self.assertEqual(action_ids, {101, 102})

            # Check counts
            aq_summary = app_repo.get_action_queue_summary()
            self.assertEqual(aq_summary["total"], 2)


if __name__ == "__main__":
    unittest.main()
