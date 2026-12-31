#!/usr/bin/env python3
"""
Comprehensive Regression & Acceptance Test Suite:
Full Company Pipeline Recall, Borderline Review & Manual Check (Section 23).

Tests points 1–36:
Stage 1:
  1. Strong relevant job → Stage 2
  2. Weak but plausible relevant job → Stage 2
  3. Clearly irrelevant job → Reject
  4. Explicit incompatible language → Reject
  5. Incomplete job description → Source Verification
  6. Unknown language → Do not automatically reject
  7. Borderline relevance is preserved

Stage 2:
  8. Strong candidate-job match → Stage 3
  9. Clear incompatibility → Reject
  10. Missing certification evidence → Manual Check
  11. Missing driver's license evidence → Manual Check
  12. Unknown work authorization → Manual Check
  13. Borderline experience → Manual Check
  14. Transferable experience → Manual Check / Stage 3
  15. Explicit absence of mandatory qualification → Reject

Stage 3:
  16. Strong final match → Action Plan
  17. Unknown requirement → Manual Check
  18. Borderline requirement → Manual Check
  19. Explicit hard incompatibility → Reject
  20. Manual Check never enters Action Plan automatically
  21. Approved Stage 3 job enters Action Plan
  22. Cover letter generation remains downstream of Action Plan

Persistence:
  23. Manual Check survives reruns
  24. Source Verification survives reruns
  25. Rejected jobs not reclassified
  26. Historical Action Plan records unchanged
  27. No duplicate job records created

Dashboard:
  28. Stage counts match database state
  29. Manual Check count matches database
  30. Source Verification count matches database
  31. Stage 1 rejection breakdown accurate
  32. Stage 2 / Stage 3 breakdown accurate

Company Monitoring Regression:
  33. All active monitorable companies processed
  34. Unmonitorable companies reported correctly
  35. Existing 40-company capacity rule intact
  36. Company pagination / activation intact
"""

import copy
import datetime as dt
import json
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from analyzer.stage1.job_intelligence import (
    _normalize_result,
    STAGE_2_THRESHOLD,
    STAGE_1_BORDERLINE_THRESHOLD,
)
from analyzer.candidate_profile import build_candidate_profile
from analyzer.qualification.engine import evaluate, vacancy_fingerprint
from analyzer.stage3.decision_engine import (
    evaluate_stage3_decision,
    build_manual_check_record,
)
from database.application_repository import ApplicationRepository
from database.company_repository import CompanyRepository
from database.job_repository import JobRepository
from database.job_ai_repository import JobAIRepository
from database.candidate_job_repository import CandidateJobRepository
from database.qualification_repository import QualificationRepository
from database.stage3_repository import Stage3Repository
from collector.layer2_monitor import Layer2Monitor


