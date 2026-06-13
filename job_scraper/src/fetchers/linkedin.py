"""
Fetcher for LinkedIn via the public guest API (no authentication required).

Endpoint: https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search

Returns HTML fragments — parsed with BeautifulSoup4 (lxml backend).

Notes:
- No API key or login needed. LinkedIn intentionally exposes job listings publicly
  so search engines can index them.
- f_TPR timespan codes: r86400=24h, r604800=7d, r1209600=14d, r2592000=30d
- Pagination via start= param; empty page signals end of results
- Sleep between pages to be polite and avoid rate limiting
- build_client() sets Accept: application/json globally; we override it per-request
  because the guest API returns HTML, not JSON

All tunables (locations, page_size, max_pages, inter_page_sleep_seconds, queries,
title_keywords, lookback_days, HTTP settings) come from the Config object.
"""
import asyncio
import logging
import time

from bs4 import BeautifulSoup

from ..config import Config
from ..helpers import (
    build_client, iso_date, iso_ts, utc_now, parse_iso, is_within_days,
    title_matches,
)
from ..types import Job, make_canonical_key

logger = logging.getLogger(__name__)

BASE_URL    = "https://www.linkedin.com"
SEARCH_PATH = "/jobs-guest/jobs/api/seeMoreJobPostings/search"

# f_TPR values by day bucket. We pick the smallest bucket >= lookback_days.
_TPR_BUCKETS = [(1, "r86400"), (7, "r604800"), (14, "r1209600"), (30, "r2592000")]

# Per-request Accept override (guest API returns HTML, not JSON)
_HTML_HEADERS = {"Accept": "text/html, application/xhtml+xml, */*;q=0.9"}

# After a 429, wait this long and retry once; a second 429 ends LinkedIn for
# the run. Long on purpose: it is only ever paid when already rate-limited.
_RATE_LIMIT_COOLDOWN_SECONDS = 60.0


async def fetch_linkedin(cfg: Config) -> list[Job]:
    """Fetch LinkedIn jobs via the public guest API. No API key needed."""
    queries        = cfg.search_queries or ["AI Engineer"]
    title_keywords = cfg.title_keywords
    lookback_days  = cfg.lookback_days
    locations      = cfg.linkedin.locations
    page_size      = cfg.linkedin.page_size
    max_pages      = cfg.linkedin.max_pages
    sleep_seconds  = cfg.linkedin.inter_page_sleep_seconds
    fetched_at     = iso_ts(utc_now())
    jobs: list[Job] = []
    seen_keys: set[str] = set()

    # Pick the nearest f_TPR bucket covering lookback_days
    tpr = "r2592000"  # default: 30d
    for days, code in _TPR_BUCKETS:
        if lookback_days <= days:
            tpr = code
            break

    # Politeness pacing applies to EVERY request, including across query and
    # location boundaries — short result sets must not turn into bursts (a
    # burst of back-to-back page-0 requests is exactly what draws 429s).
    last_request_at = 0.0
    cooldown_used   = False
    stop_all        = False

    async def paced_get(params: dict):
        """GET with global pacing. On 429: one long cooldown and retry; a
        second 429 stops LinkedIn for this run (hammering extends the block).
        Returns None when LinkedIn should be abandoned for this run."""
        nonlocal last_request_at, cooldown_used, stop_all
        for _attempt in (1, 2):
            wait = sleep_seconds - (time.monotonic() - last_request_at)
            if wait > 0:
                await asyncio.sleep(wait)
            resp = await client.get(
                BASE_URL + SEARCH_PATH, params=params, headers=_HTML_HEADERS,
            )
            last_request_at = time.monotonic()
            if resp.status_code != 429:
                resp.raise_for_status()
                return resp
            if cooldown_used:
                break
            cooldown_used = True
            logger.warning(
                "LinkedIn: rate-limited (429) — cooling down %.0fs, then one retry",
                _RATE_LIMIT_COOLDOWN_SECONDS,
            )
            await asyncio.sleep(_RATE_LIMIT_COOLDOWN_SECONDS)
        stop_all = True
        logger.warning(
            "LinkedIn: still rate-limited — stopping LinkedIn for this run, "
            "keeping the %d jobs fetched so far. The next run starts fresh.",
            len(jobs),
        )
        return None

    async with build_client(cfg.http.timeout_seconds, cfg.http.user_agent) as client:
        for query in queries:
            if stop_all:
                break
            for location, work_type in locations:
                if stop_all:
                    break
                logger.info("LinkedIn: searching '%s' in '%s'", query, location)
                start     = 0
                date_stop = False

                for page_num in range(max_pages):
                    if date_stop:
                        break

                    params = {
                        "keywords": query,
                        "location": location,
                        "f_TPR":    tpr,
                        "start":    start,
                    }
                    if work_type:
                        params["f_WT"] = work_type

                    try:
                        resp = await paced_get(params)
                    except Exception as e:
                        logger.error(
                            "LinkedIn page %d error for '%s' in '%s': %s",
                            page_num, query, location, e,
                        )
                        break
                    if resp is None:        # rate-limited out for this run
                        break

                    cards = _parse_cards(resp.text)
                    if not cards:
                        logger.info(
                            "LinkedIn '%s' in '%s': empty page at start=%d — done",
                            query, location, start,
                        )
                        break

                    skipped_title = 0
                    for raw in cards:
                        # Date gate — listings are newest-first, so we can early-exit
                        date_str = raw.get("date", "")
                        if date_str and not is_within_days(date_str, lookback_days):
                            date_stop = True
                            break

                        if not title_matches(raw.get("title", ""), "", title_keywords):
                            skipped_title += 1
                            continue

                        job = _normalise(raw, fetched_at)
                        if job is None:
                            continue
                        if job.canonical_key in seen_keys:
                            continue
                        seen_keys.add(job.canonical_key)
                        jobs.append(job)

                    if skipped_title:
                        logger.info(
                            "LinkedIn '%s' in '%s' start=%d: skipped %d off-topic titles",
                            query, location, start, skipped_title,
                        )

                    # A short page means this result set is exhausted — skip the
                    # sleep AND the guaranteed-empty next page. Saves a request
                    # plus a politeness sleep on most query/location combos.
                    if len(cards) < page_size:
                        logger.info(
                            "LinkedIn '%s' in '%s': short page (%d) at start=%d — done",
                            query, location, len(cards), start,
                        )
                        break

                    # No sleep here: paced_get() spaces the next request itself.
                    start += page_size

    logger.info("LinkedIn: collected %d jobs", len(jobs))
    return jobs


