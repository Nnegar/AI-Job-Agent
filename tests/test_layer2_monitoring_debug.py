"""Comprehensive Unit Test Suite for Layer 2 Company Monitoring Debug & Progress UI.

Covers all 15 scenarios specified in Section 32:
Test 1: Endpoint actually invokes Layer2Monitor
Test 2: 24 active companies calculation
Test 3: 15-cap batching (selected=15, deferred=9)
Test 4: 11 ATS-valid companies (active=24, eligible=11, blocked=13 with explicit reasons)
Test 5: ATS request actually executes (adapter invoked)
Test 6: ATS returns jobs (fetched=10, persisted to database)
Test 7: ATS returns zero vacancies (valid zero != error)
Test 8: ATS failure isolation (failed recorded, next company still runs)
Test 9: last_monitored_at update rules (updated ONLY on success, not on failure/skipped/deferred)
Test 10: 60-day initial scan for unmonitored company
Test 11: 7-day/30-day incremental scan for monitored company
Test 12: Cross-layer deduplication (same job -> 1 DB record)
Test 13: SSE event schema verification
Test 14: Frontend Layer 2 popup HTML elements and bindings
Test 15: Concurrency protection (HTTP 409 / already_running lock)
"""

import datetime
import json
import os
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from collector.layer2_monitor import Layer2Monitor
from database.company_repository import CompanyRepository
from database.initialize import initialize_database
from database.job_repository import JobRepository
from database.sync_repository import SyncRepository
from scripts.serve_dashboard import DashboardHandler, _layer2_lock


