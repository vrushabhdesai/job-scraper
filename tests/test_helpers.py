"""Tests for the shared helpers: date parsing, the date window, the title
filter, and salary formatting."""
import unittest
from datetime import timezone

from job_scraper.src.helpers import (
    parse_iso, is_within_days, title_matches, format_salary, iso_date, utc_now,
)


class ParseIsoTests(unittest.TestCase):
    def test_none_and_empty_return_none(self):
        self.assertIsNone(parse_iso(None))
        self.assertIsNone(parse_iso(""))

    def test_z_suffix_is_utc(self):
        dt = parse_iso("2026-06-10T05:00:00Z")
        self.assertEqual(dt.tzinfo, timezone.utc)
        self.assertEqual((dt.year, dt.month, dt.day, dt.hour), (2026, 6, 10, 5))

    def test_offset_is_converted_to_utc(self):
        dt = parse_iso("2026-06-10T05:00:00+02:00")
        self.assertEqual(dt.hour, 3)  # 05:00 +02:00 == 03:00 UTC

    def test_bare_date_is_utc_midnight(self):
        dt = parse_iso("2026-06-10")
        self.assertEqual((dt.hour, dt.minute, dt.second), (0, 0, 0))
        self.assertEqual(dt.tzinfo, timezone.utc)

    def test_garbage_returns_none(self):
        self.assertIsNone(parse_iso("not-a-date"))


class IsWithinDaysTests(unittest.TestCase):
    def test_today_is_within(self):
        self.assertTrue(is_within_days(iso_date(utc_now()), days=1))

    def test_old_date_is_outside(self):
        self.assertFalse(is_within_days("2000-01-01", days=7))

    def test_unknown_date_is_included(self):
        # Missing/unparseable dates are kept rather than silently dropped.
        self.assertTrue(is_within_days(None, days=1))
        self.assertTrue(is_within_days("garbage", days=1))


class TitleMatchesTests(unittest.TestCase):
    keywords = ["ai engineer", "applied ai", "ml engineer"]

    def test_matches_in_title(self):
        self.assertTrue(title_matches("Senior AI Engineer", "", self.keywords))

    def test_matches_in_function_title(self):
        self.assertTrue(title_matches("", "Applied AI Lead", self.keywords))

    def test_case_insensitive(self):
        self.assertTrue(title_matches("SENIOR ML ENGINEER", "", self.keywords))

    def test_no_match(self):
        self.assertFalse(title_matches("Data Scientist", "", self.keywords))


class FormatSalaryTests(unittest.TestCase):
    def test_both_bounds_in_thousands(self):
        self.assertEqual(format_salary(120000, 150000), "$120k-$150k")

    def test_equal_bounds_collapse(self):
        self.assertEqual(format_salary(120000, 120000), "$120k")

    def test_single_bound(self):
        self.assertEqual(format_salary(None, 150000), "$150k")
        self.assertEqual(format_salary(500, None), "$500")

    def test_no_usable_bounds_returns_none(self):
        self.assertIsNone(format_salary(None, None))
        self.assertIsNone(format_salary(0, 0))
        self.assertIsNone(format_salary("n/a", ""))

    def test_predicted_appends_est(self):
        self.assertEqual(format_salary(120000, 150000, predicted=True), "$120k-$150k (est)")

    def test_custom_currency_symbol(self):
        self.assertEqual(format_salary(50000, 60000, symbol="£"), "£50k-£60k")


if __name__ == "__main__":
    unittest.main()
