"""Tests for the fetchers' pure parsing/normalising functions — the code most
likely to break when a board changes its format, so the most worth pinning —
plus the LinkedIn rate-limit behaviour (against a mock transport)."""
import asyncio
import unittest
from unittest import mock
from urllib.parse import unquote

import httpx

from job_scraper.src.config import Config
from job_scraper.src.fetchers import linkedin
from job_scraper.src.fetchers.hiringcafe import (
    _build_search_url, _extract_jobs, _normalise as hc_normalise,
)
from job_scraper.src.fetchers.linkedin import _parse_cards


class LinkedInParseCardsTests(unittest.TestCase):
    CARD = """
    <div class="base-card" data-entity-urn="urn:li:jobPosting:4242">
      <h3 class="base-search-card__title"> Senior AI Engineer </h3>
      <h4 class="base-search-card__subtitle"><a href="#"> Acme Robotics </a></h4>
      <span class="job-search-card__location">Boston, MA</span>
      <time datetime="2026-06-10"></time>
    </div>
    """

    def test_parses_all_fields(self):
        cards = _parse_cards(self.CARD)
        self.assertEqual(cards, [{
            "id": "4242",
            "title": "Senior AI Engineer",
            "company": "Acme Robotics",
            "location": "Boston, MA",
            "date": "2026-06-10",
        }])

    def test_missing_pieces_become_empty_strings(self):
        cards = _parse_cards('<div class="base-card"></div>')
        self.assertEqual(
            cards, [{"id": "", "title": "", "company": "", "location": "", "date": ""}]
        )

    def test_no_cards_returns_empty_list(self):
        self.assertEqual(_parse_cards("<html><body>nothing here</body></html>"), [])


class LinkedInRateLimitTests(unittest.TestCase):
    """fetch_linkedin against a mock transport: a 429 must trigger exactly one
    cooldown retry, and a second 429 must stop ALL remaining searches."""

    def _cfg(self) -> Config:
        cfg = Config()
        cfg.search_queries = ["AI Engineer", "ML Engineer", "GenAI"]
        cfg.linkedin.locations = [("United States", None)]
        cfg.linkedin.inter_page_sleep_seconds = 0
        cfg.linkedin.max_pages = 3
        return cfg

    def _run(self, handler) -> tuple[list, int]:
        calls = {"n": 0}

        def counting_handler(request):
            calls["n"] += 1
            return handler(request)

        def fake_client(timeout=15.0, user_agent=""):
            return httpx.AsyncClient(transport=httpx.MockTransport(counting_handler))

        with mock.patch.object(linkedin, "build_client", fake_client), \
             mock.patch.object(linkedin, "_RATE_LIMIT_COOLDOWN_SECONDS", 0.01):
            jobs = asyncio.run(linkedin.fetch_linkedin(self._cfg()))
        return jobs, calls["n"]

    def test_persistent_429_stops_after_one_retry(self):
        jobs, requests = self._run(lambda req: httpx.Response(429))
        self.assertEqual(jobs, [])
        # Initial request + one post-cooldown retry — then NO further searches.
        self.assertEqual(requests, 2)

    def test_empty_pages_walk_all_searches(self):
        jobs, requests = self._run(lambda req: httpx.Response(200, text="<html></html>"))
        self.assertEqual(jobs, [])
        self.assertEqual(requests, 3)      # one page per query, no hammering


class HiringCafeTests(unittest.TestCase):
    def test_build_search_url_embeds_query(self):
        url = _build_search_url("AI Engineer", 7, [], ["Senior Level"], [[51, 200]])
        self.assertTrue(url.startswith("https://hiring.cafe/?searchState="))
        self.assertIn('"searchQuery": "AI Engineer"', unquote(url))

    def test_extract_jobs_recovers_embedded_objects(self):
        page = (
            'noise {"unrelated": 1} more '
            '{"id": "j1", "objectID": "j1", "job_information": {"title": "AI Engineer"}}'
            ' tail {"id": "j2", "objectID": "j2", "job_information": {"title": "ML Engineer"}}'
        )
        jobs = _extract_jobs(page)
        self.assertEqual([j["id"] for j in jobs], ["j1", "j2"])

    def test_extract_jobs_skips_duplicates_and_broken_objects(self):
        page = (
            '{"id": "j1", "objectID": "j1", "job_information": {"title": "AI Engineer"}}'
            ' {"id": "j1", "objectID": "j1", "job_information": {"title": "AI Engineer"}}'
            ' {"objectID": "broken", "job_information": '   # truncated → undecodable
        )
        jobs = _extract_jobs(page)
        self.assertEqual(len(jobs), 1)

    def test_normalise_trims_repeated_country_and_falls_back_url(self):
        raw = {"id": "j1"}
        v5 = {"formatted_workplace_location": "United States, United States",
              "estimated_publish_date": "2026-06-09T08:00:00Z"}
        info = {"title": "AI Engineer", "description": "<p>Build <b>agents</b>.</p>"}
        job = hc_normalise(raw, v5, info, fetched_at="2026-06-11T00:00:00Z", max_chars=20000)
        self.assertEqual(job.location, "United States")
        self.assertEqual(job.apply_url, "https://hiring.cafe/viewjob/j1")
        self.assertEqual(job.date_posted, "2026-06-09")
        self.assertEqual(job.description, "Build **agents**.")


if __name__ == "__main__":
    unittest.main()
