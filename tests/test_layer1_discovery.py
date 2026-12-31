"""
Unit & Integration Tests for Layer 1 Broad-Market Discovery.

Tests:
1. Country filtering (strict 6-country acceptance, out-of-scope rejection)
2. Country priority hierarchy (NL=1, DE=2, BE=3, DK=4, SE=5, IT=6)
3. Company-agnostic search behavior (discovers vacancies from arbitrary employers)
4. Provider isolation & graceful failure (EURES, Adzuna, TheirStack, JSearch)
5. Cross-provider deduplication
6. Remote and hybrid job location resolution & ambiguous remote rejection
7. Search taxonomy & query matrix generation
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from collector.base_provider import Layer1Job, Layer1Provider
from collector.layer1_orchestrator import Layer1Orchestrator
from collector.location_normalizer import LocationInfo, normalize_location
from collector.providers.adzuna_provider import AdzunaProvider
from collector.providers.eures_provider import EURESProvider
from collector.providers.jsearch_provider import JSearchProvider
from collector.providers.theirstack_provider import TheirStackProvider
from collector.search_matrix import SearchMatrix
from collector.target_markets import (
    TARGET_COUNTRY_PRIORITIES,
    get_country_priority,
    get_target_countries_in_priority_order,
    is_target_country,
)
from collector.taxonomy import CAREER_SEARCH_CLUSTERS, get_cluster, get_search_clusters
from database.job_repository import JobRepository


class TestCountryConfigurationAndPriority(unittest.TestCase):
    """Scenario 1 & 2: Country filtering and priority hierarchy."""

    def test_six_target_countries_accepted(self):
        accepted = ["Netherlands", "Germany", "Belgium", "Denmark", "Sweden", "Italy"]
        for country in accepted:
            self.assertTrue(is_target_country(country), f"Expected {country} to be valid target")

    def test_out_of_scope_countries_rejected(self):
        rejected = [
            "United Kingdom", "UK", "Switzerland", "Canada", "France",
            "Austria", "Finland", "Ireland", "United States", "USA", "Spain", "Poland"
        ]
        for country in rejected:
            self.assertFalse(is_target_country(country), f"Expected {country} to be out of scope")

    def test_exact_country_priorities(self):
        expected_priorities = {
            "Netherlands": 1,
            "Germany": 2,
            "Belgium": 3,
            "Denmark": 4,
            "Sweden": 5,
            "Italy": 6,
        }
        self.assertEqual(TARGET_COUNTRY_PRIORITIES, expected_priorities)
        for country, rank in expected_priorities.items():
            self.assertEqual(get_country_priority(country), rank)

        # Priority order list
        order = get_target_countries_in_priority_order()
        self.assertEqual(order, ["Netherlands", "Germany", "Belgium", "Denmark", "Sweden", "Italy"])


class TestLocationNormalizationAndRemote(unittest.TestCase):
    """Scenario 6: Location normalization and remote/hybrid handling."""

    def test_netherlands_cities_normalize_to_netherlands(self):
        cities = ["Amsterdam", "Rotterdam", "Utrecht", "Eindhoven", "The Hague", "Delft", "Groningen"]
        for city in cities:
            loc = normalize_location(f"{city}, Europe")
            self.assertTrue(loc.is_valid_target)
            self.assertEqual(loc.country, "Netherlands")
            self.assertIsNotNone(loc.city)

    def test_target_countries_cities_normalize_correctly(self):
        cases = [
            ("Berlin, Germany", "Germany", "Berlin"),
            ("Brussels, Belgium", "Belgium", "Brussels"),
            ("Copenhagen, Denmark", "Denmark", "Copenhagen"),
            ("Stockholm, Sweden", "Sweden", "Stockholm"),
            ("Milan, Italy", "Italy", "Milan"),
            ("Antwerp, Flanders", "Belgium", "Antwerp"),
            ("Aarhus, Midtjylland", "Denmark", "Aarhus"),
            ("Gothenburg, VÃ¤stra GÃ¶taland", "Sweden", "Gothenburg"),
            ("Turin, Piedmont", "Italy", "Turin"),
        ]
        for raw, exp_country, exp_city in cases:
            loc = normalize_location(raw)
            self.assertTrue(loc.is_valid_target, f"Failed for {raw}")
            self.assertEqual(loc.country, exp_country)
            self.assertEqual(loc.city, exp_city)

    def test_out_of_scope_cities_rejected(self):
        out_of_scope = [
            "London, United Kingdom",
            "Zurich, Switzerland",
            "Toronto, Canada",
            "Paris, France",
            "Vienna, Austria",
            "New York, USA",
        ]
        for raw in out_of_scope:
            loc = normalize_location(raw)
            self.assertFalse(loc.is_valid_target, f"Expected {raw} to be rejected")
            self.assertIsNone(loc.country)

    def test_explicit_remote_and_hybrid_accepted(self):
        cases = [
            ("Remote — Netherlands", "Netherlands", "remote"),
            ("Hybrid — Amsterdam, Netherlands", "Netherlands", "hybrid"),
            ("Remote within Germany", "Germany", "remote"),
            ("Hybrid — Milan, Italy", "Italy", "hybrid"),
        ]
        for raw, exp_country, exp_remote in cases:
            loc = normalize_location(raw)
            self.assertTrue(loc.is_valid_target)
            self.assertEqual(loc.country, exp_country)
            self.assertEqual(loc.remote_type, exp_remote)

    def test_ambiguous_remote_without_target_country_rejected(self):
        ambiguous = [
            "Remote — Europe",
            "Remote — EMEA",
            "Remote — Worldwide",
            "Work from anywhere",
            "Remote",
        ]
        for raw in ambiguous:
            loc = normalize_location(raw)
            self.assertFalse(loc.is_valid_target, f"Expected ambiguous '{raw}' to be rejected")
            self.assertTrue(loc.is_ambiguous_remote or not loc.is_valid_target)


class TestSearchTaxonomyAndMatrix(unittest.TestCase):
    """Scenario 7: Search taxonomy and country-cluster matrix generation."""

    def test_four_core_clusters_exist(self):
        clusters = get_search_clusters()
        self.assertEqual(len(clusters), 4)
        cluster_ids = {c.cluster_id for c in clusters}
        expected_ids = {"quality_engineering", "telecom_networking", "cybersecurity", "secondary_technical"}
        self.assertEqual(cluster_ids, expected_ids)

    def test_clusters_have_multiple_synonyms(self):
        qe = get_cluster("quality_engineering")
        self.assertIsNotNone(qe)
        self.assertIn("SDET", qe.title_synonyms)
        self.assertIn("QA Automation Engineer", qe.title_synonyms)
        self.assertIn("Verification Engineer", qe.title_synonyms)

        tel = get_cluster("telecom_networking")
        self.assertIn("5G Engineer", tel.title_synonyms)
        self.assertIn("RAN Engineer", tel.title_synonyms)
        self.assertIn("Network Automation Engineer", tel.title_synonyms)

    def test_matrix_generates_netherlands_first_queries(self):
        matrix = SearchMatrix()
        queries = matrix.generate_queries(netherlands_first=True)
        self.assertGreater(len(queries), 10)

        # First batch of queries must all be Netherlands
        nl_queries = [q for q in queries if q.country == "Netherlands"]
        self.assertGreaterEqual(len(nl_queries), 4)
        for i in range(len(nl_queries)):
            self.assertEqual(queries[i].country, "Netherlands")
            self.assertEqual(queries[i].priority_rank, 1)


class TestCompanyAgnosticDiscoveryAndDeduplication(unittest.TestCase):
    """Scenario 3, 4, 5: Company-agnostic search, provider isolation, and deduplication."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_jobs.db"

        # Initialize test schema
        schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
        import sqlite3
        conn = sqlite3.connect(self.db_path)
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_discovers_unregistered_arbitrary_companies(self):
        # Mock provider returning jobs from companies NOT in any registry
        mock_provider = MagicMock(spec=Layer1Provider)
        mock_provider.name = "MockProvider"
        mock_provider.enabled = True
        mock_provider.is_available_for_country.return_value = True
        mock_provider.safe_search.return_value = [
            Layer1Job(
                title="QA Automation Engineer",
                company="Unknown Startup B.V.",
                description="We need automated testing with Python and Playwright for our backend systems.",
                country="Netherlands",
                city="Amsterdam",
                location_raw="Amsterdam, Netherlands",
                remote_type="hybrid",
                source="mock_layer1",
                source_job_id="job_nl_1",
                url="https://unknown-startup.nl/jobs/1",
            ),
            Layer1Job(
                title="5G Network Engineer",
                company="Random Telecom Solutions B.V.",
                description="Hands-on 5G mobile core network routing and automation using Python.",
                country="Netherlands",
                city="Rotterdam",
                location_raw="Rotterdam, Netherlands",
                remote_type="on-site",
                source="mock_layer1",
                source_job_id="job_nl_2",
                url="https://random-telecom.nl/jobs/2",
            ),
        ]

        orchestrator = Layer1Orchestrator(
            db_path=self.db_path,
            providers=[mock_provider],
        )

        stats = orchestrator.run_discovery(
            max_queries=1,
            target_countries_subset=["Netherlands"],
        )
        orchestrator.close()

        self.assertEqual(stats["new_jobs_saved"], 2)
        repo = JobRepository(str(self.db_path))
        jobs = repo.get_unanalyzed_jobs()
        self.assertEqual(len(jobs), 2)
        companies = {j["company"] for j in jobs}
        self.assertIn("Unknown Startup B.V.", companies)
        self.assertIn("Random Telecom Solutions B.V.", companies)
        repo.close()

    def test_provider_isolation_when_one_fails(self):
        # Provider 1 fails (raises Exception)
        failing_provider = MagicMock(spec=Layer1Provider)
        failing_provider.name = "FailingProvider"
        failing_provider.enabled = True
        failing_provider.is_available_for_country.return_value = True
        failing_provider.safe_search.side_effect = RuntimeError("API Rate Limit 429")

        # Provider 2 succeeds
        healthy_provider = MagicMock(spec=Layer1Provider)
        healthy_provider.name = "HealthyProvider"
        healthy_provider.enabled = True
        healthy_provider.is_available_for_country.return_value = True
        healthy_provider.safe_search.return_value = [
            Layer1Job(
                title="Security Engineer",
                company="Resilient Cyber Corp",
                description="SOC monitoring, SIEM, incident response and network security engineering.",
                country="Germany",
                city="Berlin",
                location_raw="Berlin, Germany",
                remote_type="hybrid",
                source="healthy_src",
                source_job_id="sec_100",
                url="https://resilient-cyber.de/jobs/100",
            )
        ]

        orchestrator = Layer1Orchestrator(
            db_path=self.db_path,
            providers=[failing_provider, healthy_provider],
        )

        # Run discovery — must not crash despite provider 1 failure
        stats = orchestrator.run_discovery(
            max_queries=1,
            target_countries_subset=["Germany"],
        )
        orchestrator.close()

        self.assertEqual(stats["new_jobs_saved"], 1)
        self.assertGreaterEqual(stats["errors"], 1)

    def test_cross_provider_deduplication(self):
        # Two providers return the exact same job (same company + normalized title or URL)
        p1 = MagicMock(spec=Layer1Provider)
        p1.name = "ProviderEURES"
        p1.enabled = True
        p1.is_available_for_country.return_value = True
        p1.safe_search.return_value = [
            Layer1Job(
                title="Lead Test Automation Engineer",
                company="Fintech Giants B.V.",
                description="Python automation, API testing with pytest and CI/CD pipelines.",
                country="Netherlands",
                city="Utrecht",
                location_raw="Utrecht, Netherlands",
                remote_type="hybrid",
                source="eures",
                source_job_id="eures_999",
                url="https://fintech-giants.nl/careers/test-engineer",
            )
        ]

        p2 = MagicMock(spec=Layer1Provider)
        p2.name = "ProviderAdzuna"
        p2.enabled = True
        p2.is_available_for_country.return_value = True
        p2.safe_search.return_value = [
            Layer1Job(
                title="Lead Test Automation Engineer",
                company="Fintech Giants",
                description="Python automation, API testing with pytest and CI/CD pipelines.",
                country="Netherlands",
                city="Utrecht",
                location_raw="Utrecht, Netherlands",
                remote_type="hybrid",
                source="adzuna",
                source_job_id="adzuna_111",
                url="https://fintech-giants.nl/careers/test-engineer",  # Same canonical URL
            )
        ]

        orchestrator = Layer1Orchestrator(
            db_path=self.db_path,
            providers=[p1, p2],
        )

        stats = orchestrator.run_discovery(
            max_queries=1,
            target_countries_subset=["Netherlands"],
        )
        orchestrator.close()

        self.assertEqual(stats["total_fetched"], 2)
        self.assertEqual(stats["new_jobs_saved"], 1)
        self.assertEqual(stats["duplicates_skipped"], 1)


