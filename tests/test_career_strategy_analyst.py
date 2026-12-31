#!/usr/bin/env python3
"""
Regression and Integration Tests for AI Career & Application Strategy Analyst.

Verifies:
1. Import and Interface: AICareerAnalyst can be imported and exposes expected methods.
2. Layer 1 compilation: Compiles deterministic market context across canonical tracks.
3. Empty/Small dataset safety: Does not crash on zero analyzed roles or missing tracks.
4. Layer 2 execution & persistence: Processes LLM analysis and persists to career_strategy_analysis.
5. Persistence & reload: Saved analysis is retrieved by get_latest_analysis and get_history.
6. Failure handling: Upstream LLM failure raises meaningful error without corrupting data.
7. Strict isolation: Running strategic analysis does NOT alter job states, stage decisions, or action plan.
8. Dashboard API endpoints: /api/market/career-strategy/latest, /history, and /refresh operate cleanly.
"""

import json
import os
from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from analyzer.market.career_analyst import (
    AICareerAnalyst,
    CANONICAL_TRACKS,
    CAREER_STRATEGY_SCHEMA,
)
from database.application_repository import ApplicationRepository
from database.career_strategy_repository import CareerStrategyRepository
from database.market_intelligence_repository import MarketIntelligenceRepository

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def get_mock_strategic_analysis():
    return {
        "recommendation": {
            "primary_track": "quality_engineering",
            "secondary_track": "telecom_ai",
            "confidence": "high",
            "primary_track_rationale": "Quality Engineering shows highest match score and conversion rate.",
            "secondary_track_rationale": "Telecom AI directly leverages the networking background and monitoring experience.",
            "tracks_to_maintain": ["cybersecurity", "applied_ai"],
            "tracks_to_deprioritize": ["embedded_iot"],
            "deprioritize_rationale": "Low conversion and high skill gaps in embedded systems.",
        },
        "track_comparison": [
            {
                "track": "quality_engineering",
                "display_name": "Quality Engineering & Automation",
                "market_opportunity": "Solid volume with high interview conversion",
                "current_fit": "Strong existing QA skills",
                "avg_match_score": 71.4,
                "shortlist_rate": "44.0%",
                "skill_gaps": "Playwright, advanced CI/CD",
                "transition_difficulty": "Low",
                "strategic_recommendation": "Primary focus for immediate applications",
            },
            {
                "track": "telecom_ai",
                "display_name": "Telecom AI / Network Intelligence",
                "market_opportunity": "Growing demand for network intelligence",
                "current_fit": "Direct telecommunications alignment",
                "avg_match_score": 67.6,
                "shortlist_rate": "36.4%",
                "skill_gaps": "Production ML pipelines",
                "transition_difficulty": "Low to Moderate",
                "strategic_recommendation": "Strong secondary focus",
            },
            {
                "track": "cybersecurity",
                "display_name": "Cybersecurity / Network Security",
                "market_opportunity": "Highest role volume",
                "current_fit": "Moderate QA security alignment",
                "avg_match_score": 63.1,
                "shortlist_rate": "20.5%",
                "skill_gaps": "Zero Trust, SIEM tools",
                "transition_difficulty": "Moderate",
                "strategic_recommendation": "Maintain opportunistic applications",
            },
            {
                "track": "applied_ai",
                "display_name": "Applied AI & Data",
                "market_opportunity": "Moderate volume",
                "current_fit": "Developing data foundation",
                "avg_match_score": 52.2,
                "shortlist_rate": "7.5%",
                "skill_gaps": "LLM fine-tuning, RAG frameworks",
                "transition_difficulty": "High",
                "strategic_recommendation": "Maintain for skill growth",
            },
            {
                "track": "embedded_iot",
                "display_name": "Embedded Systems & IoT",
                "market_opportunity": "Lowest volume and conversion",
                "current_fit": "Low hardware/C fit",
                "avg_match_score": 53.3,
                "shortlist_rate": "0.0%",
                "skill_gaps": "RTOS, C/C++ firmware",
                "transition_difficulty": "High",
                "strategic_recommendation": "Deprioritize for now",
            },
        ],
        "application_strategy": {
            "allocation": [
                {"track": "quality_engineering", "recommended_percentage": 50, "focus": "Lead with automation & QA"},
                {"track": "telecom_ai", "recommended_percentage": 30, "focus": "Target network intelligence"},
                {"track": "cybersecurity", "recommended_percentage": 15, "focus": "Select security QA roles"},
                {"track": "applied_ai", "recommended_percentage": 5, "focus": "Opportunistic AI roles"},
            ],
            "guidance": "Prioritize quality over volume; customize cover letters emphasizing Python testing and protocol mastery.",
        },
        "skill_strategy": {
            "highest_impact_skills": [
                {
                    "skill": "Machine Learning",
                    "market_demand": "High (30.8%)",
                    "candidate_status": "Developing",
                    "tracks_helped": ["applied_ai", "telecom_ai"],
                    "strategic_value": "Bridges telecom background to AI roles",
                    "why_it_matters": "Enables higher-tier roles in telecom intelligence",
                },
                {
                    "skill": "Zero Trust",
                    "market_demand": "High (39.1%)",
                    "candidate_status": "Gap",
                    "tracks_helped": ["cybersecurity"],
                    "strategic_value": "Closes top gap in security postings",
                    "why_it_matters": "Directly required by Cloudflare and Datadog",
                },
            ],
        },
        "what_changed": {
            "has_previous_analysis": False,
            "summary": "Baseline strategic analysis established.",
            "track_changes": "None (initial run)",
            "market_changes": "None (initial run)",
            "skill_priority_changes": "None (initial run)",
        },
        "confidence_and_limitations": {
            "confidence_level": "high",
            "sample_size_notes": "Analysis based on verified opportunities in European target markets.",
            "limitations": [
                "Early-stage pipeline data with limited interview outcome samples.",
                "Regional hiring patterns may vary between Netherlands and UK.",
            ],
        },
    }


