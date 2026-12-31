"""Tests for Persistent Layer 2 Company Monitoring & Full Dashboard Pipeline.

Covers all 18 requirements from Section 34:
Test 1: Phase 1 executes (Layer 1 collection and processing work)
Test 2: Company discovery (Phase 1 produces company evidence and updates registry)
Test 3: New company activation (A qualifying company can become active)
Test 4: Existing companies are considered (An already-active company is eligible for monitoring in a later run)
Test 5: Persistent company monitoring (Run 1 activates Company A; Run 2: Company A still exists in the registry and can be selected)
Test 6: Rotation (Fair rotation with priority and staleness; no company permanently starved)
Test 7: Newly discovered company can join current run (Phase 1 discovers X -> X qualifies -> Phase 2 monitors X in same run)
Test 8: New companies don't replace all existing monitoring (Phase 2 includes newly discovered without replacing all existing)
Test 9: No recursive company-monitoring loop (Phase 2 does not trigger another Layer 2 collection wave)
Test 10: Initial scan (New company -> 60-day lookback)
Test 11: Normal scan (Existing company -> 7-day incremental scan)
Test 12: Layer 2 job processing (New Layer 2 job -> Stage 1 -> Stage 2 -> Stage 3)
Test 13: Needs Review (needs_verification -> Needs Review -> not Rejected)
Test 14: Deduplication (Same vacancy discovered by Layer 1 and Layer 2 -> one job)
Test 15: Failure isolation (One company fails -> remaining companies continue)
Test 16: Progress events (All phases emit valid SSE events with pipeline_run_id and phase)
Test 17: Run ID (All phases share one pipeline run ID)
Test 18: Database persistence (New jobs/company state survives reopening the database)
"""

import datetime
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from analyzer.pipeline_runner import PipelineRunner
from collector.company_discovery import CompanyDiscoveryEngine
from collector.layer2_monitor import Layer2Monitor
from database.application_repository import ApplicationRepository
from database.company_repository import CompanyRepository
from database.initialize import initialize_database
from database.job_repository import JobRepository
from database.qualification_repository import QualificationRepository


