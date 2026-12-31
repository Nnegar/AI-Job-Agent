"""
Comprehensive Unit & Integration Test Suite for Manual Application Entry.
Tests all 15 requirements:
1. New manual job creation (source='manual', unique UUID ID, posted_at handling).
2. Existing job by exact URL (no duplicate row, preserve source).
3. Existing job by normalized URL (query params stripped).
4. Existing job enrichment (missing fields filled, non-empty fields never overwritten).
5. Existing prepared/discovered application transitions to 'applied'.
6. Already-applied application updates without duplicates.
7. Ambiguous semantic match (company + title alone does NOT merge).
8. Manual job excluded from Stage 1 (JobRepository.get_unanalyzed_jobs).
9. Existing pipeline job with manual origin excluded from Stage 1.
10. Zero fake AI records in Stage 1, Stage 2, or Stage 3.
11. Zero OpenRouter calls.
12. API POST /api/applications/manual returns 200 OK.
13. API validation error produces 400 response.
14. Pipeline tracker displays score=None, priority=None, origin='manual_entry'.
15. Action Queue excludes manual applied jobs.
"""

import datetime
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from http.server import HTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

import analyzer.pipeline_runner
from database.application_repository import ApplicationRepository, normalize_status
from database.job_repository import JobRepository
from scripts.serve_dashboard import DashboardHandler, find_free_port

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = PROJECT_ROOT / "database" / "schema.sql"


def init_db(db_path: str):
    conn = sqlite3.connect(db_path)
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        conn.executescript(f.read())
    conn.close()


