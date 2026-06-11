"""
Fetcher for hiring.cafe — a global job board with strong US coverage.

APPROACH (2026-06): hiring.cafe gated its JSON API (`/api/search-jobs`) behind a
server-internal Firebase auth — it returns 401 to every external caller, even a
valid logged-in account token (the SSR backend calls it with its own secret).
POST is rejected (405) and anonymous Firebase auth is disabled.

BUT the server-side-rendered search page embeds the full result set as JSON. So
we simply GET the public search URL and parse the embedded job objects — no API
key, no account, no browser, no Cloudflare bypass. This is the most robust path:
there is nothing to authenticate or expire.

  URL: https://hiring.cafe/?searchState=<url-encoded JSON>
  The page contains ~80 job objects per query, each shaped like:
    {... "job_information":{"title","description"},
         "v5_processed_job_data":{"company_name","formatted_workplace_location",
                                  "estimated_publish_date"},
         "enriched_company_data":{"name"}, "apply_url", "id", "is_expired" ...}

Search filters (locations / seniority / company size) come from the config:
Config.hiringcafe. The default mirrors a saved search — Boston 50mi + US Remote +
NYC 50mi; Mid/Senior; companies 501+.
"""
import json as _json
import logging
import re
from typing import Optional
from urllib.parse import quote

from ..config import Config
from ..helpers import (
    build_client, iso_date, iso_ts, utc_now, parse_iso,
    title_matches, html_to_md, format_salary,
)
from ..types import Job, make_canonical_key

logger = logging.getLogger(__name__)

SEARCH_PAGE = "https://hiring.cafe/"

# Request the HTML page (build_client defaults Accept to application/json).
_HTML_HEADERS = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.9"}

# Each embedded job object carries a unique '"objectID":' key; we anchor on it
# and back-track to the object's opening brace to decode it.
_OBJ_ANCHOR = re.compile(r'"objectID":')
_BACKTRACK_WINDOW = 40000   # job objects with long descriptions start far back


def _build_search_url(
    query: str, lookback_days: int,
    locations: list, seniority_levels: list, company_size_ranges: list,
) -> str:
    """Build the public hiring.cafe search URL with an encoded searchState."""
    search_state = {
        "searchQuery": query,
        "locations": locations,
        "seniorityLevel": seniority_levels,
        "companySizeRanges": company_size_ranges,
        "dateFetchedPastNDays": lookback_days,
        "sortBy": "default",
    }
    return SEARCH_PAGE + "?searchState=" + quote(_json.dumps(search_state))


def _extract_jobs(html: str) -> list[dict]:
    """
    Parse job objects embedded in the server-rendered page.

    Strategy: find each '"objectID":' marker, then scan left for the opening
    brace whose JSON object decodes cleanly and contains 'job_information'.
    Objects split across RSC stream chunks won't decode and are skipped (a small
    minority); the rest are recovered.
    """
    dec = _json.JSONDecoder()
    out: list[dict] = []
    seen: set[str] = set()
    for m in _OBJ_ANCHOR.finditer(html):
        pos = m.start()
        for b in range(pos, max(0, pos - _BACKTRACK_WINDOW), -1):
            if html[b] != "{":
                continue
            try:
                obj, end = dec.raw_decode(html, b)
            except Exception:
                continue
            if end > pos and isinstance(obj, dict) and "job_information" in obj:
                jid = obj.get("id") or obj.get("objectID")
                if jid and jid not in seen:
                    seen.add(jid)
                    out.append(obj)
                break
    return out


