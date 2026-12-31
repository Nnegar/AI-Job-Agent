import json
import os
from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from http.server import HTTPServer
from unittest.mock import patch

import analyzer.pipeline_runner
from scripts.serve_dashboard import DashboardHandler, find_free_port

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestServeDashboard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 1. Create isolated temporary database for DashboardHandler
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.temp_db_path = Path(cls.temp_dir.name) / "test_jobs.db"

        conn = sqlite3.connect(cls.temp_db_path)
        schema_path = PROJECT_ROOT / "database" / "schema.sql"
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())

        # Seed isolated records
        conn.execute("""
            INSERT INTO jobs (id, source, source_job_id, company, title, location, url)
            VALUES (1, 'greenhouse', 'mock_1', 'Mock Applied Corp', 'Staff Network Engineer', 'Amsterdam', 'https://mock.com/1')
        """)
        conn.execute("""
            INSERT INTO applications (id, job_id, status, notes, applied_date)
            VALUES (1, 1, 'applied', 'Automated test applied', '2026-10-14')
        """)
        conn.execute("""
            INSERT INTO jobs (id, source, source_job_id, company, title, location, url)
            VALUES (2, 'greenhouse', 'mock_2', 'Mock Prepared Corp', 'QA Automation Engineer', 'Rotterdam', 'https://mock.com/2')
        """)
        conn.execute("""
            INSERT INTO applications (id, job_id, status, notes)
            VALUES (2, 2, 'prepared', 'Ready in queue')
        """)
        conn.execute("""
            INSERT INTO jobs (id, source, source_job_id, company, title, location, url)
            VALUES (3, 'greenhouse', 'mock_3', 'Mock Protected Corp', 'Security Engineer', 'Utrecht', 'https://mock.com/3')
        """)
        conn.execute("""
            INSERT INTO applications (id, job_id, status, notes, applied_date)
            VALUES (3, 3, 'applied', 'Applied test note', '2026-10-14')
        """)
        conn.execute("""
            INSERT INTO jobs (id, source, source_job_id, company, title, location, url)
            VALUES (4, 'greenhouse', 'mock_4', 'Mock Force Delete Corp', 'DevOps Engineer', 'Eindhoven', 'https://mock.com/4')
        """)
        conn.execute("""
            INSERT INTO applications (id, job_id, status, notes, applied_date)
            VALUES (4, 4, 'applied', 'To be force deleted', '2026-10-14')
        """)
        conn.commit()
        conn.close()

        # Set DashboardHandler class-level db_path override
        DashboardHandler.db_path = str(cls.temp_db_path)

        cls.port = find_free_port(9090)
        cls.server = HTTPServer(("127.0.0.1", cls.port), DashboardHandler)
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        DashboardHandler.db_path = None
        cls.temp_dir.cleanup()

    def test_get_applications_api(self):
        req = urllib.request.Request(f"{self.base_url}/api/applications")
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertIn("applications", data)

    def test_get_pipeline_api(self):
        req = urllib.request.Request(f"{self.base_url}/api/pipeline")
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertIn("summary", data)
            self.assertIn("jobs", data)
            self.assertIn("applied", data["summary"])
            self.assertIn("all_active", data["summary"])

    def test_get_database_jobs_paginated_api(self):
        req = urllib.request.Request(f"{self.base_url}/api/database/jobs?page=1&limit=10&search=engineering")
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertIn("items", data)
            self.assertIn("total", data)
            self.assertIn("filters", data)
            self.assertLessEqual(len(data["items"]), 10)

    def test_post_status_transition_api(self):
        payload = json.dumps({"status": "applied", "notes": "Automated test applied"}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/applications/1/status",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertEqual(data.get("status"), "applied")
            self.assertIn("summary", data)

    def test_post_notes_only_api(self):
        notes_content = json.dumps({"recruiter": "Alice Johnson", "target_comp": "€110,000"})
        payload = json.dumps({"notes": notes_content}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/applications/1/status",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertIn("summary", data)

    @patch("analyzer.pipeline_runner.PipelineRunner")
    def test_post_pipeline_run_api(self, mock_runner_cls):
        mock_instance = mock_runner_cls.return_value
        mock_instance.run_full_pipeline.return_value = {
            "collected": 50,
            "duplicates": 10,
            "new_jobs": 40,
            "stage1_evaluated": 20,
            "stage2_evaluated": 15,
            "shortlisted": 8,
            "domains": {"Cybersecurity": 5, "Telecom AI": 3},
            "queue_before": 20,
            "queue_after": 25,
        }
        mock_instance.run_repo.get_last_run_display.return_value = "Today, 14:00"

        req = urllib.request.Request(
            f"{self.base_url}/api/pipeline/run",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertIn("summary", data)
            self.assertEqual(data["summary"]["collected"], 50)
            self.assertEqual(data["summary"]["new_jobs"], 40)
            self.assertEqual(data["last_run"], "Today, 14:00")

    @patch("analyzer.pipeline_runner.PipelineRunner")
    def test_get_pipeline_run_stream_api(self, mock_runner_cls):
        def fake_run(event_callback=None, **kwargs):
            if event_callback:
                event_callback({"stage": "init", "percent": 5, "callout": "Connecting..."})
                event_callback({"stage": "complete", "percent": 100, "callout": "Done", "summary": {}})
            return {}

        mock_instance = mock_runner_cls.return_value
        mock_instance.run_full_pipeline.side_effect = fake_run

        req = urllib.request.Request(f"{self.base_url}/api/pipeline/run-stream")
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.headers.get("Content-Type", ""))
            # Read first chunk
            chunk = resp.readline().decode("utf-8")
            self.assertTrue(chunk.startswith("data:"))
            first_event = json.loads(chunk[len("data:"):].strip())
            self.assertEqual(first_event.get("stage"), "init")

    def test_serve_html_dashboard(self):
        req = urllib.request.Request(f"{self.base_url}/")
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            content = resp.read().decode("utf-8")
            self.assertIn("AI Job Agent", content)
            self.assertIn("tab-btn-applications", content)
            self.assertIn("tab-btn-pipeline", content)
            self.assertIn("tab-btn-database", content)
            self.assertIn("tab-btn-market", content)
            self.assertIn("pipe-table-body", content)
            self.assertIn("app-modal", content)
            self.assertIn("btn-run-pipeline", content)
            self.assertIn("header-last-run", content)
            self.assertIn("pipeline-run-modal", content)
            self.assertNotIn("Pipeline Healthy & Up to Date", content)

    def test_delete_unapplied_job_api(self):
        payload = json.dumps({"force_delete_applied": False}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/jobs/2/delete",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertEqual(data.get("job_id"), 2)

    def test_delete_applied_job_blocked_without_force_api(self):
        payload = json.dumps({"force_delete_applied": False}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/jobs/3/delete",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req) as resp:
                self.fail("Should have returned 409 Conflict")
        except urllib.error.HTTPError as err:
            self.assertEqual(err.code, 409)
            err_data = json.loads(err.read().decode("utf-8"))
            self.assertTrue(err_data.get("protected"))
            self.assertIn("active or historical application", err_data.get("error"))

    def test_delete_applied_job_allowed_with_force_api(self):
        payload = json.dumps({"force_delete_applied": True}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/jobs/4/delete",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertEqual(data.get("job_id"), 4)

    def test_layer2_company_endpoints(self):
        # 1. Manual company creation
        manual_payload = json.dumps({
            "name": "Adyen B.V.",
            "country": "Netherlands",
            "ats_provider": "greenhouse",
            "ats_identifier": "adyen",
            "priority": 90,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/companies/manual",
            data=manual_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success"))
            company = data.get("company")
            self.assertEqual(company["name"], "Adyen B.V.")
            self.assertEqual(company["monitoring_status"], "active_monitoring")
            comp_id = company["id"]

        # 2. Query companies
        with urllib.request.urlopen(f"{self.base_url}/api/companies") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertGreaterEqual(data["total"], 1)
            self.assertEqual(data["companies"][0]["normalized_name"], "Adyen")

        # 3. Query stats
        with urllib.request.urlopen(f"{self.base_url}/api/companies/stats") as resp:
            self.assertEqual(resp.status, 200)
            stats = json.loads(resp.read().decode("utf-8"))
            self.assertGreaterEqual(stats["total_companies"], 1)
            self.assertGreaterEqual(stats["active_monitoring_count"], 1)

        # 4. Update status
        status_payload = json.dumps({"status": "paused", "reason": "Paused for test"}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/companies/{comp_id}/status",
            data=status_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertEqual(data["company"]["monitoring_status"], "paused")

    def test_needs_review_api_endpoints(self):
        # 1. Seed a job needing review
        with closing(sqlite3.connect(self.temp_db_path, timeout=10.0)) as conn, conn:
            conn.execute("""
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url)
                VALUES (901, 'greenhouse', 'mock_901', 'Review Corp', 'QA Test Engineer', 'Amsterdam', 'https://mock.com/901')
            """)
            conn.execute("""
                INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                VALUES (901, 'needs_verification', '[{"condition": "language", "status": "uncertain", "reason": "Dutch preferred"}]', 'fp_901', '2026-10-22T12:00:00Z')
            """)
            conn.execute("""
                INSERT INTO candidate_job_analysis (job_id, match_score, primary_track)
                VALUES (901, 85, 'quality_engineering')
            """)

        # 2. Query /api/needs-review
        with urllib.request.urlopen(f"{self.base_url}/api/needs-review") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertGreaterEqual(data["total"], 1)
            matching = [j for j in data["jobs"] if j["id"] == 901]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching[0]["company"], "Review Corp")
            self.assertEqual(len(matching[0]["flagged_checks"]), 1)

        # 3. Approve job 901 to Action Plan
        req_appr = urllib.request.Request(
            f"{self.base_url}/api/jobs/901/approve-to-action-plan",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_appr) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertEqual(data["job_id"], 901)
            self.assertIn("action_plan_total", data)
            self.assertGreaterEqual(data["action_plan_total"], 1)

        # 3b. Verify job 901 appears in /api/action-queue and /api/action-plan
        with urllib.request.urlopen(f"{self.base_url}/api/action-queue") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertIn("jobs", data)
            self.assertIn("total", data)
            self.assertIn("high", data)
            self.assertIn("medium", data)
            self.assertEqual(data["total"], len(data["jobs"]))
            matching = [j for j in data["jobs"] if j["id"] == 901]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching[0]["company"], "Review Corp")

        with urllib.request.urlopen(f"{self.base_url}/api/action-plan") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            matching = [j for j in data["jobs"] if j["id"] == 901]
            self.assertEqual(len(matching), 1)

        # 4. Verify job 901 is no longer in /api/needs-review
        with urllib.request.urlopen(f"{self.base_url}/api/needs-review") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            matching = [j for j in data["jobs"] if j["id"] == 901]
            self.assertEqual(len(matching), 0)

        # 5. Seed another job for rejection
        with closing(sqlite3.connect(self.temp_db_path, timeout=10.0)) as conn, conn:
            conn.execute("""
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url)
                VALUES (902, 'greenhouse', 'mock_902', 'Reject Corp', 'Test Dev', 'Utrecht', 'https://mock.com/902')
            """)
            conn.execute("""
                INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                VALUES (902, 'needs_verification', '[{"condition": "location", "status": "fail", "reason": "Outside area"}]', 'fp_902', '2026-10-22T12:00:00Z')
            """)

        # 6. Reject job 902
        req_rej = urllib.request.Request(
            f"{self.base_url}/api/jobs/902/reject-from-review",
            data=json.dumps({"reason": "Manual rejection"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_rej) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertEqual(data["job_id"], 902)

        # 7. Verify job 902 is no longer in /api/needs-review and NOT in /api/action-queue
        with urllib.request.urlopen(f"{self.base_url}/api/needs-review") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            matching = [j for j in data["jobs"] if j["id"] == 902]
            self.assertEqual(len(matching), 0)

        with urllib.request.urlopen(f"{self.base_url}/api/action-queue") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            matching_902 = [j for j in data["jobs"] if j["id"] == 902]
            self.assertEqual(len(matching_902), 0)
            self.assertEqual(data["total"], len(data["jobs"]))

        # 8. Test sub-queue endpoints and parameters
        with closing(sqlite3.connect(self.temp_db_path, timeout=10.0)) as conn, conn:
            # Source verification job
            conn.execute("""
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url, description)
                VALUES (903, 'ats', 'mock_903', 'Unknown Employer', 'Engineer', 'Amsterdam', 'https://mock.com/903', 'Short')
            """)
            conn.execute("""
                INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                VALUES (903, 'needs_verification', '[{"condition": "vacancy", "status": "uncertain"}]', 'fp_903', '2026-10-22T12:00:00Z')
            """)
            # Language review job
            conn.execute("""
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url, description)
                VALUES (904, 'ats', 'mock_904', 'Lely Corp', 'NL Engineer', 'Amsterdam', 'https://mock.com/904', '""" + "Nederlandse vacaturetekst met voldoende lengte " * 10 + """')
            """)
            conn.execute("""
                INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                VALUES (904, 'needs_verification', '[{"condition": "vacancy", "status": "pass"}, {"condition": "language", "status": "uncertain"}]', 'fp_904', '2026-10-22T12:00:00Z')
            """)
            # Manual candidate check job
            conn.execute("""
                INSERT INTO jobs (id, source, source_job_id, company, title, location, url, description)
                VALUES (905, 'ats', 'mock_905', 'Booking Corp', 'QA Engineer', 'Amsterdam', 'https://mock.com/905', '""" + "Substantial English vacancy description with full details " * 10 + """')
            """)
            conn.execute("""
                INSERT INTO job_qualifications (job_id, status, checks_json, profile_fingerprint, evaluated_at)
                VALUES (905, 'needs_verification', '[{"condition": "vacancy", "status": "pass"}, {"condition": "language", "status": "pass"}, {"condition": "experience", "status": "uncertain"}]', 'fp_905', '2026-10-22T12:00:00Z')
            """)

        # Query /api/needs-review?queue=...
        with urllib.request.urlopen(f"{self.base_url}/api/needs-review?queue=source_verification") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(any(j["id"] == 903 for j in data["jobs"]))
            self.assertFalse(any(j["id"] in (904, 905) for j in data["jobs"]))

        with urllib.request.urlopen(f"{self.base_url}/api/needs-review?queue=language_review") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(any(j["id"] == 904 for j in data["jobs"]))
            self.assertFalse(any(j["id"] in (903, 905) for j in data["jobs"]))

        with urllib.request.urlopen(f"{self.base_url}/api/needs-review?queue=manual_candidate_check") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(any(j["id"] == 905 for j in data["jobs"]))
            self.assertFalse(any(j["id"] in (903, 904) for j in data["jobs"]))

        # Query dedicated routes
        with urllib.request.urlopen(f"{self.base_url}/api/source-verification") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(any(j["id"] == 903 for j in data["jobs"]))

        with urllib.request.urlopen(f"{self.base_url}/api/language-review") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(any(j["id"] == 904 for j in data["jobs"]))

        with urllib.request.urlopen(f"{self.base_url}/api/manual-candidate-check") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(any(j["id"] == 905 for j in data["jobs"]))

        # Verify summary breakdown
        with urllib.request.urlopen(f"{self.base_url}/api/pipeline") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            summary = data.get("summary", {})
            self.assertIn("source_verification", summary)
            self.assertIn("manual_candidate_check", summary)
            self.assertIn("language_review", summary)
            self.assertEqual(summary["source_verification"] + summary["manual_candidate_check"] + summary["language_review"], summary["needs_review"])


if __name__ == "__main__":
    unittest.main()
