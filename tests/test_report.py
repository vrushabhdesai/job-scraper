"""Tests for the report renderer's security-sensitive helpers and the
end-to-end render of a small run."""
import unittest
from datetime import timezone

from job_scraper.src.report import _safe_url, _age_days, render_html
from job_scraper.src.helpers import iso_date, utc_now


class SafeUrlTests(unittest.TestCase):
    def test_http_and_https_pass(self):
        self.assertEqual(_safe_url("https://example.com/job/1"), "https://example.com/job/1")
        self.assertEqual(_safe_url("http://example.com"), "http://example.com")

    def test_non_http_schemes_blocked(self):
        # Apply URLs come from untrusted scraped data; only http(s) is allowed.
        self.assertEqual(_safe_url("javascript:alert(1)"), "")
        self.assertEqual(_safe_url("data:text/html,<script>"), "")
        self.assertEqual(_safe_url(None), "")
        self.assertEqual(_safe_url(""), "")

    def test_query_is_escaped(self):
        self.assertEqual(_safe_url("https://x.com/a?b=1&c=2"), "https://x.com/a?b=1&amp;c=2")


class AgeDaysTests(unittest.TestCase):
    def test_today_is_zero(self):
        self.assertEqual(_age_days(iso_date(utc_now())), 0)

    def test_unparseable_is_none(self):
        self.assertIsNone(_age_days("not-a-date"))
        self.assertIsNone(_age_days(None))
        self.assertIsNone(_age_days(""))


class RenderHtmlTests(unittest.TestCase):
    def _result(self, **over):
        base = {
            "run_id": "2026-06-10_05-59-47",
            "sources": {"linkedin": 1},
            "errors": [],
            "jobs": [{
                "title": "Senior AI Engineer", "company": "Acme",
                "company_size": "500", "salary": "$120k-$150k",
                "location": "Boston", "source": "linkedin",
                "apply_url": "https://example.com/job/1",
                "date_posted": "2026-06-10", "canonical_key": "abc",
            }],
        }
        base.update(over)
        return base

    def test_renders_job_fields(self):
        out = render_html(self._result())
        self.assertIn("Senior AI Engineer", out)
        self.assertIn("Acme", out)
        self.assertIn("https://example.com/job/1", out)

    def test_escapes_untrusted_title(self):
        r = self._result()
        r["jobs"][0]["title"] = "<script>alert(1)</script>"
        out = render_html(r)
        self.assertNotIn("<script>alert(1)</script>", out)
        self.assertIn("&lt;script&gt;", out)

    def test_empty_run_renders_placeholder(self):
        out = render_html(self._result(jobs=[]))
        self.assertIn("No jobs in this run.", out)

    def test_rows_carry_tracker_actions_and_snapshot(self):
        out = render_html(self._result())
        # The three quick-action buttons routed via data-act.
        self.assertIn('data-act="applied"', out)
        self.assertIn('data-act="rejected"', out)
        self.assertIn('data-act="maybe"', out)
        # The row snapshot used to rebuild history rows in future reports.
        self.assertIn("data-snap=", out)
        # The category tabs.
        for tab in ("inbox", "applied", "maybe", "rejected", "all"):
            self.assertIn(f'data-tab="{tab}"', out)

    def test_snapshot_attribute_is_escaped(self):
        # Snapshot JSON carries raw scraped strings; it must be HTML-escaped so
        # a malicious title cannot break out of the data-snap attribute.
        r = self._result()
        r["jobs"][0]["title"] = '"><img src=x onerror=alert(1)>'
        out = render_html(r)
        self.assertNotIn("<img src=x", out)


if __name__ == "__main__":
    unittest.main()