async def fetch_hiringcafe(cfg: Config) -> list[Job]:
    """Fetch hiring.cafe jobs by parsing the public server-rendered search page."""
    queries        = cfg.search_queries or ["AI Engineer"]
    title_keywords = cfg.title_keywords
    lookback_days  = cfg.lookback_days
    loc_keywords   = cfg.hiringcafe.location_keywords
    locations      = cfg.hiringcafe.locations
    seniority      = cfg.hiringcafe.seniority_levels
    size_ranges    = cfg.hiringcafe.company_size_ranges
    max_chars      = cfg.max_description_chars
    fetched_at     = iso_ts(utc_now())
    jobs: list[Job] = []
    seen_keys: set[str] = set()

    # hiring.cafe pages are large; allow a generous timeout floor.
    timeout = max(cfg.http.timeout_seconds, 30.0)

    async with build_client(timeout=timeout, user_agent=cfg.http.user_agent) as client:
        for query in queries:
            logger.info("hiring.cafe: searching '%s'", query)
            url = _build_search_url(query, lookback_days, locations, seniority, size_ranges)
            try:
                resp = await client.get(url, headers=_HTML_HEADERS)
                resp.raise_for_status()
                raw_jobs = _extract_jobs(resp.text)
            except Exception as e:
                logger.error("hiring.cafe '%s': %s", query, e)
                continue

            logger.info("hiring.cafe '%s': parsed %d jobs from page", query, len(raw_jobs))
            skipped_title = skipped_loc = 0
            for raw in raw_jobs:
                if raw.get("is_expired"):
                    continue

                v5   = raw.get("v5_processed_job_data") or {}
                info = raw.get("job_information") or {}
                title = info.get("title") or ""

                if not title_matches(title, "", title_keywords):
                    skipped_title += 1
                    continue

                # Optional client-side location post-filter (off by default).
                loc_str = (v5.get("formatted_workplace_location") or "").lower()
                if loc_keywords and not any(k in loc_str for k in loc_keywords):
                    skipped_loc += 1
                    continue

                # NOTE: no client-side date filter here. hiring.cafe already
                # filters server-side via dateFetchedPastNDays (set from
                # lookback_days in _build_search_url). Its estimated_publish_date
                # is unreliable for tight windows and would wrongly drop most jobs.

                job = _normalise(raw, v5, info, fetched_at, max_chars)
                if job is None:
                    continue
                if job.canonical_key in seen_keys:
                    continue
                seen_keys.add(job.canonical_key)
                jobs.append(job)

            if skipped_title or skipped_loc:
                logger.info(
                    "hiring.cafe '%s': skipped %d off-topic titles, %d off-location",
                    query, skipped_title, skipped_loc,
                )

    logger.info("hiring.cafe: collected %d jobs", len(jobs))
    return jobs


_HC_CURRENCY_SYMBOL = {"USD": "$", "GBP": "£", "EUR": "€", "CAD": "$", "AUD": "$"}


def _extract_hc_salary(v5: dict) -> Optional[str]:
    """
    Best-effort pay extraction from hiring.cafe's processed job data.

    hiring.cafe sometimes ships a preformatted compensation string, sometimes
    numeric yearly bounds, and often nothing. We try the common keys and fall
    back to None, so absent or unexpected data is simply omitted (never an error).
    """
    pre = v5.get("formatted_compensation") or v5.get("compensation")
    if isinstance(pre, str) and pre.strip():
        return pre.strip()

    lo = v5.get("min_compensation") or v5.get("yearly_min_compensation")
    hi = v5.get("max_compensation") or v5.get("yearly_max_compensation")
    currency = str(v5.get("compensation_currency") or "USD").upper()
    return format_salary(lo, hi, symbol=_HC_CURRENCY_SYMBOL.get(currency, "$"))


def _normalise(raw: dict, v5: dict, info: dict, fetched_at: str, max_chars: int) -> Optional[Job]:
    job_id = raw.get("id") or ""
    title  = info.get("title") or ""
    if not job_id or not title:
        return None

    company_data = raw.get("enriched_company_data") or {}
    company = company_data.get("name") or v5.get("company_name") or ""

    nb = company_data.get("nb_employees")
    company_size = str(nb) if nb not in (None, "") else None

    location = v5.get("formatted_workplace_location") or ""
    # Trim redundant country suffix: "United States, United States" → "United States"
    parts = [p.strip() for p in location.split(",")]
    if len(parts) >= 2 and parts[-1] == parts[-2]:
        location = ", ".join(parts[:-1])

    date_str    = v5.get("estimated_publish_date") or ""
    dt          = parse_iso(date_str)
    date_posted = iso_date(dt) if dt else date_str[:10] if date_str else ""

    apply_url = raw.get("apply_url") or f"https://hiring.cafe/viewjob/{job_id}"

    return Job(
        id            = job_id,
        source        = "hiringcafe",
        title         = title,
        company       = company,
        location      = location,
        date_posted   = date_posted,
        fetched_at    = fetched_at,
        description   = html_to_md(info.get("description"), max_chars) or None,
        apply_url     = apply_url,
        canonical_key = make_canonical_key(title, company, location),
        company_size  = company_size,
        salary        = _extract_hc_salary(v5),
    )
