"""
Unit tests for Arbeitnow feed pagination and early stop behavior.
"""

import json
import unittest
from unittest.mock import MagicMock, patch

from collector.providers.arbeitnow_provider import ArbeitnowProvider


class TestArbeitnowPagination(unittest.TestCase):
    def setUp(self):
        self.provider = ArbeitnowProvider(enabled=True, max_feed_pages=5)

    @patch("collector.providers.arbeitnow_provider.urlopen")
    def test_a_all_five_pages_populated_fetches_five(self, mock_urlopen):
        """Test A: When 5 pages are returned with data and next links, all 5 are fetched."""
        responses = []
        for p in range(1, 6):
            payload = {
                "data": [
                    {
                        "slug": f"job-p{p}-{i}",
                        "company_name": f"Company {p}",
                        "title": f"DevOps Engineer {p}-{i}",
                        "location": "Amsterdam, Netherlands",
                        "remote": False,
                        "url": f"https://arbeitnow.com/jobs/job-p{p}-{i}",
                        "created_at": 1729000000 + p * 100 + i,
                        "tags": ["DevOps", "Python"],
                    }
                    for i in range(2)
                ],
                "links": {"next": f"https://arbeitnow.com/api/job-board-api?page={p+1}" if p < 5 else None},
            }
            mock_resp = MagicMock()
            mock_resp.read.return_value = json.dumps(payload).encode("utf-8")
            responses.append(mock_resp)

        mock_urlopen.return_value.__enter__.side_effect = responses

        feed = self.provider._fetch_feed()
        self.assertEqual(self.provider.pages_fetched, 5)
        self.assertEqual(len(feed), 10)  # 2 per page * 5 pages

    @patch("collector.providers.arbeitnow_provider.urlopen")
    def test_b_early_stop_when_page_returns_zero_postings(self, mock_urlopen):
        """Test B: When page 3 returns 0 postings, stops early and only fetches 2 pages."""
        responses = []
        # Page 1
        p1 = {
            "data": [{"slug": "job-1", "company_name": "Co1", "title": "QA", "location": "Berlin, Germany"}],
            "links": {"next": "https://arbeitnow.com/api/job-board-api?page=2"},
        }
        # Page 2
        p2 = {
            "data": [{"slug": "job-2", "company_name": "Co2", "title": "QA", "location": "Amsterdam, Netherlands"}],
            "links": {"next": "https://arbeitnow.com/api/job-board-api?page=3"},
        }
        # Page 3 (Empty)
        p3 = {
            "data": [],
            "links": {"next": None},
        }

        for payload in [p1, p2, p3]:
            mock_resp = MagicMock()
            mock_resp.read.return_value = json.dumps(payload).encode("utf-8")
            responses.append(mock_resp)

        mock_urlopen.return_value.__enter__.side_effect = responses

        feed = self.provider._fetch_feed()
        self.assertEqual(self.provider.pages_fetched, 2)
        self.assertEqual(len(feed), 2)
        # Mock urlopen should only have been called 3 times (p1, p2, and empty p3), never page 4 or 5
        self.assertEqual(mock_urlopen.return_value.__enter__.call_count, 3)

    @patch("collector.providers.arbeitnow_provider.urlopen")
    def test_c_max_feed_pages_cap_at_five(self, mock_urlopen):
        """Test C: Even if page 5 returns next link, provider never fetches page 6 when max_feed_pages=5."""
        responses = []
        for p in range(1, 6):
            payload = {
                "data": [{"slug": f"job-{p}", "company_name": "Co", "title": "Eng", "location": "Berlin, Germany"}],
                "links": {"next": f"https://arbeitnow.com/api/job-board-api?page={p+1}"},  # page 5 still has next link
            }
            mock_resp = MagicMock()
            mock_resp.read.return_value = json.dumps(payload).encode("utf-8")
            responses.append(mock_resp)

        mock_urlopen.return_value.__enter__.side_effect = responses

        feed = self.provider._fetch_feed()
        self.assertEqual(self.provider.pages_fetched, 5)
        self.assertEqual(len(feed), 5)
        # Never calls urlopen a 6th time
        self.assertEqual(mock_urlopen.return_value.__enter__.call_count, 5)

    @patch("collector.providers.arbeitnow_provider.urlopen")
    def test_d_deduplication_across_pages(self, mock_urlopen):
        """Test D: If page 2 has duplicate slug from page 1, it is deduplicated."""
        responses = []
        p1 = {
            "data": [
                {"slug": "dup-slug", "company_name": "Co1", "title": "QA", "location": "Amsterdam, Netherlands"},
                {"slug": "unique-1", "company_name": "Co1", "title": "QA", "location": "Amsterdam, Netherlands"},
            ],
            "links": {"next": "page2"},
        }
        p2 = {
            "data": [
                {"slug": "dup-slug", "company_name": "Co1", "title": "QA", "location": "Amsterdam, Netherlands"},  # duplicate
                {"slug": "unique-2", "company_name": "Co2", "title": "QA", "location": "Berlin, Germany"},
            ],
            "links": {"next": None},
        }
        for payload in [p1, p2]:
            mock_resp = MagicMock()
            mock_resp.read.return_value = json.dumps(payload).encode("utf-8")
            responses.append(mock_resp)

        mock_urlopen.return_value.__enter__.side_effect = responses

        feed = self.provider._fetch_feed()
        self.assertEqual(len(feed), 3)
        slugs = [item["slug"] for item in feed]
        self.assertEqual(slugs, ["dup-slug", "unique-1", "unique-2"])

    @patch("collector.providers.arbeitnow_provider.urlopen")
    def test_e_target_country_filtering(self, mock_urlopen):
        """Test E: Search applies target market country filters (NL, DE included; UK, US excluded)."""
        payload = {
            "data": [
                {"slug": "job-nl", "company_name": "ASML", "title": "QA Engineer", "location": "Veldhoven, Netherlands"},
                {"slug": "job-de", "company_name": "Siemens", "title": "Test Lead", "location": "Munich, Germany"},
                {"slug": "job-uk", "company_name": "BBC", "title": "QA Lead", "location": "London, United Kingdom"},
                {"slug": "job-us", "company_name": "Apple", "title": "QA Engineer", "location": "Cupertino, CA, United States"},
            ],
            "links": {"next": None},
        }
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(payload).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_resp

        # Search Netherlands
        nl_jobs = self.provider.search(keywords="QA", country="Netherlands")
        self.assertEqual(len(nl_jobs), 1)
        self.assertEqual(nl_jobs[0].company, "ASML")
        self.assertEqual(nl_jobs[0].country, "Netherlands")


if __name__ == "__main__":
    unittest.main()
