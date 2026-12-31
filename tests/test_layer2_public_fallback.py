"""Unit and Integration Tests for Layer 2 Public-Source Fallback Company Monitoring.

Tests:
1. Company identity validation (matching, slug, substrings, domain).
2. Agency rejection and false-positive prevention.
3. Unknown employer validation rules.
4. Monitoring capability classification (direct_ats_monitorable, public_source_monitorable, both, not_monitorable).
5. Public search execution and provenance tagging.
6. Layer2Monitor dual-path batch execution and metrics reconciliation.
"""

import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import MagicMock, patch

from collector.base_provider import Layer1Job, Layer1Provider
from collector.company_searcher import CompanyPublicSearcher, validate_company_job
from collector.layer2_monitor import Layer2Monitor
from database.company_repository import (
    CompanyRepository,
    MONITORING_CAPABILITY_BOTH,
    MONITORING_CAPABILITY_DIRECT_ATS,
    MONITORING_CAPABILITY_NOT_MONITORABLE,
    MONITORING_CAPABILITY_PUBLIC_SOURCE,
)
from database.job_repository import JobRepository


class MockProvider(Layer1Provider):
    def __init__(self, name: str, jobs: list = None, enabled: bool = True):
        super().__init__(name=name, enabled=enabled)
        self._jobs = jobs or []

    def search(self, keywords: str, country: str, max_results: int = 15, **kwargs):
        return self._jobs


