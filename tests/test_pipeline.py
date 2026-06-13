"""Tests for the pipeline's fetcher registry wiring."""
import asyncio
import unittest

from job_scraper.src.config import Config
from job_scraper.src.fetchers import FETCHERS
from job_scraper.src.pipeline import KNOWN_SOURCES, _fetch_source


class RegistryTests(unittest.TestCase):
    def test_known_sources_come_from_registry(self):
        self.assertEqual(KNOWN_SOURCES, list(FETCHERS))
        self.assertIn("linkedin", FETCHERS)
        self.assertIn("hiringcafe", FETCHERS)

    def test_unknown_source_returns_error_not_raise(self):
        jobs, err = asyncio.run(_fetch_source("nosuchboard", Config()))
        self.assertEqual(jobs, [])
        self.assertIn("Unknown source", err)

    def test_fetcher_failure_is_captured_per_source(self):
        async def boom(cfg):
            raise RuntimeError("simulated outage")
        FETCHERS["_test_boom"] = boom
        try:
            jobs, err = asyncio.run(_fetch_source("_test_boom", Config()))
            self.assertEqual(jobs, [])
            self.assertIn("simulated outage", err)
        finally:
            del FETCHERS["_test_boom"]


if __name__ == "__main__":
    unittest.main()
