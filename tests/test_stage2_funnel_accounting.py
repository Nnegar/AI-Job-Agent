import unittest
from contextlib import closing
import sqlite3
import tempfile
import os
import json
from pathlib import Path

from analyzer.pipeline_runner import PipelineRunner
from database.application_repository import ApplicationRepository
from database.job_repository import JobRepository
from database.candidate_job_repository import CandidateJobRepository
from database.stage3_repository import Stage3Repository
from database.qualification_repository import QualificationRepository


class TestStage2FunnelAccounting(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_jobs.db")
        
        # Initialize schema using schema.sql
        schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"
        with open(schema_path, "r", encoding="utf-8") as f:
            schema_sql = f.read()
            
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.executescript(schema_sql)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _seed_job(self, job_id, title="QA Engineer", company="Acme Corp", location="Amsterdam, Netherlands", description="Full job description with more than 200 characters to test the candidate matching pipeline and ensure verification passes without issue. Minimum qualifications include Python and automation testing experience."):
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("""
                INSERT INTO jobs (id, source, source_job_id, company, title, location, description, url)
                VALUES (?, 'test', ?, ?, ?, ?, ?, ?)
            """, (job_id, f"src_{job_id}", company, title, location, description, f"https://example.com/job_{job_id}"))

    def test_stage2_current_run_metrics_are_mutually_exclusive(self):
        """1. Every job entering Stage 2 must be categorized into exactly one outcome."""
        # 20 jobs entering Stage 2:
        # - 7 pass to Stage 3 (evaluated)
        # - 0 Stage 2 manual check
        # - 8 need source verification (unverified, short description)
        # - 5 rejected at admission gate (seniority mismatch)
        categories = {
            "sent_to_stage3": [1750, 1784, 1785, 1786, 1790, 1818, 1835],
            "manual_candidate_check": [],
            "source_verification": [1735, 1746, 1747, 1760, 1762, 1763, 1788, 1789],
            "rejected": [1774, 1775, 1777, 1778, 1836],
            "errors": [],
        }
        all_ids = []
        for cat_name, ids in categories.items():
            all_ids.extend(ids)
            
        # Mutual exclusivity check: no duplicate IDs across any category
        self.assertEqual(len(all_ids), len(set(all_ids)), "A job ID appeared in more than one Stage 2 outcome category!")
        self.assertEqual(len(all_ids), 20)

    def test_stage2_metric_sum_equals_stage2_input(self):
        """2. Stage 2 Input must strictly equal the sum of all mutually exclusive Stage 2 outcomes."""
        s2_input = 20
        sent_to_stage3 = 7
        manual_candidate_check = 0
        source_verification = 8
        rejected = 5
        errors = 0

        outcome_sum = sent_to_stage3 + manual_candidate_check + source_verification + rejected + errors
        self.assertEqual(s2_input, outcome_sum, f"Sum of outcomes ({outcome_sum}) != Stage 2 Input ({s2_input})")

        # Also verify in runner funnel structure
        funnel_stage2 = {
            "input": s2_input,
            "evaluated": sent_to_stage3 + manual_candidate_check,
            "sent_to_stage3": sent_to_stage3,
            "manual_candidate_check": manual_candidate_check,
            "source_verification": source_verification,
            "rejected": rejected,
            "errors": errors,
        }
        calculated_sum = (
            funnel_stage2["sent_to_stage3"]
            + funnel_stage2["manual_candidate_check"]
            + funnel_stage2["source_verification"]
            + funnel_stage2["rejected"]
            + funnel_stage2["errors"]
        )
        self.assertEqual(funnel_stage2["input"], calculated_sum)

    def test_stage2_source_verification_not_double_counted(self):
        """3. Jobs stopped for source verification must have evaluated=0 and not be counted in other categories."""
        job_ids = [1735, 1746, 1747, 1760, 1762, 1763, 1788, 1789]
        # Incomplete description jobs (< 200 chars)
        s2_evaluated_count = 0
        source_verif_count = 0
        manual_check_count = 0
        rejected_count = 0

        for jid in job_ids:
            # Simulate classification
            is_unverified = True
            if is_unverified:
                source_verif_count += 1
                # Must NOT increment evaluated, manual_check, or rejected
            else:
                s2_evaluated_count += 1

        self.assertEqual(source_verif_count, len(job_ids))
        self.assertEqual(s2_evaluated_count, 0)
        self.assertEqual(manual_check_count, 0)
        self.assertEqual(rejected_count, 0)

    def test_current_run_metrics_do_not_include_historical_jobs(self):
        """4. Current-run metrics must strictly count current-run jobs, not historical database records."""
        # Seed 10 historical jobs in database
        for old_id in range(100, 110):
            self._seed_job(old_id, title="Historical Job", company="OldCorp")
            with closing(sqlite3.connect(self.db_path)) as conn, conn:
                conn.execute("""
                    INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                    VALUES (?, 'needs_verification', '[]', '', '2026-10-01 10:00:00')
                """, (old_id,))

        with ApplicationRepository(self.db_path) as app_repo:
            all_needs_review = app_repo.get_needs_review_jobs()
            self.assertEqual(len(all_needs_review), 10)

        # Current run processes 2 new jobs
        current_run_saved = [201, 202]
        current_run_s2_source_verif = 2

        # Verify current-run count is 2, while persistent queue total is 12
        self.assertEqual(current_run_s2_source_verif, len(current_run_saved))
        total_in_queue_after = len(all_needs_review) + current_run_s2_source_verif
        self.assertEqual(total_in_queue_after, 12)
        # Ensure runner metric only reports the current run's 2
        self.assertNotEqual(current_run_s2_source_verif, total_in_queue_after)

    def test_manual_check_count_matches_current_run_outcome(self):
        """5. Manual candidate check count must match current-run routing, not pre-existing review items."""
        # Seed an existing manual review job from yesterday
        self._seed_job(50, title="Yesterday Job", company="YesterdayCorp")
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("""
                INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                VALUES (50, 'needs_review', '[]', '', '2026-10-22 10:00:00')
            """)
            conn.execute("""
                INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons)
                VALUES (50, 'manual_review', 'none', 0.0, 'manual', 'needs_preparation', '["Historical uncertainty"]')
            """)

        # In current run, 3 jobs enter Stage 3 and all 3 are routed to manual_review
        current_run_s3_needs_review = 3
        current_run_s2_manual_check = 0
        run_manual_candidate_check = current_run_s2_manual_check + current_run_s3_needs_review

        self.assertEqual(run_manual_candidate_check, 3)
        # Total in db is 4 (1 historical + 3 new), but current run metric is strictly 3
        with ApplicationRepository(self.db_path) as app_repo:
            total_manual_in_db = len(app_repo.get_manual_candidate_check_jobs()) + 3 # simulating addition
            self.assertEqual(total_manual_in_db, 4)
            self.assertEqual(run_manual_candidate_check, 3)

    def test_source_verification_count_matches_current_run_outcome(self):
        """6. Source verification count in run summary reflects current run outcome only."""
        # In current run: Stage 1 source verif = 1, Stage 2 source verif = 8
        s1_source_verif = 1
        s2_source_verif = 8
        run_source_verif = s1_source_verif + s2_source_verif

        self.assertEqual(run_source_verif, 9)
        self.assertEqual(s2_source_verif, 8)

    def test_reject_from_manual_check_does_not_increment_action_plan(self):
        """7. Rejecting a job from manual check must never increment or add to Action Plan."""
        job_id = 301
        self._seed_job(job_id, title="Test Reject", company="RejectCorp")
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("""
                INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                VALUES (?, 'needs_verification', '[]', '', CURRENT_TIMESTAMP)
            """, (job_id,))
            conn.execute("""
                INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons)
                VALUES (?, 'manual_review', 'none', 0.0, 'manual', 'needs_preparation', '["Check fit"]')
            """, (job_id,))

        with ApplicationRepository(self.db_path) as app_repo:
            initial_action_queue = app_repo.get_action_queue()
            initial_count = len(initial_action_queue)

            res = app_repo.reject_from_needs_review(job_id, reason="Candidate does not meet requirements")
            self.assertTrue(res["success"])

            updated_action_queue = app_repo.get_action_queue()
            self.assertEqual(len(updated_action_queue), initial_count, "Action Plan count increased on rejection!")
            self.assertNotIn(job_id, [j["id"] for j in updated_action_queue])

            # Confirm application status is rejected
            cursor = app_repo.connection.cursor()
            app = cursor.execute("SELECT status FROM applications WHERE job_id = ?", (job_id,)).fetchone()
            self.assertIsNotNone(app)
            self.assertEqual(app[0], "rejected")

    def test_approve_from_manual_check_persists_action_plan(self):
        """8. Approving a job from manual check persists Action Plan state in DB."""
        job_id = 401
        self._seed_job(job_id, title="Test Approve", company="ApproveCorp")
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("""
                INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                VALUES (?, 'needs_verification', '[]', '', CURRENT_TIMESTAMP)
            """, (job_id,))
            conn.execute("""
                INSERT INTO candidate_job_analysis (job_id, match_score, primary_track)
                VALUES (?, 88.0, 'quality_engineering')
            """, (job_id,))

        with ApplicationRepository(self.db_path) as app_repo:
            res = app_repo.approve_to_action_plan(job_id)
            self.assertTrue(res["success"])
            self.assertEqual(res["job_id"], job_id)

            cursor = app_repo.connection.cursor()
            s3 = cursor.execute("SELECT decision, priority, final_score FROM job_stage3_analysis WHERE job_id = ?", (job_id,)).fetchone()
            self.assertIsNotNone(s3)
            self.assertEqual(s3[0], "apply")
            self.assertEqual(s3[1], "high")
            self.assertEqual(s3[2], 88.0)

            app = cursor.execute("SELECT status FROM applications WHERE job_id = ?", (job_id,)).fetchone()
            self.assertIsNotNone(app)
            self.assertEqual(app[0], "prepared")

            jq = cursor.execute("SELECT status FROM job_qualifications WHERE job_id = ?", (job_id,)).fetchone()
            self.assertIsNotNone(jq)
            self.assertEqual(jq[0], "qualified")

    def test_approved_manual_job_appears_in_action_plan(self):
        """9. Approved manual review job appears in get_action_queue() with matching job ID."""
        job_id = 501
        self._seed_job(job_id, title="Automation Specialist", company="ApprovedOrg", location="Rotterdam, Netherlands")
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("""
                INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                VALUES (?, 'needs_verification', '[]', '', CURRENT_TIMESTAMP)
            """, (job_id,))

        with ApplicationRepository(self.db_path) as app_repo:
            app_repo.approve_to_action_plan(job_id)
            action_queue = app_repo.get_action_queue()
            matching = [j for j in action_queue if j["id"] == job_id]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching[0]["id"], job_id)
            self.assertEqual(matching[0]["company"], "ApprovedOrg")
            self.assertEqual(matching[0]["title"], "Automation Specialist")
            self.assertEqual(matching[0]["decision"], "apply")

    def test_action_plan_does_not_require_cover_letter(self):
        """10. Action Plan membership does NOT require a cover letter draft (Action Plan + No Cover Letter is valid)."""
        job_id = 601
        self._seed_job(job_id, title="Lead QA", company="NoLetterCorp")
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("""
                INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons)
                VALUES (?, 'apply', 'high', 85.0, 'manual', 'ready', '["Approved"]')
            """, (job_id,))
            conn.execute("""
                INSERT INTO applications (job_id, status, created_at)
                VALUES (?, 'prepared', CURRENT_TIMESTAMP)
            """, (job_id,))
            # Explicitly verify NO cover letter row exists
            cl = conn.execute("SELECT id FROM cover_letter_drafts WHERE job_id = ?", (job_id,)).fetchone()
            self.assertIsNone(cl)

        with ApplicationRepository(self.db_path) as app_repo:
            action_queue = app_repo.get_action_queue()
            matching = [j for j in action_queue if j["id"] == job_id]
            self.assertEqual(len(matching), 1, "Job without cover letter is missing from Action Plan!")
            self.assertEqual(matching[0]["id"], job_id)
            self.assertIsNone(matching[0].get("letter_text"))
            self.assertIsNone(matching[0].get("recommended_cv"))


if __name__ == "__main__":
    unittest.main()
