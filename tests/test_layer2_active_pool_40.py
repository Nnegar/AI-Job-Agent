"""Comprehensive Test Suite for Layer 2 40-Company Active Pool & Batch Limit Removal.

Tests all 13 specifications required by Section 27:
1. Test 1 — 33 active companies (33 monitored, 0 deferred)
2. Test 2 — 40 active companies (40 monitored, 0 deferred)
3. Test 3 — 41+ discovered companies (registry >= 41, active <= 40, all visible)
4. Test 4 — 33 active + 4 new qualified companies (active becomes 37)
5. Test 5 — 40 active + 5 new companies (active stays 40, pending becomes 5, all visible)
6. Test 6 — Pending promotion (active 39, pending > 0 -> best pending promoted to active 40)
7. Test 7 — All active companies run (40 active -> all 40 monitoring operations invoked)
8. Test 8 — No hidden batch limit (verify no 15-company execution cap remains)
9. Test 9 — Second consecutive run (two consecutive runs monitor all active companies without stale selection)
10. Test 10 — Public provider rate limiting (HTTP 429 on one provider doesn't stop others)
11. Test 11 — Same-run activation (Layer 1 discovers company under cap, immediately monitorable in Layer 2)
12. Test 12 — Registry persistence (companies outside active 40 remain persisted and visible)
13. Test 13 — last_monitored_at update rules (updated on success, not on failure)
"""

import datetime
import os
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from analyzer.pipeline_runner import PipelineRunner
from collector.company_discovery import CompanyDiscoveryEngine
from collector.company_normalizer import CompanyNormalizer
from collector.company_searcher import CompanyPublicSearcher
from collector.base_provider import Layer1Job, Layer1Provider
from collector.layer2_monitor import Layer2Monitor
from database.company_repository import (
    CompanyRepository,
    MAX_ACTIVE_COMPANIES,
    MONITORING_CAPABILITY_DIRECT_ATS,
    MONITORING_CAPABILITY_PUBLIC_SOURCE,
)
from database.job_repository import JobRepository
from database.sync_repository import SyncRepository


