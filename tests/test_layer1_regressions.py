"""Regression coverage for bounded, company-agnostic Layer 1 discovery."""
from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from unittest.mock import MagicMock, patch

from collector.base_provider import Layer1Job, Layer1Provider
from collector.providers.eures_provider import EURESProvider
from collector.providers.arbeitnow_provider import ArbeitnowProvider
from collector.layer1_orchestrator import Layer1Orchestrator
from collector.search_matrix import SearchMatrix
from collector.deduplicator import JobDeduplicator
from database.job_repository import JobRepository


def response(data):
    r = MagicMock()
    r.__enter__.return_value.read.return_value = json.dumps(data).encode()
    return r


def vacancy(identity, country="NL"):
    return {"id": identity, "title": "Test Automation Engineer", "employer": "New Employer", "locationMap": {country: []}}


class BroadMarketRegressions(unittest.TestCase):
    @patch("collector.providers.eures_provider.urlopen")
    def test_eures_default_budget_reaches_distinct_pages_and_continues(self, fetch):
        fetch.side_effect = [response({"jvs": [vacancy(str(i)) for i in range(n, n+7)]}) for n in (0,7,14,21)]
        p = EURESProvider()
        self.assertEqual(len(p.search("test engineer", "Netherlands", 15)), 14)
        self.assertEqual(len(p.search("test engineer", "Netherlands", 15)), 14)
        self.assertEqual([json.loads(c.args[0].data)["page"] for c in fetch.call_args_list], [1,2,3,4])
        self.assertEqual(json.loads(fetch.call_args.args[0].data)["keywords"][0]["keyword"], "test engineer")

    @patch("collector.providers.eures_provider.urlopen")
    def test_eures_repeated_page_stops_and_does_not_restart(self, fetch):
        fetch.return_value = response({"jvs": [vacancy("same")]})
        p = EURESProvider(max_pages=3)
        self.assertEqual(len(p.search("test", "Netherlands", 10)), 1)
        self.assertEqual(p.search("test", "Netherlands", 10), [])
        self.assertEqual(fetch.call_count, 2)

    @patch("collector.providers.eures_provider.urlopen")
    def test_eures_source_country_beats_query_country(self, fetch):
        fetch.return_value = response({"jvs": [vacancy("france", "FR"), vacancy("netherlands")]})
        self.assertEqual([j.source_job_id for j in EURESProvider(max_pages=1).search("test", "Netherlands")], ["netherlands"])

    @patch("collector.providers.arbeitnow_provider.urlopen")
    def test_feed_is_bounded_and_cached_across_clusters(self, fetch):
        fetch.side_effect = [response({"data": [{"slug": str(i), "title": "QA Engineer", "company_name": "New Co", "location": "Amsterdam, Netherlands"}], "links": {"next": "ignored"}}) for i in range(2)]
        p = ArbeitnowProvider(max_feed_pages=2)
        self.assertEqual(len(p.search("QA Engineer", "Netherlands")), 2)
        p.search("Network Engineer", "Germany")
        self.assertEqual(fetch.call_count, 2)
        for c in fetch.call_args_list:
            self.assertNotIn("Authorization", c.args[0].headers)

    @patch("collector.providers.arbeitnow_provider.urlopen")
    def test_empty_and_failed_feeds_are_cached(self, fetch):
        fetch.side_effect = URLError("offline")
        p = ArbeitnowProvider()
        for _ in range(3):
            self.assertEqual(p.safe_search("test", "Netherlands"), [])
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(p.errors, 1)

    def test_feed_engineer_alone_is_not_taxonomy_match(self):
        self.assertFalse(ArbeitnowProvider()._matches_keywords({"title": "Sales Engineer"}, "QA Engineer"))

    def test_matrix_filters_and_prioritizes_requested_countries(self):
        queries = SearchMatrix(countries=["Italy", "France", "Netherlands", "Germany"]).generate_queries()
        self.assertEqual(queries[0].country, "Netherlands")
        self.assertEqual({q.country for q in queries}, {"Italy", "Netherlands", "Germany"})
        self.assertEqual(len({q.cluster_id for q in queries[:4]}), 4)
        self.assertEqual(SearchMatrix(countries=[]).generate_queries(), [])

    def test_location_and_distinct_vacancies_survive_deduplication(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = JobDeduplicator(Path(tmp)/"missing.db")
            job = {"source": "eures", "source_job_id": "1", "company": "New Co", "title": "Test Engineer", "location": "Amsterdam, Netherlands", "url": "https://example.com/1"}
            p.register_job(job)
            self.assertFalse(p.is_duplicate(dict(job, source_job_id="2", url="https://example.com/2", location="Berlin, Germany"))[0])
            self.assertFalse(p.is_duplicate(dict(job, source_job_id="2", url="https://example.com/2"))[0])
            self.assertTrue(p.is_duplicate(dict(job, source="adzuna", source_job_id="3", url="https://example.com/3"))[0])
            unknown = dict(job, company="Unknown Employer", url="https://example.com/4", source_job_id="4")
            p.register_job(unknown)
            self.assertFalse(p.is_duplicate(dict(unknown, source="adzuna", source_job_id="5", url="https://example.com/5"))[0])

    def test_additive_location_persistence_preserves_old_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"jobs.db"
            schema = (Path(__file__).resolve().parents[1]/"database/schema.sql").read_text()
            for col in ("country", "city", "location_raw", "remote_type"):
                schema = schema.replace(f"    {col} TEXT,", "")
            with closing(sqlite3.connect(path)) as conn:
                conn.executescript(schema)
                conn.execute("INSERT INTO jobs(source,source_job_id,title,url) VALUES ('old','1','Old job','https://old')")
                conn.commit()
            repo = JobRepository(path)
            try:
                repo.save_job({"source": "test", "source_job_id": "2", "url": "https://new", "country": "Netherlands", "city": "Amsterdam", "location_raw": "Hybrid — Amsterdam, Netherlands", "remote_type": "hybrid"})
                self.assertEqual(len(repo.get_all_jobs()), 2)
                self.assertEqual(repo.get_job_by_id(2)["remote_type"], "hybrid")
                self.assertEqual(repo.get_job_by_id(1)["title"], "Old job")
            finally:
                repo.close()

    def test_failure_status_and_sse_are_recorded_without_stopping_other_provider(self):
        class Limited(Layer1Provider):
            def search(self, **kwargs):
                raise HTTPError("https://example.com", 429, "Too many requests", {}, None)
        class Healthy(Layer1Provider):
            def search(self, **kwargs):
                return [Layer1Job("Test Engineer", "Unregistered Co", "Python automation testing", "Netherlands", "Amsterdam", "Amsterdam, Netherlands", "hybrid", "healthy", "1", "https://new-job")]
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/"jobs.db"
            with closing(sqlite3.connect(db)) as conn:
                conn.executescript((Path(__file__).resolve().parents[1]/"database/schema.sql").read_text())
            events=[]
            runner=Layer1Orchestrator(db, providers=[Limited("Limited"), Healthy("Healthy")])
            try:
                stats=runner.run_discovery(max_queries=2, target_countries_subset=["Netherlands"], progress_callback=events.append)
                self.assertEqual(stats["saved"], 1)
                self.assertEqual(stats["provider_summaries"]["Limited"]["errors"], 2)
                self.assertIn("HTTP 429", stats["provider_summaries"]["Limited"]["status"])
                self.assertEqual(events[0]["errors"], 1)
                self.assertEqual(stats["fetched"], stats["saved"]+stats["duplicates"]+sum(p["filtered"] for p in stats["provider_summaries"].values()))
            finally:
                runner.close()

    def test_optional_providers_are_disabled_without_credentials(self):
        from collector.providers.adzuna_provider import AdzunaProvider
        from collector.providers.theirstack_provider import TheirStackProvider
        from collector.providers.jsearch_provider import JSearchProvider
        with patch.dict("os.environ", {}, clear=True):
            for provider in [AdzunaProvider(), TheirStackProvider(), JSearchProvider()]:
                self.assertFalse(provider.enabled)
                self.assertEqual(provider.errors, 0)
                self.assertEqual(provider.safe_search("test", "Netherlands"), [])

    @patch("collector.providers.arbeitnow_provider.urlopen")
    def test_feed_accepts_only_explicit_target_locations(self, fetch):
        locations = ["Netherlands", "Germany", "Belgium", "Denmark", "Sweden", "Italy", "UK", "Switzerland", "Canada", "France", "Austria", "USA", "Remote — Europe", "Remote — Worldwide"]
        fetch.return_value = response({"data": [{"slug": str(i), "title": "QA Engineer", "location": loc, "company_name": "Any employer"} for i, loc in enumerate(locations)]})
        provider = ArbeitnowProvider()
        for country in locations[:6]:
            jobs = provider.search("QA Engineer", country)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].country, country)
        self.assertEqual(fetch.call_count, 1)

    @patch("collector.providers.eures_provider.urlopen")
    def test_eures_three_pages_and_hard_ceiling(self, fetch):
        fetch.side_effect = [response({"jvs": [vacancy(str(i))]}) for i in range(10)]
        provider = EURESProvider(max_pages=3)
        self.assertEqual(len(provider.search("test", "Netherlands", 9)), 3)
        for _ in range(4):
            provider.search("test", "Netherlands", 9)
        pages = [json.loads(c.args[0].data)["page"] for c in fetch.call_args_list]
        self.assertEqual(pages, list(range(1, 11)))