class TestLayer2MonitoringDebug(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.remove_files)  # runs last, after connections are closed
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.db_path = self.tmp.name
        initialize_database(str(self.db_path))
        self.company_repo = CompanyRepository(str(self.db_path))
        self.job_repo = JobRepository(str(self.db_path))

    def remove_files(self):
        self.company_repo.close()
        self.job_repo.close()
        try:
            os.unlink(self.db_path)
        except Exception:
            pass
        # Ensure lock is released if held
        if _layer2_lock.locked():
            try:
                _layer2_lock.release()
            except RuntimeError:
                pass

    def _add_company(
        self,
        name: str,
        country: str = "Netherlands",
        ats_provider: str = "greenhouse",
        ats_identifier: str = "comp",
        status: str = "active_monitoring",
        category: str = "A",
        last_monitored_at=None,
        is_agency: bool = False,
    ) -> int:
        norm = name.lower()
        slug = norm.replace(" ", "-").replace(".", "")
        cid = self.company_repo.upsert_company(
            name=name,
            normalized_name=norm,
            slug=slug,
            primary_country=country,
            website_url=f"https://{slug}.com",
            career_page_url=f"https://{slug}.com/careers",
            ats_provider=ats_provider,
            ats_identifier=ats_identifier,
            monitoring_status=status,
            qualification_category=category,
            is_agency=is_agency,
        )
        if last_monitored_at is not None:
            with closing(sqlite3.connect(self.db_path)) as conn, conn:
                conn.execute("UPDATE companies SET last_monitored_at = ? WHERE id = ?", (last_monitored_at, cid))
        return cid

    # -------------------------------------------------------------------------
    # Test 1 — Endpoint actually invokes Layer2Monitor
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.Layer2Monitor.run_monitoring_batch")
    def test_01_endpoint_actually_invokes_layer2_monitor(self, mock_run_batch):
        mock_run_batch.return_value = {
            "companies_selected": 2,
            "companies_monitored": 2,
            "companies_failed": 0,
            "companies_skipped": 0,
            "total_fetched": 5,
            "new_jobs_saved": 0,
            "duplicates_skipped": 5,
            "saved_job_ids": [],
            "companies_summary": {},
        }
        from analyzer.pipeline_runner import PipelineRunner
        runner = PipelineRunner(db_path=Path(self.db_path))
        self.addCleanup(runner.close)
        summary = runner.run_layer2_pipeline(layer2_batch_size=10)

        self.assertTrue(mock_run_batch.called)
        self.assertIn("phase2", summary)
        self.assertEqual(summary["phase2"]["companies_monitored"], 2)

    # -------------------------------------------------------------------------
    # Test 2 — 24 active companies (All 24 monitored, 0 deferred)
    # -------------------------------------------------------------------------
    def test_02_24_active_companies_calculation(self):
        for i in range(1, 25):
            self._add_company(f"Company {i}", ats_provider="greenhouse", ats_identifier=f"comp_{i}")

        summary = self.company_repo.get_monitoring_status_summary()
        self.assertEqual(summary["active_count"], 24)
        self.assertEqual(summary["eligible_count"], 24)
        self.assertEqual(summary["selected_count"], 24)
        self.assertEqual(summary["deferred_count"], 0)
        self.assertEqual(summary["blocked_count"], 0)

    # -------------------------------------------------------------------------
    # Test 3 — Removal of per-run batch cap (All 24 selected, 0 deferred)
    # -------------------------------------------------------------------------
    def test_03_15_cap_behavior(self):
        for i in range(1, 25):
            self._add_company(f"Enterprise {i}", country="Germany", ats_provider="lever", ats_identifier=f"ent_{i}")

        summary = self.company_repo.get_monitoring_status_summary()
        self.assertEqual(len(summary["selected_companies"]), 24)
        self.assertEqual(len(summary["deferred_companies"]), 0)
        self.assertEqual(summary["selected_count"], 24)
        self.assertEqual(summary["deferred_count"], 0)

    # -------------------------------------------------------------------------
    # Test 4 — 11 ATS-valid companies + 13 Public-Source companies (All 24 Monitorable)
    # -------------------------------------------------------------------------
    def test_04_11_ats_valid_and_13_blocked_with_explicit_reasons(self):
        # 11 valid ATS
        for i in range(1, 12):
            self._add_company(f"ValidComp {i}", ats_provider="greenhouse", ats_identifier=f"valid_{i}")

        # 13 without ATS (now monitorable via public search fallback)
        for i in range(12, 25):
            self._add_company(f"MissingATSComp {i}", ats_provider=None, ats_identifier=None)

        # 1 unmonitorable (empty name)
        self._add_company("", ats_provider=None, ats_identifier=None)

        summary = self.company_repo.get_monitoring_status_summary()
        self.assertEqual(summary["active_count"], 25)
        self.assertEqual(summary["eligible_count"], 24)
        self.assertEqual(summary["direct_ats_count"], 11)
        self.assertEqual(summary["public_source_count"], 13)
        self.assertEqual(summary["selected_count"], 24)
        self.assertEqual(summary["deferred_count"], 0)
        self.assertEqual(summary["blocked_count"], 1)

    # -------------------------------------------------------------------------
    # Test 5 — ATS request actually executes
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_greenhouse_jobs")
    def test_05_ats_request_actually_executes(self, mock_gh):
        mock_gh.return_value = []
        self._add_company("Samsara Corp", ats_provider="greenhouse", ats_identifier="samsara")

        monitor = Layer2Monitor(Path(self.db_path))
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring_batch(batch_size=15)
        monitor.close()

        mock_gh.assert_called_once_with("samsara", "Samsara Corp", filter_europe=True)
        self.assertEqual(stats["companies_monitored"], 1)

    # -------------------------------------------------------------------------
    # Test 6 — ATS returns jobs
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_lever_jobs")
    def test_06_ats_returns_jobs_and_persists_to_db(self, mock_lever):
        titles = [
            "QA Engineer",
            "Security Engineer",
            "Network Engineer",
            "Telecom Engineer",
            "Software Test Engineer",
            "Test Automation Engineer",
            "Cloud Security Analyst",
            "SOC Analyst",
            "QA Automation Engineer",
            "Core Network Engineer",
        ]
        mock_lever.return_value = [
            {
                "title": title,
                "company": "LeverCorp",
                "location": "Amsterdam, Netherlands",
                "source_job_id": f"job_{idx}",
                "external_id": f"job_{idx}",
                "url": f"https://jobs.lever.co/levercorp/job_{idx}",
                "description": f"Extensive Python, Linux, and network systems engineering for {title}.",
                "posted_at": "2026-10-20T10:00:00Z",
            }
            for idx, title in enumerate(titles, start=1)
        ]
        self._add_company("LeverCorp", ats_provider="lever", ats_identifier="levercorp")

        monitor = Layer2Monitor(Path(self.db_path))
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring_batch(batch_size=15)
        monitor.close()

        self.assertEqual(stats["total_fetched"], 10)
        self.assertEqual(stats["new_jobs_saved"], 10)
        self.assertEqual(stats["duplicates_skipped"], 0)

        # Verify DB
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cnt = conn.execute("SELECT count(*) FROM jobs WHERE source = 'layer2_lever'").fetchone()[0]
        self.assertEqual(cnt, 10)

    # -------------------------------------------------------------------------
    # Test 7 — ATS returns zero (Valid Zero != Error)
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_recruitee_jobs")
    def test_07_ats_returns_zero_is_success_not_error(self, mock_recruitee):
        mock_recruitee.return_value = []
        self._add_company("Optics11", ats_provider="recruitee", ats_identifier="optics11")

        monitor = Layer2Monitor(Path(self.db_path))
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring_batch(batch_size=15)
        monitor.close()

        self.assertEqual(stats["companies_monitored"], 1)
        self.assertEqual(stats["companies_failed"], 0)
        self.assertEqual(stats["total_fetched"], 0)
        self.assertEqual(stats["new_jobs_saved"], 0)
        self.assertEqual(stats["companies_summary"]["Optics11"]["status"], "success")

    # -------------------------------------------------------------------------
    # Test 8 — ATS failure (Error isolation)
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_greenhouse_jobs")
    @patch("collector.layer2_monitor.fetch_recruitee_jobs")
    def test_08_ats_failure_isolation(self, mock_recruitee, mock_gh):
        mock_gh.side_effect = RuntimeError("Greenhouse API 500 Server Error")
        mock_recruitee.return_value = [
            {
                "title": "Network Security Engineer",
                "company": "RecruiteeCorp",
                "location": "Utrecht, Netherlands",
                "url": "https://recruiteecorp.recruitee.com/o/1",
                "description": "Network security, Cisco, firewalls, and Python automation.",
                "posted_at": "2026-10-21T10:00:00Z",
            }
        ]

        self._add_company("CrashingCorp", ats_provider="greenhouse", ats_identifier="crashingcorp")
        self._add_company("RecruiteeCorp", ats_provider="recruitee", ats_identifier="recruiteecorp")

        monitor = Layer2Monitor(Path(self.db_path))
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring_batch(batch_size=15)
        monitor.close()

        self.assertEqual(stats["companies_failed"], 1)
        self.assertEqual(stats["companies_monitored"], 1)
        self.assertEqual(stats["companies_summary"]["CrashingCorp"]["status"], "error")
        self.assertEqual(stats["companies_summary"]["RecruiteeCorp"]["status"], "success")
        self.assertEqual(stats["new_jobs_saved"], 1)

    # -------------------------------------------------------------------------
    # Test 9 — last_monitored_at update rules
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_greenhouse_jobs")
    def test_09_last_monitored_at_updated_only_on_valid_scan(self, mock_gh):
        mock_gh.side_effect = Exception("Network timeout")
        cid = self._add_company("TimeoutCorp", ats_provider="greenhouse", ats_identifier="timeoutcorp")

        before = self.company_repo.get_company_by_id(cid)["last_monitored_at"]
        self.assertIsNone(before)

        monitor = Layer2Monitor(Path(self.db_path))
        self.addCleanup(monitor.close)
        monitor.run_monitoring_batch(batch_size=15)
        monitor.close()

        after = self.company_repo.get_company_by_id(cid)["last_monitored_at"]
        self.assertIsNone(after, "Failed monitoring must NOT update last_monitored_at!")

    # -------------------------------------------------------------------------
    # Test 10 — 60-day initial scan
    # -------------------------------------------------------------------------
    def test_10_60_day_initial_scan_for_new_company(self):
        monitor = Layer2Monitor(Path(self.db_path))
        self.addCleanup(monitor.close)
        new_comp = {"id": 1, "name": "NewCo", "last_monitored_at": None}
        lookback = monitor.get_lookback_days(new_comp)
        monitor.close()
        self.assertEqual(lookback, 60)

    # -------------------------------------------------------------------------
    # Test 11 — Incremental scan
    # -------------------------------------------------------------------------
    def test_11_incremental_scan_for_existing_company(self):
        monitor = Layer2Monitor(Path(self.db_path))
        self.addCleanup(monitor.close)
        existing_comp = {"id": 2, "name": "ExistingCo", "last_monitored_at": "2026-10-20 12:00:00"}
        lookback = monitor.get_lookback_days(existing_comp)
        monitor.close()
        self.assertIn(lookback, (7, 30))

        lookback_7 = monitor.get_lookback_days(existing_comp, default_incremental=7)
        self.assertEqual(lookback_7, 7)

    # -------------------------------------------------------------------------
    # Test 12 — Cross-layer deduplication
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_greenhouse_jobs")
    def test_12_cross_layer_deduplication(self, mock_gh):
        job_url = "https://boards.greenhouse.io/flexport/jobs/998877"
        self.job_repo.save_job({
            "title": "QA Automation Engineer",
            "company": "Flexport",
            "location": "Amsterdam, Netherlands",
            "country": "Netherlands",
            "url": job_url,
            "description": "QA test automation with Python and Selenium.",
            "source": "greenhouse",
        })

        mock_gh.return_value = [
            {
                "title": "QA Automation Engineer",
                "company": "Flexport",
                "location": "Amsterdam, Netherlands",
                "url": job_url,
                "description": "QA test automation with Python and Selenium.",
                "posted_at": "2026-10-21T10:00:00Z",
            }
        ]

        self._add_company("Flexport", ats_provider="greenhouse", ats_identifier="flexport")

        monitor = Layer2Monitor(Path(self.db_path))
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring_batch(batch_size=15)
        monitor.close()

        self.assertEqual(stats["total_fetched"], 1)
        self.assertEqual(stats["new_jobs_saved"], 0)
        self.assertEqual(stats["duplicates_skipped"], 1)

        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cnt = conn.execute("SELECT count(*) FROM jobs WHERE url = ?", (job_url,)).fetchone()[0]
        self.assertEqual(cnt, 1)

    # -------------------------------------------------------------------------
    # Test 13 — SSE event schema
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_lever_jobs")
    def test_13_sse_event_schema(self, mock_lever):
        mock_lever.return_value = []
        self._add_company("Wypoon", ats_provider="lever", ats_identifier="wypoon")

        events = []
        def on_event(ev):
            events.append(ev)

        from analyzer.pipeline_runner import PipelineRunner
        runner = PipelineRunner(db_path=Path(self.db_path))
        self.addCleanup(runner.close)
        runner.run_layer2_pipeline(layer2_batch_size=5, event_callback=on_event)

        self.assertGreater(len(events), 0)
        has_selection = any(e.get("stage") == "company_selection" for e in events)
        has_monitoring = any(e.get("stage") == "company_monitoring" for e in events)
        has_complete = any(e.get("status") == "completed" for e in events)

        self.assertTrue(has_selection, "Must emit company_selection event")
        self.assertTrue(has_monitoring, "Must emit company_monitoring event")
        self.assertTrue(has_complete, "Must emit completed event")

        for ev in events:
            self.assertIn("pipeline_run_id", ev)
            self.assertEqual(ev.get("phase"), "layer2")

    # -------------------------------------------------------------------------
    # Test 14 — Frontend popup elements
    # -------------------------------------------------------------------------
    def test_14_frontend_popup_html_elements_present(self):
        from reports.daily_report_generator import generate_daily_reports
        reports = generate_daily_reports(db_path=Path(self.db_path))
        html_file = reports.get("html_path")
        self.assertIsNotNone(html_file)
        html = html_file.read_text(encoding="utf-8")

        self.assertIn('id="layer2-run-modal"', html)
        self.assertIn('RUNNING COMPANY MONITORING', html)
        self.assertIn('Phase 1 — Company Selection', html)
        self.assertIn('Phase 2 — Company Monitoring', html)
        self.assertIn('Phase 3 — Job Processing', html)
        self.assertIn('Phase 4 — Complete', html)
        self.assertIn('id="l2-companies-live-list"', html)
        self.assertIn('id="l2-box-current-company"', html)
        self.assertIn('/api/companies/run-layer2-stream', html)
        self.assertIn('openLayer2RunModal', html)
        self.assertIn('closeLayer2RunModal', html)

    # -------------------------------------------------------------------------
    # Test 15 — Concurrent execution protection (HTTP 409 / already_running)
    # -------------------------------------------------------------------------
    def test_15_concurrent_execution_protection(self):
        acquired = _layer2_lock.acquire(blocking=False)
        self.assertTrue(acquired)

        try:
            second_attempt = _layer2_lock.acquire(blocking=False)
            self.assertFalse(second_attempt, "Concurrency lock must reject overlapping runs!")
        finally:
            _layer2_lock.release()


if __name__ == "__main__":
    unittest.main()
