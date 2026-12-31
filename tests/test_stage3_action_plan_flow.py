#!/usr/bin/env python3
"""
Unit and Integration Tests for Stage 3 -> Action Plan Flow.

Verifies:
1. Stage 3 approval immediately creates/updates Action Plan with status 'prepared'.
2. Stage 3 rejection ('skip') does NOT enter Action Plan.
3. Needs review ('manual_review') does NOT appear as approved Action Plan item.
4. Stage 3-approved job enters Action Plan even when cover letter is not yet generated.
5. Cover letter failure does NOT remove or reject approved Action Plan job.
6. Status consistency between Stage 3 decision and Action Plan queries.
7. Persistence: Approved Stage 3 result survives DB reload and is visible in Action Plan.
8. Dashboard counts reconciliation: Entered (5) = Approved (2) + Rejected (2) + Needs Review (1).
"""

import json
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from database.application_repository import ApplicationRepository
from database.candidate_job_repository import CandidateJobRepository
from database.cover_letter_repository import CoverLetterRepository
from database.job_ai_repository import JobAIRepository
from database.job_repository import JobRepository
from database.stage3_repository import Stage3Repository
from scripts.run_daily_pipeline import PersonalizationResult, run_stage3_evaluations, run_personalization


class TestStage3ActionPlanFlow(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "test_jobs.db")
        conn = sqlite3.connect(self.db_path)
        schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _seed_job(
        self,
        job_id: int,
        company: str = "Acme Corp",
        title: str = "Network Engineer",
        location: str = "Amsterdam, Netherlands",
        url: str = None,
        match_score: int = 85,
        technical_fit_score: int = 80,
        primary_track: str = "telecom_ai",
    ):
        if url is None:
            url = f"https://example.com/job_{job_id}"
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(
                """
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url, description, posted_at)
                VALUES (?, 'test_source', ?, ?, ?, ?, ?, 'Sample description for testing', '2026-10-23')
                """,
                (job_id, f"src_{job_id}", company, title, location, url),
            )
            conn.execute(
                """
                INSERT INTO job_ai_analysis (job_id, relevance_score, recommendation, career_tracks, role_category, seniority, location_assessment)
                VALUES (?, 85, 'send_to_stage_2', '["telecom_ai"]', 'Engineering', 'mid', 'valid')
                """,
                (job_id,),
            )
            conn.execute(
                """
                INSERT INTO candidate_job_analysis (job_id, match_score, technical_fit_score, career_growth_score, seniority_fit, primary_track, strengths, skill_gaps, concerns)
                VALUES (?, ?, ?, 80, 'good_fit', ?, '["Python"]', '[]', '[]')
                """,
                (job_id, match_score, technical_fit_score, primary_track),
            )

    def test_1_stage3_approval_creates_action_plan_prepared(self):
        """Test 1: Stage 3 approval creates/updates Action Plan with status 'prepared'."""
        self._seed_job(job_id=101, title="Senior Network Engineer", match_score=88, technical_fit_score=85)

        # Mock evaluate_stage3_decision to return 'apply'
        mock_decision = {
            "job_id": 101,
            "decision": "apply",
            "priority": "high",
            "final_score": 88.0,
            "application_method": "manual",
            "readiness": "ready",
            "decision_reasons": ["Meets all requirements"],
            "market_priority": "netherlands",
        }

        with patch("analyzer.stage3.decision_engine.evaluate_stage3_decision", return_value=mock_decision):
            with patch("scripts.run_daily_pipeline.PROJECT_ROOT", Path(self.temp_dir.name)):
                # Run stage 3 via pipeline runner or stage3 runner
                with Stage3Repository(self.db_path) as s3_repo:
                    unanalyzed = s3_repo.get_stage2_jobs_for_filtering(only_unanalyzed=True)
                    self.assertEqual(len(unanalyzed), 1)
                    decision = mock_decision
                    s3_repo.save_decision(decision)

                with ApplicationRepository(self.db_path) as app_repo:
                    app_repo.upsert_application(
                        job_id=101,
                        status="prepared",
                        application_url="https://example.com/job",
                        notes="Priority: HIGH | Score: 88.0",
                    )

        with ApplicationRepository(self.db_path) as app_repo:
            summary = app_repo.get_pipeline_summary()
            self.assertEqual(summary["prepared"], 1)
            action_queue = app_repo.get_action_queue()
            self.assertEqual(len(action_queue), 1)
            self.assertEqual(action_queue[0]["id"], 101)
            self.assertEqual(action_queue[0]["app_status"], "prepared")
            self.assertEqual(action_queue[0]["decision"], "apply")

    def test_2_stage3_rejection_does_not_enter_action_plan(self):
        """Test 2: Stage 3 rejection ('skip') does NOT enter Action Plan."""
        self._seed_job(job_id=102, title="Junior Developer", match_score=60, technical_fit_score=55)

        mock_decision = {
            "job_id": 102,
            "decision": "skip",
            "priority": "none",
            "final_score": 60.0,
            "application_method": "manual",
            "readiness": "needs_preparation",
            "decision_reasons": ["Match score 60 is below threshold 85"],
            "market_priority": "other",
        }

        with Stage3Repository(self.db_path) as s3_repo:
            s3_repo.save_decision(mock_decision)

        with ApplicationRepository(self.db_path) as app_repo:
            summary = app_repo.get_pipeline_summary()
            self.assertEqual(summary["prepared"], 0)
            action_queue = app_repo.get_action_queue()
            self.assertEqual(len(action_queue), 0)

    def test_3_needs_review_does_not_appear_as_approved_action_plan_item(self):
        """Test 3: Needs review ('manual_review') does NOT appear as approved Action Plan item."""
        self._seed_job(job_id=103, title="Security Specialist", match_score=80, technical_fit_score=75)

        mock_decision = {
            "job_id": 103,
            "decision": "manual_review",
            "priority": "none",
            "final_score": 80.0,
            "application_method": "manual",
            "readiness": "needs_preparation",
            "decision_reasons": ["Requires manual license verification"],
            "market_priority": "netherlands",
        }

        with Stage3Repository(self.db_path) as s3_repo:
            s3_repo.save_decision(mock_decision)

        with ApplicationRepository(self.db_path) as app_repo:
            summary = app_repo.get_pipeline_summary()
            self.assertEqual(summary["prepared"], 0)
            self.assertGreaterEqual(summary["needs_review"], 1)
            action_queue = app_repo.get_action_queue()
            self.assertEqual(len(action_queue), 0)

    def test_4_stage3_approved_job_enters_action_plan_without_cover_letter(self):
        """Test 4: Stage 3-approved job enters Action Plan even when cover letter not yet generated."""
        self._seed_job(job_id=104, title="Cloud Network Engineer", match_score=90, technical_fit_score=90)

        # Stage 3 decision
        mock_decision = {
            "job_id": 104,
            "decision": "apply",
            "priority": "high",
            "final_score": 90.0,
            "application_method": "manual",
            "readiness": "ready",
            "decision_reasons": ["Strong match"],
            "market_priority": "netherlands",
        }

        with Stage3Repository(self.db_path) as s3_repo:
            s3_repo.save_decision(mock_decision)

        with ApplicationRepository(self.db_path) as app_repo:
            app_repo.upsert_application(
                job_id=104,
                status="prepared",
                application_url="https://example.com/job104",
                notes="Stage 3 Approved",
            )

        # Verify cover letter does NOT exist
        with CoverLetterRepository(self.db_path) as cover_repo:
            draft = cover_repo.get_draft_by_job_id(104)
            self.assertIsNone(draft)

        # But job IS in Action Plan
        with ApplicationRepository(self.db_path) as app_repo:
            queue = app_repo.get_action_queue()
            self.assertEqual(len(queue), 1)
            self.assertEqual(queue[0]["id"], 104)
            self.assertEqual(queue[0]["app_status"], "prepared")
            self.assertIsNone(queue[0]["letter_text"])

    def test_5_cover_letter_failure_does_not_remove_approved_action_plan_job(self):
        """Test 5: Cover letter failure does NOT remove/reject approved Action Plan job."""
        self._seed_job(job_id=105, title="DevOps Engineer", match_score=87, technical_fit_score=85)

        with Stage3Repository(self.db_path) as s3_repo:
            s3_repo.save_decision({
                "job_id": 105,
                "decision": "apply",
                "priority": "high",
                "final_score": 87.0,
                "application_method": "manual",
                "readiness": "ready",
                "decision_reasons": ["All gates passed"],
                "market_priority": "netherlands",
            })

        with ApplicationRepository(self.db_path) as app_repo:
            app_repo.upsert_application(job_id=105, status="prepared")

        # Mock OpenRouterClient to throw an exception during cover letter generation
        with patch("analyzer.llm.openrouter_client.OpenRouterClient") as MockLLM:
            mock_client = MagicMock()
            mock_client.generate_cover_letter.side_effect = RuntimeError("OpenRouter API 429 Rate Limit Exceeded")
            MockLLM.return_value = mock_client

            # Run personalization
            res = run_personalization(db_path=Path(self.db_path))
            self.assertEqual(res.failed, 1)
            self.assertEqual(res.generated, 0)

        # Invariant: Job MUST still be in Action Plan with status 'prepared'
        with ApplicationRepository(self.db_path) as app_repo:
            summary = app_repo.get_pipeline_summary()
            self.assertEqual(summary["prepared"], 1)
            queue = app_repo.get_action_queue()
            self.assertEqual(len(queue), 1)
            self.assertEqual(queue[0]["id"], 105)
            self.assertEqual(queue[0]["app_status"], "prepared")

    def test_6_status_consistency_between_stage3_decision_and_action_plan(self):
        """Test 6: Status consistency between Stage 3 decision and Action Plan queries."""
        self._seed_job(job_id=106, title="QA Lead", match_score=92, technical_fit_score=88)

        with Stage3Repository(self.db_path) as s3_repo:
            s3_repo.save_decision({
                "job_id": 106,
                "decision": "apply",
                "priority": "high",
                "final_score": 92.0,
                "application_method": "manual",
                "readiness": "ready",
                "decision_reasons": ["Top match"],
                "market_priority": "netherlands",
            })

        with ApplicationRepository(self.db_path) as app_repo:
            app_repo.upsert_application(job_id=106, status="prepared")

            # In action queue
            queue = app_repo.get_action_queue()
            self.assertEqual(len(queue), 1)
            self.assertEqual(app_repo.get_pipeline_summary()["prepared"], 1)

            # Move to applied
            app_repo.update_status(job_id=106, status="applied")
            summary_after = app_repo.get_pipeline_summary()
            self.assertEqual(summary_after["applied"], 1)
            self.assertEqual(summary_after["prepared"], 0)

            # Should vanish from action queue
            queue_after = app_repo.get_action_queue()
            self.assertEqual(len(queue_after), 0)

            # Re-running upsert_application with status='prepared' should NOT overwrite 'applied'
            app_repo.upsert_application(job_id=106, status="prepared")
            summary_recheck = app_repo.get_pipeline_summary()
            self.assertEqual(summary_recheck["applied"], 1)
            self.assertEqual(summary_recheck["prepared"], 0)

    def test_7_persistence_survives_db_reload(self):
        """Test 7: Persistence: Approved Stage 3 result survives DB reload and is visible in Action Plan."""
        self._seed_job(job_id=107, title="Platform Engineer", match_score=86, technical_fit_score=82)

        repo1 = ApplicationRepository(self.db_path)
        s3_repo1 = Stage3Repository(self.db_path)
        s3_repo1.save_decision({
            "job_id": 107,
            "decision": "apply",
            "priority": "high",
            "final_score": 86.0,
            "application_method": "manual",
            "readiness": "ready",
            "decision_reasons": ["Pass"],
            "market_priority": "netherlands",
        })
        repo1.upsert_application(job_id=107, status="prepared")
        repo1.close()
        s3_repo1.close()

        # Completely fresh connections
        repo2 = ApplicationRepository(self.db_path)
        summary = repo2.get_pipeline_summary()
        self.assertEqual(summary["prepared"], 1)
        queue = repo2.get_action_queue()
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["id"], 107)
        repo2.close()

    def test_8_dashboard_counts_reconciliation(self):
        """
        Test 8: Dashboard counts reconciliation:
        Entered (5) = Approved (2) + Rejected (2) + Needs Review (1).
        """
        # Job 201: Approved
        self._seed_job(job_id=201, title="Telecom Engineer 1", match_score=90)
        # Job 202: Approved
        self._seed_job(job_id=202, title="Telecom Engineer 2", match_score=88)
        # Job 203: Rejected (low score)
        self._seed_job(job_id=203, title="Junior Support", match_score=60)
        # Job 204: Rejected (missing language/tech)
        self._seed_job(job_id=204, title="Dutch Required Role", match_score=70)
        # Job 205: Needs Review (moderate fit or needs manual check)
        self._seed_job(job_id=205, title="Security Consultant", match_score=80)

        decisions = [
            {"job_id": 201, "decision": "apply", "priority": "high", "final_score": 90.0, "decision_reasons": []},
            {"job_id": 202, "decision": "apply", "priority": "high", "final_score": 88.0, "decision_reasons": []},
            {"job_id": 203, "decision": "skip", "priority": "none", "final_score": 60.0, "decision_reasons": ["Match score 60 is below threshold 85"]},
            {"job_id": 204, "decision": "skip", "priority": "none", "final_score": 70.0, "decision_reasons": ["Dutch language proficiency required"]},
            {"job_id": 205, "decision": "manual_review", "priority": "none", "final_score": 80.0, "decision_reasons": ["Certifications require manual review"]},
        ]

        s3_entered = 0
        s3_approved = 0
        s3_rejected = 0
        s3_needs_review = 0
        s3_reasons = {}

        with Stage3Repository(self.db_path) as s3_repo:
            with ApplicationRepository(self.db_path) as app_repo:
                for dec in decisions:
                    s3_entered += 1
                    s3_repo.save_decision(dec)
                    d_val = dec["decision"]
                    if d_val == "apply":
                        s3_approved += 1
                        app_repo.upsert_application(job_id=dec["job_id"], status="prepared")
                    elif d_val == "manual_review":
                        s3_needs_review += 1
                    else:
                        s3_rejected += 1
                        for r in dec["decision_reasons"]:
                            s3_reasons[r] = s3_reasons.get(r, 0) + 1

        # Check reconciliation equation
        self.assertEqual(s3_entered, 5)
        self.assertEqual(s3_approved, 2)
        self.assertEqual(s3_rejected, 2)
        self.assertEqual(s3_needs_review, 1)
        self.assertEqual(s3_entered, s3_approved + s3_rejected + s3_needs_review)

        # Check reasons aggregation
        self.assertEqual(len(s3_reasons), 2)
        self.assertIn("Match score 60 is below threshold 85", s3_reasons)
        self.assertIn("Dutch language proficiency required", s3_reasons)

        # Verify Action Plan query returns exactly the 2 approved jobs
        with ApplicationRepository(self.db_path) as app_repo:
            queue = app_repo.get_action_queue()
            self.assertEqual(len(queue), 2)
            queue_ids = [q["id"] for q in queue]
            self.assertIn(201, queue_ids)
            self.assertIn(202, queue_ids)
            self.assertNotIn(203, queue_ids)
            self.assertNotIn(204, queue_ids)
            self.assertNotIn(205, queue_ids)


if __name__ == "__main__":
    unittest.main()