class TestLayer1PipelineIntegrationAndLegacyRemoval(unittest.TestCase):
    """Verifies legacy company sources are disabled by default and Layer 1 providers are wired."""

    def test_unified_collector_defaults_layer2_disabled(self):
        import inspect
        from collector.unified_collector import UnifiedCollector

        sig = inspect.signature(UnifiedCollector.collect_from_all_sources)
        params = sig.parameters

        self.assertTrue(params["enable_layer1"].default)
        self.assertFalse(params["enable_greenhouse"].default)
        self.assertFalse(params["enable_lever"].default)
        self.assertFalse(params["enable_ashby"].default)
        self.assertFalse(params["enable_recruitee"].default)
        self.assertFalse(params["enable_arbeitnow"].default)

    @patch("collector.unified_collector.fetch_greenhouse_jobs")
    @patch("collector.unified_collector.fetch_lever_jobs")
    @patch("collector.unified_collector.fetch_ashby_jobs")
    @patch("collector.unified_collector.fetch_recruitee_jobs")
    @patch("collector.unified_collector.fetch_arbeitnow_jobs")
    def test_legacy_scrapers_not_called_by_default(
        self, mock_an, mock_rec, mock_ashby, mock_lever, mock_gh
    ):
        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_db = Path(tmp_dir) / "test.db"
            import sqlite3
            schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
            conn = sqlite3.connect(temp_db)
            with open(schema_path, "r", encoding="utf-8") as f:
                conn.executescript(f.read())
            conn.close()

            from collector.unified_collector import UnifiedCollector
            uc = UnifiedCollector(db_path=temp_db)
            with patch.object(uc.layer1, "run_discovery") as mock_l1:
                mock_l1.return_value = {
                    "total_fetched": 10,
                    "new_jobs_saved": 5,
                    "duplicates_skipped": 5,
                    "passed_hybrid_filter": 10,
                    "provider_summaries": {
                        "EURES": {"fetched": 10, "saved": 5, "duplicates": 5, "filtered": 0, "errors": 0, "status": "active"},
                        "Adzuna": {"fetched": 0, "saved": 0, "duplicates": 0, "filtered": 0, "errors": 0, "status": "disabled (requires API key in .env)"},
                        "TheirStack": {"fetched": 0, "saved": 0, "duplicates": 0, "filtered": 0, "errors": 0, "status": "disabled (requires API key in .env)"},
                        "JSearch": {"fetched": 0, "saved": 0, "duplicates": 0, "filtered": 0, "errors": 0, "status": "disabled (requires API key in .env)"},
                    },
                }

                stats = uc.collect_from_all_sources()

                # Verify all legacy company sources are NOT called
                mock_gh.assert_not_called()
                mock_lever.assert_not_called()
                mock_ashby.assert_not_called()
                mock_rec.assert_not_called()
                mock_an.assert_not_called()

                # Verify Layer 1 was called
                mock_l1.assert_called_once()

                # Verify individual Layer 1 providers present in sources_summary
                self.assertIn("EURES", stats["sources_summary"])
                self.assertIn("Adzuna", stats["sources_summary"])
                self.assertIn("TheirStack", stats["sources_summary"])
                self.assertIn("JSearch", stats["sources_summary"])
                self.assertEqual(stats["sources_summary"]["EURES"]["saved"], 5)
                self.assertIn("disabled", stats["sources_summary"]["Adzuna"]["status"])

            uc.close()

    def test_dashboard_contains_layer1_chips_and_no_legacy_hardcoded_chips(self):
        report_gen_file = Path(__file__).resolve().parents[1] / "reports" / "templates" / "dashboard.html"
        with open(report_gen_file, "r", encoding="utf-8") as f:
            content = f.read()

        # Must have Layer 1 chips
        self.assertIn('id="chip-eures"', content)
        self.assertIn('id="chip-arbeitnow"', content)
        self.assertIn('id="chip-adzuna"', content)
        self.assertIn('id="chip-theirstack"', content)
        self.assertIn('id="chip-jsearch"', content)

        # Must NOT have legacy hardcoded chips
        self.assertNotIn('id="chip-cloudflare"', content)
        self.assertNotIn('id="chip-datadog"', content)
        self.assertNotIn('id="chip-elastic"', content)

    def test_layer1_providers_deduplicate_across_sources(self):
        from collector.providers.arbeitnow_provider import ArbeitnowProvider
        from collector.providers.adzuna_provider import AdzunaProvider

        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_db = Path(tmp_dir) / "test.db"
            import sqlite3
            schema_path = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
            conn = sqlite3.connect(temp_db)
            with open(schema_path, "r", encoding="utf-8") as f:
                conn.executescript(f.read())
            conn.close()

            # Mock providers
            p_eures = EURESProvider(enabled=True)
            p_an = ArbeitnowProvider(enabled=True)
            p_adzuna = AdzunaProvider(app_id="test", app_key="test")

            # EURES returns job 1
            p_eures.search = MagicMock(return_value=[
                Layer1Job(
                    title="QA Automation Engineer",
                    company="ASML",
                    description="Pytest and CI/CD",
                    country="Netherlands",
                    city="Veldhoven",
                    location_raw="Veldhoven, Netherlands",
                    remote_type="hybrid",
                    source="eures",
                    source_job_id="eures_1",
                    url="https://europa.eu/eures/portal/jv-se/jv-details/eures_1",
                )
            ])

            # Arbeitnow returns job 2
            p_an.search = MagicMock(return_value=[
                Layer1Job(
                    title="SDET Lead",
                    company="Booking.com",
                    description="Selenium and Python",
                    country="Netherlands",
                    city="Amsterdam",
                    location_raw="Amsterdam, Netherlands",
                    remote_type="hybrid",
                    source="arbeitnow",
                    source_job_id="an_2",
                    url="https://arbeitnow.com/jobs/sdet-lead",
                )
            ])

            # Adzuna returns job 3 + duplicate of job 1
            p_adzuna.search = MagicMock(return_value=[
                Layer1Job(
                    title="Test Automation Architect",
                    company="Adyen",
                    description="Payment systems automation",
                    country="Netherlands",
                    city="Amsterdam",
                    location_raw="Amsterdam, Netherlands",
                    remote_type="hybrid",
                    source="adzuna",
                    source_job_id="adzuna_3",
                    url="https://www.adzuna.nl/details/9999",
                ),
                Layer1Job(
                    title="QA Automation Engineer",
                    company="ASML",
                    description="Same position already found by EURES",
                    country="Netherlands",
                    city="Veldhoven",
                    location_raw="Veldhoven, Netherlands",
                    remote_type="hybrid",
                    source="adzuna",
                    source_job_id="adzuna_dup",
                    url="https://europa.eu/eures/portal/jv-se/jv-details/eures_1",  # duplicate URL
                ),
            ])

            orchestrator = Layer1Orchestrator(
                db_path=temp_db,
                providers=[p_eures, p_an, p_adzuna],
            )

            stats = orchestrator.run_discovery(
                max_queries=1,
                target_countries_subset=["Netherlands"],
            )
            orchestrator.close()

            # 4 total fetched across the 3 providers
            self.assertEqual(stats["total_fetched"], 4)
            # 3 unique jobs saved, 1 duplicate skipped
            self.assertEqual(stats["new_jobs_saved"], 3)
            self.assertEqual(stats["duplicates_skipped"], 1)

            # Verify provider summaries
            self.assertEqual(stats["provider_summaries"]["EURES"]["saved"], 1)
            self.assertEqual(stats["provider_summaries"]["Arbeitnow"]["saved"], 1)
            self.assertEqual(stats["provider_summaries"]["Adzuna"]["saved"], 1)
            self.assertEqual(stats["provider_summaries"]["Adzuna"]["duplicates"], 1)

            # Verify in SQLite
            repo = JobRepository(db_path=temp_db)
            saved_jobs = repo.get_all_jobs()
            self.assertEqual(len(saved_jobs), 3)
            repo.close()
            companies = {j.company for j in saved_jobs}
            self.assertEqual(companies, {"ASML", "Booking.com", "Adyen"})


if __name__ == "__main__":
    unittest.main()