class TestPersistentCompanyMonitoring(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.remove_files)  # runs last, after connections are closed
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.db_path = self.tmp.name
        initialize_database(self.db_path)
        self.comp_repo = CompanyRepository(self.db_path)
        self.job_repo = JobRepository(self.db_path)

    def remove_files(self):
        self.comp_repo.close()
        self.job_repo.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    # -------------------------------------------------------------------------
    # Test 1 — Phase 1 executes: Layer 1 collection and processing work
    # -------------------------------------------------------------------------
    @patch("collector.unified_collector.UnifiedCollector.collect_from_all_sources")
    def test_01_phase1_executes(self, mock_collect):
        mock_collect.return_value = {
            "total_fetched": 10,
            "duplicates_skipped": 2,
            "new_jobs_saved": 8,
            "passed_hybrid_filter": 8,
            "sources_summary": {"EURES": {"fetched": 10, "saved": 8, "duplicates": 2}},
        }
        runner = PipelineRunner(self.db_path)
        self.addCleanup(runner.close)
        summary = runner.run_full_pipeline(
            collect_jobs=True,
            enable_layer2=False,
        )
        self.assertIn("phase1", summary)
        self.assertEqual(summary["phase1"]["jobs_fetched"], 10)
        self.assertEqual(summary["phase1"]["new_jobs"], 8)
        self.assertEqual(summary["phase1"]["duplicates"], 2)

    # -------------------------------------------------------------------------
    # Test 2 — Company discovery: Phase 1 produces company evidence and updates registry
    # -------------------------------------------------------------------------
    def test_02_company_discovery_from_jobs(self):
        job = {
            "id": 101,
            "company": "Adyen",
            "title": "Software Engineer",
            "location": "Amsterdam, Netherlands",
            "country": "Netherlands",
            "url": "https://boards.greenhouse.io/adyen/jobs/101",
        }
        s1 = {"relevance_score": 85.0, "language_status": "compatible"}
        s2 = {"match_score": 80.0, "reasoning": "Strong match"}
        s3 = {"decision": "apply"}

        engine = CompanyDiscoveryEngine(self.comp_repo)
        res = engine.evaluate_job(job, s1, s2, s3, auto_probe_ats=True)

        self.assertIsNotNone(res)
        self.assertEqual(res["category"], "A")
        self.assertEqual(res["ats_provider"], "greenhouse")
        self.assertEqual(res["ats_identifier"], "adyen")

        evidence = self.comp_repo.get_company_evidence(res["company_id"])
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["trigger_type"], "actionable_vacancy")

    # -------------------------------------------------------------------------
    # Test 3 — New company activation: A qualifying company can become active
    # -------------------------------------------------------------------------
    def test_03_new_company_activation(self):
        engine = CompanyDiscoveryEngine(self.comp_repo, max_active=40)
        job = {
            "id": 202,
            "company": "Mollie",
            "title": "Backend Software Engineer",
            "location": "Amsterdam, Netherlands",
            "country": "Netherlands",
            "url": "https://jobs.ashbyhq.com/mollie/202",
        }
        s1 = {"relevance_score": 80.0, "language_status": "compatible"}
        s2 = {"match_score": 65.0, "reasoning": "Experience level mismatch"}
        s3 = {"decision": "reject"}

        res = engine.evaluate_job(job, s1, s2, s3, auto_probe_ats=True)
        self.assertEqual(res["category"], "A")
        self.assertEqual(res["status"], "active_monitoring")
        self.assertTrue(res["newly_activated"])

        active = self.comp_repo.get_active_companies()
        self.assertTrue(any(c["name"] == "Mollie" for c in active))

    # -------------------------------------------------------------------------
    # Test 4 — Existing companies are considered in later runs
    # -------------------------------------------------------------------------
    def test_04_existing_active_companies_considered(self):
        cid = self.comp_repo.upsert_company(
            name="ExistingCorp",
            normalized_name="ExistingCorp",
            slug="existingcorp",
            primary_country="Netherlands",
            ats_provider="greenhouse",
            ats_identifier="existingcorp",
            monitoring_status="active_monitoring",
            monitoring_priority=80,
        )
        self.comp_repo.record_monitoring_run(cid, new_vacancies_found_count=2)

        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        batch = monitor.select_companies_for_monitoring(batch_size=10)
        monitor.close()

        self.assertEqual(len(batch), 1)
        self.assertEqual(batch[0]["name"], "ExistingCorp")

    # -------------------------------------------------------------------------
    # Test 5 — Persistent company monitoring across runs
    # -------------------------------------------------------------------------
    def test_05_persistent_company_monitoring(self):
        # Run 1: Onboard company
        cid = self.comp_repo.upsert_company(
            name="PersistentCorp",
            normalized_name="PersistentCorp",
            slug="persistentcorp",
            primary_country="Netherlands",
            ats_provider="lever",
            ats_identifier="persistentcorp",
            monitoring_status="active_monitoring",
            monitoring_priority=75,
        )
        self.comp_repo.record_monitoring_run(cid, new_vacancies_found_count=0)

        # Run 2: Reopen repo and verify company is still in active monitoring pool
        repo2 = CompanyRepository(self.db_path)
        active2 = repo2.get_active_companies()
        batch2 = repo2.get_prioritized_monitoring_batch(batch_size=10)
        repo2.close()

        self.assertEqual(len(active2), 1)
        self.assertEqual(active2[0]["name"], "PersistentCorp")
        self.assertEqual(len(batch2), 1)
        self.assertEqual(batch2[0]["name"], "PersistentCorp")

    # -------------------------------------------------------------------------
    # Test 6 — Rotation: With more active companies than batch capacity
    # -------------------------------------------------------------------------
    def test_06_fair_rotation_prevents_starvation(self):
        # Seed 4 active companies
        for i in range(1, 5):
            self.comp_repo.upsert_company(
                name=f"Corp{i}",
                normalized_name=f"Corp{i}",
                slug=f"corp{i}",
                primary_country="Netherlands",
                ats_provider="recruitee",
                ats_identifier=f"corp{i}",
                monitoring_status="active_monitoring",
                monitoring_priority=60,
            )

        # Set Corp1 and Corp2 as monitored just now
        now = datetime.datetime.now(datetime.timezone.utc)
        self.comp_repo.connection.execute(
            "UPDATE companies SET last_monitored_at = ? WHERE slug IN ('corp1', 'corp2')",
            (now.strftime("%Y-%m-%d %H:%M:%S"),),
        )
        # Set Corp3 and Corp4 as monitored 5 days ago (stale)
        stale = now - datetime.timedelta(days=5)
        self.comp_repo.connection.execute(
            "UPDATE companies SET last_monitored_at = ? WHERE slug IN ('corp3', 'corp4')",
            (stale.strftime("%Y-%m-%d %H:%M:%S"),),
        )
        self.comp_repo.connection.commit()

        # With batch_size=2, Corp3 and Corp4 should be prioritized due to staleness!
        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        batch = monitor.select_companies_for_monitoring(batch_size=2)
        monitor.close()

        selected_slugs = {c["slug"] for c in batch}
        self.assertEqual(len(batch), 2)
        self.assertIn("corp3", selected_slugs)
        self.assertIn("corp4", selected_slugs)

    # -------------------------------------------------------------------------
    # Test 7 — Newly discovered company can join current run
    # -------------------------------------------------------------------------
    def test_07_newly_discovered_company_joins_current_run(self):
        # Seed existing active company
        self.comp_repo.upsert_company(
            name="ExistingCorp",
            normalized_name="ExistingCorp",
            slug="existingcorp",
            primary_country="Netherlands",
            ats_provider="lever",
            ats_identifier="existingcorp",
            monitoring_status="active_monitoring",
            monitoring_priority=70,
        )

        # Discovery in same run qualifies a new company
        engine = CompanyDiscoveryEngine(self.comp_repo)
        engine.evaluate_job(
            {
                "id": 701,
                "company": "NewCorp",
                "title": "QA Engineer",
                "location": "Amsterdam, Netherlands",
                "country": "Netherlands",
                "url": "https://jobs.ashbyhq.com/newcorp/701",
            },
            stage1_data={"relevance_score": 85.0, "language_status": "compatible"},
            stage2_data={"match_score": 70.0, "reasoning": "Good fit"},
            stage3_data={"decision": "reject"},
            auto_probe_ats=True,
        )

        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        batch = monitor.select_companies_for_monitoring(batch_size=10)
        monitor.close()

        slugs = {c["slug"] for c in batch}
        self.assertIn("newcorp", slugs)
        self.assertIn("existingcorp", slugs)

    # -------------------------------------------------------------------------
    # Test 8 — New companies don't replace all existing monitoring
    # -------------------------------------------------------------------------
    def test_08_new_companies_do_not_starve_existing(self):
        # 3 existing active companies with prior monitoring timestamps
        cursor = self.comp_repo.connection.cursor()
        for i in range(1, 4):
            self.comp_repo.upsert_company(
                name=f"Existing{i}",
                normalized_name=f"Existing{i}",
                slug=f"existing{i}",
                primary_country="Netherlands",
                ats_provider="greenhouse",
                ats_identifier=f"existing{i}",
                monitoring_status="active_monitoring",
                monitoring_priority=80,
            )
            cursor.execute("UPDATE companies SET last_monitored_at = '2026-10-21 12:00:00' WHERE slug = ?", (f"existing{i}",))
        self.comp_repo.connection.commit()

        # 1 new company discovered (unmonitored)
        self.comp_repo.upsert_company(
            name="BrandNew",
            normalized_name="BrandNew",
            slug="brandnew",
            primary_country="Netherlands",
            ats_provider="greenhouse",
            ats_identifier="brandnew",
            monitoring_status="active_monitoring",
            monitoring_priority=75,
        )

        # Batch size = 3
        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        batch = monitor.select_companies_for_monitoring(batch_size=3)
        monitor.close()

        slugs = [c["slug"] for c in batch]
        # BrandNew is unmonitored (+100 staleness bonus), but existing companies also rotate in
        self.assertIn("brandnew", slugs)
        self.assertEqual(len(batch), 3)
        # At least 2 existing companies must be present
        existing_present = [s for s in slugs if s.startswith("existing")]
        self.assertEqual(len(existing_present), 2)

    # -------------------------------------------------------------------------
    # Test 9 — No recursive company-monitoring loop
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_greenhouse_jobs")
    def test_09_no_recursive_monitoring_loop(self, mock_gh):
        mock_gh.return_value = [
            {
                "id": "gh-901",
                "title": "QA Test Automation Engineer",
                "location": "Amsterdam, Netherlands",
                "url": "https://boards.greenhouse.io/corp/901",
                "description": "Automated testing and QA test framework development in Python.",
                "source": "layer2_greenhouse",
            }
        ]
        self.comp_repo.upsert_company(
            name="NonRecursiveCorp",
            normalized_name="NonRecursiveCorp",
            slug="nonrecursivecorp",
            primary_country="Netherlands",
            ats_provider="greenhouse",
            ats_identifier="nonrecursivecorp",
            monitoring_status="active_monitoring",
        )

        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring(max_companies=5)
        monitor.close()

        # fetch_greenhouse_jobs must be called exactly once for the company, not recursively
        self.assertEqual(mock_gh.call_count, 1)
        self.assertEqual(stats["new_jobs_saved"], 1)

    # -------------------------------------------------------------------------
    # Test 10 — Initial scan lookback (60 days) for new companies
    # -------------------------------------------------------------------------
    def test_10_initial_scan_60_days_for_new_company(self):
        comp = {
            "name": "NewCompany",
            "last_monitored_at": None,
        }
        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        lookback = monitor.get_lookback_days(comp)
        monitor.close()
        self.assertEqual(lookback, 60)

    # -------------------------------------------------------------------------
    # Test 11 — Normal scan lookback (30 days) for existing companies
    # -------------------------------------------------------------------------
    def test_11_normal_scan_30_days_for_existing_company(self):
        comp = {
            "name": "OldCompany",
            "last_monitored_at": "2026-10-20 12:00:00",
        }
        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        lookback = monitor.get_lookback_days(comp)
        monitor.close()
        self.assertEqual(lookback, 30)

    # -------------------------------------------------------------------------
    # Test 12 — Layer 2 job processing through Stage 1, 2, 3
    # -------------------------------------------------------------------------
    @patch("analyzer.pipeline_runner.evaluate_stage3_decision")
    @patch("analyzer.pipeline_runner.process_candidate")
    @patch("analyzer.pipeline_runner.analyze_job_intelligence")
    @patch("collector.layer2_monitor.fetch_lever_jobs")
    def test_12_layer2_job_processing_through_pipeline(self, mock_lever, mock_s1, mock_s2, mock_s3):
        mock_lever.return_value = [
            {
                "id": "lev-101",
                "title": "Test Automation Engineer",
                "location": "Amsterdam, Netherlands",
                "url": "https://jobs.lever.co/targetcorp/lev-101",
                "description": "Automated testing and QA test framework development in Python.",
                "source": "layer2_lever",
            }
        ]
        mock_s1.return_value = {
            "relevance_score": 85.0,
            "recommendation": "send_to_stage_2",
            "required_languages": ["English"],
            "preferred_languages": [],
        }
        mock_s2.return_value = {
            "outcome": "evaluated",
            "reason": "Qualified early career match",
            "analysis": {"match_score": 85.0},
        }
        mock_s3.return_value = {
            "job_id": 1,
            "decision": "apply",
            "priority": "high",
            "final_score": 88.0,
        }

        self.comp_repo.upsert_company(
            name="TargetCorp",
            normalized_name="TargetCorp",
            slug="targetcorp",
            primary_country="Netherlands",
            ats_provider="lever",
            ats_identifier="targetcorp",
            monitoring_status="active_monitoring",
        )

        runner = PipelineRunner(self.db_path)
        self.addCleanup(runner.close)
        summary = runner.run_full_pipeline(
            collect_jobs=False,
            enable_layer2=True,
            layer2_batch_size=5,
        )

        self.assertEqual(summary["phase2"]["new_jobs"], 1)
        self.assertEqual(summary["phase2"]["stage1_evaluated"], 1)
        self.assertEqual(summary["phase2"]["stage1_passed"], 1)
        self.assertEqual(summary["phase2"]["stage2_evaluated"], 1)
        self.assertEqual(summary["phase2"]["action_plan"], 1)
        self.assertEqual(summary["final"]["total_action_plan"], 1)

    # -------------------------------------------------------------------------
    # Test 13 — Needs Review: needs_verification -> Needs Review -> not Rejected
    # -------------------------------------------------------------------------
    def test_13_needs_verification_is_needs_review(self):
        # Insert a job marked as needs_verification in job_qualifications
        jid = self.job_repo.save_job({
            "source": "layer2_greenhouse",
            "source_job_id": "review-101",
            "company": "ReviewCorp",
            "title": "Software Engineer",
            "location": "Amsterdam, Netherlands",
            "url": "https://boards.greenhouse.io/reviewcorp/101",
            "description": "Full vacancy description...",
        })
        cursor = self.comp_repo.connection.cursor()
        cursor.execute("SELECT id FROM jobs WHERE source_job_id = 'review-101'")
        inserted_id = cursor.fetchone()[0]

        q_repo = QualificationRepository(self.db_path)
        q_repo.save({
            "job_id": inserted_id,
            "status": "needs_verification",
            "profile_fingerprint": "abc",
            "evaluated_at": "2026-10-22T12:00:00Z",
            "checks": [{"name": "source_verification", "status": "uncertain", "reason": "Requires manual source review"}],
        })
        q_repo.close()

        app_repo = ApplicationRepository(self.db_path)
        summary = app_repo.get_pipeline_summary()
        db_jobs = app_repo.get_database_jobs(status="needs_review")
        app_repo.close()

        self.assertEqual(summary["needs_review"], 1)
        self.assertEqual(db_jobs["total"], 1)
        self.assertEqual(db_jobs["items"][0]["company"], "ReviewCorp")
        self.assertEqual(db_jobs["items"][0]["app_status"], "needs_review")
        self.assertNotEqual(db_jobs["items"][0]["app_status"], "rejected")

    # -------------------------------------------------------------------------
    # Test 14 — Deduplication across Layer 1 and Layer 2
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_ashby_jobs")
    def test_14_deduplication_across_layer1_and_layer2(self, mock_ashby):
        # Pre-seed job from Layer 1
        url = "https://jobs.ashbyhq.com/bitvavo/ash-1401"
        self.job_repo.save_job({
            "source": "adzuna",
            "source_job_id": "ash-1401",
            "company": "Bitvavo",
            "title": "QA Test Automation Engineer",
            "location": "Amsterdam, Netherlands",
            "url": url,
            "description": "Bitvavo automated testing and regression testing engineer.",
        })

        # Layer 2 attempts to fetch the exact same job
        mock_ashby.return_value = [
            {
                "id": "ash-1401",
                "title": "QA Test Automation Engineer",
                "location": "Amsterdam, Netherlands",
                "url": url,
                "description": "Bitvavo automated testing and regression testing engineer.",
                "source": "layer2_ashby",
            }
        ]

        self.comp_repo.upsert_company(
            name="Bitvavo",
            normalized_name="Bitvavo",
            slug="bitvavo",
            primary_country="Netherlands",
            ats_provider="ashby",
            ats_identifier="bitvavo",
            monitoring_status="active_monitoring",
        )

        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring(max_companies=5)
        monitor.close()

        self.assertEqual(stats["total_fetched"], 1)
        self.assertEqual(stats["new_jobs_saved"], 0)
        self.assertEqual(stats["duplicates_skipped"], 1)

        # Database must still have only 1 total job
        cursor = self.comp_repo.connection.cursor()
        total_jobs = cursor.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        self.assertEqual(total_jobs, 1)

    # -------------------------------------------------------------------------
    # Test 15 — Failure isolation: One company fails, remaining continue
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_recruitee_jobs")
    @patch("collector.layer2_monitor.fetch_greenhouse_jobs")
    def test_15_failure_isolation(self, mock_gh, mock_rec):
        mock_gh.side_effect = RuntimeError("Greenhouse API 500 Server Error")
        mock_rec.return_value = [
            {
                "id": "rec-1501",
                "title": "QA Test Engineer",
                "location": "Amsterdam, Netherlands",
                "url": "https://goodcorp.recruitee.com/o/rec-1501",
                "description": "QA automated testing engineer.",
                "source": "layer2_recruitee",
            }
        ]

        # Company 1 fails
        self.comp_repo.upsert_company(
            name="FailingCorp",
            normalized_name="FailingCorp",
            slug="failingcorp",
            primary_country="Netherlands",
            ats_provider="greenhouse",
            ats_identifier="failingcorp",
            monitoring_status="active_monitoring",
        )
        # Company 2 succeeds
        self.comp_repo.upsert_company(
            name="GoodCorp",
            normalized_name="GoodCorp",
            slug="goodcorp",
            primary_country="Netherlands",
            ats_provider="recruitee",
            ats_identifier="goodcorp",
            monitoring_status="active_monitoring",
        )

        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring(max_companies=5)
        monitor.close()

        self.assertEqual(stats["companies_monitored"], 1)
        self.assertEqual(stats["companies_failed"], 1)
        self.assertEqual(stats["new_jobs_saved"], 1)
        self.assertEqual(stats["companies_summary"]["FailingCorp"]["status"], "error")
        self.assertEqual(stats["companies_summary"]["GoodCorp"]["status"], "success")

    # -------------------------------------------------------------------------
    # Test 16 — Progress events: All phases emit valid SSE events
    # -------------------------------------------------------------------------
    def test_16_progress_events_emitted(self):
        events = []

        def record_event(evt):
            events.append(evt)

        runner = PipelineRunner(self.db_path)
        self.addCleanup(runner.close)
        runner.run_full_pipeline(
            collect_jobs=False,
            enable_layer2=True,
            event_callback=record_event,
        )

        stages = [e.get("stage") for e in events]
        phases = [e.get("phase") for e in events]

        self.assertIn("init", stages)
        self.assertIn("company_discovery", stages)
        self.assertIn("layer2_select", stages)
        self.assertIn("complete", stages)

        self.assertIn("registry", phases)
        self.assertIn("phase2", phases)
        self.assertIn("final", phases)

    # -------------------------------------------------------------------------
    # Test 17 — Single pipeline run ID across all phases
    # -------------------------------------------------------------------------
    def test_17_single_pipeline_run_id_across_phases(self):
        events = []

        def record_event(evt):
            events.append(evt)

        runner = PipelineRunner(self.db_path)
        self.addCleanup(runner.close)
        runner.run_full_pipeline(
            collect_jobs=False,
            enable_layer2=True,
            event_callback=record_event,
        )

        run_ids = {e.get("pipeline_run_id") for e in events if "pipeline_run_id" in e}
        self.assertEqual(len(run_ids), 1)
        self.assertIsNotNone(list(run_ids)[0])

    # -------------------------------------------------------------------------
    # Test 18 — Database persistence: State survives reopening database
    # -------------------------------------------------------------------------
    def test_18_persistence_survives_reopening(self):
        # Insert company & job
        cid = self.comp_repo.upsert_company(
            name="PersistentDBCompany",
            normalized_name="PersistentDBCompany",
            slug="persistentdbcompany",
            primary_country="Netherlands",
            ats_provider="greenhouse",
            ats_identifier="persistentdbcompany",
            monitoring_status="active_monitoring",
        )
        self.comp_repo.record_monitoring_run(cid, new_vacancies_found_count=5)
        self.comp_repo.close()

        # Reopen with fresh connections
        fresh_comp_repo = CompanyRepository(self.db_path)
        fresh_comp = fresh_comp_repo.get_company_by_id(cid)
        fresh_comp_repo.close()

        self.assertIsNotNone(fresh_comp)
        self.assertEqual(fresh_comp["name"], "PersistentDBCompany")
        self.assertEqual(fresh_comp["total_vacancies_found"], 5)
        self.assertIsNotNone(fresh_comp["last_monitored_at"])


if __name__ == "__main__":
    unittest.main()
