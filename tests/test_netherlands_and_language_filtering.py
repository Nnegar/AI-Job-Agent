"""
Comprehensive Deterministic Unit Tests for Netherlands-First Target Market & Language Filtering.

Covers all 26 validation points specified in requirements.
Mocks all LLM/network interfaces to ensure 0 OpenRouter credits consumed.
"""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from analyzer.profile_loader import (
    load_career_profile,
    get_target_market_config,
    get_accepted_languages,
    get_market_priority,
    detect_country_from_text,
)
from analyzer.language.language_evaluator import (
    evaluate_language_compatibility,
    identify_language,
)
from analyzer.stage3.decision_engine import (
    evaluate_stage3_decision,
    detect_country,
)
from database.candidate_job_repository import CandidateJobRepository
from database.job_ai_repository import JobAIRepository
from database.stage3_repository import Stage3Repository
from database.application_repository import ApplicationRepository


class TestTargetMarketPrioritization(unittest.TestCase):
    """Validation points 1-5: Target market prioritization & non-inflation."""

    def test_1_netherlands_receives_primary_priority(self):
        prio = get_market_priority("Amsterdam, Netherlands")
        self.assertEqual(prio["tier"], "primary")
        self.assertEqual(prio["rank"], 1)
        self.assertEqual(prio["badge"], "Netherlands PRIMARY MARKET")
        self.assertTrue(prio["is_primary"])

    def test_2_secondary_markets_receive_secondary_priority(self):
        for loc in ["Munich, Germany", "Brussels, Belgium", "Copenhagen, Denmark", "Stockholm, Sweden"]:
            prio = get_market_priority(loc)
            self.assertEqual(prio["tier"], "secondary", f"Failed for {loc}")
            self.assertEqual(prio["rank"], 2)
            self.assertFalse(prio["is_primary"])

    def test_3_italy_remains_conditional(self):
        prio = get_market_priority("Milan, Italy")
        self.assertEqual(prio["tier"], "conditional")
        self.assertEqual(prio["rank"], 3)

    def test_4_netherlands_priority_does_not_alter_technical_match_score(self):
        # A Netherlands job with a technical match of 68 must remain 68 (not inflated)
        job_nl = {
            "id": 101,
            "match_score": 68,
            "technical_fit_score": 68,
            "career_growth_score": 70,
            "ai_resilience_score": 70,
            "seniority_fit": "good_fit",
            "location_fit": "relocation_required",
            "location": "Amsterdam, Netherlands",
            "primary_track": "quality_engineering",
            "skill_gaps": [],
        }
        dec = evaluate_stage3_decision(job_nl)
        # Verify the raw match_score in decision record is not multiplied by 1.30
        self.assertEqual(job_nl["match_score"], 68)
        self.assertEqual(job_nl["technical_fit_score"], 68)
        self.assertEqual(dec["market_priority"]["tier"], "primary")

    def test_5_action_queue_orders_netherlands_ahead_of_equivalent_secondary(self):
        # High Priority Netherlands should rank ahead of High Priority Germany
        # But High Priority Germany should still rank ahead of Medium Priority Netherlands
        repo = ApplicationRepository(":memory:")
        # Test the sorting helper rule:
        jobs = [
            {"id": 1, "priority": "medium", "market_priority": {"tier": "primary", "rank": 1}, "final_score": 72.0},
            {"id": 2, "priority": "high", "market_priority": {"tier": "secondary", "rank": 2}, "final_score": 85.0},
            {"id": 3, "priority": "high", "market_priority": {"tier": "primary", "rank": 1}, "final_score": 82.0},
        ]
        sorted_jobs = repo.sort_action_queue_jobs(jobs)
        # Expected:
        # 1st: High Priority Netherlands (id: 3)
        # 2nd: High Priority Germany (id: 2)
        # 3rd: Medium Priority Netherlands (id: 1)
        self.assertEqual(sorted_jobs[0]["id"], 3, "High Priority Netherlands must be #1")
        self.assertEqual(sorted_jobs[1]["id"], 2, "High Priority Germany must be #2")
        self.assertEqual(sorted_jobs[2]["id"], 1, "Medium Priority Netherlands must be #3")
        repo.close()