class TestLayer2ActivePool40(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.remove_files)  # runs last, after connections are closed
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_jobs.db"
        
        # Initialize database tables
        schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
        if schema_path.exists():
            with closing(sqlite3.connect(self.db_path)) as conn, conn:
                conn.executescript(schema_path.read_text(encoding="utf-8"))
        
        self.repo = CompanyRepository(str(self.db_path))

    def remove_files(self):
        self.repo.close()
        self.temp_dir.cleanup()

    def _add_company(
        self,
        name: str,
        country: str = "Netherlands",
        status: str = "active_monitoring",
        category: str = "A",
        ats_provider: str = "greenhouse",
        ats_identifier: str = "test",
        priority: int = 80,
    ) -> int:
        norm = CompanyNormalizer.normalize_name(name)
        slug = CompanyNormalizer.to_slug(name)
        return self.repo.upsert_company(
            name=name,
            normalized_name=norm,
            slug=slug,
            primary_country=country,
            monitoring_status=status,
            qualification_category=category,
            ats_provider=ats_provider,
            ats_identifier=ats_identifier,
            monitoring_priority=priority,
        )

    # -------------------------------------------------------------------------
    # Test 1 — 33 active companies
    # -------------------------------------------------------------------------
    def test_01_33_active_companies_monitoring(self):
        """Active = 33 -> 33 monitored, 0 deferred."""
        for i in range(1, 34):
            self._add_company(f"Company {i}", ats_identifier=f"comp_{i}")

        summary = self.repo.get_monitoring_status_summary()
        self.assertEqual(summary["active_count"], 33)
        self.assertEqual(summary["eligible_count"], 33)
        self.assertEqual(summary["selected_count"], 33)
        self.assertEqual(summary["deferred_count"], 0)
        self.assertEqual(len(summary["selected_companies"]), 33)
        self.assertEqual(len(summary["deferred_companies"]), 0)

    # -------------------------------------------------------------------------
    # Test 2 — 40 active companies
    # -------------------------------------------------------------------------
    def test_02_40_active_companies_monitoring(self):
        """Active = 40 -> 40 monitored, 0 deferred."""
        for i in range(1, 41):
            self._add_company(f"Employer {i}", ats_identifier=f"emp_{i}")

        summary = self.repo.get_monitoring_status_summary()
        self.assertEqual(summary["active_count"], 40)
        self.assertEqual(summary["eligible_count"], 40)
        self.assertEqual(summary["selected_count"], 40)
        self.assertEqual(summary["deferred_count"], 0)
        self.assertEqual(len(summary["selected_companies"]), 40)

    # -------------------------------------------------------------------------
    # Test 3 — 41+ discovered companies
    # -------------------------------------------------------------------------
    def test_03_41_discovered_companies_registry_persistence(self):
        """Registry can exceed 40, while active <= 40; all remain visible."""
        # 40 active
        for i in range(1, 41):
            self._add_company(f"ActiveCo {i}", status="active_monitoring", ats_identifier=f"act_{i}")
        # 10 pending/discovered
        for i in range(41, 51):
            self._add_company(f"PendingCo {i}", status="monitoring_candidate", ats_identifier=f"pen_{i}")

        stats = self.repo.get_stats()
        self.assertEqual(stats["total_companies"], 50)
        self.assertEqual(stats["active_monitoring_count"], 40)
        self.assertEqual(stats["candidates_count"], 10)

        summary = self.repo.get_monitoring_status_summary()
        self.assertEqual(summary["active_count"], 40)
        self.assertEqual(summary["selected_count"], 40)
        self.assertEqual(summary["pending_activation_count"], 10)
        self.assertEqual(summary["total_registry_count"], 50)

        # All 50 visible in paginated listing
        comps, total = self.repo.get_companies(limit=100)
        self.assertEqual(total, 50)
        self.assertEqual(len(comps), 50)

    # -------------------------------------------------------------------------
    # Test 4 — 33 active + 4 new qualified companies
    # -------------------------------------------------------------------------
    def test_04_activation_under_cap(self):
        """33 active + 4 new qualified companies -> active becomes 37."""
        for i in range(1, 34):
            self._add_company(f"ExistingCo {i}", status="active_monitoring")

        self.assertEqual(self.repo.count_active_companies(), 33)

        engine = CompanyDiscoveryEngine(self.repo, max_active=40)
        for i in range(1, 5):
            job = {
                "id": 100 + i,
                "company": f"NewQualifiedCo {i}",
                "country": "Netherlands",
                "title": f"DevOps Engineer {i}",
                "url": f"https://job-boards.greenhouse.io/newco{i}/jobs/{100+i}",
            }
            s1 = {"relevance_score": 85, "language_status": "compatible"}
            res = engine.evaluate_job(job, stage1_data=s1, auto_probe_ats=False)
            self.assertIsNotNone(res)
            self.assertEqual(res["status"], "active_monitoring")
            self.assertTrue(res["newly_activated"])

        self.assertEqual(self.repo.count_active_companies(), 37)
        summary = self.repo.get_monitoring_status_summary()
        self.assertEqual(summary["active_count"], 37)
        self.assertEqual(summary["selected_count"], 37)
        self.assertEqual(summary["deferred_count"], 0)

    # -------------------------------------------------------------------------
    # Test 5 — 40 active + 5 new companies
    # -------------------------------------------------------------------------
    def test_05_pool_full_queuing(self):
        """Active = 40 + 5 new qualified companies -> active stays 40, pending = 5."""
        for i in range(1, 41):
            self._add_company(f"FullCo {i}", status="active_monitoring")

        self.assertEqual(self.repo.count_active_companies(), 40)

        engine = CompanyDiscoveryEngine(self.repo, max_active=40)
        for i in range(1, 6):
            job = {
                "id": 200 + i,
                "company": f"OverflowCo {i}",
                "country": "Netherlands",
                "title": f"Security Engineer {i}",
                "url": f"https://jobs.lever.co/overflow{i}/{200+i}",
            }
            s1 = {"relevance_score": 90, "language_status": "compatible"}
            res = engine.evaluate_job(job, stage1_data=s1, auto_probe_ats=False)
            self.assertIsNotNone(res)
            # Must NOT be discarded, but queued as monitoring_candidate
            self.assertEqual(res["status"], "monitoring_candidate")
            self.assertFalse(res["newly_activated"])

        self.assertEqual(self.repo.count_active_companies(), 40)
        stats = self.repo.get_stats()
        self.assertEqual(stats["total_companies"], 45)
        self.assertEqual(stats["active_monitoring_count"], 40)
        self.assertEqual(stats["candidates_count"], 5)

        summary = self.repo.get_monitoring_status_summary()
        self.assertEqual(summary["active_count"], 40)
        self.assertEqual(summary["selected_count"], 40)
        self.assertEqual(summary["pending_activation_count"], 5)

    # -------------------------------------------------------------------------
    # Test 6 — Pending promotion
    # -------------------------------------------------------------------------
    def test_06_pending_promotion_when_slot_opens(self):
        """Active = 39, pending > 0 -> best pending promoted to active (active becomes 40)."""
        # Create 40 active
        active_ids = []
        for i in range(1, 41):
            cid = self._add_company(f"Corp {i}", priority=50)
            active_ids.append(cid)

        # Create 2 pending with different priorities
        p1 = self._add_company("PendingHigh", status="monitoring_candidate", priority=95)
        p2 = self._add_company("PendingLow", status="monitoring_candidate", priority=60)

        # One company becomes inactive (e.g. paused)
        self.repo.update_monitoring_status(active_ids[0], "paused")
        self.assertEqual(self.repo.count_active_companies(), 39)

        # Trigger deterministic promotion
        promoted = self.repo.promote_pending_to_active(max_active=40)
        self.assertEqual(len(promoted), 1)
        self.assertEqual(promoted[0]["id"], p1)  # Higher priority was promoted!
        self.assertEqual(self.repo.count_active_companies(), 40)

        # Verify PendingLow is still pending
        low_comp = self.repo.get_company_by_id(p2)
        self.assertEqual(low_comp["monitoring_status"], "monitoring_candidate")

    # -------------------------------------------------------------------------
    # Test 7 — All active companies run
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_greenhouse_jobs")
    def test_07_all_40_active_companies_run(self, mock_gh):
        """With 40 active companies, all 40 monitoring operations are executed."""
        mock_gh.return_value = []
        for i in range(1, 41):
            self._add_company(f"BatchCorp {i}", ats_provider="greenhouse", ats_identifier=f"corp_{i}")

        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring_batch()

        self.assertEqual(stats["active_count"], 40)
        self.assertEqual(stats["companies_selected"], 40)
        self.assertEqual(stats["companies_monitored"], 40)
        self.assertEqual(stats["deferred_count"], 0)
        self.assertEqual(mock_gh.call_count, 40)

    # -------------------------------------------------------------------------
    # Test 8 — No hidden batch limit
    # -------------------------------------------------------------------------
    def test_08_no_hidden_batch_limit(self):
        """Verify no 15-company execution cap exists in summary or batch selection."""
        for i in range(1, 35):
            self._add_company(f"LimitTestCo {i}", ats_identifier=f"lco_{i}")

        batch = self.repo.get_prioritized_monitoring_batch()
        self.assertEqual(len(batch), 34)  # All 34 returned, not 15!

        summary = self.repo.get_monitoring_status_summary()
        self.assertEqual(summary["selected_count"], 34)
        self.assertEqual(summary["deferred_count"], 0)

    # -------------------------------------------------------------------------
    # Test 9 — Second consecutive run
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_greenhouse_jobs")
    def test_09_second_consecutive_run_monitors_all(self, mock_gh):
        """Two consecutive runs monitor all 33 active companies, without repeating an old subset."""
        mock_gh.return_value = []
        for i in range(1, 34):
            self._add_company(f"DualRunCo {i}", ats_provider="greenhouse", ats_identifier=f"dco_{i}")

        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)

        # Run 1
        stats1 = monitor.run_monitoring_batch()
        self.assertEqual(stats1["companies_monitored"], 33)
        self.assertEqual(stats1["deferred_count"], 0)

        # Run 2 immediately
        stats2 = monitor.run_monitoring_batch()
        self.assertEqual(stats2["companies_monitored"], 33)
        self.assertEqual(stats2["deferred_count"], 0)
        self.assertEqual(mock_gh.call_count, 66)

    # -------------------------------------------------------------------------
    # Test 10 — Public provider rate limiting
    # -------------------------------------------------------------------------
    def test_10_public_provider_rate_limiting_isolation(self):
        """HTTP 429 on one provider marks it unavailable, but other companies continue."""
        mock_adzuna = MagicMock(spec=Layer1Provider)
        mock_adzuna.name = "Adzuna"
        mock_adzuna.enabled = True
        mock_adzuna.rate_limited = False
        mock_adzuna.search.side_effect = RuntimeError("HTTP 429 Too Many Requests")

        mock_arbeitnow = MagicMock(spec=Layer1Provider)
        mock_arbeitnow.name = "Arbeitnow"
        mock_arbeitnow.enabled = True
        mock_arbeitnow.rate_limited = False
        job1 = Layer1Job(
            title="Software Engineer",
            company="Company A",
            description="Python developer",
            country="Netherlands",
            city="Amsterdam",
            location_raw="Amsterdam, Netherlands",
            remote_type="hybrid",
            source="layer2_arbeitnow",
            source_job_id="arbeitnow_1",
            url="https://arbeitnow.com/jobs/1",
        )
        mock_arbeitnow.search.return_value = [job1]

        searcher = CompanyPublicSearcher(providers=[mock_adzuna, mock_arbeitnow])

        comp_a = {"id": 1, "name": "Company A", "primary_country": "Netherlands"}
        res_a = searcher.search_company(comp_a)

        # Adzuna should have hit 429 and set rate_limited = True
        self.assertTrue(mock_adzuna.rate_limited)
        self.assertEqual(res_a["provider_stats"]["adzuna"]["status"], "rate-limited / temporarily unavailable")
        # Arbeitnow should still have succeeded!
        self.assertEqual(res_a["provider_stats"]["arbeitnow"]["status"], "active")
        self.assertEqual(len(res_a["validated_jobs"]), 1)

        # Now test Company B: Adzuna should be skipped immediately without raising
        comp_b = {"id": 2, "name": "Company B", "primary_country": "Netherlands"}
        res_b = searcher.search_company(comp_b)
        self.assertEqual(res_b["provider_stats"]["adzuna"]["status"], "rate-limited / temporarily unavailable")

    # -------------------------------------------------------------------------
    # Test 11 — Same-run activation
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_greenhouse_jobs")
    def test_11_same_run_activation(self, mock_gh):
        """Layer 1 discovers a company under cap; Layer 2 immediately monitors it in the same run."""
        mock_gh.return_value = []
        # Start with 20 active companies
        for i in range(1, 21):
            self._add_company(f"InitCo {i}", ats_identifier=f"ico_{i}")

        self.assertEqual(self.repo.count_active_companies(), 20)

        # Layer 1 discovers 2 new qualified companies
        engine = CompanyDiscoveryEngine(self.repo, max_active=40)
        for i in range(1, 3):
            job = {
                "id": 500 + i,
                "company": f"SameRunCo {i}",
                "country": "Netherlands",
                "title": f"Security Analyst {i}",
                "url": f"https://job-boards.greenhouse.io/samerun{i}/jobs/{500+i}",
            }
            s1 = {"relevance_score": 88, "language_status": "compatible"}
            engine.evaluate_job(job, stage1_data=s1, auto_probe_ats=False)

        # Active count should now be 22
        self.assertEqual(self.repo.count_active_companies(), 22)

        # When Layer 2 executes, it monitors all 22!
        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring_batch()
        self.assertEqual(stats["active_count"], 22)
        self.assertEqual(stats["companies_monitored"], 22)

    # -------------------------------------------------------------------------
    # Test 12 — Registry persistence
    # -------------------------------------------------------------------------
    def test_12_registry_persistence_outside_active_40(self):
        """Companies outside the active 40 are never deleted or ignored."""
        # 40 active
        for i in range(1, 41):
            self._add_company(f"PersistActive {i}", status="active_monitoring")

        # 15 candidates
        for i in range(1, 16):
            self._add_company(f"PersistCandidate {i}", status="monitoring_candidate")

        stats = self.repo.get_stats()
        self.assertEqual(stats["total_companies"], 55)
        self.assertEqual(stats["active_monitoring_count"], 40)
        self.assertEqual(stats["candidates_count"], 15)

        # Verify candidate records remain intact in DB
        cand = self.repo.get_company_by_slug("persistcandidate-1")
        self.assertIsNotNone(cand)
        self.assertEqual(cand["monitoring_status"], "monitoring_candidate")

    # -------------------------------------------------------------------------
    # Test 13 — last_monitored_at update rules
    # -------------------------------------------------------------------------
    @patch("collector.layer2_monitor.fetch_greenhouse_jobs")
    def test_13_last_monitored_at_updated_only_on_success(self, mock_gh):
        """Successful monitoring updates last_monitored_at; failure does not."""
        cid_succ = self._add_company("SuccessCorp", ats_provider="greenhouse", ats_identifier="succ")
        cid_fail = self._add_company("FailCorp", ats_provider="greenhouse", ats_identifier="fail")

        def side_effect(token, *args, **kwargs):
            if token == "fail":
                raise RuntimeError("Greenhouse API 500")
            return []

        mock_gh.side_effect = side_effect

        monitor = Layer2Monitor(self.db_path)
        self.addCleanup(monitor.close)
        stats = monitor.run_monitoring_batch()

        self.assertEqual(stats["companies_monitored"], 1)
        self.assertEqual(stats["companies_failed"], 1)

        succ_co = self.repo.get_company_by_id(cid_succ)
        fail_co = self.repo.get_company_by_id(cid_fail)

        self.assertIsNotNone(succ_co["last_monitored_at"])
        self.assertIsNone(fail_co["last_monitored_at"])


if __name__ == "__main__":
    unittest.main()