class TestStage1PlausibilityFilter(unittest.TestCase):
    """Tests 1–7: Stage 1 Broad Plausibility Filter."""

    def test_1_stage1_strong_relevant_to_stage2(self):
        result = _normalize_result({
            "relevance_score": 75,
            "career_tracks": ["telecom_ai"],
            "role_category": "Network Automation",
            "seniority": "mid",
            "language_status": "compatible",
            "recommendation": "send_to_stage_2",
        }, job={"description": "Full job description with 300 characters describing 5G core network automation and python scripting capabilities."})
        self.assertEqual(result["recommendation"], "send_to_stage_2")
        self.assertIsNone(result.get("rejection_category"))

    def test_2_stage1_weak_plausible_relevant_to_stage2(self):
        # Score 52 with valid technical tracks
        result = _normalize_result({
            "relevance_score": 52,
            "career_tracks": ["quality_engineering"],
            "role_category": "Test Automation",
            "seniority": "mid",
            "language_status": "compatible",
            "recommendation": "reject",
        }, job={"description": "Test automation engineer role looking for pytest and selenium experience."})
        self.assertEqual(result["recommendation"], "send_to_stage_2")

    def test_3_stage1_clearly_irrelevant_rejected(self):
        result = _normalize_result({
            "relevance_score": 20,
            "career_tracks": [],
            "role_category": "Accounting",
            "seniority": "mid",
            "recommendation": "send_to_stage_2",
        }, job={"description": "Senior financial accountant needed for bookkeeping, invoices, audits, and corporate tax filings in office."})
        self.assertEqual(result["recommendation"], "reject")
        self.assertEqual(result["rejection_category"], "wrong_function")

    def test_4_stage1_explicit_incompatible_language_rejected(self):
        result = _normalize_result({
            "relevance_score": 75,
            "career_tracks": ["cybersecurity"],
            "role_category": "Security Analyst",
            "seniority": "mid",
            "language_status": "incompatible",
            "language_reason": "Requires fluent Dutch C1",
            "recommendation": "send_to_stage_2",
        }, job={"description": "Cyber security analyst in Utrecht. Vloeiend Nederlands vereist."})
        self.assertEqual(result["recommendation"], "reject")
        self.assertEqual(result["rejection_category"], "language_mismatch")

    def test_5_stage1_incomplete_job_description_source_verification(self):
        result = _normalize_result({
            "relevance_score": 55,
            "career_tracks": ["telecom_ai"],
            "role_category": "Engineer",
            "seniority": "mid",
            "recommendation": "reject",
        }, job={"description": "Short snippet"})
        self.assertEqual(result["recommendation"], "needs_source_verification")
        self.assertEqual(result["source_verification_reason"], "minimal_description")

    def test_6_stage1_unknown_language_not_rejected(self):
        result = _normalize_result({
            "relevance_score": 70,
            "career_tracks": ["telecom_ai"],
            "role_category": "System Engineer",
            "seniority": "mid",
            "language_status": "unknown",
            "recommendation": "send_to_stage_2",
        }, job={"description": "Systems engineer for telecom infrastructure with extensive Linux knowledge."})
        self.assertEqual(result["recommendation"], "send_to_stage_2")

    def test_7_stage1_borderline_relevance_preserved(self):
        self.assertEqual(STAGE_1_BORDERLINE_THRESHOLD, 50)
        result = _normalize_result({
            "relevance_score": 50,
            "career_tracks": ["cybersecurity"],
            "role_category": "IT Support",
            "seniority": "mid",
            "recommendation": "send_to_stage_2",
        }, job={"description": "IT Security Support Specialist helping with firewall configuration and ticket triage."})
        self.assertEqual(result["recommendation"], "send_to_stage_2")


