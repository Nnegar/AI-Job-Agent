#!/usr/bin/env python3
"""
Unit and Integration Tests for Stage 1 Model Pool & Resilience.

Verifies:
1. A truncated Stage 1 response (finish_reason=length) is treated as a retryable failure.
2. A permanently unavailable/deprecated model is skipped rather than repeatedly retried.
3. A rate-limited provider enters the existing cooldown/retry mechanism.
4. If one Stage 1 model fails, another viable model can be attempted.
5. If all Stage 1 models are unavailable, the job is NOT rejected.
6. A job with no available Stage 1 model remains retryable for a later run.
7. Infrastructure failures are not counted as Stage 1 evaluated.
8. Infrastructure failures are not counted as Stage 1 rejected.
9. Infrastructure failures do not enter Stage 2 or Stage 3.
10. Existing funnel accounting remains correct when infrastructure failures occur.
"""

import json
import os
from contextlib import closing
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from openai import RateLimitError

from analyzer.llm.openrouter_client import (
    ModelTruncatedResponseError,
    OpenRouterClient,
)
from analyzer.llm.stage1_runtime import (
    Stage1JobRequestLimitReached,
    Stage1NoAvailableModels,
    Stage1Runtime,
)
import analyzer.llm.stage1_runtime as stage1_rt_mod
from analyzer.pipeline_runner import PipelineRunner
from database.application_repository import ApplicationRepository
from database.candidate_job_repository import CandidateJobRepository
from database.job_ai_repository import JobAIRepository
from database.job_repository import JobRepository
from database.stage3_repository import Stage3Repository

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestStage1ModelResilience(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.remove_files)  # runs last, after connections are closed
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_jobs.db"
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            schema_path = PROJECT_ROOT / "database" / "schema.sql"
            conn.executescript(schema_path.read_text(encoding="utf-8"))

        self.runtime_state_file = Path(self.temp_dir.name) / "stage1_runtime.json"
        self.custom_runtime_config = {
            "state_path": str(self.runtime_state_file),
            "requests_per_minute": 18,
            "max_consecutive_rate_limits": 2,
            "daily_request_limit": 950,
            "rate_limit_cooldown_seconds": 60,
            "temporary_error_cooldown_seconds": 30,
            "output_error_cooldown_seconds": 90,
            "unavailable_model_cooldown_seconds": 3600,
        }

        self.orig_api_key = os.environ.get("OPENROUTER_API_KEY")
        os.environ["OPENROUTER_API_KEY"] = "mock-key-for-testing"
        stage1_rt_mod._STAGE1_RUNTIME = None

    def remove_files(self):
        if self.orig_api_key is not None:
            os.environ["OPENROUTER_API_KEY"] = self.orig_api_key
        else:
            os.environ.pop("OPENROUTER_API_KEY", None)
        stage1_rt_mod._STAGE1_RUNTIME = None
        self.temp_dir.cleanup()

    def _seed_job(
        self,
        job_id: int,
        company: str = "TestCorp",
        title: str = "Network Automation Engineer",
        location: str = "Amsterdam, Netherlands",
        description: str = "Network automation with Python and BGP.",
    ):
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(
                """
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url, description, posted_at)
                VALUES (?, 'greenhouse', ?, ?, ?, ?, ?, ?, '2026-10-23')
                """,
                (job_id, f"src_{job_id}", company, title, location, f"https://example.com/job/{job_id}", description),
            )

    # -------------------------------------------------------------------------
    # Test 1: Truncated Stage 1 response is treated as a retryable failure
    # -------------------------------------------------------------------------
    @patch("analyzer.llm.openrouter_client.OpenAI")
    def test_1_truncated_stage1_response_treated_as_retryable_failure(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_openai_cls.return_value = mock_client

        # Simulate first model returning finish_reason="length"
        # and second model returning a valid complete response
        truncated_choice = MagicMock()
        truncated_choice.finish_reason = "length"
        truncated_choice.message.content = '{"relevance_score": 85, "summary": "Truncated...'
        truncated_resp = MagicMock(choices=[truncated_choice])

        valid_choice = MagicMock()
        valid_choice.finish_reason = "stop"
        valid_choice.message.content = json.dumps({
            "relevance_score": 85,
            "career_tracks": ["telecom_ai"],
            "role_category": "Engineering",
            "seniority": "mid",
            "location_assessment": "valid",
            "summary": "Valid network role",
            "why_relevant": ["Matches networking"],
            "concerns": [],
            "recommendation": "send_to_stage_2",
            "required_languages": ["English"],
            "preferred_languages": [],
        })
        valid_resp = MagicMock(choices=[valid_choice])

        mock_client.chat.completions.create.side_effect = [truncated_resp, valid_resp]

        client = OpenRouterClient()
        schema = {"type": "object"}

        with patch("analyzer.llm.stage1_runtime.LLM_RUNTIME_CONFIG", self.custom_runtime_config):
            runtime = Stage1Runtime()
            model_configs = [
                {"name": "google/gemma-4-31b-it", "structured_output": "json_schema"},
                {"name": "deepseek/deepseek-v4-flash-0731", "structured_output": "json_schema"},
            ]

            result, used_model = client._generate_stage1_json(
                messages=[{"role": "user", "content": "analyze"}],
                schema=schema,
                model_configs=model_configs,
                runtime=runtime,
                max_requests=2,
            )

            # Gemma was truncated, cooled down, and DeepSeek succeeded
            self.assertEqual(used_model, "deepseek/deepseek-v4-flash-0731")
            self.assertEqual(result["relevance_score"], 85)
            self.assertEqual(result["recommendation"], "send_to_stage_2")
            # Gemma must be on cooldown
            self.assertIn("google/gemma-4-31b-it", runtime.state["model_cooldowns"])

    # -------------------------------------------------------------------------
    # Test 2: Permanently unavailable / deprecated model is skipped
    # -------------------------------------------------------------------------
    def test_2_permanently_unavailable_model_skipped(self):
        with patch("analyzer.llm.stage1_runtime.LLM_RUNTIME_CONFIG", self.custom_runtime_config):
            runtime = Stage1Runtime()
            models = [
                {"name": "qwen/qwen3.8-27b:free", "structured_output": "json_schema"},
                {"name": "google/gemma-4-31b-it", "structured_output": "json_schema"},
            ]

            # Mark 404 failure for qwen
            runtime.mark_failure("qwen/qwen3.8-27b:free", Exception("HTTP 404: No endpoints available for this model"))

            # Must be recorded in permanently_unavailable_models
            self.assertTrue(runtime.is_model_permanently_unavailable("qwen/qwen3.8-27b:free"))

            # ordered_models must completely skip the permanently unavailable model
            ordered = runtime.ordered_models(models)
            model_names = [m["name"] for m in ordered]
            self.assertNotIn("qwen/qwen3.8-27b:free", model_names)
            self.assertIn("google/gemma-4-31b-it", model_names)

    # -------------------------------------------------------------------------
    # Test 3: Rate-limited provider enters cooldown mechanism
    # -------------------------------------------------------------------------
    def test_3_rate_limited_provider_enters_cooldown(self):
        with patch("analyzer.llm.stage1_runtime.LLM_RUNTIME_CONFIG", self.custom_runtime_config):
            runtime = Stage1Runtime()
            models = [
                {"name": "google/gemma-4-31b-it", "structured_output": "json_schema"},
            ]

            # Simulate 429
            runtime.mark_failure("google/gemma-4-31b-it", Exception("HTTP 429 Rate limit exceeded"))

            self.assertIn("google/gemma-4-31b-it", runtime.state["model_cooldowns"])
            cooldown_until = runtime.state["model_cooldowns"]["google/gemma-4-31b-it"]
            self.assertGreater(cooldown_until, time.time())

            # While on cooldown, ordered_models must exclude it
            self.assertEqual(len(runtime.ordered_models(models)), 0)

    # -------------------------------------------------------------------------
    # Test 4: If one Stage 1 model fails, another viable model is attempted
    # -------------------------------------------------------------------------
    @patch("analyzer.llm.openrouter_client.OpenAI")
    def test_4_one_model_fails_another_viable_model_attempted(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_openai_cls.return_value = mock_client

        valid_choice = MagicMock()
        valid_choice.finish_reason = "stop"
        valid_choice.message.content = json.dumps({
            "relevance_score": 90,
            "career_tracks": ["cybersecurity"],
            "role_category": "Security",
            "seniority": "senior",
            "location_assessment": "valid",
            "summary": "Security Analyst",
            "why_relevant": ["Core security"],
            "concerns": [],
            "recommendation": "send_to_stage_2",
            "required_languages": ["English"],
            "preferred_languages": [],
        })
        valid_resp = MagicMock(choices=[valid_choice])

        # Model 1 throws a 500 API connection error, Model 2 succeeds
        mock_client.chat.completions.create.side_effect = [
            RuntimeError("Provider Connection Timed Out"),
            valid_resp,
        ]

        client = OpenRouterClient()
        with patch("analyzer.llm.stage1_runtime.LLM_RUNTIME_CONFIG", self.custom_runtime_config):
            runtime = Stage1Runtime()
            model_configs = [
                {"name": "google/gemma-4-31b-it", "structured_output": "json_schema"},
                {"name": "openai/gpt-4.1-mini", "structured_output": "json_schema"},
            ]

            result, used_model = client._generate_stage1_json(
                messages=[{"role": "user", "content": "test"}],
                schema={"type": "object"},
                model_configs=model_configs,
                runtime=runtime,
                max_requests=2,
            )

            self.assertEqual(used_model, "openai/gpt-4.1-mini")
            self.assertEqual(result["relevance_score"], 90)

    # -------------------------------------------------------------------------
    # Test 5: If all Stage 1 models are unavailable, job is NOT rejected
    # -------------------------------------------------------------------------
    @patch("analyzer.pipeline_runner.generate_daily_reports")
    @patch("analyzer.pipeline_runner.analyze_job_intelligence")
    def test_5_all_models_unavailable_job_not_rejected(self, mock_analyze, mock_reports):
        mock_analyze.side_effect = Stage1NoAvailableModels("No Stage 1 model is currently available.")

        self._seed_job(job_id=101, title="Embedded QA Engineer")

        runner = PipelineRunner(db_path=self.db_path)
        self.addCleanup(runner.close)
        summary = runner.run_full_pipeline(
            collect_jobs=False,
            max_stage1_batch=1,
            max_stage2_batch=1,
            max_stage3_batch=1,
            enable_layer2=False,
        )

        # Confirm job was NOT saved as rejected in job_ai_analysis
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            row = conn.execute("SELECT * FROM job_ai_analysis WHERE job_id = 101").fetchone()
            self.assertIsNone(row, "Job must not be persisted as rejected in job_ai_analysis on model unavailability")

        # Summary must NOT count it as rejected
        self.assertEqual(summary["stage1_evaluated"], 0)
        self.assertEqual(summary["phase1"]["stage1_rejected"], 0)
        self.assertEqual(summary["stage1_infrastructure_failures"], 1)

    # -------------------------------------------------------------------------
    # Test 6: Job with no available Stage 1 model remains retryable for a later run
    # -------------------------------------------------------------------------
    @patch("analyzer.pipeline_runner.generate_daily_reports")
    @patch("analyzer.pipeline_runner.analyze_job_intelligence")
    def test_6_no_available_model_job_remains_retryable(self, mock_analyze, mock_reports):
        mock_analyze.side_effect = Stage1JobRequestLimitReached("Stage 1 exhausted hard limit: 5/5")

        self._seed_job(job_id=202, title="Cloud Network Engineer")

        runner = PipelineRunner(db_path=self.db_path)
        self.addCleanup(runner.close)
        runner.run_full_pipeline(
            collect_jobs=False,
            max_stage1_batch=1,
            max_stage2_batch=1,
            max_stage3_batch=1,
            enable_layer2=False,
        )

        # In SQLite, the job must remain unanalyzed and queryable for future runs
        job_repo = JobRepository(str(self.db_path))
        unanalyzed = job_repo.get_unanalyzed_jobs()
        job_repo.close()

        unanalyzed_ids = [j["id"] for j in unanalyzed]
        self.assertIn(202, unanalyzed_ids, "Job must remain in unanalyzed pool for subsequent pipeline retries")

    # -------------------------------------------------------------------------
    # Test 7: Infrastructure failures are NOT counted as Stage 1 evaluated
    # -------------------------------------------------------------------------
    @patch("analyzer.pipeline_runner.generate_daily_reports")
    @patch("analyzer.pipeline_runner.analyze_job_intelligence")
    def test_7_infrastructure_failures_not_counted_as_evaluated(self, mock_analyze, mock_reports):
        self._seed_job(job_id=301, title="Job One")
        self._seed_job(job_id=302, title="Job Two")

        def side_effect(job):
            if job["id"] == 301:
                return {
                    "relevance_score": 80,
                    "career_tracks": ["telecom_ai"],
                    "role_category": "Engineering",
                    "seniority": "mid",
                    "location_assessment": "valid",
                    "summary": "Valid role",
                    "why_relevant": ["Relevant"],
                    "concerns": [],
                    "recommendation": "send_to_stage_2",
                    "required_languages": ["English"],
                    "preferred_languages": [],
                }
            raise Stage1NoAvailableModels("Models cooling down")

        mock_analyze.side_effect = side_effect

        runner = PipelineRunner(db_path=self.db_path)
        self.addCleanup(runner.close)
        summary = runner.run_full_pipeline(
            collect_jobs=False,
            max_stage1_batch=2,
            max_stage2_batch=1,
            max_stage3_batch=1,
            enable_layer2=False,
        )

        # Exactly 1 evaluated, exactly 1 infrastructure failure
        self.assertEqual(summary["stage1_evaluated"], 1)
        self.assertEqual(summary["phase1"]["stage1_evaluated"], 1)
        self.assertEqual(summary["stage1_infrastructure_failures"], 1)

    # -------------------------------------------------------------------------
    # Test 8: Infrastructure failures are NOT counted as Stage 1 rejected
    # -------------------------------------------------------------------------
    @patch("analyzer.pipeline_runner.generate_daily_reports")
    @patch("analyzer.pipeline_runner.analyze_job_intelligence")
    def test_8_infrastructure_failures_not_counted_as_rejected(self, mock_analyze, mock_reports):
        self._seed_job(job_id=401, title="Genuine Rejection")
        self._seed_job(job_id=402, title="Infrastructure Failure")

        def side_effect(job):
            if job["id"] == 401:
                return {
                    "relevance_score": 20,
                    "career_tracks": [],
                    "role_category": "Sales",
                    "seniority": "entry",
                    "location_assessment": "valid",
                    "summary": "Account Manager",
                    "why_relevant": [],
                    "concerns": ["Sales role"],
                    "recommendation": "reject",
                    "rejection_category": "wrong_function",
                    "required_languages": ["English"],
                    "preferred_languages": [],
                }
            raise Stage1NoAvailableModels("No models available")

        mock_analyze.side_effect = side_effect

        runner = PipelineRunner(db_path=self.db_path)
        self.addCleanup(runner.close)
        summary = runner.run_full_pipeline(
            collect_jobs=False,
            max_stage1_batch=2,
            max_stage2_batch=1,
            max_stage3_batch=1,
            enable_layer2=False,
        )

        # Exactly 1 genuine rejection, NOT 2
        self.assertEqual(summary["phase1"]["stage1_rejected"], 1)
        self.assertEqual(summary["stage1_infrastructure_failures"], 1)

    # -------------------------------------------------------------------------
    # Test 9: Infrastructure failures do not enter Stage 2 or Stage 3
    # -------------------------------------------------------------------------
    @patch("analyzer.pipeline_runner.generate_daily_reports")
    @patch("analyzer.pipeline_runner.analyze_job_intelligence")
    def test_9_infrastructure_failures_do_not_enter_stage2_or_stage3(self, mock_analyze, mock_reports):
        mock_analyze.side_effect = Stage1JobRequestLimitReached("Limit reached")

        self._seed_job(job_id=501, title="Stuck Job")

        runner = PipelineRunner(db_path=self.db_path)
        self.addCleanup(runner.close)
        runner.run_full_pipeline(
            collect_jobs=False,
            max_stage1_batch=1,
            max_stage2_batch=1,
            max_stage3_batch=1,
            enable_layer2=False,
        )

        cand_repo = CandidateJobRepository(str(self.db_path))
        s2_analysis = cand_repo.get_analysis_by_job_id(501)
        cand_repo.close()
        self.assertIsNone(s2_analysis, "Failed Stage 1 job must never enter candidate_job_analysis (Stage 2)")

        s3_repo = Stage3Repository(str(self.db_path))
        s3_dec = s3_repo.get_decision_by_job_id(501)
        s3_repo.close()
        self.assertIsNone(s3_dec, "Failed Stage 1 job must never enter job_stage3_analysis (Stage 3)")

        app_repo = ApplicationRepository(str(self.db_path))
        action_jobs = app_repo.get_action_queue()
        review_jobs = app_repo.get_needs_review_jobs()
        app_repo.close()
        self.assertNotIn(501, [j["id"] for j in action_jobs])
        self.assertNotIn(501, [j["id"] for j in review_jobs])

    # -------------------------------------------------------------------------
    # Test 10: Existing funnel accounting remains mathematically correct
    # -------------------------------------------------------------------------
    @patch("analyzer.pipeline_runner.generate_daily_reports")
    @patch("analyzer.pipeline_runner.analyze_job_intelligence")
    def test_10_funnel_accounting_remains_correct_with_infrastructure_failures(self, mock_analyze, mock_reports):
        # 10 new jobs: 3 pass, 3 reject, 4 fail infrastructure
        for i in range(1, 11):
            self._seed_job(job_id=600 + i, title=f"Job {i}")

        def side_effect(job):
            jid = job["id"]
            if jid in (601, 602, 603):
                return {
                    "relevance_score": 85,
                    "career_tracks": ["telecom_ai"],
                    "role_category": "Engineering",
                    "seniority": "mid",
                    "location_assessment": "valid",
                    "summary": f"Job {jid} pass",
                    "why_relevant": ["Matches"],
                    "concerns": [],
                    "recommendation": "send_to_stage_2",
                    "required_languages": ["English"],
                    "preferred_languages": [],
                }
            elif jid in (604, 605, 606):
                return {
                    "relevance_score": 30,
                    "career_tracks": [],
                    "role_category": "Legal",
                    "seniority": "mid",
                    "location_assessment": "valid",
                    "summary": f"Job {jid} reject",
                    "why_relevant": [],
                    "concerns": ["Legal role"],
                    "recommendation": "reject",
                    "rejection_category": "clearly_unrelated",
                    "required_languages": ["English"],
                    "preferred_languages": [],
                }
            else:
                raise Stage1NoAvailableModels(f"Model pool exhausted on job {jid}")

        mock_analyze.side_effect = side_effect

        runner = PipelineRunner(db_path=self.db_path)
        self.addCleanup(runner.close)
        summary = runner.run_full_pipeline(
            collect_jobs=False,
            max_stage1_batch=10,
            max_stage2_batch=10,
            max_stage3_batch=10,
            enable_layer2=False,
        )

        p1 = summary["phase1"]
        # Evaluated jobs = 3 passed + 3 rejected = 6
        self.assertEqual(p1["stage1_evaluated"], 6)
        self.assertEqual(p1["stage1_passed"], 3)
        self.assertEqual(p1["stage1_rejected"], 3)
        self.assertEqual(p1["stage1_infrastructure_failures"], 4)

        # Mathematical consistency equation:
        # total_attempted (10) = evaluated (6) + infrastructure_failures (4)
        total_attempted = p1["stage1_evaluated"] + p1["stage1_infrastructure_failures"]
        self.assertEqual(total_attempted, 10)
        self.assertEqual(p1["stage1_evaluated"], p1["stage1_passed"] + p1["stage1_rejected"])


if __name__ == "__main__":
    unittest.main()
