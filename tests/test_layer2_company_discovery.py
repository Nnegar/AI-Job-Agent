import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from collector.ats_detector import ATSDetector
from collector.company_discovery import CompanyDiscoveryEngine
from collector.company_normalizer import CompanyNormalizer
from collector.layer2_monitor import Layer2Monitor
from database.company_repository import CompanyRepository
from database.initialize import initialize_database
from database.job_repository import JobRepository

class TestCompanyNormalizer(unittest.TestCase):
    def test_normalize_name(self):
        self.assertEqual(CompanyNormalizer.normalize_name("Adyen B.V."), "Adyen")
        self.assertEqual(CompanyNormalizer.normalize_name("Delivery Hero SE"), "Delivery Hero")
        self.assertEqual(CompanyNormalizer.normalize_name("Siemens AG"), "Siemens")
        self.assertEqual(CompanyNormalizer.normalize_name("Zalando GmbH & Co. KG"), "Zalando")
        self.assertEqual(CompanyNormalizer.normalize_name("ASML Netherlands B.V."), "ASML")
        self.assertEqual(CompanyNormalizer.normalize_name("Booking.com - Netherlands"), "Booking.com")
        self.assertEqual(CompanyNormalizer.normalize_name("TomTom (Netherlands)"), "TomTom")

    def test_to_slug(self):
        self.assertEqual(CompanyNormalizer.to_slug("Adyen B.V."), "adyen")
        self.assertEqual(CompanyNormalizer.to_slug("Delivery Hero SE"), "delivery-hero")
        self.assertEqual(CompanyNormalizer.to_slug("NXP Semiconductors"), "nxp-semiconductors")

    def test_is_agency(self):
        is_ag, reason = CompanyNormalizer.is_agency("Hays Specialist Recruitment")
        self.assertTrue(is_ag)
        self.assertIn("hays", reason.lower())

        is_ag, reason = CompanyNormalizer.is_agency("Randstad Professionals")
        self.assertTrue(is_ag)

        is_ag, reason = CompanyNormalizer.is_agency("Michael Page")
        self.assertTrue(is_ag)

        is_ag, reason = CompanyNormalizer.is_agency("WR.nl Werving & Selectie")
        self.assertTrue(is_ag)

        # Direct employers
        is_ag, _ = CompanyNormalizer.is_agency("Adyen B.V.")
        self.assertFalse(is_ag)

        is_ag, _ = CompanyNormalizer.is_agency("Booking.com")
        self.assertFalse(is_ag)

        is_ag, _ = CompanyNormalizer.is_agency("SAP SE")
        self.assertFalse(is_ag)

    def test_clean_domain(self):
        self.assertEqual(CompanyNormalizer.clean_domain("https://www.adyen.com/careers"), "adyen.com")
        self.assertEqual(CompanyNormalizer.clean_domain("http://jobs.lever.co/company"), "jobs.lever.co")
        self.assertEqual(CompanyNormalizer.clean_domain("zalando.de"), "zalando.de")

