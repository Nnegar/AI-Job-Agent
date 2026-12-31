"""
Unit and integration tests for Recruitee Collector.
All network calls and OpenRouter APIs are completely mocked.
"""

import datetime
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from collector.recruitee import (
    DEFAULT_RECRUITEE_COMPANIES,
    _normalize_recruitee_location,
    _parse_recruitee_date,
    extract_recruitee_locations,
    fetch_recruitee_jobs,
    is_recruitee_european_job,
)
from collector.deduplicator import JobDeduplicator
from collector.unified_collector import UnifiedCollector
from database.sync_repository import SyncRepository

SAMPLE_RECRUITEE_PAYLOAD = {
    "offers": [
        {
            "id": 101,
            "guid": "guid-101",
            "slug": "senior-security-engineer",
            "title": "Senior Security Engineer",
            "company_name": "Northwave Cyber",
            "city": "Utrecht",
            "country": "Nederland",
            "country_code": "NL",
            "hybrid": True,
            "remote": False,
            "department": "Cyber Resilience",
            "tags": ["Security", "Incident Response", "Network"],
            "published_at": "2026-10-12 14:00:00 UTC",
            "careers_url": "https://careers.northwave-cybersecurity.com/o/senior-security-engineer",
            "description": "<p>Protect critical Dutch digital infrastructure.</p>",
            "requirements": "<ul><li>Python & Network Security</li></ul>",
            "locations": [
                {
                    "id": 901,
                    "name": "Utrecht HQ",
                    "city": "Utrecht",
                    "country": "Nederland",
                    "country_code": "NL",
                }
            ],
        },
        {
            "id": 102,
            "guid": "guid-102",
            "slug": "cloud-network-architect",
            "title": "Cloud Network Architect",
            "company_name": "Conclusion IT",
            "city": "Amsterdam",
            "country": "Netherlands",
            "country_code": "NL",
            "hybrid": False,
            "remote": True,
            "department": "Infrastructure & Cloud",
            "tags": ["Cloud", "5G", "Telecom"],
            "published_at": "2026-10-13T10:30:00Z",
            "careers_url": "https://conclusion.recruitee.com/o/cloud-network-architect",
            "description": "<p>Designing next-generation telecom and cloud architectures.</p>",
            "requirements": "Experience with high-scale networks and automation.",
            "locations": [
                {
                    "id": 902,
                    "name": "Amsterdam Office",
                    "city": "Amsterdam",
                    "country": "Netherlands",
                    "country_code": "NL",
                },
                {
                    "id": 903,
                    "name": "Utrecht Campus",
                    "city": "Utrecht",
                    "country": "Nederland",
                    "country_code": "NL",
                },
            ],
        },
        {
            "id": 103,
            "slug": "old-systems-engineer",
            "title": "Old Systems Engineer",
            "company_name": "Northwave Cyber",
            "city": "Utrecht",
            "country": "Netherlands",
            "country_code": "NL",
            "published_at": "2026-09-01 08:00:00 UTC",  # 40+ days old
            "careers_url": "https://careers.northwave-cybersecurity.com/o/old-systems-engineer",
            "description": "<p>Legacy maintenance</p>",
            "locations": [],
        },
        {
            "id": 104,
            "slug": "us-account-executive",
            "title": "US Account Executive",
            "company_name": "Bunq",
            "city": "New York",
            "country": "United States",
            "country_code": "US",
            "published_at": "2026-10-13 12:00:00 UTC",
            "careers_url": "https://bunq.recruitee.com/o/us-account-executive",
            "description": "<p>Sales in US</p>",
            "locations": [
                {
                    "id": 904,
                    "name": "New York Office",
                    "city": "New York",
                    "country": "United States",
                    "country_code": "US",
                }
            ],
        },
        {
            "id": 105,
            # Missing title
            "slug": "missing-title",
            "published_at": "2026-10-13 12:00:00 UTC",
            "description": "<p>Malformed</p>",
        },
    ]
}


class MockHTTPResponse:
    def __init__(self, data_dict: dict, status: int = 200):
        self.data_bytes = json.dumps(data_dict).encode("utf-8")
        self.status = status

    def read(self, *args, **kwargs):
        return self.data_bytes

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass


class TestRecruiteeCollector(unittest.TestCase):
    """
    Test suite for Recruitee Collector satisfying all requirements 1-19.
    """

    def setUp(self):
        self.recent_since = datetime.datetime(2026, 10, 10, 0, 0, 0, tzinfo=datetime.timezone.utc)

    # 1. Successful JSON response parsing
    @patch("collector.recruitee.urlopen")
    def test_1_successful_json_response_parsing(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        jobs = fetch_recruitee_jobs("northwave", "Northwave Cyber", since_date=None, filter_europe=False)
        self.assertIsInstance(jobs, list)
        self.assertGreater(len(jobs), 0)

    # 2. Job title extraction
    @patch("collector.recruitee.urlopen")
    def test_2_job_title_extraction(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        jobs = fetch_recruitee_jobs("northwave", "Northwave Cyber", since_date=None, filter_europe=False)
        titles = [j["title"] for j in jobs]
        self.assertIn("Senior Security Engineer", titles)
        self.assertIn("Cloud Network Architect", titles)

    # 3. Description extraction
    @patch("collector.recruitee.urlopen")
    def test_3_description_extraction(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        jobs = fetch_recruitee_jobs("northwave", "Northwave Cyber", since_date=None, filter_europe=False)
        job1 = next(j for j in jobs if j["source_job_id"] == "101")
        self.assertIn("Protect critical Dutch digital infrastructure", job1["description"])
        self.assertIn("Python & Network Security", job1["description"])

    # 4. Location extraction
    @patch("collector.recruitee.urlopen")
    def test_4_location_extraction(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        jobs = fetch_recruitee_jobs("northwave", "Northwave Cyber", since_date=None, filter_europe=False)
        job1 = next(j for j in jobs if j["source_job_id"] == "101")
        self.assertIn("Utrecht", job1["location"])
        self.assertIn("Netherlands", job1["location"])

    # 5. Country / country_code handling
    def test_5_country_country_code_handling(self):
        loc1 = {"city": "Utrecht", "country": "Nederland", "country_code": "NL"}
        norm1 = _normalize_recruitee_location(loc1)
        self.assertEqual(norm1, "Utrecht, Netherlands")

        loc2 = {"city": "Berlin", "country": "Deutschland", "country_code": "DE"}
        norm2 = _normalize_recruitee_location(loc2)
        self.assertEqual(norm2, "Berlin, Germany")

    # 6. Multiple locations
    @patch("collector.recruitee.urlopen")
    def test_6_multiple_locations(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        jobs = fetch_recruitee_jobs("conclusion", "Conclusion IT", since_date=None, filter_europe=False)
        job2 = next(j for j in jobs if j["source_job_id"] == "102")
        self.assertGreaterEqual(len(job2["posting_locations"]), 2)
        self.assertTrue(any("Amsterdam" in loc for loc in job2["posting_locations"]))
        self.assertTrue(any("Utrecht" in loc for loc in job2["posting_locations"]))

    # 7. Posting date parsing
    def test_7_posting_date_parsing(self):
        dt1 = _parse_recruitee_date("2026-10-12 14:00:00 UTC")
        self.assertIsNotNone(dt1)
        self.assertEqual(dt1.year, 2026)
        self.assertEqual(dt1.month, 10)
        self.assertEqual(dt1.day, 12)

        dt2 = _parse_recruitee_date("2026-10-13T10:30:00Z")
        self.assertIsNotNone(dt2)
        self.assertEqual(dt2.hour, 10)

    # 8. Stable source_job_id extraction
    @patch("collector.recruitee.urlopen")
    def test_8_stable_source_job_id_extraction(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        jobs = fetch_recruitee_jobs("northwave", "Northwave Cyber", since_date=None, filter_europe=False)
        ids = [j["source_job_id"] for j in jobs]
        self.assertIn("101", ids)
        self.assertIn("102", ids)

    # 9. Canonical application URL extraction
    @patch("collector.recruitee.urlopen")
    def test_9_canonical_application_url_extraction(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        jobs = fetch_recruitee_jobs("northwave", "Northwave Cyber", since_date=None, filter_europe=False)
        job1 = next(j for j in jobs if j["source_job_id"] == "101")
        self.assertEqual(
            job1["url"],
            "https://careers.northwave-cybersecurity.com/o/senior-security-engineer",
        )

    # 10. Normalized unified job output
    @patch("collector.recruitee.urlopen")
    def test_10_normalized_unified_job_output(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        jobs = fetch_recruitee_jobs("northwave", "Northwave Cyber", since_date=None, filter_europe=False)
        job = jobs[0]
        required_keys = {
            "source",
            "source_job_id",
            "company",
            "title",
            "location",
            "url",
            "description",
            "requirements",
            "posted_at",
            "posting_locations",
        }
        for k in required_keys:
            self.assertIn(k, job)
        self.assertEqual(job["source"], "recruitee")

    # 11. Netherlands location recognition
    def test_11_netherlands_location_recognition(self):
        offer_nl = {
            "country_code": "NL",
            "country": "Nederland",
            "city": "Utrecht",
            "locations": [{"city": "Utrecht", "country": "Nederland", "country_code": "NL"}],
        }
        primary, all_locs = extract_recruitee_locations(offer_nl)
        self.assertIn("Netherlands", primary)
        self.assertTrue(is_recruitee_european_job(offer_nl, primary, all_locs))

    # 12. since_date filtering
    @patch("collector.recruitee.urlopen")
    def test_12_since_date_filtering(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        # Filter for recent jobs after Oct 10, 2026
        jobs = fetch_recruitee_jobs(
            "northwave", "Northwave Cyber", since_date=self.recent_since, filter_europe=False
        )
        job_ids = [j["source_job_id"] for j in jobs]
        self.assertIn("101", job_ids)
        self.assertIn("102", job_ids)

    # 13. Older jobs are excluded
    @patch("collector.recruitee.urlopen")
    def test_13_older_jobs_excluded(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        jobs = fetch_recruitee_jobs(
            "northwave", "Northwave Cyber", since_date=self.recent_since, filter_europe=False
        )
        job_ids = [j["source_job_id"] for j in jobs]
        self.assertNotIn("103", job_ids)  # Job 103 is from Sept 1, 2026

    # 14. HTTP error handling
    @patch("collector.recruitee.urlopen")
    def test_14_http_error_handling(self, mock_urlopen):
        mock_urlopen.side_effect = HTTPError("url", 404, "Not Found", {}, None)
        jobs = fetch_recruitee_jobs("unknown_company", "Unknown", since_date=None)
        self.assertEqual(jobs, [])

    # 15. Malformed / partial response handling
    @patch("collector.recruitee.urlopen")
    def test_15_malformed_partial_response_handling(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse({"invalid": "payload"})
        jobs = fetch_recruitee_jobs("test", "Test", since_date=None)
        self.assertEqual(jobs, [])

    # 16. One company failing does not terminate the entire source collection
    @patch("collector.unified_collector.fetch_recruitee_jobs")
    def test_16_one_company_failing_does_not_terminate_source(self, mock_fetch):
        def side_effect(slug, company, **kwargs):
            if slug == "northwave":
                raise RuntimeError("Network timeout")
            return [
                {
                    "source": "recruitee",
                    "source_job_id": "999",
                    "company": company,
                    "title": "Cloud Engineer",
                    "location": "Utrecht, Netherlands",
                    "url": "https://conclusion.recruitee.com/o/999",
                    "description": "Cloud architecture",
                    "requirements": "Cloud",
                    "posted_at": "2026-10-14T00:00:00Z",
                    "posting_locations": ["Utrecht, Netherlands"],
                }
            ]

        mock_fetch.side_effect = side_effect

        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            temp_db = f.name
        try:
            # Create minimal schema
            conn = sqlite3.connect(temp_db)
            conn.execute("""
                CREATE TABLE jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT,
                    source_job_id TEXT,
                    company TEXT,
                    title TEXT,
                    location TEXT,
                    url TEXT,
                    description TEXT,
                    requirements TEXT,
                    posted_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(source, source_job_id)
                )
            """)
            conn.close()

            uc = UnifiedCollector(db_path=Path(temp_db))
            stats = uc.collect_from_all_sources(
                enable_layer1=False,
                enable_greenhouse=False,
                enable_lever=False,
                enable_ashby=False,
                enable_recruitee=True,
                enable_arbeitnow=False,
            )
            # Northwave had error, but Conclusion proceeded
            self.assertEqual(stats["sources_summary"]["recruitee:Northwave Cyber"]["errors"], 1)
            self.assertEqual(stats["sources_summary"]["recruitee:Conclusion IT"]["errors"], 0)
            uc.close()
        finally:
            if os.path.exists(temp_db):
                os.remove(temp_db)

    # 17. Structured source metrics are produced correctly
    @patch("collector.unified_collector.fetch_recruitee_jobs")
    def test_17_structured_source_metrics_produced(self, mock_fetch):
        def side_effect(slug, company, **kwargs):
            return [
                {
                    "source": "recruitee",
                    "source_job_id": f"id-{slug}",
                    "company": company,
                    "title": f"QA Engineer",
                    "location": "Amsterdam, Netherlands",
                    "url": f"https://{slug}.recruitee.com/o/job-1",
                    "description": "Python test automation and automated testing framework design in Amsterdam.",
                    "requirements": "Testing",
                    "posted_at": "2026-10-14T00:00:00Z",
                    "posting_locations": ["Amsterdam, Netherlands"],
                }
            ]

        mock_fetch.side_effect = side_effect

        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            temp_db = f.name
        try:
            conn = sqlite3.connect(temp_db)
            conn.execute("""
                CREATE TABLE jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT,
                    source_job_id TEXT,
                    company TEXT,
                    title TEXT,
                    location TEXT,
                    url TEXT,
                    description TEXT,
                    requirements TEXT,
                    posted_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(source, source_job_id)
                )
            """)
            conn.close()

            uc = UnifiedCollector(db_path=Path(temp_db))
            callback_events = []

            def cb(data):
                callback_events.append(data)

            stats = uc.collect_from_all_sources(
                enable_layer1=False,
                enable_greenhouse=False,
                enable_lever=False,
                enable_ashby=False,
                enable_recruitee=True,
                enable_arbeitnow=False,
                progress_callback=cb,
            )
            self.assertGreater(stats["new_jobs_saved"], 0)
            self.assertIn("recruitee:Bunq", stats["sources_summary"])
            bunq_summary = stats["sources_summary"]["recruitee:Bunq"]
            self.assertIn("fetched", bunq_summary)
            self.assertIn("saved", bunq_summary)
            self.assertIn("duplicates", bunq_summary)
            self.assertIn("filtered", bunq_summary)
            self.assertIn("errors", bunq_summary)
            self.assertEqual(bunq_summary["saved"], 1)
            uc.close()
        finally:
            if os.path.exists(temp_db):
                os.remove(temp_db)

    # 18. No browser automation is required (pure HTTP JSON)
    def test_18_no_browser_automation_required(self):
        import collector.recruitee as r_module

        with open(r_module.__file__, "r", encoding="utf-8") as f:
            module_source = f.read()
        self.assertNotIn("selenium", module_source.lower())
        self.assertNotIn("playwright", module_source.lower())
        self.assertNotIn("puppeteer", module_source.lower())
        self.assertNotIn("webdriver", module_source.lower())

    # 19. No OpenRouter calls occur during collection
    @patch("collector.recruitee.urlopen")
    def test_19_no_openrouter_calls_occur(self, mock_urlopen):
        mock_urlopen.return_value = MockHTTPResponse(SAMPLE_RECRUITEE_PAYLOAD)
        with patch("analyzer.stage1.job_intelligence.analyze_job_intelligence") as mock_ai:
            jobs = fetch_recruitee_jobs("northwave", "Northwave Cyber")
            mock_ai.assert_not_called()
            self.assertGreater(len(jobs), 0)

    # Integration: Deduplication against existing jobs
    def test_20_recruitee_deduplication(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            temp_db = f.name
        try:
            conn = sqlite3.connect(temp_db)
            conn.execute("""
                CREATE TABLE jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT,
                    source_job_id TEXT,
                    company TEXT,
                    title TEXT,
                    location TEXT,
                    url TEXT,
                    description TEXT,
                    requirements TEXT,
                    posted_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(source, source_job_id)
                )
            """)
            conn.execute(
                "INSERT INTO jobs (source, source_job_id, company, title, url) VALUES (?, ?, ?, ?, ?)",
                ("recruitee", "101", "Northwave Cyber", "Senior Security Engineer", "https://northwave.recruitee.com/o/101"),
            )
            conn.commit()
            conn.close()

            dedup = JobDeduplicator(Path(temp_db))
            # Test duplicate URL
            is_dup, reason = dedup.is_duplicate({"url": "https://northwave.recruitee.com/o/101?utm_source=feed"})
            self.assertTrue(is_dup)
            self.assertEqual(reason, "duplicate_url")

            # Test duplicate source ID
            is_dup2, reason2 = dedup.is_duplicate({"source": "recruitee", "source_job_id": "101"})
            self.assertTrue(is_dup2)
            self.assertEqual(reason2, "duplicate_source_id")

            # Test semantic signature
            is_dup3, reason3 = dedup.is_duplicate({
                "company": "Northwave Cyber B.V.",
                "title": "Senior Security Engineer (m/f/d) - Netherlands",
            })
            self.assertTrue(is_dup3)
            self.assertEqual(reason3, "duplicate_semantic_signature")
        finally:
            if os.path.exists(temp_db):
                os.remove(temp_db)

    # Integration: SyncRepository incremental tracking
    def test_21_recruitee_sync_repository_tracking(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            temp_db = f.name
        try:
            sync = SyncRepository(temp_db)
            # Initial lookback should be capped at 7 days
            since1 = sync.get_since_date("recruitee", "northwave", max_lookback_days=7)
            now = datetime.datetime.now(datetime.timezone.utc)
            self.assertAlmostEqual((now - since1).total_seconds() / 86400, 7.0, delta=0.1)

            # Update sync state
            sync.update_sync_state("recruitee", "northwave", jobs_collected=5)
            since2 = sync.get_since_date("recruitee", "northwave", max_lookback_days=7)
            # Subsequent pull returns recent timestamp
            self.assertAlmostEqual((now - since2).total_seconds(), 0.0, delta=5.0)
            sync.close()
        finally:
            if os.path.exists(temp_db):
                os.remove(temp_db)


if __name__ == "__main__":
    unittest.main()