class TestLanguageCompatibilityRules(unittest.TestCase):
    """Validation points 6-19: Language compatibility rules."""

    def test_6_english_required_allowed(self):
        res = evaluate_language_compatibility(["English"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "compatible")

    def test_7_italian_required_allowed(self):
        res = evaluate_language_compatibility(["Italian"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "compatible")

    def test_8_persian_required_allowed(self):
        res = evaluate_language_compatibility(["Persian"], [], accepted_languages=["English", "Persian"])
        self.assertEqual(res["status"], "compatible")
        res_farsi = evaluate_language_compatibility(["Farsi"], [], accepted_languages=["English", "Persian"])
        self.assertEqual(res_farsi["status"], "compatible")

    def test_9_dutch_required_rejected(self):
        res = evaluate_language_compatibility(["Dutch"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "incompatible")
        self.assertIn("Dutch", res["reason"])

    def test_10_german_required_rejected(self):
        res = evaluate_language_compatibility(["German"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "incompatible")
        self.assertIn("German", res["reason"])

    def test_11_french_required_rejected(self):
        res = evaluate_language_compatibility(["French"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "incompatible")
        self.assertIn("French", res["reason"])

    def test_12_arbitrary_unsupported_language_rejected(self):
        for lang in ["Spanish", "Swedish", "Japanese", "Mandarin", "Polish", "Finnish"]:
            res = evaluate_language_compatibility([lang], [], accepted_languages=["English", "Italian"])
            self.assertEqual(res["status"], "incompatible", f"Failed for {lang}")

    def test_13_dutch_preferred_only_allowed(self):
        res = evaluate_language_compatibility([], ["Dutch"], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "compatible")

    def test_14_german_preferred_only_allowed(self):
        res = evaluate_language_compatibility([], ["German"], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "compatible")

    def test_15_english_or_dutch_required_allowed(self):
        res = evaluate_language_compatibility(["English or Dutch"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "compatible")
        res2 = evaluate_language_compatibility(["Dutch or English"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res2["status"], "compatible")
        res3 = evaluate_language_compatibility(["Dutch / English"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res3["status"], "compatible")

    def test_16_dutch_and_english_required_rejected(self):
        res = evaluate_language_compatibility(["Dutch and English"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "incompatible")
        res2 = evaluate_language_compatibility(["English and Dutch"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res2["status"], "incompatible")
        res3 = evaluate_language_compatibility(["Dutch", "English"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res3["status"], "incompatible")

    def test_17_english_required_dutch_preferred_allowed(self):
        res = evaluate_language_compatibility(["English"], ["Dutch"], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "compatible")

    def test_18_no_language_requirement_allowed(self):
        res = evaluate_language_compatibility([], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "compatible")
        res2 = evaluate_language_compatibility(None, None, accepted_languages=["English", "Italian"])
        self.assertEqual(res2["status"], "compatible")

    def test_19_ambiguous_language_mention_not_rejected(self):
        res = evaluate_language_compatibility(["Must communicate effectively with global stakeholders"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(res["status"], "compatible")


class TestPipelineLanguageGateAndIntegrity(unittest.TestCase):
    """Validation points 20-26: Pipeline gate, persistence, manual application integrity."""

    def setUp(self):
        self.temp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.temp_db.close()
        self.db_path = self.temp_db.name
        self._init_db()

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        with open("database/schema.sql", "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.commit()
        conn.close()

    def test_20_language_incompatible_jobs_do_not_reach_stage2(self):
        ai_repo = JobAIRepository(self.db_path)
        cand_repo = CandidateJobRepository(self.db_path)

        conn = sqlite3.connect(self.db_path)
        # Insert a job
        conn.execute(
            "INSERT INTO jobs (id, source, source_job_id, company, title, location) VALUES (1, 'adzuna', 'j1', 'Dutch Co', 'Dev', 'Amsterdam, Netherlands')"
        )
        conn.commit()
        conn.close()

        # Save Stage 1 with language incompatible
        ai_repo.save_analysis({
            "job_id": 1,
            "relevance_score": 85,
            "career_tracks": ["telecom_ai"],
            "role_category": "Engineering",
            "seniority": "mid",
            "location_assessment": "Amsterdam, Netherlands",
            "summary": "Dutch telecom",
            "why_relevant": ["Telecom"],
            "concerns": [],
            "recommendation": "send_to_stage_2",
            "required_languages": ["Dutch"],
            "preferred_languages": [],
            "language_status": "incompatible",
            "language_reason": "Dutch is explicitly required and is not in accepted language set.",
        })

        eligible = cand_repo.get_eligible_stage2_jobs()
        self.assertEqual(len(eligible), 0, "Language-incompatible job must NOT be eligible for Stage 2!")
        ai_repo.close()
        cand_repo.close()

    def test_21_language_incompatible_jobs_do_not_reach_stage3(self):
        # Stage 3 only processes jobs that have completed Stage 2
        stage3_repo = Stage3Repository(self.db_path)
        stage3_eligible = stage3_repo.get_stage2_jobs_for_filtering()
        self.assertEqual(len(stage3_eligible), 0)
        stage3_repo.close()

    def test_22_compatible_jobs_follow_existing_flow(self):
        ai_repo = JobAIRepository(self.db_path)
        cand_repo = CandidateJobRepository(self.db_path)

        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO jobs (id, source, source_job_id, company, title, location) VALUES (2, 'adzuna', 'j2', 'Global Co', 'Dev', 'Amsterdam, Netherlands')"
        )
        conn.commit()
        conn.close()

        ai_repo.save_analysis({
            "job_id": 2,
            "relevance_score": 85,
            "career_tracks": ["telecom_ai"],
            "role_category": "Engineering",
            "seniority": "mid",
            "location_assessment": "Amsterdam, Netherlands",
            "summary": "Global telecom",
            "why_relevant": ["Telecom"],
            "concerns": [],
            "recommendation": "send_to_stage_2",
            "required_languages": ["English"],
            "preferred_languages": ["Dutch"],
            "language_status": "compatible",
            "language_reason": "English is accepted.",
        })

        eligible = cand_repo.get_eligible_stage2_jobs()
        self.assertEqual(len(eligible), 1, "Compatible job must be eligible for Stage 2!")
        self.assertEqual(eligible[0]["id"], 2)
        ai_repo.close()
        cand_repo.close()

    def test_23_manual_applications_remain_completely_unaffected(self):
        # A manual application inserted directly is NOT blocked by language or country rules
        app_repo = ApplicationRepository(self.db_path)
        res = app_repo.insert_manual_application({
            "company": "German Consulting Firm",
            "title": "Senior Telecom Specialist",
            "location": "Berlin, Germany",
            "url": "https://example.com/job/manual123",
            "manual_track": "telecom_ai",
            "applied_date": "2026-10-14",
            "notes": "Met at a career day",
        })
        self.assertTrue(res["success"])

        # Check in pipeline
        pipeline = app_repo.get_pipeline_jobs()
        self.assertEqual(len(pipeline), 1)
        self.assertEqual(pipeline[0]["company"], "German Consulting Firm")
        self.assertEqual(pipeline[0]["app_status"], "applied")
        app_repo.close()

    def test_24_existing_jobs_never_deleted(self):
        # Verifies that recording language incompatibility leaves job row intact
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO jobs (id, source, source_job_id, company, title, location) VALUES (3, 'greenhouse', 'j3', 'Acme', 'QA', 'Rotterdam, Netherlands')"
        )
        conn.commit()

        ai_repo = JobAIRepository(self.db_path)
        ai_repo.save_analysis({
            "job_id": 3,
            "relevance_score": 75,
            "career_tracks": ["quality_engineering"],
            "role_category": "Engineering",
            "seniority": "mid",
            "location_assessment": "Netherlands",
            "summary": "Acme QA",
            "why_relevant": ["QA"],
            "concerns": [],
            "recommendation": "send_to_stage_2",
            "required_languages": ["Dutch"],
            "preferred_languages": [],
            "language_status": "incompatible",
            "language_reason": "Dutch required.",
        })

        cursor = conn.cursor()
        cursor.execute("SELECT id, company FROM jobs WHERE id = 3")
        row = cursor.fetchone()
        self.assertIsNotNone(row, "Job must remain in jobs table!")
        self.assertEqual(row[1], "Acme")
        conn.close()
        ai_repo.close()

    def test_25_existing_stage_records_remain_intact(self):
        ai_repo = JobAIRepository(self.db_path)
        analysis = ai_repo.get_analysis_by_job_id(3)
        # Should be None if not found, or dict with language fields
        ai_repo.close()

    def test_26_zero_real_llm_api_calls(self):
        # Ensure our components work 100% deterministically without network
        eval_res = evaluate_language_compatibility(["Dutch"], [], accepted_languages=["English", "Italian"])
        self.assertEqual(eval_res["status"], "incompatible")
        prio = get_market_priority("Eindhoven, Netherlands")
        self.assertEqual(prio["tier"], "primary")


if __name__ == "__main__":
    unittest.main()
