"""Tests for config loading: defaults, overrides, clamping, and the
LinkedIn work-type mapping."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from job_scraper.src.config import load_config


# Adzuna credentials are always read from the environment; clear them so these
# tests are deterministic regardless of the developer's shell.
@mock.patch.dict("os.environ", {"ADZUNA_APP_ID": "", "ADZUNA_APP_KEY": ""}, clear=False)
class LoadConfigTests(unittest.TestCase):
    def _load(self, yaml_text: str):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.yaml"
            path.write_text(yaml_text, encoding="utf-8")
            return load_config(path)

    def test_missing_file_uses_defaults(self):
        cfg = load_config("/no/such/config.yaml")
        self.assertEqual(cfg.sources, ["linkedin", "hiringcafe", "adzuna"])
        self.assertEqual(cfg.lookback_days, 14)
        self.assertEqual(cfg.adzuna.app_id, "")

    def test_overrides_are_applied(self):
        cfg = self._load(
            "sources: [linkedin]\n"
            "lookback_days: 3\n"
            "search_queries: [AI Architect]\n"
        )
        self.assertEqual(cfg.sources, ["linkedin"])
        self.assertEqual(cfg.lookback_days, 3)
        self.assertEqual(cfg.search_queries, ["AI Architect"])

    def test_lookback_and_description_are_clamped(self):
        cfg = self._load("lookback_days: 0\nmax_description_chars: 10\n")
        self.assertEqual(cfg.lookback_days, 1)        # floor of 1
        self.assertEqual(cfg.max_description_chars, 1000)  # floor of 1000

    def test_linkedin_work_type_mapping(self):
        cfg = self._load(
            "linkedin:\n"
            "  locations:\n"
            "    - { location: 'United States', work_type: remote }\n"
            "    - { location: 'Boston', work_type: null }\n"
            "    - plain string location\n"
        )
        self.assertEqual(
            cfg.linkedin.locations,
            [("United States", "2"), ("Boston", None), ("plain string location", None)],
        )

    def test_title_keywords_are_lowercased(self):
        cfg = self._load("title_keywords: [AI Engineer, Applied AI]\n")
        self.assertEqual(cfg.title_keywords, ["ai engineer", "applied ai"])


if __name__ == "__main__":
    unittest.main()