class TestLayer2PublicFallback(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.remove_files)  # runs last, after connections are closed
        self.test_dir = Path("tests/fixtures_runtime/test_l2_fallback")
        self.test_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.test_dir / "test_jobs.db"
        if self.db_path.exists():
            self.db_path.unlink()

        # Initialize schema
        schema_path = Path("database/schema.sql")
        conn = sqlite3.connect(self.db_path)
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.close()

        self.comp_repo = CompanyRepository(str(self.db_path))
        self.job_repo = JobRepository(str(self.db_path))

    def remove_files(self):
        self.comp_repo.close()
        self.job_repo.close()
        if self.db_path.exists():
            self.db_path.unlink()

    def test_01_company_identity_validation_exact_and_slug(self):
        """Tests that normalized and slug matching validates authentic company postings."""
        target_company = {
            "id": 1,
            "name": "Eurofiber",
            "primary_country": "Netherlands",
            "website_url": "https://www.eurofiber.com",
        }

        # Exact match
        job1 = Layer1Job(
            title="Senior Network Engineer",
            company="Eurofiber",
            description="Working at Eurofiber in Maarssen",
            country="Netherlands",
            city="Maarssen",
            location_raw="Maarssen, Utrecht, Netherlands",
            remote_type="hybrid",
            source="test",
            source_job_id="1",
            url="https://example.com/job1",
        )
        is_valid, reason = validate_company_job(job1, target_company)
        self.assertTrue(is_valid, f"Expected valid, got: {reason}")

        # Legal suffix variation: 'Eurofiber B.V.' matches 'Eurofiber'
        job2 = Layer1Job(
            title="DevOps Engineer",
            company="Eurofiber B.V.",
            description="Platform engineer role",
            country="Netherlands",
            city="Utrecht",
            location_raw="Utrecht, Netherlands",
            remote_type="hybrid",
            source="test",
            source_job_id="2",
            url="https://example.com/job2",
        )
        is_valid2, reason2 = validate_company_job(job2, target_company)
        self.assertTrue(is_valid2, f"Expected valid, got: {reason2}")

    def test_02_agency_rejection(self):
        """Tests that staffing and recruitment agencies are strictly rejected."""
        target_company = {
            "id": 1,
            "name": "Eurofiber",
            "primary_country": "Netherlands",
        }

        # Agency posting on behalf of client
        job_agency = Layer1Job(
            title="Network Engineer for Eurofiber",
            company="Hays",
            description="Our client Eurofiber is looking for a network engineer in Amsterdam",
            country="Netherlands",
            city="Amsterdam",
            location_raw="Amsterdam, Netherlands",
            remote_type="on-site",
            source="test",
            source_job_id="3",
            url="https://example.com/job3",
        )
        is_valid, reason = validate_company_job(job_agency, target_company)
        self.assertFalse(is_valid)
        self.assertIn("agency", reason.lower())

    def test_03_false_positive_rejection(self):
        """Tests that unrelated companies mentioning target words are rejected."""
        target_company = {
            "id": 2,
            "name": "TOPIC Embedded Systems",
            "primary_country": "Netherlands",
        }

        # Google job mentioning 'topic modeling'
        job_false = Layer1Job(
            title="Machine Learning Engineer - Topic Modeling",
            company="Google",
            description="NLP research at Google",
            country="Netherlands",
            city="Amsterdam",
            location_raw="Amsterdam, Netherlands",
            remote_type="hybrid",
            source="test",
            source_job_id="4",
            url="https://example.com/job4",
        )
        is_valid, reason = validate_company_job(job_false, target_company)
        self.assertFalse(is_valid)
        self.assertIn("mismatch", reason.lower())

    def test_04_country_mismatch_rejection(self):
        """Tests that postings outside the target country are rejected."""
        target_company = {
            "id": 3,
            "name": "ABC Netherlands",
            "primary_country": "Netherlands",
        }

        # Job explicitly in Germany
        job_de = Layer1Job(
            title="Software Engineer",
            company="ABC Netherlands",
            description="Software engineer role in Munich",
            country="Germany",
            city="Munich",
            location_raw="Munich, Germany",
            remote_type="on-site",
            source="test",
            source_job_id="5",
            url="https://example.com/job5",
        )
        is_valid, reason = validate_company_job(job_de, target_company)
        self.assertFalse(is_valid)
        self.assertIn("location mismatch", reason.lower())

    def test_05_unknown_employer_handling(self):
        """Tests that unknown employer items are validated only with explicit verification."""
        target_company = {
            "id": 4,
            "name": "Eurofiber",
            "primary_country": "Netherlands",
            "website_url": "https://www.eurofiber.com",
        }

        # Verified in text
        job_unknown_good = Layer1Job(
            title="IT Teamlead Supportdesk",
            company="Unknown Employer",
            description="Eurofiber logoEurofiber logo IT Teamlead supportdesk Maarssen, NL",
            country="Netherlands",
            city="Maarssen",
            location_raw="Maarssen, Netherlands",
            remote_type="hybrid",
            source="test",
            source_job_id="6",
            url="https://example.com/job6",
        )
        is_valid, reason = validate_company_job(job_unknown_good, target_company)
        self.assertTrue(is_valid, f"Expected verified in description, got: {reason}")

        # Unknown employer with no mention of target company
        job_unknown_bad = Layer1Job(
            title="Glasvezelmonteur",
            company="Unknown Employer",
            description="Ben jij een ervaren glasvezelmonteur die zelfstandig aan de slag kan",
            country="Netherlands",
            city="Utrecht",
            location_raw="Utrecht, Netherlands",
            remote_type="on-site",
            source="test",
            source_job_id="7",
            url="https://example.com/job7",
        )
        is_valid_bad, reason_bad = validate_company_job(job_unknown_bad, target_company)
        self.assertFalse(is_valid_bad)

    def test_06_monitoring_capability_classification(self):
        """Tests that CompanyRepository correctly distinguishes monitoring capabilities."""
        # Company with direct ATS
        c1 = {"name": "Adyen", "ats_provider": "greenhouse", "ats_identifier": "adyen", "is_agency": 0}
        cap1 = CompanyRepository.determine_monitoring_capability(c1)
        self.assertEqual(cap1, MONITORING_CAPABILITY_DIRECT_ATS)

        # Company with ATS and previous vacancies -> both
        c2 = {"name": "Spotify", "ats_provider": "lever", "ats_identifier": "spotify", "total_vacancies_found": 5, "is_agency": 0}
        cap2 = CompanyRepository.determine_monitoring_capability(c2)
        self.assertEqual(cap2, MONITORING_CAPABILITY_BOTH)

        # Company without ATS -> public_source_monitorable
        c3 = {"name": "Eurofiber", "ats_provider": None, "ats_identifier": None, "is_agency": 0}
        cap3 = CompanyRepository.determine_monitoring_capability(c3)
        self.assertEqual(cap3, MONITORING_CAPABILITY_PUBLIC_SOURCE)

        # Agency -> not_monitorable
        c4 = {"name": "Hays", "ats_provider": None, "ats_identifier": None, "is_agency": 1}
        cap4 = CompanyRepository.determine_monitoring_capability(c4)
        self.assertEqual(cap4, MONITORING_CAPABILITY_NOT_MONITORABLE)

    def test_07_status_summary_does_not_block_companies_without_ats(self):
        """Tests that get_monitoring_status_summary considers public-source companies eligible."""
        self.comp_repo.upsert_company(
            name="Eurofiber",
            normalized_name="eurofiber",
            slug="eurofiber",
            primary_country="Netherlands",
            monitoring_status="active_monitoring",
            ats_provider=None,
            ats_identifier=None,
        )
        self.comp_repo.upsert_company(
            name="Adyen",
            normalized_name="adyen",
            slug="adyen",
            primary_country="Netherlands",
            monitoring_status="active_monitoring",
            ats_provider="greenhouse",
            ats_identifier="adyen",
        )

        summary = self.comp_repo.get_monitoring_status_summary(batch_size=10)
        self.assertEqual(summary["active_count"], 2)
        self.assertEqual(summary["eligible_count"], 2)
        self.assertEqual(summary["direct_ats_count"], 1)
        self.assertEqual(summary["public_source_count"], 1)
        self.assertEqual(summary["blocked_count"], 0)
        self.assertEqual(len(summary["selected_companies"]), 2)

    def test_08_public_searcher_and_provenance(self):
        """Tests CompanyPublicSearcher attaches full provenance to discovered jobs."""
        test_job = Layer1Job(
            title="Senior Network Engineer",
            company="Eurofiber",
            description="Core IP backbone engineering",
            country="Netherlands",
            city="Maarssen",
            location_raw="Maarssen, Netherlands",
            remote_type="hybrid",
            source="adzuna",
            source_job_id="li_101",
            url="https://www.adzuna.nl/details/101",
        )
        mock_provider = MockProvider("Adzuna", jobs=[test_job])
        searcher = CompanyPublicSearcher(providers=[mock_provider])

        company = {"id": 10, "name": "Eurofiber", "primary_country": "Netherlands"}
        res = searcher.search_company(company)

        self.assertEqual(res["total_raw"], 1)
        self.assertEqual(res["total_validated"], 1)
        val_job = res["validated_jobs"][0]

        # Verify strict provenance
        self.assertEqual(val_job["source_layer"], "layer2")
        self.assertEqual(val_job["monitoring_method"], "public_company_search")
        self.assertEqual(val_job["provider"], "adzuna")
        self.assertEqual(val_job["company_id"], 10)
        self.assertEqual(val_job["company"], "Eurofiber")
        self.assertEqual(val_job["source"], "layer2_adzuna")

    def test_09_layer2_monitor_dual_path_execution(self):
        """Tests Layer2Monitor handles both ATS and public search within one batch with reconciled stats."""
        # Setup 2 companies: 1 ATS, 1 Public Search
        cid1 = self.comp_repo.upsert_company(
            name="Crisp",
            normalized_name="crisp",
            slug="crisp",
            primary_country="Netherlands",
            monitoring_status="active_monitoring",
            ats_provider="greenhouse",
            ats_identifier="crisp",
        )
        cid2 = self.comp_repo.upsert_company(
            name="Eurofiber",
            normalized_name="eurofiber",
            slug="eurofiber",
            primary_country="Netherlands",
            monitoring_status="active_monitoring",
            ats_provider=None,
            ats_identifier=None,
        )

        gh_job = {
            "id": 201,
            "title": "QA Automation Engineer",
            "company": "Crisp",
            "location": "Amsterdam, Netherlands",
            "url": "https://boards.greenhouse.io/crisp/jobs/201",
            "description": "Python, Playwright, pytest automation",
            "requirements": "3+ years Python experience",
            "posted_at": "2026-10-20T10:00:00Z",
        }

        pub_job = Layer1Job(
            title="QA Engineer",
            company="Eurofiber",
            description="Core automation testing",
            country="Netherlands",
            city="Maarssen",
            location_raw="Maarssen, Netherlands",
            remote_type="hybrid",
            source="adzuna",
            source_job_id="li_301",
            url="https://www.adzuna.nl/details/301",
        )

        mock_searcher = CompanyPublicSearcher(providers=[MockProvider("Adzuna", jobs=[pub_job])])
        monitor = Layer2Monitor(db_path=self.db_path, company_searcher=mock_searcher)
        self.addCleanup(monitor.close)

        with patch("collector.layer2_monitor.fetch_greenhouse_jobs", return_value=[gh_job]):
            stats = monitor.run_monitoring_batch(batch_size=5)

        self.assertEqual(stats["companies_monitored"], 2)
        self.assertEqual(stats["direct_ats_monitored"], 1)
        self.assertEqual(stats["public_source_monitored"], 1)
        self.assertEqual(stats["ats_fetched"], 1)
        self.assertEqual(stats["public_fetched"], 1)
        self.assertEqual(stats["total_fetched"], 2)
        self.assertEqual(stats["new_jobs_saved"], 2)

        # Verify saved jobs in DB have correct provenance
        cursor = self.job_repo.connection.cursor()
        rows = cursor.execute("SELECT source, source_layer, monitoring_method, provider, company_id, company FROM jobs ORDER BY id ASC").fetchall()
        self.assertEqual(len(rows), 2)

        # Job 1 (Crisp from Greenhouse)
        self.assertEqual(rows[0][0], "layer2_greenhouse")
        self.assertEqual(rows[0][1], "layer2")
        self.assertEqual(rows[0][2], "direct_ats")
        self.assertEqual(rows[0][3], "greenhouse")
        self.assertEqual(rows[0][4], cid1)

        # Job 2 (Eurofiber from Adzuna public search)
        self.assertEqual(rows[1][0], "layer2_adzuna")
        self.assertEqual(rows[1][1], "layer2")
        self.assertEqual(rows[1][2], "public_company_search")
        self.assertEqual(rows[1][3], "adzuna")
        self.assertEqual(rows[1][4], cid2)

        monitor.close()


if __name__ == "__main__":
    unittest.main()