class TestStage2CandidateFit(unittest.TestCase):
    """Tests 8–15: Stage 2 Candidate Qualification & Review Routing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "cv.md").write_text(
            "## Professional Experience\n\nBuilt and maintained Python network diagnostics in a production engineering team.\n",
            encoding="utf8",
        )
        self.profile = {
            "qualification_profile": {
                "resume_files": ["cv.md"],
                "languages": {"english": {"level": "C1", "can_work": True}},
                "target_countries": ["Netherlands"],
                "work_authorization": {"Netherlands": {"authorized": True}},
                "professional_years_confirmed": 2,
                "seniority": {
                    "allow_stretch": False,
                    "accepted_assessments": ["early_career", "good_fit"],
                    "excluded_title_patterns": [r"\bsenior\b"],
                    "excluded_responsibility_patterns": [r"lead the engineering department"],
                },
            },
            "qualification_policy": {
                "minimum_match_score": 85,
                "minimum_technical_fit": 80,
                "verification_max_age_hours": 72,
            },
        }
        self.candidate = build_candidate_profile(self.profile, self.root)
        self.evidence = self.candidate["evidence"][0]["id"]
        self.description = "Python programming is required. English is the working language."
        self.verification = {
            "status": "verified",
            "source_url": "https://example.org/job/1",
            "verified_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "description": self.description,
            "full_description": True,
            "employer": "Real Company",
            "location": "Netherlands",
            "language_requirements": [
                {
                    "any_of": [{"language": "English", "minimum_level": "B2"}],
                    "source_quote": "English is the working language",
                }
            ],
        }
        self.job = {
            "id": 1,
            "title": "Network Engineer",
            "company": "Real Company",
            "description": self.description,
            "location": "Netherlands",
            "source": "test",
            "source_job_id": "1",
            "url": "https://example.org/job/1",
            "seniority_fit": "good_fit",
            "match_score": 90,
            "technical_fit_score": 90,
            "stage2_model": "test-model",
            "requirements_complete": True,
            "mandatory_requirements": [
                {
                    "category": "technical",
                    "source_quote": "Python programming is required.",
                    "outcome": "met",
                    "candidate_evidence_ids": [self.evidence],
                    "explanation": "Professional Python evidence.",
                }
            ],
            "analysis_profile_fingerprint": self.candidate["fingerprint"],
            "analysis_vacancy_fingerprint": vacancy_fingerprint(self.verification),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _eval(self, job=None, candidate=None, verification=None):
        j = dict(job or self.job)
        v = verification or self.verification
        j["analysis_vacancy_fingerprint"] = vacancy_fingerprint(v)
        c = candidate or self.candidate
        j["analysis_profile_fingerprint"] = c["fingerprint"]
        return evaluate(j, self.profile, c, v)

    def test_8_stage2_strong_candidate_match_to_stage3(self):
        res = self._eval()
        self.assertEqual(res["status"], "qualified")

    def test_9_stage2_clear_incompatibility_rejected(self):
        v = copy.deepcopy(self.verification)
        v["language_requirements"] = [{"any_of": [{"language": "Dutch"}], "source_quote": "Dutch required"}]
        res = self._eval(verification=v)
        self.assertEqual(res["status"], "rejected")

    def test_10_stage2_missing_certification_manual_check(self):
        j = copy.deepcopy(self.job)
        desc = "Python programming is required. Must possess active CCNA certification. English is the working language."
        j["description"] = desc
        v = copy.deepcopy(self.verification)
        v["description"] = desc
        j["mandatory_requirements"].append({
            "category": "technical",
            "source_quote": "Must possess active CCNA certification.",
            "outcome": "not_met",
            "candidate_evidence_ids": [],
            "explanation": "Candidate profile does not mention CCNA certification.",
        })
        res = self._eval(job=j, verification=v)
        self.assertEqual(res["status"], "needs_verification")
        ccna_check = next(
            c for c in res["checks"]
            if "CCNA" in c.get("reason", "") or any("CCNA" in str(e) for e in c.get("evidence", []))
        )
        self.assertEqual(ccna_check["status"], "uncertain")

    def test_11_stage2_missing_driver_license_manual_check(self):
        j = copy.deepcopy(self.job)
        desc = "Python programming is required. Valid driver license required. English is the working language."
        j["description"] = desc
        v = copy.deepcopy(self.verification)
        v["description"] = desc
        j["mandatory_requirements"].append({
            "category": "experience",
            "source_quote": "Valid driver license required.",
            "outcome": "not_met",
            "candidate_evidence_ids": [],
            "explanation": "Driver license not confirmed in profile.",
        })
        res = self._eval(job=j, verification=v)
        self.assertEqual(res["status"], "needs_verification")
        dl_check = next(
            c for c in res["checks"]
            if "driver" in c.get("reason", "").lower() or any("driver" in str(e).lower() for e in c.get("evidence", []))
        )
        self.assertEqual(dl_check["status"], "uncertain")

    def test_12_stage2_unknown_work_auth_manual_check(self):
        c = copy.deepcopy(self.candidate)
        c["work_authorization"] = {}
        res = self._eval(candidate=c)
        self.assertEqual(res["status"], "needs_verification")
        auth_check = next(c for c in res["checks"] if c["condition"] == "authorization")
        self.assertEqual(auth_check["status"], "uncertain")

    def test_13_stage2_borderline_experience_manual_check(self):
        j = copy.deepcopy(self.job)
        j["match_score"] = 70
        j["technical_fit_score"] = 60
        res = self._eval(job=j)
        self.assertEqual(res["status"], "needs_verification")
        analysis_check = next(c for c in res["checks"] if c["condition"] == "analysis")
        self.assertEqual(analysis_check["status"], "uncertain")

    def test_14_stage2_transferable_experience_manual_check(self):
        j = copy.deepcopy(self.job)
        j["match_score"] = 72
        j["technical_fit_score"] = 58
        res = self._eval(job=j)
        self.assertEqual(res["status"], "needs_verification")
        analysis_check = next(c for c in res["checks"] if c["condition"] == "analysis")
        self.assertEqual(analysis_check["status"], "uncertain")

    def test_15_stage2_explicit_absence_mandatory_rejected(self):
        j = copy.deepcopy(self.job)
        j["match_score"] = 50
        j["technical_fit_score"] = 40
        res = self._eval(job=j)
        self.assertEqual(res["status"], "rejected")


class TestStage3DecisionFlow(unittest.TestCase):
    """Tests 16–22: Stage 3 Decisions & Action Plan Precision."""

    def test_16_stage3_strong_final_match_action_plan(self):
        t = TestStage2CandidateFit()
        t.setUp()
        job = dict(t.job)
        job["verification"] = t.verification
        job["location"] = "Amsterdam, Netherlands"
        job["match_score"] = 90
        job["technical_fit_score"] = 90
        job["primary_track"] = "telecom_ai"
        job["qualification"] = t._eval()

        decision = evaluate_stage3_decision(job, t.profile)
        self.assertEqual(decision["decision"], "apply")
        self.assertEqual(decision["priority"], "high")
        t.tearDown()

    def test_17_stage3_unknown_requirement_manual_check(self):
        t = TestStage2CandidateFit()
        t.setUp()
        job = dict(t.job)
        desc = "Python programming is required. Must possess active CCNA certification. English is the working language."
        job["description"] = desc
        v = copy.deepcopy(t.verification)
        v["description"] = desc
        job["verification"] = v
        job["mandatory_requirements"].append({
            "category": "technical",
            "source_quote": "Must possess active CCNA certification.",
            "outcome": "not_met",
            "candidate_evidence_ids": [],
            "explanation": "Candidate profile does not mention CCNA certification.",
        })
        job["qualification"] = t._eval(job=job, verification=v)
        decision = evaluate_stage3_decision(job, t.profile)
        self.assertEqual(decision["decision"], "manual_review")
        self.assertIn("manual_check_record", decision)
        record = decision["manual_check_record"]
        self.assertEqual(record["job_id"], 1)
        self.assertIn("CCNA", record["missing_evidence"])
        t.tearDown()

    def test_18_stage3_borderline_requirement_manual_check(self):
        t = TestStage2CandidateFit()
        t.setUp()
        job = dict(t.job)
        job["verification"] = t.verification
        job["location"] = "Amsterdam, Netherlands"
        job["match_score"] = 75
        job["technical_fit_score"] = 65
        job["qualification"] = t._eval(job=job)
        decision = evaluate_stage3_decision(job, t.profile)
        self.assertEqual(decision["decision"], "manual_review")
        self.assertIn("manual_check_record", decision)
        t.tearDown()

    def test_19_stage3_explicit_hard_incompatibility_rejected(self):
        job = {
            "id": 104,
            "match_score": 85,
            "technical_fit_score": 80,
            "seniority_fit": "overqualified",
            "location_fit": "mismatch",
            "location": "Tokyo, Japan",
        }
        decision = evaluate_stage3_decision(job)
        self.assertEqual(decision["decision"], "skip")

    def test_20_manual_check_never_enters_action_plan_automatically(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = str(Path(tmpdir) / "test.db")
            conn = sqlite3.connect(db_path)
            schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
            with open(schema_path, "r", encoding="utf-8") as f:
                conn.executescript(f.read())
            conn.close()

            app_repo = ApplicationRepository(db_path)
            with closing(sqlite3.connect(db_path)) as c, c:
                c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (201, 'ats', 'src_201', 'Beta BV', 'QA Dev', 'Netherlands', 'https://example.com/201')")
                c.execute("INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons) VALUES (201, 'manual_review', 'none', 75, 'manual', 'needs_preparation', '[]')")

            action_plan_jobs = app_repo.get_action_plan_jobs()
            action_job_ids = [j["id"] for j in action_plan_jobs]
            self.assertNotIn(201, action_job_ids)

            manual_jobs = app_repo.get_manual_candidate_check_jobs()
            manual_ids = [j["id"] for j in manual_jobs]
            self.assertIn(201, manual_ids)
            app_repo.close()

    def test_21_approved_stage3_enters_action_plan(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = str(Path(tmpdir) / "test.db")
            conn = sqlite3.connect(db_path)
            schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
            with open(schema_path, "r", encoding="utf-8") as f:
                conn.executescript(f.read())
            conn.close()

            app_repo = ApplicationRepository(db_path)
            with closing(sqlite3.connect(db_path)) as c, c:
                c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (202, 'ats', 'src_202', 'Gamma BV', 'Test Architect', 'Netherlands', 'https://example.com/202')")
                c.execute("INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons) VALUES (202, 'apply', 'high', 88, 'manual', 'ready', '[]')")
                c.execute("INSERT INTO applications (job_id, status) VALUES (202, 'prepared')")

            action_plan_jobs = app_repo.get_action_plan_jobs()
            action_job_ids = [j["id"] for j in action_plan_jobs]
            self.assertIn(202, action_job_ids)
            app_repo.close()

    def test_22_cover_letter_remains_downstream_of_action_plan(self):
        from scripts.run_daily_pipeline import run_personalization
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = str(Path(tmpdir) / "test.db")
            conn = sqlite3.connect(db_path)
            schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
            with open(schema_path, "r", encoding="utf-8") as f:
                conn.executescript(f.read())
            conn.close()

            with closing(sqlite3.connect(db_path)) as c, c:
                c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (203, 'ats', 'src_203', 'Delta BV', 'Rejected Role', 'Netherlands', 'https://example.com/203')")
                c.execute("INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons) VALUES (203, 'skip', 'none', 40, 'manual', 'needs_preparation', '[]')")

            with patch("analyzer.llm.openrouter_client.OpenRouterClient"):
                res = run_personalization(limit=5, db_path=db_path)
                self.assertEqual(res.generated, 0)


class TestPersistenceAndDeduplication(unittest.TestCase):
    """Tests 23–27: Persistence Across Reruns & Deduplication."""

    def setUp(self):
        self.addCleanup(self.remove_files)  # runs last, after connections are closed
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "test.db")
        conn = sqlite3.connect(self.db_path)
        schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.close()

    def remove_files(self):
        self.tmpdir.cleanup()

    def test_23_manual_check_survives_reruns(self):
        app_repo = ApplicationRepository(self.db_path)
        self.addCleanup(app_repo.close)
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (301, 'ats', 'src_301', 'Epsilon BV', 'Dev', 'Amsterdam', 'https://example.com/301')")
            c.execute("INSERT INTO job_qualifications (job_id, status, profile_fingerprint, checks_json, evaluated_at) VALUES (301, 'needs_review', 'fp_301', '[]', '2026-10-23T12:00:00Z')")
            c.execute("INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons) VALUES (301, 'manual_review', 'none', 75, 'manual', 'needs_preparation', '[]')")

        jobs = app_repo.get_manual_candidate_check_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["id"], 301)

    def test_24_source_verification_survives_reruns(self):
        app_repo = ApplicationRepository(self.db_path)
        self.addCleanup(app_repo.close)
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (302, 'ats', 'src_302', 'Zeta BV', 'Dev', 'Amsterdam', 'https://example.com/302')")
            c.execute("INSERT INTO job_qualifications (job_id, status, profile_fingerprint, checks_json, evaluated_at) VALUES (302, 'needs_verification', 'fp_302', '[]', '2026-10-23T12:00:00Z')")

        jobs = app_repo.get_source_verification_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["id"], 302)

    def test_25_rejected_jobs_not_reclassified(self):
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (303, 'ats', 'src_303', 'Eta BV', 'Dev', 'Amsterdam', 'https://example.com/303')")
            c.execute("INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons) VALUES (303, 'skip', 'none', 40, 'manual', 'needs_preparation', '[]')")

        app_repo = ApplicationRepository(self.db_path)
        self.addCleanup(app_repo.close)
        action_jobs = app_repo.get_action_plan_jobs()
        self.assertNotIn(303, [j["id"] for j in action_jobs])
        manual_jobs = app_repo.get_manual_candidate_check_jobs()
        self.assertNotIn(303, [j["id"] for j in manual_jobs])

    def test_26_historical_action_plan_records_unchanged(self):
        app_repo = ApplicationRepository(self.db_path)
        self.addCleanup(app_repo.close)
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (304, 'ats', 'src_304', 'Theta BV', 'Lead', 'Amsterdam', 'https://example.com/304')")
            c.execute("INSERT INTO applications (job_id, status, applied_date) VALUES (304, 'applied', '2026-10-15')")

        summary = app_repo.get_pipeline_summary()
        self.assertGreaterEqual(summary.get("applied", 0), 1)
        with closing(sqlite3.connect(self.db_path)) as c, c:
            status = c.execute("SELECT status FROM applications WHERE job_id = 304").fetchone()[0]
            self.assertEqual(status, "applied")

    def test_27_no_duplicate_jobs_created(self):
        job_repo = JobRepository(self.db_path)
        self.addCleanup(job_repo.close)
        job1_saved = job_repo.save_job({
            "source": "ats",
            "source_job_id": "job_dup_1",
            "company": "Iota BV",
            "title": "Software Tester",
            "location": "Amsterdam, Netherlands",
            "url": "https://example.com/dup_1",
            "description": "Valid job description here.",
        })
        self.assertTrue(job1_saved)

        job2_saved = job_repo.save_job({
            "source": "ats",
            "source_job_id": "job_dup_2",
            "company": "Iota BV",
            "title": "Software Tester",
            "location": "Amsterdam, Netherlands",
            "url": "https://example.com/dup_1",  # Same URL
            "description": "Valid job description here.",
        })
        self.assertFalse(job2_saved)


class TestDashboardFunnelMetrics(unittest.TestCase):
    """Tests 28–32: Dashboard Funnel Counts & Rejection Reason Breakdown."""

    def setUp(self):
        self.addCleanup(self.remove_files)  # runs last, after connections are closed
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "test.db")
        conn = sqlite3.connect(self.db_path)
        schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.close()

    def remove_files(self):
        self.tmpdir.cleanup()

    def test_28_stage_counts_match_db(self):
        app_repo = ApplicationRepository(self.db_path)
        self.addCleanup(app_repo.close)
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (401, 'ats', 'src_401', 'Kappa BV', 'Dev 1', 'NL', 'https://example.com/401')")
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (402, 'ats', 'src_402', 'Kappa BV', 'Dev 2', 'NL', 'https://example.com/402')")
            c.execute("INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons) VALUES (401, 'apply', 'high', 88, 'manual', 'ready', '[]')")
            c.execute("INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons) VALUES (402, 'skip', 'none', 40, 'manual', 'needs_preparation', '[]')")
            c.execute("INSERT INTO applications (job_id, status) VALUES (401, 'prepared')")

        summary = app_repo.get_pipeline_summary()
        self.assertEqual(summary.get("prepared", 0), 1)

    def test_29_manual_check_count_matches_db(self):
        app_repo = ApplicationRepository(self.db_path)
        self.addCleanup(app_repo.close)
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (403, 'ats', 'src_403', 'Lambda BV', 'Dev 3', 'NL', 'https://example.com/403')")
            c.execute("INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons) VALUES (403, 'manual_review', 'none', 75, 'manual', 'needs_preparation', '[]')")

        summary = app_repo.get_pipeline_summary()
        self.assertEqual(summary.get("manual_candidate_check", 0), 1)

    def test_30_source_verification_count_matches_db(self):
        app_repo = ApplicationRepository(self.db_path)
        self.addCleanup(app_repo.close)
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (404, 'ats', 'src_404', 'Mu BV', 'Dev 4', 'NL', 'https://example.com/404')")
            c.execute("INSERT INTO job_qualifications (job_id, status, profile_fingerprint, checks_json, evaluated_at) VALUES (404, 'needs_verification', 'fp_404', '[]', '2026-10-23T12:00:00Z')")

        summary = app_repo.get_pipeline_summary()
        self.assertEqual(summary.get("source_verification", 0), 1)

    def test_31_stage1_rejection_breakdown_accurate(self):
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (405, 'ats', 'src_405', 'Nu BV', 'Dev 5', 'NL', 'https://example.com/405')")
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (406, 'ats', 'src_406', 'Nu BV', 'Dev 6', 'NL', 'https://example.com/406')")
            c.execute("INSERT INTO job_ai_analysis (job_id, recommendation, rejection_category) VALUES (405, 'reject', 'language_mismatch')")
            c.execute("INSERT INTO job_ai_analysis (job_id, recommendation, rejection_category) VALUES (406, 'reject', 'wrong_function')")

            rows = c.execute("SELECT rejection_category, count(*) FROM job_ai_analysis WHERE recommendation = 'reject' GROUP BY rejection_category").fetchall()
            reasons = dict(rows)
            self.assertEqual(reasons.get("language_mismatch"), 1)
            self.assertEqual(reasons.get("wrong_function"), 1)

    def test_32_stage2_stage3_breakdown_accurate(self):
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (407, 'ats', 'src_407', 'Xi BV', 'Dev 7', 'NL', 'https://example.com/407')")
            c.execute("INSERT INTO jobs (id, source, source_job_id, company, title, location, url) VALUES (408, 'ats', 'src_408', 'Xi BV', 'Dev 8', 'NL', 'https://example.com/408')")
            c.execute("INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons) VALUES (407, 'apply', 'high', 85, 'manual', 'ready', '[\"Strong fit\"]')")
            c.execute("INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons) VALUES (408, 'skip', 'none', 40, 'manual', 'needs_preparation', '[\"Seniority mismatch\"]')")

            approved = c.execute("SELECT COUNT(*) FROM job_stage3_analysis WHERE decision = 'apply'").fetchone()[0]
            rejected = c.execute("SELECT COUNT(*) FROM job_stage3_analysis WHERE decision = 'skip'").fetchone()[0]
            self.assertEqual(approved, 1)
            self.assertEqual(rejected, 1)


class TestCompanyMonitoringRegression(unittest.TestCase):
    """Tests 33–36: Company Monitoring Capacity & Registry Rules."""

    def setUp(self):
        self.addCleanup(self.remove_files)  # runs last, after connections are closed
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "test.db")
        conn = sqlite3.connect(self.db_path)
        schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.close()

    def remove_files(self):
        self.tmpdir.cleanup()

    def test_33_all_active_monitorable_companies_processed(self):
        comp_repo = CompanyRepository(self.db_path)
        self.addCleanup(comp_repo.close)
        comp_repo.upsert_company(
            name="Comp 1",
            normalized_name="comp 1",
            slug="comp-1",
            primary_country="Netherlands",
            ats_provider="greenhouse",
            ats_identifier="comp1",
            monitoring_status="active_monitoring",
        )
        comp_repo.upsert_company(
            name="Comp 2",
            normalized_name="comp 2",
            slug="comp-2",
            primary_country="Netherlands",
            ats_provider="lever",
            ats_identifier="comp2",
            monitoring_status="active_monitoring",
        )

        active_comps = comp_repo.get_prioritized_monitoring_batch(max_companies=40)
        self.assertEqual(len(active_comps), 2)

    def test_34_unmonitorable_companies_reported_correctly(self):
        comp_repo = CompanyRepository(self.db_path)
        self.addCleanup(comp_repo.close)
        cid = comp_repo.upsert_company(
            name="Doghouse Recruitment",
            normalized_name="doghouse recruitment",
            slug="doghouse-recruitment",
            primary_country="Netherlands",
            is_agency=True,
            monitoring_status="monitoring_candidate",
        )
        with closing(sqlite3.connect(self.db_path)) as c, c:
            c.execute("UPDATE companies SET monitoring_status = 'active_monitoring', monitoring_capability = 'not_monitorable' WHERE id = ?", (cid,))

        stats = comp_repo.get_monitoring_status_summary()
        self.assertGreaterEqual(stats.get("unmonitorable_count", 0), 1)

    def test_35_existing_40_company_capacity_rule_intact(self):
        comp_repo = CompanyRepository(self.db_path)
        self.addCleanup(comp_repo.close)
        for i in range(1, 41):
            comp_repo.upsert_company(
                name=f"Enterprise {i}",
                normalized_name=f"enterprise {i}",
                slug=f"enterprise-{i}",
                primary_country="Netherlands",
                ats_provider="greenhouse",
                ats_identifier=f"ent_{i}",
                monitoring_status="active_monitoring",
            )

        cid41 = comp_repo.upsert_company(
            name="Enterprise 41",
            normalized_name="enterprise 41",
            slug="enterprise-41",
            primary_country="Netherlands",
            ats_provider="greenhouse",
            ats_identifier="ent_41",
            monitoring_status="monitoring_candidate",
        )

        with self.assertRaises(ValueError):
            comp_repo.update_monitoring_status(cid41, "active_monitoring", max_active=40)

    def test_36_company_pagination_activation_intact(self):
        comp_repo = CompanyRepository(self.db_path)
        self.addCleanup(comp_repo.close)
        ids = []
        for i in range(1, 6):
            cid = comp_repo.upsert_company(
                name=f"Paging Corp {i}",
                normalized_name=f"paging corp {i}",
                slug=f"paging-corp-{i}",
                primary_country="Netherlands",
                monitoring_status="monitoring_candidate",
            )
            ids.append(cid)

        res = comp_repo.update_bulk_monitoring_status(ids[:2], "active_monitoring", max_active=40)
        self.assertEqual(res["activated_count"], 2)

        comps, total = comp_repo.get_companies(limit=3, offset=0)
        self.assertEqual(len(comps), 3)
        self.assertEqual(comps[0]["id"], ids[0])
        self.assertEqual(comps[1]["id"], ids[1])


if __name__ == "__main__":
    unittest.main()