def _parse_cards(html: str) -> list[dict]:
    """Parse job cards from a LinkedIn guest API HTML fragment."""
    soup  = BeautifulSoup(html, "lxml")
    cards = []

    for card in soup.find_all("div", class_="base-card"):
        # Job ID from data-entity-urn="urn:li:jobPosting:1234567890"
        urn    = card.get("data-entity-urn", "")
        job_id = urn.split(":")[-1] if urn else ""

        title_tag = card.find("h3", class_="base-search-card__title")
        title     = title_tag.get_text(strip=True) if title_tag else ""

        subtitle  = card.find("h4", class_="base-search-card__subtitle")
        company_a = subtitle.find("a") if subtitle else None
        company   = company_a.get_text(strip=True) if company_a else ""

        loc_tag  = card.find("span", class_="job-search-card__location")
        location = loc_tag.get_text(strip=True) if loc_tag else ""

        time_tag = card.find("time")
        date_str = time_tag.get("datetime", "") if time_tag else ""

        cards.append({
            "id":       job_id,
            "title":    title,
            "company":  company,
            "location": location,
            "date":     date_str,
        })

    return cards


def _normalise(raw: dict, fetched_at: str) -> Job | None:
    title   = raw.get("title", "")
    company = raw.get("company", "")
    if not title:
        return None

    # LinkedIn location strings: "Boston, Massachusetts, United States" → city only
    loc_full = raw.get("location", "")
    city     = loc_full.split(",")[0].strip() if loc_full else ""

    job_id      = raw.get("id", "")
    date_str    = raw.get("date", "")
    dt          = parse_iso(date_str)
    date_posted = iso_date(dt) if dt else date_str

    apply_url = f"{BASE_URL}/jobs/view/{job_id}/" if job_id else ""

    return Job(
        id            = job_id or make_canonical_key(title, company, city)[:16],
        source        = "linkedin",
        title         = title,
        company       = company,
        location      = city,
        date_posted   = date_posted,
        fetched_at    = fetched_at,
        description   = None,  # search results don't include full descriptions
        apply_url     = apply_url,
        canonical_key = make_canonical_key(title, company, city),
    )
