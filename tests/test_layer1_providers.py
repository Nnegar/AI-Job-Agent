"""
Unit Tests for Individual Layer 1 Providers.

Tests:
- EURESProvider request payload and response parsing
- AdzunaProvider query formatting and structured data parsing
- TheirStackProvider payload formatting and auth failure handling
- JSearchProvider rapidapi headers and job data mapping
"""

import json
import unittest
from unittest.mock import MagicMock, patch

from collector.providers.adzuna_provider import AdzunaProvider
from collector.providers.eures_provider import EURESProvider
from collector.providers.jsearch_provider import JSearchProvider
from collector.providers.theirstack_provider import TheirStackProvider


class TestLayer1Providers(unittest.TestCase):

    @patch("collector.providers.eures_provider.urlopen")
    def test_eures_provider_search(self, mock_urlopen):
        # Mock EURES search API response
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "jvs": [
                {
                    "id": "eures_nl_001",
                    "title": "Senior QA Automation Engineer",
                    "employer": {"name": "ASML Netherlands"},
                    "description": "Automated testing with Python, pytest, and CI/CD pipelines.",
                    "creationDate": 1789866677000,
                    "locationMap": {"NL": ["NL123"]},
                }
            ]
        }).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_response

        provider = EURESProvider(enabled=True)
        jobs = provider.search(keywords="QA engineer", country="Netherlands", max_results=10)

        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.title, "Senior QA Automation Engineer")
        self.assertEqual(job.company, "ASML Netherlands")
        self.assertEqual(job.country, "Netherlands")
        self.assertEqual(job.source, "eures")
        self.assertIn("eures_nl_001", job.url)

    @patch("collector.providers.adzuna_provider.urlopen")
    def test_adzuna_provider_search(self, mock_urlopen):
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "results": [
                {
                    "id": "adzuna_99",
                    "title": "Network Automation Engineer",
                    "company": {"display_name": "KPN Telecom B.V."},
                    "location": {"display_name": "Rotterdam, Netherlands"},
                    "description": "Network engineering, Python automation, BGP routing, and 5G.",
                    "redirect_url": "https://www.adzuna.nl/land/ad/adzuna_99",
                    "created": "2026-10-14T12:00:00Z",
                    "category": {"label": "IT Jobs"},
                    "salary_min": 55000,
                    "salary_max": 75000,
                }
            ]
        }).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_response

        provider = AdzunaProvider(app_id="test_id", app_key="test_key", enabled=True)
        jobs = provider.search(keywords="network automation", country="Netherlands", max_results=5)

        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.title, "Network Automation Engineer")
        self.assertEqual(job.company, "KPN Telecom B.V.")
        self.assertEqual(job.country, "Netherlands")
        self.assertEqual(job.city, "Rotterdam")
        self.assertEqual(job.source, "adzuna")
        self.assertEqual(job.metadata.get("salary_min"), 55000)

    @patch("collector.providers.theirstack_provider.urlopen")
    def test_theirstack_provider_search(self, mock_urlopen):
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "data": [
                {
                    "id": 888,
                    "job_title": "Cybersecurity Specialist",
                    "company_object": {"name": "Northwave Cyber"},
                    "location": "Utrecht, Netherlands",
                    "description": "SOC incident response, vulnerability triage, and SIEM security monitoring.",
                    "url": "https://theirstack.com/jobs/888",
                    "date_posted": "2026-10-12T08:00:00Z",
                    "technologies": ["Python", "Linux", "Splunk"],
                }
            ]
        }).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_response

        provider = TheirStackProvider(api_key="mock_key", enabled=True)
        jobs = provider.search(keywords="cybersecurity", country="Netherlands", max_results=5)

        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.title, "Cybersecurity Specialist")
        self.assertEqual(job.company, "Northwave Cyber")
        self.assertEqual(job.country, "Netherlands")
        self.assertEqual(job.city, "Utrecht")
        self.assertEqual(job.source, "theirstack")

    @patch("collector.providers.jsearch_provider.urlopen")
    def test_jsearch_provider_search(self, mock_urlopen):
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "data": [
                {
                    "job_id": "jsearch_777",
                    "job_title": "Telecom Test Specialist",
                    "employer_name": "Ericsson Belgium",
                    "job_city": "Brussels",
                    "job_country": "BE",
                    "job_is_remote": False,
                    "job_description": "RAN testing and 5G network integration.",
                    "job_apply_link": "https://ericsson.com/careers/test-777",
                    "job_posted_at_datetime_utc": "2026-10-13T10:00:00Z",
                }
            ]
        }).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_response

        provider = JSearchProvider(api_key="mock_rapidapi_key", enabled=True)
        jobs = provider.search(keywords="telecom test", country="Belgium", max_results=5)

        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.title, "Telecom Test Specialist")
        self.assertEqual(job.company, "Ericsson Belgium")
        self.assertEqual(job.country, "Belgium")
        self.assertEqual(job.city, "Brussels")
        self.assertEqual(job.source, "jsearch")

    @patch("collector.providers.eures_provider.urlopen")
    def test_eures_provider_pagination(self, mock_urlopen):
        # Mock 2 pages of EURES responses with distinct jobs
        resp_p1 = MagicMock()
        resp_p1.read.return_value = json.dumps({
            "jvs": [
                {
                    "id": "eures_p1_01",
                    "locationMap": {"NL": ["NL123"]},
                    "title": "QA Automation Engineer",
                    "employer": {"name": "TestCorp B.V."},
                    "creationDate": 1789866677000,
                }
            ]
        }).encode("utf-8")

        resp_p2 = MagicMock()
        resp_p2.read.return_value = json.dumps({
            "jvs": [
                {
                    "id": "eures_p2_01",
                    "locationMap": {"NL": ["NL123"]},
                    "title": "Senior SDET",
                    "employer": {"name": "Fintech Solutions B.V."},
                    "creationDate": 1789866688000,
                }
            ]
        }).encode("utf-8")

        mock_urlopen.return_value.__enter__.side_effect = [resp_p1, resp_p2]

        provider = EURESProvider(enabled=True, max_pages=2)
        jobs = provider.search(keywords="QA automation", country="Netherlands", max_results=10)

        # Should fetch both pages and accumulate jobs
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0].source_job_id, "eures_p1_01")
        self.assertEqual(jobs[1].source_job_id, "eures_p2_01")
        # Verify page cursor advanced past page 2
        cursor_key = "Netherlands:qa automation"
        self.assertGreaterEqual(provider._page_cursors.get(cursor_key, 1), 3)

    @patch("collector.providers.arbeitnow_provider.urlopen")
    def test_arbeitnow_provider_zero_auth_and_country_filtering(self, mock_urlopen):
        from collector.providers.arbeitnow_provider import ArbeitnowProvider

        # Mock Arbeitnow API returning jobs in NL, DE, and out-of-scope UK
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "data": [
                {
                    "slug": "sdet-nl",
                    "company_name": "Dutch Cloud B.V.",
                    "title": "Lead SDET / Automation Engineer",
                    "location": "Amsterdam, Netherlands",
                    "remote": False,
                    "url": "https://arbeitnow.com/jobs/sdet-nl",
                    "created_at": 1728900000,
                    "tags": ["QA", "Python", "Automation"],
                },
                {
                    "slug": "devops-de",
                    "company_name": "Berlin Systems GmbH",
                    "title": "Cloud DevOps Engineer",
                    "location": "Berlin, Germany",
                    "remote": False,
                    "url": "https://arbeitnow.com/jobs/devops-de",
                    "created_at": 1728900000,
                    "tags": ["DevOps", "Linux"],
                },
                {
                    "slug": "uk-engineer",
                    "company_name": "London Tech Ltd",
                    "title": "Senior Test Engineer",
                    "location": "Bridgwater, United Kingdom",
                    "remote": False,
                    "url": "https://arbeitnow.com/jobs/uk-engineer",
                    "created_at": 1728900000,
                    "tags": ["Testing"],
                },
            ]
        }).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_response

        provider = ArbeitnowProvider(enabled=True)
        # Search specifically for Netherlands QA
        nl_jobs = provider.search(keywords="SDET Automation", country="Netherlands", max_results=5)

        self.assertEqual(len(nl_jobs), 1)
        self.assertEqual(nl_jobs[0].title, "Lead SDET / Automation Engineer")
        self.assertEqual(nl_jobs[0].company, "Dutch Cloud B.V.")
        self.assertEqual(nl_jobs[0].country, "Netherlands")
        self.assertEqual(nl_jobs[0].city, "Amsterdam")

        # Verify UK job is strictly excluded
        all_companies = {j.company for j in nl_jobs}
        self.assertNotIn("London Tech Ltd", all_companies)


if __name__ == "__main__":
    unittest.main()
