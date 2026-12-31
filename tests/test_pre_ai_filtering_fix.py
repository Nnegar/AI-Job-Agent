"""Unit tests verifying the Pre-AI Filtering Bottleneck Fix.

Ensures:
1. Technically plausible jobs with non-keyword titles (weak titles) are NOT discarded.
2. Valid vacancies with empty descriptions (e.g. search result cards) are NOT discarded.
3. Pure corporate non-target functions (Sales Manager, Recruiter, HR) are cleanly rejected,
   while technical roles with broad terms (Sales Engineer, Solutions Engineer) are preserved.
4. Out-of-scope geographic locations (US, UK) are rejected.
5. Duplicates are rejected by deduplication.
6. Employer mismatches in Layer 2 public search are rejected.
7. New valid jobs are persisted to SQLite and returned by get_unanalyzed_jobs().
8. Pre-AI metadata signals (title_match, description_match, pre_ai_classification, pre_ai_relevance_signal) are attached.
"""

from collections import Counter
from pathlib import Path
import sqlite3
import tempfile
import unittest

from collector.base_provider import Layer1Job
from collector.company_searcher import validate_company_job
from collector.deduplicator import JobDeduplicator
from collector.hybrid_filter import classify_job, filter_jobs_for_ai, is_non_target_title
from collector.location_normalizer import normalize_location
from database.initialize import initialize_database
from database.job_repository import JobRepository


