"""Tests for the SQLite dedup store: batch insert semantics, pruning, queries."""
import tempfile
import unittest
from pathlib import Path

from job_scraper.src import state
from job_scraper.src.types import Job, make_canonical_key


def _job(title: str, company: str = "Acme", city: str = "Boston",
         source: str = "linkedin") -> Job:
    return Job(
        id="1", source=source, title=title, company=company, location=city,
        date_posted="2026-06-11", fetched_at="2026-06-11T00:00:00Z",
        description=None, apply_url="https://example.com/j/1",
        canonical_key=make_canonical_key(title, company, city),
    )


class StateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        state.set_db_path(Path(self._tmp.name) / "state.db")
        state.init_db()

    def tearDown(self):
        self._tmp.cleanup()

    def test_batch_insert_marks_new_then_dupes(self):
        a, b = _job("AI Engineer"), _job("ML Engineer")
        self.assertEqual(state.mark_seen_batch([a, b]), [True, True])
        # Second run: both already seen.
        self.assertEqual(state.mark_seen_batch([a, b]), [False, False])

    def test_batch_dedupes_within_one_batch(self):
        # Same canonical key from two sources in one run: first occurrence wins.
        a = _job("AI Engineer", source="linkedin")
        b = _job("AI Engineer", source="hiringcafe")
        self.assertEqual(state.mark_seen_batch([a, b]), [True, False])

    def test_get_jobs_filters_by_source(self):
        state.mark_seen_batch([_job("AI Engineer", source="linkedin"),
                               _job("GenAI Architect", company="Globex", source="hiringcafe")])
        rows = state.get_jobs(source="hiringcafe")
        self.assertEqual([r["title"] for r in rows], ["GenAI Architect"])

    def test_prune_old_keeps_recent_rows(self):
        state.mark_seen_batch([_job("AI Engineer")])
        self.assertEqual(state.prune_old(days=30), 0)   # just inserted → kept
        rows = state.get_jobs()
        self.assertEqual(len(rows), 1)

    def _backdate(self, key: str, iso_ts: str) -> None:
        with state._conn() as con:
            con.execute("UPDATE seen_jobs SET first_seen = ? WHERE canonical_key = ?",
                        (iso_ts, key))

    def test_prune_old_spares_tracked_jobs(self):
        old_tracked, old_plain = _job("AI Engineer"), _job("ML Engineer")
        state.mark_seen_batch([old_tracked, old_plain])
        self._backdate(old_tracked.canonical_key, "2000-01-01T00:00:00+00:00")
        self._backdate(old_plain.canonical_key, "2000-01-01T00:00:00+00:00")
        state.set_status(old_tracked.canonical_key, "applied")
        self.assertEqual(state.prune_old(days=30), 1)   # only the untracked one
        titles = [r["title"] for r in state.get_jobs()]
        self.assertEqual(titles, ["AI Engineer"])

    def test_set_status_and_clear(self):
        job = _job("AI Engineer")
        state.mark_seen_batch([job])
        state.set_status(job.canonical_key, "applied")
        rows = state.get_report_jobs(since="2999-01-01")   # tracked only
        self.assertEqual([r["status"] for r in rows], ["applied"])
        # Clearing with no note removes the tracking row entirely.
        state.set_status(job.canonical_key, "")
        self.assertEqual(state.get_report_jobs(since="2999-01-01"), [])

    def test_note_survives_status_clear(self):
        job = _job("AI Engineer")
        state.mark_seen_batch([job])
        state.set_status(job.canonical_key, "maybe")
        state.set_note(job.canonical_key, "ask Sam about referral")
        state.set_status(job.canonical_key, "")
        rows = state.get_report_jobs(since="2999-01-01")
        self.assertEqual(rows[0]["note"], "ask Sam about referral")
        self.assertIsNone(rows[0]["status"])

    def test_report_jobs_unions_new_and_tracked_history(self):
        today_job, old_job = _job("AI Engineer"), _job("ML Engineer")
        state.mark_seen_batch([today_job, old_job])
        self._backdate(old_job.canonical_key, "2000-01-01T00:00:00+00:00")
        state.set_status(old_job.canonical_key, "applied")
        rows = state.get_report_jobs(since="2020-01-01")
        titles = {r["title"] for r in rows}
        self.assertEqual(titles, {"AI Engineer", "ML Engineer"})

    def test_applied_daily_counts_only_count_applied(self):
        a, b, c = _job("AI Engineer"), _job("ML Engineer"), _job("GenAI Architect")
        state.mark_seen_batch([a, b, c])
        state.set_status(a.canonical_key, "applied")
        state.set_status(b.canonical_key, "applied")
        state.set_status(c.canonical_key, "rejected")    # not an application
        counts = state.get_applied_daily_counts(days=7)
        self.assertEqual(len(counts), 7)
        self.assertEqual(counts[-1][1], 2)               # both applied today

    def test_applied_for_day_and_note_keeps_applied_date(self):
        job = _job("AI Engineer")
        state.mark_seen_batch([job])
        state.set_status(job.canonical_key, "applied")
        applied_day = state.get_tracked_jobs()[0]["updated_at"][:10]
        # A later note edit must not move the applied day.
        state.set_note(job.canonical_key, "sent follow-up")
        rows = state.get_applied_for_day(applied_day)
        self.assertEqual([r["title"] for r in rows], ["AI Engineer"])
        self.assertEqual(rows[0]["note"], "sent follow-up")
        self.assertEqual(state.get_applied_for_day("1999-01-01"), [])

    def test_daily_counts_zero_fill_and_today(self):
        state.mark_seen_batch([_job("AI Engineer"), _job("ML Engineer")])
        counts = state.get_daily_counts(days=7)
        self.assertEqual(len(counts), 7)                  # zero-filled, full window
        self.assertTrue(all(n == 0 for _, n in counts[:-1]))
        self.assertEqual(counts[-1][1], 2)                # both inserted today

    def test_set_status_many_and_delete_jobs_batch(self):
        a, b, c = _job("AI Engineer"), _job("ML Engineer"), _job("GenAI Architect")
        state.mark_seen_batch([a, b, c])
        state.set_status_many([a.canonical_key, b.canonical_key], "rejected")
        rows = state.get_report_jobs(since="2999-01-01")
        self.assertEqual([r["status"] for r in rows], ["rejected", "rejected"])
        # Batch clear removes both tracking rows (no notes).
        state.set_status_many([a.canonical_key, b.canonical_key], "")
        self.assertEqual(state.get_report_jobs(since="2999-01-01"), [])
        # Batch delete reports how many existed.
        self.assertEqual(state.delete_jobs([a.canonical_key, b.canonical_key,
                                            "no-such-key"]), 2)
        self.assertEqual([r["title"] for r in state.get_jobs()], ["GenAI Architect"])

    def test_get_jobs_for_day_filters_by_first_seen_date(self):
        today_job, old_job = _job("AI Engineer"), _job("ML Engineer")
        state.mark_seen_batch([today_job, old_job])
        self._backdate(old_job.canonical_key, "2026-06-01T09:00:00+00:00")
        rows = state.get_jobs_for_day("2026-06-01")
        self.assertEqual([r["title"] for r in rows], ["ML Engineer"])
        self.assertEqual(state.get_jobs_for_day("1999-01-01"), [])

    def test_delete_job_removes_posting_and_tracking(self):
        job = _job("AI Engineer")
        state.mark_seen_batch([job])
        state.set_status(job.canonical_key, "applied")
        self.assertTrue(state.delete_job(job.canonical_key))
        self.assertEqual(state.get_jobs(), [])
        self.assertEqual(state.get_tracked_jobs(), [])
        # Deleting again reports nothing was there.
        self.assertFalse(state.delete_job(job.canonical_key))
        # Dedup memory is gone: the same posting inserts as new again.
        self.assertEqual(state.mark_seen_batch([job]), [True])

    def test_tracked_jobs_join_details_for_export(self):
        job = _job("AI Engineer")
        state.mark_seen_batch([job])
        state.set_status(job.canonical_key, "applied")
        rows = state.get_tracked_jobs()
        self.assertEqual(rows[0]["title"], "AI Engineer")
        self.assertEqual(rows[0]["status"], "applied")


if __name__ == "__main__":
    unittest.main()
