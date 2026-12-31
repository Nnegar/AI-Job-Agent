import unittest
from contextlib import closing
import sqlite3
import tempfile
import json
from pathlib import Path
from database.application_repository import ApplicationRepository

PROJECT_ROOT = Path(__file__).resolve().parents[1]

class TestQueueRoutingAndLanguageReview(unittest.TestCase):
    """
    Focused regression test suite covering the 14 requirements for
    Queue A (Source Verification), Queue B (Manual Candidate Check),
    and Queue C (Language Review).
    """

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "test_jobs.db")
        conn = sqlite3.connect(self.db_path)
        schema_path = PROJECT_ROOT / "database" / "schema.sql"
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.close()
        self.repo = ApplicationRepository(self.db_path)

    def tearDown(self):
        self.repo.close()
        self.tmpdir.cleanup()

    def _insert_job(self, job_id, company="ValidCorp", title="Test Engineer", desc="Substantial description with over 200 characters of rich text details about testing, automation, requirements and engineering responsibilities.", source="ats"):
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("""
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url, description)
                VALUES (?, ?, ?, ?, ?, 'Amsterdam, Netherlands', ?, ?)
            """, (job_id, source, f"src_{job_id}", company, title, f"https://example.com/job/{job_id}", desc))

    def _insert_qual(self, job_id, status="needs_verification", checks=None):
        if checks is None:
            checks = []
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("""
                INSERT OR REPLACE INTO job_qualifications (job_id, status, profile_fingerprint, checks_json, evaluated_at)
                VALUES (?, ?, 'fp_test', ?, CURRENT_TIMESTAMP)
            """, (job_id, status, json.dumps(checks)))

    def _insert_s1(self, job_id, rec="send_to_stage_2"):
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("""
                INSERT OR REPLACE INTO job_ai_analysis (job_id, recommendation, relevance_score)
                VALUES (?, ?, 85.0)
            """, (job_id, rec))

    def _insert_s3(self, job_id, decision="manual_review"):
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("""
                INSERT OR REPLACE INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons)
                VALUES (?, ?, 'medium', 75.0, 'manual', 'needs_preparation', '[]')
            """, (job_id, decision))

    # 1. needs_verification does NOT automatically mean Source Verification
    def test_01_needs_verification_not_automatically_source_verification(self):
        self._insert_job(101, company="Adyen", desc="A" * 500)
        self._insert_qual(101, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass", "reason": "Verified"},
            {"condition": "language", "status": "pass", "reason": "English"},
            {"condition": "experience", "status": "uncertain", "reason": "Seniority unconfirmed"}
        ])
        self._insert_s3(101, decision="manual_review")

        jobs = self.repo.get_needs_review_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertNotEqual(jobs[0]["queue_type"], "needs_source_verification")
        self.assertEqual(jobs[0]["queue_type"], "manual_candidate_check")

    # 2. Complete vacancy + candidate uncertainty -> Manual Candidate Check
    def test_02_complete_vacancy_candidate_uncertainty_routes_to_manual_candidate_check(self):
        self._insert_job(102, company="Booking.com", desc="Valid description " * 20)
        self._insert_qual(102, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass", "reason": "Verified"},
            {"condition": "language", "status": "pass", "reason": "English"},
            {"condition": "certification", "status": "uncertain", "reason": "Cisco CCNA missing"}
        ])
        mc = self.repo.get_manual_candidate_check_jobs()
        self.assertEqual(len(mc), 1)
        self.assertEqual(mc[0]["id"], 102)

    # 3. Complete Dutch vacancy + unknown working language -> Language Review
    def test_03_complete_dutch_vacancy_unknown_language_routes_to_language_review(self):
        self._insert_job(103, company="Axians NL", desc="Nederlandse vacature tekst " * 25)
        self._insert_qual(103, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass", "reason": "Verified"},
            {"condition": "language", "status": "uncertain", "reason": "No explicit language clause (Rule E)"},
            {"condition": "experience", "status": "pass", "reason": "Fits"}
        ])
        lr = self.repo.get_language_review_jobs()
        self.assertEqual(len(lr), 1)
        self.assertEqual(lr[0]["id"], 103)
        self.assertEqual(lr[0]["queue_type"], "language_review")

    # 4. Incomplete vacancy -> Source Verification
    def test_04_incomplete_vacancy_routes_to_source_verification(self):
        self._insert_job(104, company="ValidCorp", desc="Short stub") # < 200 chars
        self._insert_qual(104, status="needs_verification", checks=[])
        sv = self.repo.get_source_verification_jobs()
        self.assertEqual(len(sv), 1)
        self.assertEqual(sv[0]["id"], 104)

    # 5. Unknown employer -> Source Verification
    def test_05_unknown_employer_routes_to_source_verification(self):
        self._insert_job(105, company="Unknown Employer", desc="Long description " * 30, source="eures")
        self._insert_qual(105, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "uncertain", "reason": "Employer anonymous on portal"},
            {"condition": "language", "status": "pass", "reason": "English"}
        ])
        sv = self.repo.get_source_verification_jobs()
        self.assertEqual(len(sv), 1)
        self.assertEqual(sv[0]["id"], 105)

    # 6. Explicit Dutch requirement -> rejected, not Language Review
    def test_06_explicit_dutch_requirement_is_rejected_not_language_review(self):
        self._insert_job(106, company="KvK", desc="Nederlandse tekst " * 30)
        self._insert_qual(106, status="rejected", checks=[
            {"condition": "vacancy", "status": "pass"},
            {"condition": "language", "status": "fail", "reason": "Explicit Dutch requirement"}
        ])
        self._insert_s3(106, decision="skip")

        # Must not appear in Language Review
        lr = self.repo.get_language_review_jobs()
        self.assertEqual(len(lr), 0)

    # 7. Explicit English requirement -> not Language Review
    def test_07_explicit_english_requirement_is_not_language_review(self):
        self._insert_job(107, company="Benchmark", desc="Dutch text with explicit English " * 20)
        self._insert_qual(107, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass"},
            {"condition": "language", "status": "pass", "reason": "Goede beheersing Engelse taal"},
            {"condition": "experience", "status": "uncertain", "reason": "Seniority"}
        ])
        lr = self.repo.get_language_review_jobs()
        self.assertEqual(len(lr), 0)
        mc = self.repo.get_manual_candidate_check_jobs()
        self.assertEqual(len(mc), 1)
        self.assertEqual(mc[0]["id"], 107)

    # 8. Manual approval from Manual Candidate Check -> Action Plan
    def test_08_manual_approval_from_candidate_check_enters_action_plan(self):
        self._insert_job(108, company="Sprint and Partners", desc="Long text " * 30)
        self._insert_qual(108, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass"},
            {"condition": "language", "status": "pass"},
            {"condition": "experience", "status": "uncertain"}
        ])
        # Approve
        res = self.repo.approve_to_action_plan(108)
        self.assertTrue(res["success"])
        with closing(sqlite3.connect(self.db_path)) as c, c:
            row = c.execute("SELECT status FROM applications WHERE job_id = ?", (108,)).fetchone()
            self.assertEqual(row[0], "prepared")

        # Now in action plan
        action_jobs = self.repo.get_action_plan_jobs()
        self.assertIn(108, [j["id"] for j in action_jobs])

        # Excluded from review
        mc = self.repo.get_manual_candidate_check_jobs()
        self.assertNotIn(108, [j["id"] for j in mc])

    # 9. Manual rejection from Manual Candidate Check -> rejected and NOT Action Plan
    def test_09_manual_rejection_from_candidate_check_does_not_enter_action_plan(self):
        self._insert_job(109, company="Sprint and Partners", desc="Long text " * 30)
        self._insert_qual(109, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass"},
            {"condition": "language", "status": "pass"},
            {"condition": "experience", "status": "uncertain"}
        ])
        self.repo.reject_from_needs_review(109, reason="User rejected candidate fit")

        action_jobs = self.repo.get_action_plan_jobs()
        self.assertNotIn(109, [j["id"] for j in action_jobs])

        mc = self.repo.get_manual_candidate_check_jobs()
        self.assertNotIn(109, [j["id"] for j in mc])

    # 10. Manual approval from Language Review -> Action Plan
    def test_10_manual_approval_from_language_review_enters_action_plan(self):
        self._insert_job(110, company="Lely", desc="Dutch text " * 30)
        self._insert_qual(110, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass"},
            {"condition": "language", "status": "uncertain"}
        ])
        res = self.repo.approve_to_action_plan(110)
        self.assertTrue(res["success"])
        with closing(sqlite3.connect(self.db_path)) as c, c:
            row = c.execute("SELECT status FROM applications WHERE job_id = ?", (110,)).fetchone()
            self.assertEqual(row[0], "prepared")

        action_jobs = self.repo.get_action_plan_jobs()
        self.assertIn(110, [j["id"] for j in action_jobs])

        lr = self.repo.get_language_review_jobs()
        self.assertNotIn(110, [j["id"] for j in lr])

    # 11. Manual rejection from Language Review -> rejected
    def test_11_manual_rejection_from_language_review_is_rejected(self):
        self._insert_job(111, company="Lely", desc="Dutch text " * 30)
        self._insert_qual(111, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass"},
            {"condition": "language", "status": "uncertain"}
        ])
        self.repo.reject_from_needs_review(111, reason="Dutch is required in practice")

        action_jobs = self.repo.get_action_plan_jobs()
        self.assertNotIn(111, [j["id"] for j in action_jobs])

        lr = self.repo.get_language_review_jobs()
        self.assertNotIn(111, [j["id"] for j in lr])

    # 12. Historical human decisions remain protected
    def test_12_historical_human_decisions_remain_protected(self):
        self._insert_job(112, company="Atos", desc="English vacancy text " * 30)
        self._insert_qual(112, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass"},
            {"condition": "language", "status": "pass"}
        ])
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("INSERT INTO applications (job_id, status, origin, notes) VALUES (112, 'rejected', 'needs_review_rejection', 'Rejected by user')")

        all_review = self.repo.get_needs_review_jobs()
        self.assertNotIn(112, [j["id"] for j in all_review])

    # 13. Pending queue counts are mutually exclusive
    # 14. Every pending review job belongs to exactly one queue
    def test_13_and_14_queues_are_mutually_exclusive_and_exhaustive(self):
        # 1. Source verification job (unknown employer)
        self._insert_job(201, company="Unknown Employer", desc="Text " * 40, source="eures")
        self._insert_qual(201, status="needs_verification", checks=[{"condition": "vacancy", "status": "uncertain"}])

        # 2. Language review job (Dutch posting, unknown language)
        self._insert_job(202, company="Simac", desc="Text " * 40)
        self._insert_qual(202, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass"},
            {"condition": "language", "status": "uncertain"}
        ])

        # 3. Manual candidate check job (English vacancy, seniority uncertain)
        self._insert_job(203, company="WLG", desc="Text " * 40)
        self._insert_qual(203, status="needs_verification", checks=[
            {"condition": "vacancy", "status": "pass"},
            {"condition": "language", "status": "pass"},
            {"condition": "experience", "status": "uncertain"}
        ])

        sv = self.repo.get_source_verification_jobs()
        mc = self.repo.get_manual_candidate_check_jobs()
        lr = self.repo.get_language_review_jobs()
        all_rev = self.repo.get_needs_review_jobs()

        sv_ids = set(j["id"] for j in sv)
        mc_ids = set(j["id"] for j in mc)
        lr_ids = set(j["id"] for j in lr)
        all_ids = set(j["id"] for j in all_rev)

        # Mutually exclusive: intersections are empty
        self.assertEqual(sv_ids & mc_ids, set(), "Source Verification and Candidate Check overlap")
        self.assertEqual(sv_ids & lr_ids, set(), "Source Verification and Language Review overlap")
        self.assertEqual(mc_ids & lr_ids, set(), "Candidate Check and Language Review overlap")

        # Partition is exhaustive: union equals total
        self.assertEqual(sv_ids | mc_ids | lr_ids, all_ids, "Union of queues does not equal all review jobs")
        self.assertEqual(len(all_rev), len(sv) + len(mc) + len(lr), "Count sum mismatch")

        summary = self.repo.get_pipeline_summary()
        self.assertEqual(summary["source_verification"], len(sv))
        self.assertEqual(summary["manual_candidate_check"], len(mc))
        self.assertEqual(summary["language_review"], len(lr))
        self.assertEqual(summary["needs_review"], len(all_rev))

if __name__ == "__main__":
    unittest.main()
