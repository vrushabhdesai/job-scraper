"""Tests for the Job canonical key (cross-source dedup fingerprint)."""
import unittest

from job_scraper.src.types import make_canonical_key


class MakeCanonicalKeyTests(unittest.TestCase):
    def test_is_40_char_sha1_hex(self):
        key = make_canonical_key("AI Engineer", "Acme", "Boston")
        self.assertEqual(len(key), 40)
        self.assertTrue(all(c in "0123456789abcdef" for c in key))

    def test_case_and_whitespace_insensitive(self):
        # The same posting written differently must collapse to one key, so a
        # duplicate is detected regardless of casing or stray padding.
        a = make_canonical_key("  AI Engineer ", "ACME", "Boston")
        b = make_canonical_key("ai engineer", "acme", "  boston")
        self.assertEqual(a, b)

    def test_distinct_fields_give_distinct_keys(self):
        base = make_canonical_key("AI Engineer", "Acme", "Boston")
        self.assertNotEqual(base, make_canonical_key("ML Engineer", "Acme", "Boston"))
        self.assertNotEqual(base, make_canonical_key("AI Engineer", "Globex", "Boston"))
        self.assertNotEqual(base, make_canonical_key("AI Engineer", "Acme", "NYC"))


if __name__ == "__main__":
    unittest.main()