class TestManualApplicationEntry(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "test_jobs.db")
        init_db(self.db_path)
        self.app_repo = ApplicationRepository(db_path=self.db_path)
        self.job_repo = JobRepository(db_path=self.db_path)

    def tearDown(self):
        self.app_repo.close()
        self.job_repo.close()
        self.temp_dir.cleanup()

    # 1. New manual job creation
    def test_01_new_manual_job_creation(self):
        job_data = {
            "company": "DeepMind",
            "title": "Research Engineer - Systems",
            "url": "https://deepmind.google/careers/1001",
            "location": "London / Hybrid",
            "description": "Building next-gen AI infrastructure",
            "requirements": "Python, C++, Distributed Systems",
            "posted_at": "2026-10-10",
        }
        app_data = {
            "track": "applied_ai",
            "cv_used": "Systems_AI_CV.pdf",
            "notes": "Referral via research collaborator",
            "applied_date": "2026-10-12",
        }
        res = self.app_repo.create_or_link_manual_application(job_data, app_data)

        self.assertTrue(res["success"])
        self.assertFalse(res["is_existing_job"])
        self.assertEqual(res["status"], "applied")
        self.assertEqual(res["origin"], "manual_entry")

        # Verify jobs record
        job = self.job_repo.get_job_by_id(res["job_id"])
        self.assertIsNotNone(job)
        self.assertEqual(job["source"], "manual")
        self.assertTrue(job["source_job_id"].startswith("manual_"))
        self.assertEqual(job["company"], "DeepMind")
        self.assertEqual(job["title"], "Research Engineer - Systems")
        self.assertEqual(job["location"], "London / Hybrid")
        self.assertEqual(job["posted_at"], "2026-10-10")

        # Verify application record
        app = self.app_repo.get_by_job_id(res["job_id"])
        self.assertIsNotNone(app)
        self.assertEqual(app["status"], "applied")
        self.assertEqual(app["notes"], "Referral via research collaborator")
        self.assertEqual(app["applied_date"], "2026-10-12")

    # 2. Existing job by exact URL
    def test_02_existing_job_by_exact_url(self):
        # Pre-seed job from greenhouse
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO jobs (source, source_job_id, company, title, location, url, description)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("greenhouse", "gh_987", "Nokia", "5G Cloud Architect", "Munich", "https://boards.greenhouse.io/nokia/jobs/987", "Cloud RAN"),
        )
        existing_job_id = c.lastrowid
        conn.commit()
        conn.close()

        # Link manual application with exact URL
        job_data = {
            "company": "Nokia GmbH",
            "title": "5G Cloud Architect",
            "url": "https://boards.greenhouse.io/nokia/jobs/987",
            "location": "Munich, Germany",
        }
        app_data = {
            "track": "telecom_ai",
            "cv_used": "Telecom_CV.pdf",
            "notes": "Direct portal application",
        }
        res = self.app_repo.create_or_link_manual_application(job_data, app_data)

        self.assertTrue(res["success"])
        self.assertTrue(res["is_existing_job"])
        self.assertEqual(res["job_id"], existing_job_id)

        # Verify source was NOT overwritten
        job = self.job_repo.get_job_by_id(existing_job_id)
        self.assertEqual(job["source"], "greenhouse")
        self.assertEqual(job["source_job_id"], "gh_987")

        # Verify no duplicate job was created
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM jobs")
        self.assertEqual(c.fetchone()[0], 1)
        conn.close()

    # 3. Existing job by normalized URL
    def test_03_existing_job_by_normalized_url(self):
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO jobs (source, source_job_id, company, title, location, url)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("ashby", "ash_456", "Datadog", "Security Engineer", "Paris", "https://jobs.ashbyhq.com/datadog/456"),
        )
        existing_job_id = c.lastrowid
        conn.commit()
        conn.close()

        # Apply with tracking params in URL
        job_data = {
            "company": "Datadog",
            "title": "Security Engineer",
            "url": "https://jobs.ashbyhq.com/datadog/456?utm_source=newsletter&utm_campaign=job_board&ref=xyz#apply",
            "location": "Paris, France",
        }
        app_data = {"track": "cybersecurity"}
        res = self.app_repo.create_or_link_manual_application(job_data, app_data)

        self.assertTrue(res["is_existing_job"])
        self.assertEqual(res["job_id"], existing_job_id)

        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM jobs")
        self.assertEqual(c.fetchone()[0], 1)
        conn.close()

    # 4. Existing job enrichment (missing fields updated, non-empty fields preserved)
    def test_04_existing_job_enrichment(self):
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO jobs (source, source_job_id, company, title, location, url, description, requirements)
            VALUES (?, ?, ?, ?, ?, ?, NULL, '')
            """,
            ("lever", "lev_111", "Spotify", "Backend Engineer", "Stockholm", "https://jobs.lever.co/spotify/111"),
        )
        existing_job_id = c.lastrowid
        conn.commit()
        conn.close()

        # Provide description and new location attempt
        job_data = {
            "company": "Spotify",
            "title": "Backend Engineer",
            "url": "https://jobs.lever.co/spotify/111",
            "location": "Gothenburg",  # Should NOT overwrite Stockholm
            "description": "Enriched Spotify job description",
            "requirements": "Java, Python",
        }
        res = self.app_repo.create_or_link_manual_application(job_data, {})

        job = self.job_repo.get_job_by_id(existing_job_id)
        # Location was not empty -> preserved
        self.assertEqual(job["location"], "Stockholm")
        # Description was NULL -> enriched
        self.assertEqual(job["description"], "Enriched Spotify job description")
        # Requirements was empty string -> enriched
        self.assertEqual(job["requirements"], "Java, Python")

    # 5. Existing prepared/discovered application transitions to 'applied'
    def test_05_existing_prepared_application_transitions(self):
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO jobs (source, source_job_id, company, title, location, url)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("greenhouse", "gh_222", "Cisco", "Network Engineer", "Amsterdam", "https://boards.greenhouse.io/cisco/222"),
        )
        job_id = c.lastrowid
        c.execute(
            """
            INSERT INTO applications (job_id, status, origin)
            VALUES (?, 'prepared', 'pipeline')
            """,
            (job_id,),
        )
        conn.commit()
        conn.close()

        job_data = {
            "company": "Cisco",
            "title": "Network Engineer",
            "url": "https://boards.greenhouse.io/cisco/222",
            "location": "Amsterdam",
        }
        res = self.app_repo.create_or_link_manual_application(job_data, {"track": "telecom_ai"})
        self.assertEqual(res["status"], "applied")

        app = self.app_repo.get_by_job_id(job_id)
        self.assertEqual(app["status"], "applied")

        # Verify if job was in screening or interview, status is NOT overwritten
        self.app_repo.update_status(job_id, "interview")
        res2 = self.app_repo.create_or_link_manual_application(job_data, {"notes": "Followup call"})
        self.assertEqual(res2["status"], "interview")
        app_after = self.app_repo.get_by_job_id(job_id)
        self.assertEqual(app_after["status"], "interview")

    # 6. Already-applied application updates without duplicates
    def test_06_already_applied_application_updates_without_duplicates(self):
        job_data = {
            "company": "Adyen",
            "title": "QA Automation Lead",
            "url": "https://careers.adyen.com/job/qa-lead",
            "location": "Amsterdam",
        }
        res1 = self.app_repo.create_or_link_manual_application(job_data, {"track": "quality_engineering", "notes": "V1"})
        res2 = self.app_repo.create_or_link_manual_application(job_data, {"notes": "V2 notes updated"})

        self.assertEqual(res1["job_id"], res2["job_id"])
        self.assertEqual(res2["status"], "applied")

        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM applications WHERE job_id = ?", (res1["job_id"],))
        self.assertEqual(c.fetchone()[0], 1)
        conn.close()

        app = self.app_repo.get_by_job_id(res1["job_id"])
        self.assertEqual(app["notes"], "V2 notes updated")

    # 7. Ambiguous semantic match (company + title alone does NOT merge)
    def test_07_ambiguous_semantic_match_does_not_merge(self):
        # Insert job at Siemens
        self.app_repo.create_or_link_manual_application(
            {"company": "Siemens", "title": "IoT Security Engineer", "url": "https://jobs.siemens.com/pos/101", "location": "Berlin"},
            {"track": "embedded_iot"},
        )
        # Apply to different posting URL with same company and title
        res2 = self.app_repo.create_or_link_manual_application(
            {"company": "Siemens", "title": "IoT Security Engineer", "url": "https://jobs.siemens.com/pos/202", "location": "Munich"},
            {"track": "embedded_iot"},
        )

        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM jobs")
        self.assertEqual(c.fetchone()[0], 2)
        conn.close()

    # 8. Manual job excluded from Stage 1 (JobRepository.get_unanalyzed_jobs)
    def test_08_manual_job_excluded_from_stage1(self):
        # Insert 1 scraped job and 1 manual job
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO jobs (source, source_job_id, company, title, location, url)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("greenhouse", "gh_999", "TechCorp", "SWE", "Remote", "https://techcorp.com/jobs/999"),
        )
        conn.commit()
        conn.close()

        self.app_repo.create_or_link_manual_application(
            {"company": "ManualCorp", "title": "Manual Lead", "url": "https://manual.com/jobs/1", "location": "Remote"},
            {"track": "applied_ai"},
        )

        unanalyzed = self.job_repo.get_unanalyzed_jobs()
        self.assertEqual(len(unanalyzed), 1)
        self.assertEqual(unanalyzed[0]["company"], "TechCorp")
        self.assertEqual(unanalyzed[0]["source"], "greenhouse")

    # 9. Existing pipeline job with manual origin excluded from Stage 1
    def test_09_existing_pipeline_job_with_manual_origin_excluded_from_stage1(self):
        # Job was scraped via greenhouse and has NO job_ai_analysis
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO jobs (source, source_job_id, company, title, location, url)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("greenhouse", "gh_555", "UnanalyzedCorp", "Cloud Eng", "Dublin", "https://unanalyzed.com/jobs/555"),
        )
        conn.commit()
        conn.close()

        # Before manual application: job is unanalyzed in Stage 1 queue
        self.assertEqual(len(self.job_repo.get_unanalyzed_jobs()), 1)

        # User manually records application to this exact URL
        self.app_repo.create_or_link_manual_application(
            {"company": "UnanalyzedCorp", "title": "Cloud Eng", "url": "https://unanalyzed.com/jobs/555", "location": "Dublin"},
            {"track": "telecom_ai"},
        )

        # After manual application: job MUST be excluded from Stage 1 queue!
        unanalyzed_after = self.job_repo.get_unanalyzed_jobs()
        self.assertEqual(len(unanalyzed_after), 0)

    # 10. Zero fake AI records
    def test_10_zero_fake_ai_records(self):
        for i in range(3):
            self.app_repo.create_or_link_manual_application(
                {"company": f"Corp {i}", "title": f"Title {i}", "url": f"https://example.com/job/{i}", "location": "Remote"},
                {"track": "general"},
            )

        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM job_ai_analysis")
        self.assertEqual(c.fetchone()[0], 0)

        c.execute("SELECT COUNT(*) FROM candidate_job_analysis")
        self.assertEqual(c.fetchone()[0], 0)

        c.execute("SELECT COUNT(*) FROM job_stage3_analysis")
        self.assertEqual(c.fetchone()[0], 0)
        conn.close()

    # 11. Zero OpenRouter calls
    def test_11_zero_openrouter_calls(self):
        with patch("urllib.request.urlopen") as mock_urlopen, patch("urllib.request.Request") as mock_req:
            self.app_repo.create_or_link_manual_application(
                {"company": "NoAI Corp", "title": "Engineer", "url": "https://noai.com/job/1", "location": "Berlin"},
                {"track": "applied_ai"},
            )
            # Ensure no network calls were dispatched
            mock_urlopen.assert_not_called()

    # 14. Pipeline tracker displays score=None, priority=None, origin='manual_entry'
    def test_14_pipeline_tracker_display_manual_values(self):
        res = self.app_repo.create_or_link_manual_application(
            {"company": "DisplayCorp", "title": "Display Specialist", "url": "https://display.com/job/1", "location": "Remote"},
            {"track": "telecom_ai", "cv_used": "Telecom_CV.pdf"},
        )
        pipe_jobs = self.app_repo.get_pipeline_jobs()
        self.assertEqual(len(pipe_jobs), 1)
        j = pipe_jobs[0]
        self.assertEqual(j["id"], res["job_id"])
        self.assertIsNone(j["final_score"])
        self.assertIsNone(j["match_score"])
        self.assertIsNone(j["priority"])
        self.assertEqual(j["primary_track"], "telecom_ai")
        self.assertEqual(j["recommended_cv"], "Telecom_CV.pdf")
        self.assertEqual(j["origin"], "manual_entry")

    # 15. Action Queue excludes manual applied jobs
    def test_15_action_queue_excludes_manual_applied_jobs(self):
        self.app_repo.create_or_link_manual_application(
            {"company": "ActionCorp", "title": "Action Lead", "url": "https://action.com/job/1", "location": "Remote"},
            {"track": "general"},
        )
        action_jobs = self.app_repo.get_action_queue()
        self.assertEqual(len(action_jobs), 0)

        aq_summary = self.app_repo.get_action_queue_summary()
        self.assertEqual(aq_summary["total"], 0)


class TestManualApplicationAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.db_path = str(Path(cls.temp_dir.name) / "api_test_jobs.db")
        init_db(cls.db_path)

        # Patch DEFAULT_DB_PATH in ApplicationRepository and serve_dashboard
        cls.patch_db1 = patch("database.application_repository.DEFAULT_DB_PATH", Path(cls.db_path))
        cls.patch_db2 = patch("scripts.serve_dashboard.PROJECT_ROOT", Path(cls.temp_dir.name))
        cls.patch_report = patch("scripts.serve_dashboard.generate_daily_reports")
        cls.patch_db1.start()
        cls.patch_db2.start()
        cls.mock_gen_reports = cls.patch_report.start()

        cls.port = find_free_port(9190)
        cls.server = HTTPServer(("127.0.0.1", cls.port), DashboardHandler)
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.patch_report.stop()
        cls.patch_db2.stop()
        cls.patch_db1.stop()
        cls.temp_dir.cleanup()

    # 12. API POST /api/applications/manual returns 200 OK
    def test_12_api_manual_application_success(self):
        payload = {
            "company": "API Tech Corp",
            "title": "Senior Solutions Architect",
            "url": "https://apitech.com/jobs/42",
            "location": "Berlin / Hybrid",
            "track": "telecom_ai",
            "cv_used": "Telecom_CV.pdf",
            "notes": "Fast-track referral",
            "applied_date": "2026-10-14",
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/applications/manual",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertIn("job_id", data)
            self.assertEqual(data.get("status"), "applied")
            self.assertEqual(data.get("origin"), "manual_entry")
            self.assertIn("summary", data)
            self.assertGreaterEqual(data["summary"]["applied"], 1)

    # 13. API validation error produces 400 response
    def test_13_api_validation_errors(self):
        # Missing company
        bad_reqs = [
            ({"title": "Role", "url": "https://test.com", "location": "Remote"}, "company"),
            ({"company": "Corp", "url": "https://test.com", "location": "Remote"}, "title"),
            ({"company": "Corp", "title": "Role", "location": "Remote"}, "url"),
            ({"company": "Corp", "title": "Role", "url": "https://test.com"}, "location"),
            ({"company": "Corp", "title": "Role", "url": "https://test.com", "location": "Remote", "applied_date": "invalid-date"}, "applied_date"),
            ({"company": "Corp", "title": "Role", "url": "https://test.com", "location": "Remote", "track": "invalid_track_name"}, "track"),
        ]

        for payload, field_tested in bad_reqs:
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                f"{self.base_url}/api/applications/manual",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req)
            self.assertEqual(ctx.exception.code, 400, f"Expected 400 when testing {field_tested}")
            err_data = json.loads(ctx.exception.read().decode("utf-8"))
            self.assertIn("error", err_data)


if __name__ == "__main__":
    unittest.main()