class TestPreAIFilteringFix(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "jobs.db"
        initialize_database(self.db_path)
        self.job_repo = JobRepository(str(self.db_path))
        self.deduplicator = JobDeduplicator(self.db_path)

    def tearDown(self):
        self.job_repo.close()
        self.tmp_dir.cleanup()

    def test_01_weak_title_not_discarded(self):
        """Test 1: Plausible jobs whose titles are not in TITLE_KEYWORDS must still reach Stage 1."""
        non_keyword_jobs = [
            {"title": "Platform Engineer", "location": "Amsterdam, Netherlands", "description": "Cloud platform infrastructure with Kubernetes."},
            {"title": "Systems Specialist", "location": "Eindhoven, Netherlands", "description": "Linux and high-availability systems."},
            {"title": "Software Developer", "location": "Utrecht, Netherlands", "description": "Python backend development."},
            {"title": "Network Systems Specialist", "location": "Rotterdam, Netherlands", "description": "Routing protocols and network switches."},
            {"title": "Infrastructure Specialist", "location": "Amsterdam, Netherlands", "description": "Virtualization and storage clusters."},
        ]

        candidates, stats = filter_jobs_for_ai(non_keyword_jobs)

        # All 5 must be preserved as candidates for AI
        self.assertEqual(len(candidates), 5)
        for cand in candidates:
            self.assertIn(cand["pre_ai_classification"], ("strong_match", "weak_match"))
            self.assertIn("pre_ai_relevance_signal", cand)
            self.assertIn("title_match", cand)
            self.assertIn("description_match", cand)

        # Verify persistence and stage 1 queue availability
        for idx, cand in enumerate(candidates, start=2000):
            cand["source"] = "test_src"
            cand["source_job_id"] = f"wk_{idx}"
            cand["url"] = f"https://example.com/wk_{idx}"
            cand["country"] = "Netherlands"
            cand["city"] = "Amsterdam"
            cand["external_id"] = f"wk_{idx}"
            self.job_repo.save_job(cand)

        unanalyzed = self.job_repo.get_unanalyzed_jobs()
        unanalyzed_titles = [j["title"] for j in unanalyzed]
        for job in non_keyword_jobs:
            self.assertIn(job["title"], unanalyzed_titles)

    def test_02_empty_description_not_rejected(self):
        """Test 2: A valid job with description = '' (e.g. Adzuna card) must not be rejected."""
        card_jobs = [
            {"title": "Senior QA Automation Engineer", "location": "Amsterdam, Netherlands", "description": ""},
            {"title": "Systems Engineer", "location": "Eindhoven, Netherlands", "description": None},
            {"title": "Software Developer", "location": "Utrecht, Netherlands", "description": "   "},
        ]

        candidates, stats = filter_jobs_for_ai(card_jobs)
        self.assertEqual(len(candidates), 3)

        # First job matches title keyword, description is empty
        self.assertTrue(candidates[0]["title_match"])
        self.assertFalse(candidates[0]["description_match"])
        self.assertEqual(candidates[0]["pre_ai_classification"], "strong_match")

        # Second job has non-keyword title and empty description: classified as weak_match but NOT discarded
        self.assertEqual(candidates[1]["pre_ai_classification"], "weak_match")
        self.assertEqual(candidates[1]["pre_ai_relevance_signal"], "weak")

        # Third job
        self.assertEqual(candidates[2]["pre_ai_classification"], "weak_match")

    def test_03_clearly_irrelevant_roles_rejected_while_technical_preserved(self):
        """Test 3: Clearly irrelevant corporate roles are rejected; technical roles with broad terms are preserved."""
        corporate_rejections = [
            "Sales Manager",
            "Sales Representative",
            "Account Executive",
            "Marketing Specialist",
            "Talent Acquisition Specialist",
            "Recruiter",
            "Human Resources Manager",
            "Payroll Administrator",
            "Legal Counsel",
            "Director of Finance",
        ]
        for title in corporate_rejections:
            self.assertTrue(is_non_target_title(title), f"Expected '{title}' to be recognized as non-target corporate title")
            decision, _, _ = classify_job({"title": title, "location": "Amsterdam, Netherlands"})
            self.assertEqual(decision, "non_target_function", f"Expected '{title}' to be rejected as non_target_function")

        # Technical roles containing broad words must NOT be rejected
        technical_roles = [
            "Sales Engineer",
            "Technical Account Manager",
            "Solutions Engineer",
            "Customer Success Engineer",
            "Implementation Engineer",
            "Technical Consultant",
            "Product Manager",
            "Technical Product Manager",
            "Product Manager - AI Platform",
        ]
        for title in technical_roles:
            self.assertFalse(is_non_target_title(title), f"Expected '{title}' NOT to be rejected as non-target corporate title")
            decision, _, _ = classify_job({"title": title, "location": "Amsterdam, Netherlands"})
            self.assertIn(decision, ("strong_match", "weak_match"), f"Expected '{title}' to proceed towards AI queue")

    def test_04_out_of_scope_country_rejected(self):
        """Test 4: Postings in out-of-scope countries (US, UK) must still be rejected before Stage 1."""
        foreign_jobs = [
            {"title": "QA Engineer", "location": "London, United Kingdom", "description": "Python test automation"},
            {"title": "Security Engineer", "location": "San Francisco, United States", "description": "Cloud security"},
            {"title": "Network Engineer", "location": "Sydney, Australia", "description": "Routing and switching"},
        ]

        # In location normalizer
        for j in foreign_jobs:
            loc = normalize_location(j["location"])
            self.assertFalse(loc.is_valid_target)

        # In hybrid filter
        for j in foreign_jobs:
            decision, _, priority = classify_job(j)
            self.assertEqual(priority["location_priority"], "outside")
            self.assertEqual(decision, "outside_region")

        candidates, stats = filter_jobs_for_ai(foreign_jobs)
        self.assertEqual(len(candidates), 0)
        self.assertEqual(stats["outside_region"], 3)

    def test_05_duplicate_rejected_by_deduplication(self):
        """Test 5: Duplicate jobs must be rejected by deduplication."""
        job = {
            "title": "Software Test Engineer",
            "company": "TestCorp BV",
            "location": "Amsterdam, Netherlands",
            "source": "lever",
            "source_job_id": "job_dup_1",
            "url": "https://example.com/jobs/dup1",
            "external_id": "job_dup_1",
            "description": "Python pytest automation",
        }

        # First insertion
        is_dup, reason = self.deduplicator.is_duplicate(job)
        self.assertFalse(is_dup)
        inserted = self.job_repo.save_job(job)
        self.assertTrue(inserted)
        self.deduplicator.register_job(job)

        # Attempt duplicate via exact URL
        is_dup_url, reason_url = self.deduplicator.is_duplicate(job)
        self.assertTrue(is_dup_url)
        self.assertEqual(reason_url, "duplicate_url")

        # Attempt duplicate via (source, source_job_id) with altered URL
        dup_job_id = dict(job, url="https://example.com/jobs/dup1_alt")
        is_dup_id, reason_id = self.deduplicator.is_duplicate(dup_job_id)
        self.assertTrue(is_dup_id)
        self.assertEqual(reason_id, "duplicate_source_id")

        # Attempt duplicate via semantic signature from another source
        dup_sig = dict(job, source="greenhouse", source_job_id="gh_999", url="https://boards.greenhouse.io/testcorp/999")
        is_dup_sig, reason_sig = self.deduplicator.is_duplicate(dup_sig)
        self.assertTrue(is_dup_sig)
        self.assertEqual(reason_sig, "duplicate_semantic_signature")

    def test_06_layer2_employer_mismatch_rejected(self):
        """Test 6: Public search vacancy belonging to a different employer must be rejected."""
        target_company = {
            "name": "Lely",
            "primary_country": "Netherlands",
            "website_url": "https://www.lely.com",
        }

        # Case A: Totally unrelated company
        unrelated_job = Layer1Job(
            title="Senior Test Engineer",
            company="Randstad Staffing",
            description="Testing position for client",
            location_raw="Maassluis, Netherlands",
            country="Netherlands",
            city="Maassluis",
            remote_type="on-site",
            source="adzuna",
            source_job_id="unrelated_1",
            url="https://www.adzuna.nl/details/1",
        )
        is_valid, reason = validate_company_job(unrelated_job, target_company)
        self.assertFalse(is_valid)
        self.assertIn("agency", reason.lower())

        # Case B: Other company with no relation
        other_job = Layer1Job(
            title="Embedded Software Engineer",
            company="Philips",
            description="Medical device development",
            location_raw="Eindhoven, Netherlands",
            country="Netherlands",
            city="Eindhoven",
            remote_type="on-site",
            source="adzuna",
            source_job_id="unrelated_2",
            url="https://www.adzuna.nl/details/2",
        )
        is_valid_other, reason_other = validate_company_job(other_job, target_company)
        self.assertFalse(is_valid_other)
        self.assertIn("mismatch", reason_other.lower())

        # Case C: Correct employer matches
        matching_job = Layer1Job(
            title="Test Automation Engineer",
            company="Lely",
            description="Robotics test automation",
            location_raw="Maassluis, Netherlands",
            country="Netherlands",
            city="Maassluis",
            remote_type="on-site",
            source="adzuna",
            source_job_id="matching_1",
            url="https://www.adzuna.nl/details/3",
        )
        is_valid_match, reason_match = validate_company_job(matching_job, target_company)
        self.assertTrue(is_valid_match)

    def test_07_new_job_becomes_eligible_for_get_unanalyzed_jobs(self):
        """Test 7: A new valid job that passed deterministic validation must appear in get_unanalyzed_jobs()."""
        raw_job = {
            "title": "Network Automation Engineer",
            "company": "TelecomOps",
            "location": "Amsterdam, Netherlands",
            "description": "Python, Netmiko, and Ansible for BGP/OSPF router provisioning.",
            "source": "layer2_ats",
            "source_job_id": "auto_net_1",
            "external_id": "auto_net_1",
            "url": "https://telecomops.nl/careers/auto_net_1",
            "country": "Netherlands",
            "city": "Amsterdam",
        }

        candidates, stats = filter_jobs_for_ai([raw_job])
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]

        # Insert to database
        inserted = self.job_repo.save_job(candidate)
        self.assertTrue(inserted)

        # Retrieve newly inserted ID
        cursor = self.job_repo.connection.cursor()
        row = cursor.execute("SELECT id, pre_ai_classification, pre_ai_relevance_signal FROM jobs WHERE url = ?", (candidate["url"],)).fetchone()
        self.assertIsNotNone(row)
        new_id = row[0]
        self.assertEqual(row[1], "strong_match")
        self.assertIn(row[2], ("medium", "high"))

        # Because pipeline boundary is preserved_through (default 0 for new db),
        # get_unanalyzed_jobs must return it
        unanalyzed = self.job_repo.get_unanalyzed_jobs()
        job_ids = [j["id"] for j in unanalyzed]
        self.assertIn(new_id, job_ids)

    def test_08_missing_title_rejected_as_structural_invalidity(self):
        """Test 8: Vacancies with missing or whitespace-only titles are cleanly rejected."""
        bad_jobs = [
            {"title": "", "location": "Amsterdam, Netherlands", "description": "Good description"},
            {"title": "   ", "location": "Amsterdam, Netherlands", "description": "Good description"},
            {"title": None, "location": "Amsterdam, Netherlands", "description": "Good description"},
        ]
        candidates, stats = filter_jobs_for_ai(bad_jobs)
        self.assertEqual(len(candidates), 0)
        self.assertEqual(stats["missing_title"], 3)


if __name__ == "__main__":
    unittest.main()
