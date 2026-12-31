"""The dashboard has no login, so it must stay local and treat job text as untrusted."""
import html
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer

from reports.daily_report_generator import js_argument, json_for_script
from scripts.serve_dashboard import HOST, DashboardHandler


class LocalOnlyTests(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer((HOST, 0), DashboardHandler)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.url = f"http://{HOST}:{self.server.server_port}/no-such-page"

    def status(self, **headers):
        request = urllib.request.Request(self.url, headers=headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.headers
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.headers

    def test_server_listens_on_loopback_only(self):
        self.assertEqual(HOST, "127.0.0.1")

    def test_other_websites_are_rejected(self):
        self.assertEqual(self.status(Origin="https://evil.example")[0], 403)
        self.assertEqual(self.status(Origin="null")[0], 403)
        self.assertEqual(self.status(Host="evil.example")[0], 403)

    def test_local_requests_pass_without_cors_headers(self):
        status, headers = self.status(Origin=self.url.rsplit("/", 1)[0])
        self.assertEqual(status, 404)
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))


class UntrustedTextTests(unittest.TestCase):
    def test_job_text_cannot_close_the_script_tag(self):
        jobs = [{"title": "</script><script>alert(1)</script>"}]
        output = json_for_script(jobs)
        self.assertNotIn("<", output)
        self.assertEqual(json.loads(output), jobs)

    def test_job_text_cannot_leave_the_onclick_string(self):
        title = "QA'); alert(\"x\"); ('"
        output = js_argument(title)
        self.assertNotIn('"', output)
        self.assertEqual(json.loads(html.unescape(output)), title)


if __name__ == "__main__":
    unittest.main()