class TestCompanyRepository(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        self.tmp.close()
        self.repo = CompanyRepository(self.tmp.name)

    def tearDown(self):
        self.repo.close()
        if os.path.exists(self.tmp.name):
            os.remove(self.tmp.name)

    def test_upsert_and_retrieve_company(self):
        cid = self.repo.upsert_company(
            name="Adyen B.V.",
            normalized_name="Adyen",
            slug="adyen",
            primary_country="Netherlands",
            ats_provider="greenhouse",
            ats_identifier="adyen",
            monitoring_status="active_monitoring",
            qualification_category="A",
            monitoring_priority=85,
        )
        self.assertGreater(cid, 0)

        comp = self.repo.get_company_by_id(cid)
        self.assertIsNotNone(comp)
        self.assertEqual(comp["normalized_name"], "Adyen")
        self.assertEqual(comp["qualification_category"], "A")
        self.assertEqual(comp["monitoring_status"], "active_monitoring")
        self.assertEqual(comp["monitoring_priority"], 85)

        # Upsert again with higher priority and updated career page
        cid2 = self.repo.upsert_company(
            name="Adyen B.V.",
            normalized_name="Adyen",
            slug="adyen",
            primary_country="Netherlands",
            career_page_url="https://careers.adyen.com",
            monitoring_priority=95,
        )
        self.assertEqual(cid, cid2)
        comp2 = self.repo.get_company_by_id(cid)
        self.assertEqual(comp2["monitoring_priority"], 95)
        self.assertEqual(comp2["career_page_url"], "https://careers.adyen.com")
        self.assertEqual(comp2["monitoring_status"], "active_monitoring")

    def test_add_evidence_and_stats(self):
        cid = self.repo.upsert_company(
            name="Northwave Cyber Security",
            normalized_name="Northwave Cyber Security",
            slug="northwave-cyber-security",
            primary_country="Netherlands",
            ats_provider="recruitee",
            ats_identifier="northwavecyber",
            monitoring_status="active_monitoring",
            qualification_category="A",
        )
        eid = self.repo.add_evidence(
            company_id=cid,
            job_id=101,
            trigger_type="actionable_vacancy",
            job_title="Security QA Specialist",
            job_country="Netherlands",
            language_status="compatible",
            relevance_score=88.0,
        )
        self.assertGreater(eid, 0)

        ev_list = self.repo.get_company_evidence(cid)
        self.assertEqual(len(ev_list), 1)
        self.assertEqual(ev_list[0]["trigger_type"], "actionable_vacancy")
        self.assertEqual(ev_list[0]["job_title"], "Security QA Specialist")

        stats = self.repo.get_stats()
        self.assertEqual(stats["total_companies"], 1)
        self.assertEqual(stats["active_monitoring_count"], 1)
        self.assertEqual(stats["total_evidence_records"], 1)

    def test_agency_rejection(self):
        cid = self.repo.upsert_company(
            name="Hays Specialist Recruitment",
            normalized_name="Hays Specialist",
            slug="hays-specialist",
            primary_country="Netherlands",
            is_agency=True,
            qualification_category="C",
            monitoring_status="rejected",
        )
        comp = self.repo.get_company_by_id(cid)
        self.assertEqual(comp["qualification_category"], "C")
        self.assertEqual(comp["monitoring_status"], "rejected")
        self.assertEqual(comp["is_agency"], 1)


class TestATSDetector(unittest.TestCase):
    def test_detect_from_url(self):
        # Greenhouse
        res = ATSDetector.detect_from_url("https://boards.greenhouse.io/cloudflare/jobs/12345")
        self.assertEqual(res, ("greenhouse", "cloudflare"))

        res = ATSDetector.detect_from_url("https://job-boards.greenhouse.io/adyen/jobs/6789")
        self.assertEqual(res, ("greenhouse", "adyen"))

        # Lever
        res = ATSDetector.detect_from_url("https://jobs.lever.co/spotify/abcdef-1234")
        self.assertEqual(res, ("lever", "spotify"))

        # Ashby
        res = ATSDetector.detect_from_url("https://jobs.ashbyhq.com/synthesia/111-222")
        self.assertEqual(res, ("ashby", "synthesia"))

        # Recruitee
        res = ATSDetector.detect_from_url("https://northwave.recruitee.com/o/qa-engineer")
        self.assertEqual(res, ("recruitee", "northwave"))

        # Non-ATS / generic job board
        res = ATSDetector.detect_from_url("https://www.linkedin.com/jobs/view/1234567")
        self.assertIsNone(res)

        res = ATSDetector.detect_from_url("https://ec.europa.eu/eures/eures-apps/job-vacancy/#/detail/123")
        self.assertIsNone(res)


class TestCompanyDiscoveryEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        self.tmp.close()
        self.repo = CompanyRepository(self.tmp.name)
        self.engine = CompanyDiscoveryEngine(self.repo, max_active=2)  # Small cap for test

    def tearDown(self):
        self.repo.close()
        if os.path.exists(self.tmp.name):
            os.remove(self.tmp.name)

    def test_category_a_condition1_actionable(self):
        job = {
            "id": 1,
            "company": "Adyen B.V.",
            "title": "Senior QA Engineer",
            "country": "Netherlands",
            "url": "https://boards.greenhouse.io/adyen/jobs/101",
        }
        s1 = {"relevance_score": 85, "language_status": "compatible"}
        s2 = {"match_score": 80, "reasoning": "Strong match"}
        s3 = {"decision": "apply"}

        res = self.engine.evaluate_job(job, s1, s2, s3, auto_probe_ats=False)
        self.assertIsNotNone(res)
        self.assertEqual(res["category"], "A")
        self.assertEqual(res["status"], "active_monitoring")  # Under cap (0 < 2)
        self.assertEqual(res["priority"], 90)
        self.assertEqual(res["ats_provider"], "greenhouse")
        self.assertEqual(res["ats_identifier"], "adyen")

    def test_category_a_condition2_language_compatible_unsuitable(self):
        job = {
            "id": 2,
            "company": "Delivery Hero SE",
            "title": "Staff QA Automation Architect",
            "country": "Germany",
            "url": "https://jobs.lever.co/deliveryhero/202",
        }
        # English compatible, high technical relevance, but candidate rejected in Stage 2 due to 10+ yrs required
        s1 = {"relevance_score": 80, "language_status": "compatible"}
        s2 = {"match_score": 45, "reasoning": "Candidate lacks 10+ years staff architecture experience"}
        s3 = {"decision": "reject"}

        res = self.engine.evaluate_job(job, s1, s2, s3, auto_probe_ats=False)
        self.assertIsNotNone(res)
        self.assertEqual(res["category"], "A")
        self.assertEqual(res["status"], "active_monitoring")  # Under cap (1 < 2)
        self.assertEqual(res["priority"], 70)  # DE: 50 + 20
        self.assertEqual(res["ats_provider"], "lever")

    def test_category_b_manual_review_for_unknown_language(self):
        job = {
            "id": 3,
            "company": "ASML",
            "title": "Software Test Engineer",
            "country": "Netherlands",
            "url": "https://www.asml.com/careers/303",
        }
        s1 = {"relevance_score": 80, "language_status": "unknown"}

        res = self.engine.evaluate_job(job, s1, None, None, auto_probe_ats=False)
        self.assertIsNotNone(res)
        self.assertEqual(res["category"], "B")
        self.assertEqual(res["status"], "manual_review")
        self.assertEqual(res["priority"], 50)  # NL: 60 - 10

    def test_category_c_language_incompatible(self):
        job = {
            "id": 4,
            "company": "BMW Group",
            "title": "Testingenieur",
            "country": "Germany",
            "url": "https://bmw.de/jobs/404",
        }
        s1 = {"relevance_score": 85, "language_status": "incompatible", "language_reason": "Verhandlungssicheres Deutsch erforderlich"}

        res = self.engine.evaluate_job(job, s1, None, None, auto_probe_ats=False)
        self.assertIsNotNone(res)
        self.assertEqual(res["category"], "C")
        # Incompatible vacancy must NOT reject the employer; company remains eligible
        self.assertEqual(res["status"], "discovered")
        self.assertEqual(res["priority"], 0)
        comp = self.repo.get_company_by_id(res["company_id"])
        self.assertIsNotNone(comp)
        self.assertEqual(comp["monitoring_status"], "discovered")
        self.assertNotEqual(comp["monitoring_status"], "rejected")

    # =========================================================================
    # Section 20 — Company-vs-Job Separation Tests (Tests 1 to 7)
    # =========================================================================
    def test_section20_test1_incompatible_language_job(self):
        """Test 1: Company has a vacancy with incompatible language.
        Expected: Job can be rejected; company remains eligible unless company-level evidence.
        """
        job = {
            "id": 101,
            "company": "ASML Netherlands",
            "title": "Senior Metrology Engineer",
            "country": "Netherlands",
            "url": "https://asml.com/careers/101",
        }
        s1 = {"relevance_score": 90, "language_status": "incompatible", "language_reason": "Dutch mandatory"}
        res = self.engine.evaluate_job(job, s1, None, None, auto_probe_ats=False)

        self.assertIsNotNone(res)
        # Vacancy is not qualified for monitoring, but company status is NOT rejected
        self.assertEqual(res["status"], "discovered")
        comp = self.repo.get_company_by_slug("asml")
        self.assertIsNotNone(comp)
        self.assertEqual(comp["monitoring_status"], "discovered")
        self.assertFalse(bool(comp["is_agency"]))
        # Verify evidence recorded
        evidence = self.repo.get_company_evidence(comp["id"])
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["trigger_type"], "language_incompatible")

    def test_section20_test2_irrelevant_job(self):
        """Test 2: Company has one irrelevant vacancy.
        Expected: Vacancy rejected; company not automatically rejected.
        """
        job = {
            "id": 102,
            "company": "Philips",
            "title": "Executive Assistant to Vice President",
            "country": "Netherlands",
            "url": "https://philips.com/careers/102",
        }
        s1 = {"relevance_score": 20, "language_status": "compatible"}
        res = self.engine.evaluate_job(job, s1, None, None, auto_probe_ats=False)

        self.assertIsNotNone(res)
        self.assertEqual(res["status"], "discovered")
        comp = self.repo.get_company_by_slug("philips")
        self.assertIsNotNone(comp)
        self.assertEqual(comp["monitoring_status"], "discovered")
        self.assertNotEqual(comp["monitoring_status"], "rejected")

    def test_section20_test3_experience_mismatch(self):
        """Test 3: Language compatible, technical relevance high, experience requirement too high.
        Expected: Job rejected for candidate; company qualifies for monitoring evidence (Category A).
        """
        job = {
            "id": 103,
            "company": "Elastic",
            "title": "Principal QA Automation Architect",
            "country": "Netherlands",
            "url": "https://elastic.co/careers/103",
        }
        s1 = {"relevance_score": 88, "language_status": "compatible"}
        s2 = {"match_score": 40, "reasoning": "Candidate lacks 12+ years distributed systems architect experience"}
        s3 = {"decision": "reject"}

        res = self.engine.evaluate_job(job, s1, s2, s3, auto_probe_ats=False)
        self.assertIsNotNone(res)
        self.assertEqual(res["category"], "A")
        self.assertIn(res["status"], ("monitoring_candidate", "active_monitoring"))
        self.assertGreaterEqual(res["priority"], 70)
        # Evidence trigger is language_compatible_unsuitable
        comp = self.repo.get_company_by_slug("elastic")
        evidence = self.repo.get_company_evidence(comp["id"])
        self.assertEqual(evidence[0]["trigger_type"], "language_compatible_unsuitable")

    def test_section20_test4_actionable_vacancy(self):
        """Test 4: Job reaches Action Plan.
        Expected: Company qualifies for monitoring (Category A, high priority).
        """
        job = {
            "id": 104,
            "company": "Miro",
            "title": "QA Automation Engineer",
            "country": "Netherlands",
            "url": "https://miro.com/careers/104",
        }
        s1 = {"relevance_score": 92, "language_status": "compatible"}
        s2 = {"match_score": 85, "reasoning": "Great fit with Python and Playwright"}
        s3 = {"decision": "apply"}

        res = self.engine.evaluate_job(job, s1, s2, s3, auto_probe_ats=False)
        self.assertIsNotNone(res)
        self.assertEqual(res["category"], "A")
        self.assertEqual(res["priority"], 90)  # NL actionable = 60 + 30
        comp = self.repo.get_company_by_slug("miro")
        self.assertEqual(comp["qualification_category"], "A")

    def test_section20_test5_agency(self):
        """Test 5: Confirmed recruitment agency.
        Expected: Company can be rejected at company level.
        """
        job = {
            "id": 105,
            "company": "Michael Page Netherlands",
            "title": "Lead Software QA Engineer",
            "country": "Netherlands",
            "url": "https://michaelpage.nl/jobs/105",
        }
        s1 = {"relevance_score": 90, "language_status": "compatible"}
        s3 = {"decision": "apply"}

        res = self.engine.evaluate_job(job, s1, None, s3, auto_probe_ats=False)
        self.assertIsNotNone(res)
        self.assertEqual(res["category"], "C")
        self.assertEqual(res["status"], "rejected")
        comp = self.repo.get_company_by_slug("michael-page")
        self.assertEqual(comp["monitoring_status"], "rejected")
        self.assertEqual(comp["qualification_category"], "C")
        self.assertTrue(bool(comp["is_agency"]))

    def test_section20_test6_multiple_jobs(self):
        """Test 6: Company has:
        Job A -> incompatible language
        Job B -> highly relevant English job
        Expected: Company remains eligible (Category A); Job A rejected; Job B can continue.
        """
        job_a = {
            "id": 1061,
            "company": "Coolblue BV",
            "title": "Klantenservice Tester (Nederlands vereist)",
            "country": "Netherlands",
            "url": "https://coolblue.nl/jobs/1061",
        }
        s1_a = {"relevance_score": 70, "language_status": "incompatible", "language_reason": "Vloeiend Nederlands verplicht"}

        job_b = {
            "id": 1062,
            "company": "Coolblue BV",
            "title": "Senior QA Automation Engineer",
            "country": "Netherlands",
            "url": "https://coolblue.nl/jobs/1062",
        }
        s1_b = {"relevance_score": 85, "language_status": "compatible"}
        s2_b = {"match_score": 50, "reasoning": "Missing cloud certs"}

        # 1. Job A evaluated first
        res_a = self.engine.evaluate_job(job_a, s1_a, None, None, auto_probe_ats=False)
        self.assertEqual(res_a["status"], "discovered")
        comp_a = self.repo.get_company_by_slug("coolblue")
        self.assertEqual(comp_a["monitoring_status"], "discovered")

        # 2. Job B evaluated second -> promotes to Category A
        res_b = self.engine.evaluate_job(job_b, s1_b, s2_b, None, auto_probe_ats=False)
        self.assertEqual(res_b["category"], "A")
        comp_b = self.repo.get_company_by_slug("coolblue")
        self.assertEqual(comp_b["qualification_category"], "A")
        self.assertIn(comp_b["monitoring_status"], ("monitoring_candidate", "active_monitoring"))

        # 3. Third job with incompatible language comes later -> must NOT downgrade Category A
        job_c = {
            "id": 1063,
            "company": "Coolblue BV",
            "title": "Magazijn Teamleider",
            "country": "Netherlands",
            "url": "https://coolblue.nl/jobs/1063",
        }
        s1_c = {"relevance_score": 15, "language_status": "incompatible"}
        self.engine.evaluate_job(job_c, s1_c, None, None, auto_probe_ats=False)
        comp_c = self.repo.get_company_by_slug("coolblue")
        self.assertEqual(comp_c["qualification_category"], "A")
        self.assertIn(comp_c["monitoring_status"], ("monitoring_candidate", "active_monitoring"))

    def test_section20_test7_idempotency(self):
        """Test 7: Idempotency.
        Running company discovery twice must not create duplicate company records
        or duplicate evidence records.
        """
        job = {
            "id": 107,
            "company": "Bunq B.V.",
            "title": "Backend QA Engineer",
            "country": "Netherlands",
            "url": "https://bunq.com/careers/107",
        }
        s1 = {"relevance_score": 85, "language_status": "compatible"}
        s2 = {"match_score": 80, "reasoning": "Good fit"}
        s3 = {"decision": "apply"}

        # First evaluation
        res1 = self.engine.evaluate_job(job, s1, s2, s3, auto_probe_ats=False)
        comp1 = self.repo.get_company_by_slug("bunq")
        evidence1 = self.repo.get_company_evidence(comp1["id"])
        self.assertEqual(len(evidence1), 1)

        # Second evaluation with identical job and pipeline data
        res2 = self.engine.evaluate_job(job, s1, s2, s3, auto_probe_ats=False)
        self.assertEqual(res1["company_id"], res2["company_id"])

        # Check companies count in repo
        comps, total = self.repo.get_companies(search="bunq")
        self.assertEqual(total, 1)

        # Check evidence count: must remain exactly 1
        evidence2 = self.repo.get_company_evidence(comp1["id"])
        self.assertEqual(len(evidence2), 1)

    def test_category_c_agency(self):
        job = {
            "id": 5,
            "company": "Randstad Professionals",
            "title": "QA Engineer",
            "country": "Netherlands",
            "url": "https://randstad.nl/jobs/505",
        }
        res = self.engine.evaluate_job(job, None, None, None, auto_probe_ats=False)
        self.assertIsNotNone(res)
        self.assertEqual(res["category"], "C")
        self.assertEqual(res["status"], "rejected")

    def test_active_monitoring_cap_enforced(self):
        # We already added Adyen and Delivery Hero when cap is 2
        # Let's add a 3rd Category A company with ATS
        self.test_category_a_condition1_actionable()
        self.test_category_a_condition2_language_compatible_unsuitable()

        job3 = {
            "id": 6,
            "company": "Synthesia",
            "title": "QA Lead",
            "country": "Netherlands",
            "url": "https://jobs.ashbyhq.com/synthesia/606",
        }
        s1 = {"relevance_score": 90, "language_status": "compatible"}
        s3 = {"decision": "apply"}

        res = self.engine.evaluate_job(job3, s1, None, s3, auto_probe_ats=False)
        self.assertIsNotNone(res)
        self.assertEqual(res["category"], "A")
        # Since cap is 2 and we already have 2 active companies, Synthesia becomes monitoring_candidate
        self.assertEqual(res["status"], "monitoring_candidate")