class TestAICareerAnalyst(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_jobs.db"

        # Initialize schema
        schema_path = PROJECT_ROOT / "database" / "schema.sql"
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.executescript(schema_path.read_text(encoding="utf-8"))

        # Seed test data across tracks
        self._seed_database()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _seed_database(self):
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            # 5 jobs across different tracks
            conn.execute(
                """
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url, description, posted_at)
                VALUES
                (1, 'greenhouse', 'src1', 'Cloudflare', 'Security QA Engineer', 'Amsterdam, Netherlands', 'https://example.com/1', 'Python and security testing', '2026-10-20'),
                (2, 'greenhouse', 'src2', 'Datadog', 'Telecom AI Engineer', 'Amsterdam, Netherlands', 'https://example.com/2', '5G protocol intelligence and Python', '2026-10-21'),
                (3, 'lever', 'src3', 'Canonical', 'Test Automation Engineer', 'Remote, Netherlands', 'https://example.com/3', 'Python pytest and automation', '2026-10-22'),
                (4, 'ashby', 'src4', 'Elastic', 'Data Engineer', 'Utrecht, Netherlands', 'https://example.com/4', 'Data pipelines and AI models', '2026-10-22'),
                (5, 'arbeitnow', 'src5', 'Rivian', 'Embedded Firmware Engineer', 'Eindhoven, Netherlands', 'https://example.com/5', 'C/C++ firmware and RTOS', '2026-10-23')
                """
            )

            # Stage 2 candidate analysis
            conn.execute(
                """
                INSERT INTO candidate_job_analysis (job_id, match_score, technical_fit_score, career_growth_score, primary_track)
                VALUES
                (1, 65, 60, 70, 'cybersecurity'),
                (2, 75, 70, 80, 'telecom_ai'),
                (3, 85, 80, 85, 'quality_engineering'),
                (4, 50, 45, 60, 'applied_ai'),
                (5, 40, 35, 45, 'embedded_iot')
                """
            )

            # Stage 3 decisions
            conn.execute(
                """
                INSERT INTO job_stage3_analysis (job_id, decision, priority, final_score, application_method, readiness, decision_reasons)
                VALUES
                (1, 'manual_review', 'medium', 65.0, 'ats_portal', 'ready', '["Moderate match"]'),
                (2, 'apply', 'high', 75.0, 'ats_portal', 'ready', '["High match"]'),
                (3, 'apply', 'high', 85.0, 'ats_portal', 'ready', '["Strong fit"]'),
                (4, 'skip', 'low', 50.0, 'ats_portal', 'ready', '["Low fit"]'),
                (5, 'skip', 'low', 40.0, 'ats_portal', 'ready', '["Low fit"]')
                """
            )

            # Skills
            conn.execute(
                """
                INSERT INTO job_market_skills (job_id, skill_name, category, is_gap)
                VALUES
                (1, 'Python', 'programming', 0),
                (1, 'Zero Trust', 'security', 1),
                (2, 'Python', 'programming', 0),
                (2, '5G', 'networking_telecom', 0),
                (3, 'Python', 'programming', 0),
                (3, 'Playwright', 'quality_testing', 1)
                """
            )

    # -------------------------------------------------------------------------
    # Test 1: Import and Public Interface
    # -------------------------------------------------------------------------
    def test_1_import_and_public_interface(self):
        from analyzer.market.career_analyst import AICareerAnalyst

        analyst = AICareerAnalyst(db_path=self.db_path)
        self.assertTrue(hasattr(analyst, "compile_market_context"))
        self.assertTrue(hasattr(analyst, "generate_strategic_analysis"))
        self.assertTrue(hasattr(analyst, "close"))
        analyst.close()

    # -------------------------------------------------------------------------
    # Test 2: Layer 1 Deterministic Market Context Compilation
    # -------------------------------------------------------------------------
    def test_2_compile_market_context(self):
        analyst = AICareerAnalyst(db_path=self.db_path)
        ctx = analyst.compile_market_context()
        analyst.close()

        self.assertEqual(ctx["total_analyzed_roles"], 5)
        self.assertEqual(len(ctx["track_metrics"]), 5)

        # Verify tracks match canonical taxonomy
        tracks = [m["track"] for m in ctx["track_metrics"]]
        for t in CANONICAL_TRACKS:
            self.assertIn(t, tracks)

        # Check Quality Engineering metrics
        qe = next(m for m in ctx["track_metrics"] if m["track"] == "quality_engineering")
        self.assertEqual(qe["volume"], 1)
        self.assertEqual(qe["shortlisted_to_apply"], 1)
        self.assertEqual(qe["shortlist_conversion_rate_pct"], 100.0)
        self.assertEqual(qe["avg_match_score"], 85.0)

        # Check Cybersecurity metrics
        sec = next(m for m in ctx["track_metrics"] if m["track"] == "cybersecurity")
        self.assertEqual(sec["volume"], 1)
        self.assertEqual(sec["manual_review_count"], 1)
        self.assertEqual(sec["shortlisted_to_apply"], 0)

    # -------------------------------------------------------------------------
    # Test 3: Empty Database Safety (No Division by Zero)
    # -------------------------------------------------------------------------
    def test_3_empty_database_safety(self):
        empty_db = Path(self.temp_dir.name) / "empty.db"
        schema_path = PROJECT_ROOT / "database" / "schema.sql"
        with closing(sqlite3.connect(empty_db)) as conn, conn:
            conn.executescript(schema_path.read_text(encoding="utf-8"))

        analyst = AICareerAnalyst(db_path=empty_db)
        ctx = analyst.compile_market_context()
        analyst.close()

        self.assertEqual(ctx["total_analyzed_roles"], 0)
        for m in ctx["track_metrics"]:
            self.assertEqual(m["volume"], 0)
            self.assertEqual(m["share_of_analyzed_roles_pct"], 0.0)
            self.assertEqual(m["shortlist_conversion_rate_pct"], 0.0)
            self.assertEqual(m["avg_match_score"], 0.0)

    # -------------------------------------------------------------------------
    # Test 4: Layer 2 AI Strategic Analysis Execution & Persistence
    # -------------------------------------------------------------------------
    def test_4_generate_strategic_analysis_persists_record(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = (
            get_mock_strategic_analysis(),
            "openai/gpt-4.1-mini",
        )

        analyst = AICareerAnalyst(db_path=self.db_path, client=mock_client)
        res = analyst.generate_strategic_analysis()
        analyst.close()

        self.assertIn("id", res)
        self.assertIn("generated_at", res)
        self.assertEqual(res["model"], "openai/gpt-4.1-mini")
        self.assertEqual(res["primary_track"], "quality_engineering")
        self.assertEqual(res["secondary_track"], "telecom_ai")

        # Verify saved in career_strategy_analysis table
        strat_repo = CareerStrategyRepository(str(self.db_path))
        latest = strat_repo.get_latest_analysis()
        strat_repo.close()

        self.assertIsNotNone(latest)
        self.assertEqual(latest["id"], res["id"])
        self.assertEqual(latest["analysis"]["recommendation"]["primary_track"], "quality_engineering")

    # -------------------------------------------------------------------------
    # Test 5: Persistence and Reload (Survives Refresh & Retrieval)
    # -------------------------------------------------------------------------
    def test_5_persisted_analysis_reloadable_after_reinitialization(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = (
            get_mock_strategic_analysis(),
            "openai/gpt-4.1-mini",
        )

        # Generate once
        analyst1 = AICareerAnalyst(db_path=self.db_path, client=mock_client)
        first_run = analyst1.generate_strategic_analysis()
        analyst1.close()

        # Reopen repository fresh
        strat_repo = CareerStrategyRepository(str(self.db_path))
        latest = strat_repo.get_latest_analysis()
        history = strat_repo.get_history()
        strat_repo.close()

        self.assertIsNotNone(latest)
        self.assertEqual(latest["id"], first_run["id"])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["primary_track"], "quality_engineering")

    # -------------------------------------------------------------------------
    # Test 6: Failure Handling (LLM API Failure)
    # -------------------------------------------------------------------------
    def test_6_upstream_failure_does_not_corrupt_data(self):
        mock_client = MagicMock()
        mock_client.generate_json.side_effect = RuntimeError("OpenRouter 429: Rate Limit Exceeded")

        analyst = AICareerAnalyst(db_path=self.db_path, client=mock_client)
        with self.assertRaises(RuntimeError) as ctx:
            analyst.generate_strategic_analysis()
        self.assertIn("429", str(ctx.exception))
        analyst.close()

        # Confirm no record was added
        strat_repo = CareerStrategyRepository(str(self.db_path))
        latest = strat_repo.get_latest_analysis()
        strat_repo.close()
        self.assertIsNone(latest)

        # Confirm existing tables are untouched
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            job_count = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            self.assertEqual(job_count, 5)

    # -------------------------------------------------------------------------
    # Test 7: Strict Isolation from Job Funnel
    # -------------------------------------------------------------------------
    def test_7_running_market_intelligence_does_not_modify_jobs_or_funnel(self):
        # Snapshot state before
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            jobs_before = conn.execute("SELECT id, title FROM jobs ORDER BY id").fetchall()
            s1_before = conn.execute("SELECT id, job_id, primary_track FROM candidate_job_analysis ORDER BY id").fetchall()
            s3_before = conn.execute("SELECT id, job_id, decision FROM job_stage3_analysis ORDER BY id").fetchall()

        app_repo = ApplicationRepository(str(self.db_path))
        action_before = [j["id"] for j in app_repo.get_action_queue()]
        app_repo.close()

        # Run analysis
        mock_client = MagicMock()
        mock_client.generate_json.return_value = (
            get_mock_strategic_analysis(),
            "openai/gpt-4.1-mini",
        )
        analyst = AICareerAnalyst(db_path=self.db_path, client=mock_client)
        analyst.generate_strategic_analysis()
        analyst.close()

        # Snapshot state after
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            jobs_after = conn.execute("SELECT id, title FROM jobs ORDER BY id").fetchall()
            s1_after = conn.execute("SELECT id, job_id, primary_track FROM candidate_job_analysis ORDER BY id").fetchall()
            s3_after = conn.execute("SELECT id, job_id, decision FROM job_stage3_analysis ORDER BY id").fetchall()

        app_repo = ApplicationRepository(str(self.db_path))
        action_after = [j["id"] for j in app_repo.get_action_queue()]
        app_repo.close()

        self.assertEqual(jobs_before, jobs_after, "jobs table was modified by Market Intelligence!")
        self.assertEqual(s1_before, s1_after, "candidate_job_analysis was modified by Market Intelligence!")
        self.assertEqual(s3_before, s3_after, "job_stage3_analysis was modified by Market Intelligence!")
        self.assertEqual(action_before, action_after, "Action Plan queue was modified by Market Intelligence!")

    # -------------------------------------------------------------------------
    # Test 8: Dashboard API Routes
    # -------------------------------------------------------------------------
    def test_8_dashboard_api_routes(self):
        # Save a strategy first
        mock_client = MagicMock()
        mock_client.generate_json.return_value = (
            get_mock_strategic_analysis(),
            "openai/gpt-4.1-mini",
        )
        analyst = AICareerAnalyst(db_path=self.db_path, client=mock_client)
        saved = analyst.generate_strategic_analysis()
        analyst.close()

        from scripts.serve_dashboard import DashboardHandler

        # Test latest route
        handler = MagicMock()
        handler.db_path = str(self.db_path)
        captured = {}

        def mock_send_json(data, status_code=200):
            captured["data"] = data
            captured["code"] = status_code

        handler._send_json = mock_send_json

        handler.path = "/api/market/career-strategy/latest"
        DashboardHandler.do_GET(handler)
        self.assertIn("latest_analysis", captured["data"])
        self.assertEqual(captured["data"]["latest_analysis"]["id"], saved["id"])

        # Test history route
        handler.path = "/api/market/career-strategy/history"
        DashboardHandler.do_GET(handler)
        self.assertIn("history", captured["data"])
        self.assertEqual(len(captured["data"]["history"]), 1)

        # Test specific ID route
        handler.path = f"/api/market/career-strategy/{saved['id']}"
        DashboardHandler.do_GET(handler)
        self.assertIn("analysis_record", captured["data"])
        self.assertEqual(captured["data"]["analysis_record"]["id"], saved["id"])

    # -------------------------------------------------------------------------
    # Test 9: Dashboard POST Refresh Route
    # -------------------------------------------------------------------------
    @patch("analyzer.market.career_analyst.AICareerAnalyst")
    def test_9_dashboard_post_refresh_route(self, mock_analyst_cls):
        mock_instance = MagicMock()
        mock_analyst_cls.return_value = mock_instance
        mock_instance.generate_strategic_analysis.return_value = {
            "id": 42,
            "generated_at": "2026-10-23T12:00:00Z",
            "model": "openai/gpt-4.1-mini",
            "analysis": get_mock_strategic_analysis(),
        }

        from scripts.serve_dashboard import DashboardHandler
        handler = MagicMock()
        handler.db_path = str(self.db_path)
        handler.path = "/api/market/career-strategy/refresh"
        handler._generate_reports = MagicMock()

        captured = {}
        def mock_send_json(data, status_code=200):
            captured["data"] = data
            captured["code"] = status_code
        handler._send_json = mock_send_json

        DashboardHandler.do_POST(handler)

        self.assertEqual(captured["code"], 200)
        self.assertTrue(captured["data"]["success"])
        self.assertEqual(captured["data"]["id"], 42)
        handler._generate_reports.assert_called_once()
        mock_instance.close.assert_called_once()


    # -------------------------------------------------------------------------
    # Test 10: Population Reconciliation & No Hardcoded 279
    # -------------------------------------------------------------------------
    def test_10_market_intelligence_population_reconciliation(self):
        from reports.daily_report_generator import (
            build_career_strategy_html,
            generate_html_report,
            generate_markdown_report,
        )
        from analyzer.market.market_analyzer import MarketAnalyzer

        # Verify MarketAnalyzer report compilation on test db
        ma = MarketAnalyzer(self.db_path)
        market_rep = ma.get_market_intelligence_report()
        ma.close()

        stats = {
            "total_jobs": 10,
            "stage1_total": 8,
            "stage1_passed": 5,
            "stage2_total": 5,
            "shortlist_total": 2,
            "drafts_total": 1,
            "app_statuses": {},
        }

        # Check empty strategy card uses dynamic roles text
        empty_html = build_career_strategy_html(None, total_roles=stats["stage2_total"])
        self.assertNotIn("279", empty_html)
        self.assertIn("5 analyzed roles", empty_html)

        # Check full html report
        html = generate_html_report(
            date_str="2026-10-23",
            stats=stats,
            action_jobs=[],
            pipeline_jobs=[],
            all_db_jobs=[],
            pipeline_summary={},
            market=market_rep,
            latest_strategy={"id": 1, "generated_at": "2026-10-23T12:00:00Z", "analysis": get_mock_strategic_analysis()},
        )
        self.assertNotIn("279 analyzed", html)
        self.assertNotIn("279 verified", html)
        self.assertIn("Directly aggregated from SQLite facts across 5 candidate-evaluated opportunities", html)
        self.assertIn("🎯 Most Requested Skills", html)
        self.assertIn("Share of jobs that ask for each skill, out of jobs with at least one recognized skill.", html)

        # Check markdown report
        md = generate_markdown_report(
            date_str="2026-10-23",
            stats=stats,
            action_jobs=[],
            pipeline_jobs=[],
            pipeline_summary={},
            market=market_rep,
        )
        self.assertNotIn("279 analyzed", md)
        self.assertIn("Skill Demand in Indexed Jobs", md)

    # -------------------------------------------------------------------------
    # Test 11: Auto-Indexing & Actionable Blueprints
    # -------------------------------------------------------------------------
    def test_11_market_analyzer_auto_indexing_and_blueprints(self):
        from analyzer.market.market_analyzer import MarketAnalyzer, _generate_recommendation

        # Check specific demonstration blueprints for top recurring skills
        top_skills = [
            "Zero Trust / Network Security",
            "Zero Trust",
            "REST APIs",
            "Git",
            "Rust",
            "Routing & Switching",
            "Threat Detection & Incident Response",
            "CI/CD",
            "Go (Golang)",
        ]
        for skill in top_skills:
            rec = _generate_recommendation(skill, "technical")
            self.assertFalse(
                rec.startswith("Build a small, documented GitHub demonstration project showcasing practical usage"),
                f"Skill '{skill}' fell back to generic blueprint!",
            )
            self.assertGreater(len(rec), 30)

        # Verify auto-indexing executes inside get_market_intelligence_report
        ma = MarketAnalyzer(self.db_path)
        with patch.object(ma, "index_all_analyzed_jobs", wraps=ma.index_all_analyzed_jobs) as mock_index:
            rep = ma.get_market_intelligence_report()
            mock_index.assert_called_once_with(force=False)
            self.assertIn("high_roi_skills_to_learn", rep)
            self.assertIn("skill_demand", rep)
        ma.close()


if __name__ == "__main__":
    unittest.main()
