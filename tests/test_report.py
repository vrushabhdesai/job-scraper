"""Tests for the report renderer's security-sensitive helpers and the
end-to-end render of a small run."""
import unittest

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

    def test_rows_carry_tracker_actions_and_tabs(self):
        out = render_html(self._result())
        # The three quick-action buttons routed via data-act.
        self.assertIn('data-act="applied"', out)
        self.assertIn('data-act="rejected"', out)
        self.assertIn('data-act="maybe"', out)
        # The category tabs.
        for tab in ("inbox", "applied", "maybe", "rejected", "all"):
            self.assertIn(f'data-tab="{tab}"', out)

    def test_tracked_status_is_baked_into_row(self):
        r = self._result()
        r["jobs"][0]["status"] = "applied"
        r["jobs"][0]["updated_at"] = "2026-06-11T09:00:00+00:00"
        r["jobs"][0]["note"] = "spoke to recruiter"
        out = render_html(r)
        self.assertIn('data-status="applied"', out)
        self.assertIn('class="st-applied"', out)
        self.assertIn('class="sbtn yes active"', out)          # ✓ pre-selected
        self.assertIn('<span class="when">2026-06-11</span>', out)
        self.assertIn('value="spoke to recruiter"', out)

    def test_daily_counts_render_as_trend_bars(self):
        out = render_html(self._result(
            daily_counts=[("2026-06-10", 3), ("2026-06-11", 7)]
        ))
        self.assertIn("New roles per day", out)
        self.assertIn('title="2026-06-11: 7 new"', out)

    def test_no_daily_counts_omits_trend(self):
        out = render_html(self._result())
        self.assertNotIn("New roles per day", out)

    def test_live_bars_link_to_day_view_static_bars_do_not(self):
        counts = [("2026-06-10", 3)]
        live = render_html(self._result(daily_counts=counts, track_token="tok"))
        self.assertIn('href="/?day=2026-06-10"', live)
        static = render_html(self._result(daily_counts=counts))
        self.assertNotIn('href="/?day=', static)

    def test_applied_chart_links_and_filter_open_applied_tab(self):
        out = render_html(self._result(
            applied_daily_counts=[("2026-06-11", 4)], track_token="tok",
        ))
        self.assertIn("Applied per day", out)
        self.assertIn('href="/?applied=2026-06-11"', out)
        filtered = render_html(self._result(
            applied_daily_counts=[("2026-06-11", 4)], applied_filter="2026-06-11",
            track_token="tok",
        ))
        self.assertIn('var INITIAL_TAB = "applied"', filtered)
        self.assertIn("Applied 2026-06-11", filtered)

    def test_day_filter_marks_bar_active_and_defaults_to_all_tab(self):
        out = render_html(self._result(
            daily_counts=[("2026-06-10", 3)], day_filter="2026-06-10",
            track_token="tok",
        ))
        self.assertIn('class="bar active"', out)
        self.assertIn("show all", out)
        self.assertIn('var INITIAL_TAB = "all"', out)
        self.assertIn("Found 2026-06-10", out)

    def test_rows_carry_delete_button(self):
        out = render_html(self._result())
        self.assertIn('class="dbtn"', out)

    def test_selection_and_batch_bar_present(self):
        out = render_html(self._result())
        self.assertIn('id="selAll"', out)            # header select-all
        self.assertIn('class="rowsel"', out)         # per-row checkbox
        self.assertIn('id="batchbar"', out)          # batch action bar
        self.assertIn("batchDelete()", out)
        self.assertIn("batchStatus('applied')", out)

    def test_unknown_status_renders_untracked(self):
        r = self._result()
        r["jobs"][0]["status"] = "bogus"
        out = render_html(r)
        self.assertIn('data-status=""', out)

    def test_malicious_title_and_note_are_escaped(self):
        r = self._result()
        r["jobs"][0]["title"] = '"><img src=x onerror=alert(1)>'
        r["jobs"][0]["note"] = '"><script>alert(2)</script>'
        out = render_html(r)
        self.assertNotIn("<img src=x", out)
        self.assertNotIn("<script>alert(2)</script>", out)


if __name__ == "__main__":
    unittest.main()