class TestLayer2Monitor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        self.tmp.close()
        initialize_database(self.tmp.name)
        self.comp_repo = CompanyRepository(self.tmp.name)
        self.job_repo = JobRepository(self.tmp.name)
        # Seed an active company
        self.comp_repo.upsert_company(
            name="Optics11",
            normalized_name="Optics11",
            slug="optics11",
            primary_country="Netherlands",
            ats_provider="recruitee",
            ats_identifier="optics11",
            monitoring_status="active_monitoring",
            qualification_category="A",
            monitoring_priority=80,
        )

    def tearDown(self):
        self.comp_repo.close()
        self.job_repo.close()
        if os.path.exists(self.tmp.name):
            os.remove(self.tmp.name)

    @patch("collector.layer2_monitor.fetch_recruitee_jobs")
    def test_run_monitoring_flow(self, mock_fetch):
        mock_fetch.return_value = [
            {
                "id": "optics-101",
                "external_id": "optics-101",
                "source_job_id": "optics-101",
                "title": "Senior Optical QA Engineer",
                "company": "Optics11",
                "location": "Amsterdam, Netherlands",
                "country": "Netherlands",
                "url": "https://optics11.recruitee.com/o/senior-qa-engineer",
                "description": "Looking for senior QA engineer in automated optical systems with Python and CI/CD.",
                "source": "recruitee",
            }
        ]

        monitor = Layer2Monitor(self.tmp.name)
        stats = monitor.run_monitoring(max_companies=10)
        monitor.close()

        self.assertEqual(stats["companies_monitored"], 1)
        self.assertEqual(stats["total_fetched"], 1)
        self.assertEqual(stats["new_jobs_saved"], 1)
        self.assertEqual(stats["duplicates_skipped"], 0)

        # Verify job saved in database
        saved_jobs = self.job_repo.get_unanalyzed_jobs(limit=10)
        self.assertEqual(len(saved_jobs), 1)
        self.assertEqual(saved_jobs[0]["title"], "Senior Optical QA Engineer")
        self.assertEqual(saved_jobs[0]["source"], "layer2_recruitee")

        # Verify company metrics updated
        comp = self.comp_repo.get_company_by_slug("optics11")
        self.assertEqual(comp["total_vacancies_found"], 1)
        self.assertIsNotNone(comp["last_monitored_at"])

        # Second run: identical job should be deduplicated
        monitor2 = Layer2Monitor(self.tmp.name)
        stats2 = monitor2.run_monitoring(max_companies=10)
        monitor2.close()

        self.assertEqual(stats2["total_fetched"], 1)
        self.assertEqual(stats2["new_jobs_saved"], 0)
        self.assertEqual(stats2["duplicates_skipped"], 1)

    def test_evidence_idempotency_and_upgrade(self):
        cid = self.comp_repo.upsert_company(
            name="TestCorp",
            normalized_name="TestCorp",
            slug="testcorp",
            primary_country="Netherlands",
            qualification_category="A",
            monitoring_status="active_monitoring",
        )
        # First insertion: low_relevance
        eid1 = self.comp_repo.add_evidence(
            company_id=cid,
            job_id=9999,
            trigger_type="low_relevance",
            job_title="Software Engineer",
            relevance_score=35.0,
        )
        # Second call with same company_id and job_id: upgrades to language_compatible_unsuitable
        eid2 = self.comp_repo.add_evidence(
            company_id=cid,
            job_id=9999,
            trigger_type="language_compatible_unsuitable",
            job_title="Software Engineer",
            relevance_score=85.0,
            rejection_reason="seniority",
        )
        self.assertEqual(eid1, eid2)

        # Verify only 1 row exists in company_discovery_evidence
        cursor = self.comp_repo.connection.cursor()
        rows = cursor.execute(
            "SELECT id, trigger_type, relevance_score, rejection_reason FROM company_discovery_evidence WHERE company_id = ? AND job_id = ?",
            (cid, 9999),
        ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["trigger_type"], "language_compatible_unsuitable")
        self.assertEqual(rows[0]["relevance_score"], 85.0)
        self.assertEqual(rows[0]["rejection_reason"], "seniority")

    @patch("collector.greenhouse.urlopen")
    def test_greenhouse_european_filtering(self, mock_urlopen):
        import io
        import json
        from collector.greenhouse import fetch_greenhouse_jobs

        mock_payload = {
            "jobs": [
                {
                    "id": 101,
                    "title": "Software Engineer",
                    "absolute_url": "https://boards.greenhouse.io/test/jobs/101",
                    "location": {"name": "San Francisco, CA"},
                    "content": "<p>Build cloud software</p>",
                },
                {
                    "id": 102,
                    "title": "Backend Engineer",
                    "absolute_url": "https://boards.greenhouse.io/test/jobs/102",
                    "location": {"name": "Amsterdam, Netherlands"},
                    "content": "<p>Build European cloud software</p>",
                },
            ]
        }
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(mock_payload).encode("utf-8")
        mock_resp.__enter__.return_value = io.BytesIO(json.dumps(mock_payload).encode("utf-8"))
        mock_urlopen.return_value = mock_resp

        # With filter_europe=True (default)
        filtered_jobs = fetch_greenhouse_jobs("test", "TestCorp", filter_europe=True)
        self.assertEqual(len(filtered_jobs), 1)
        self.assertEqual(filtered_jobs[0]["external_id"], "102")
        self.assertEqual(filtered_jobs[0]["location"], "Amsterdam, Netherlands")

        # With filter_europe=False
        mock_resp.__enter__.return_value = io.BytesIO(json.dumps(mock_payload).encode("utf-8"))
        all_jobs = fetch_greenhouse_jobs("test", "TestCorp", filter_europe=False)
        self.assertEqual(len(all_jobs), 2)

    def test_ats_verification_adapter(self):
        from analyzer.qualification.verification import VacancyVerifier

        verifier = VacancyVerifier(budget=5)
        job = {
            "source": "layer2_greenhouse",
            "company": "Samsara",
            "title": "Software Engineer",
            "location": "Amsterdam, Netherlands",
            "url": "https://boards.greenhouse.io/samsara/jobs/999",
            "description": "We are seeking an experienced Software Engineer to join our expanding engineering team in Amsterdam. Candidates should have demonstrated proficiency in Python, Go, and distributed cloud systems. Fluency in English is required for daily collaboration across global offices. A minimum of 2 years of relevant software development experience is preferred.",
        }
        result = verifier.verify(job)
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["full_description"])
        self.assertEqual(result["employer"], "Samsara")
        self.assertIn("language_requirements", result)
        # Verifier shouldn't have deducted from network budget because description was present
        self.assertEqual(verifier.remaining, 5)


if __name__ == "__main__":
    unittest.main()
