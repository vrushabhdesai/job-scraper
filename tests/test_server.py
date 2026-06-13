"""Integration tests for the local tracking dashboard: serves on an ephemeral
loopback port and exercises rendering, the write API, and its protections."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from job_scraper.src import state
from job_scraper.src.server import make_server
from job_scraper.src.types import Job, make_canonical_key


def _job(title: str = "Senior AI Engineer") -> Job:
    return Job(
        id="1", source="linkedin", title=title, company="Acme", location="Boston",
        date_posted="2026-06-11", fetched_at="2026-06-11T00:00:00Z",
        description=None, apply_url="https://example.com/j/1",
        canonical_key=make_canonical_key(title, "Acme", "Boston"),
    )


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        state.set_db_path(Path(self._tmp.name) / "state.db")
        state.init_db()
        self.job = _job()
        state.mark_seen_batch([self.job])
        self.httpd = make_server(port=0)            # ephemeral port
        self.port = self.httpd.server_address[1]
        self.token = self.httpd.track_token
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self._tmp.cleanup()

    def _request(self, method: str, path: str, body: dict | None = None,
                 headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = json.dumps(body) if body is not None else None
        conn.request(method, path, body=payload, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def _auth(self):
        return {"Content-Type": "application/json", "X-Track-Token": self.token}

    def test_dashboard_renders_jobs(self):
        status, body = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Senior AI Engineer", body)
        self.assertIn(self.token.encode(), body)    # token embedded for the JS

    def test_post_writes_status_to_db(self):
        status, _ = self._request(
            "POST", "/api/track",
            body={"key": self.job.canonical_key, "status": "applied"},
            headers=self._auth(),
        )
        self.assertEqual(status, 204)
        rows = state.get_report_jobs(since="2999-01-01")
        self.assertEqual([r["status"] for r in rows], ["applied"])

    def test_post_writes_note(self):
        status, _ = self._request(
            "POST", "/api/track",
            body={"key": self.job.canonical_key, "note": "emailed hiring manager"},
            headers=self._auth(),
        )
        self.assertEqual(status, 204)
        rows = state.get_report_jobs(since="2999-01-01")
        self.assertEqual(rows[0]["note"], "emailed hiring manager")

    def test_post_without_token_is_rejected(self):
        status, _ = self._request(
            "POST", "/api/track",
            body={"key": self.job.canonical_key, "status": "applied"},
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(state.get_tracked_jobs(), [])

    def test_invalid_status_is_rejected(self):
        status, _ = self._request(
            "POST", "/api/track",
            body={"key": self.job.canonical_key, "status": "definitely-hacked"},
            headers=self._auth(),
        )
        self.assertEqual(status, 400)

    def test_foreign_host_header_is_rejected(self):
        status, _ = self._request("GET", "/", headers={"Host": "evil.example.com"})
        self.assertEqual(status, 403)

    def test_day_drilldown_filters_jobs(self):
        old = _job("Old ML Engineer")
        state.mark_seen_batch([old])
        with state._conn() as con:
            con.execute("UPDATE seen_jobs SET first_seen = ? WHERE canonical_key = ?",
                        ("2026-06-01T09:00:00+00:00", old.canonical_key))
        status, body = self._request("GET", "/?day=2026-06-01")
        self.assertEqual(status, 200)
        self.assertIn(b"Old ML Engineer", body)
        self.assertNotIn(b"Senior AI Engineer", body)     # today's job filtered out

    def test_applied_drilldown_shows_only_that_days_applications(self):
        state.set_status(self.job.canonical_key, "applied")
        day = state.get_tracked_jobs()[0]["updated_at"][:10]
        status, body = self._request("GET", f"/?applied={day}")
        self.assertEqual(status, 200)
        self.assertIn(b"Senior AI Engineer", body)
        self.assertIn(b'var INITIAL_TAB = "applied"', body)
        status, body = self._request("GET", "/?applied=1999-01-01")
        self.assertEqual(status, 200)
        self.assertNotIn(b"Senior AI Engineer", body)

    def test_applied_drilldown_rejects_bad_day(self):
        status, _ = self._request("GET", "/?applied=notaday")
        self.assertEqual(status, 400)

    def test_day_drilldown_rejects_bad_day(self):
        for bad in ("notaday", "20261399", "2026-06-11x"):
            status, _ = self._request("GET", f"/?day={bad}")
            self.assertEqual(status, 400, bad)

    def test_delete_endpoint_removes_job(self):
        status, _ = self._request(
            "POST", "/api/delete",
            body={"key": self.job.canonical_key},
            headers=self._auth(),
        )
        self.assertEqual(status, 204)
        self.assertEqual(state.get_jobs(), [])

    def test_delete_without_token_is_rejected(self):
        status, _ = self._request(
            "POST", "/api/delete",
            body={"key": self.job.canonical_key},
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(len(state.get_jobs()), 1)        # still there

    def test_batch_status_via_keys_list(self):
        other = _job("ML Engineer")
        state.mark_seen_batch([other])
        status, _ = self._request(
            "POST", "/api/track",
            body={"keys": [self.job.canonical_key, other.canonical_key],
                  "status": "rejected"},
            headers=self._auth(),
        )
        self.assertEqual(status, 204)
        rows = state.get_report_jobs(since="2999-01-01")
        self.assertEqual([r["status"] for r in rows], ["rejected", "rejected"])

    def test_batch_delete_via_keys_list(self):
        other = _job("ML Engineer")
        state.mark_seen_batch([other])
        status, _ = self._request(
            "POST", "/api/delete",
            body={"keys": [self.job.canonical_key, other.canonical_key]},
            headers=self._auth(),
        )
        self.assertEqual(status, 204)
        self.assertEqual(state.get_jobs(), [])

    def test_malformed_keys_are_rejected(self):
        for bad in ({"keys": [], "status": "applied"},
                    {"keys": "not-a-list", "status": "applied"},
                    {"keys": [""], "status": "applied"}):
            status, _ = self._request("POST", "/api/track", body=bad,
                                      headers=self._auth())
            self.assertEqual(status, 400, bad)

    def test_export_csv_lists_tracked_jobs(self):
        state.set_status(self.job.canonical_key, "applied")
        status, body = self._request("GET", "/api/export.csv")
        self.assertEqual(status, 200)
        text = body.decode("utf-8-sig")
        self.assertIn("Senior AI Engineer", text)
        self.assertIn("applied", text)


if __name__ == "__main__":
    unittest.main()
