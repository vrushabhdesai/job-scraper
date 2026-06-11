"""
Fetcher for Adzuna via the official public REST API.

API: https://api.adzuna.com/v1/api/jobs/{country}/search/{page}

KEY FINDINGS:
  - Requires ADZUNA_APP_ID and ADZUNA_APP_KEY (register at developer.adzuna.com).
    Credentials come from the environment via Config.adzuna; if either is missing
    the fetcher logs a warning and returns [].
  - Page number is in the URL path (/search/1, /search/2, ...), not a query param.
  - max_days_old filters server-side — no need to break on stale dates.
  - sort_by=date returns newest-first.
  - Optional `where` narrows to a location; empty scopes to the whole country.
  - results_per_page max is 50.
  - Response: {"results": [...], "count": N}
  - Each job: id, title, company.display_name, location.display_name,
    created (ISO 8601), redirect_url, description (truncated snippet).

All tunables (country, where, results_per_page, max_pages, queries,
title_keywords, lookback_days, HTTP settings) come from the Config object.
"""
import logging
from typing import Optional

from ..config import Config
from ..helpers import (
    build_client, iso_date, iso_ts, utc_now, parse_iso, title_matches,
    format_salary,
)
from ..types import Job, make_canonical_key

logger = logging.getLogger(__name__)

# Currency symbol by Adzuna country code. Anything not listed (us, ca, au, nz,
# sg, ...) falls back to "$".
_COUNTRY_SYMBOL = {
    "gb": "£", "in": "₹",
    "at": "€", "be": "€", "de": "€", "es": "€", "fr": "€", "it": "€", "nl": "€",
}


async def fetch_adzuna(cfg: Config) -> list[Job]:
    """
    Fetch Adzuna jobs via the official API.

    Requires ADZUNA_APP_ID and ADZUNA_APP_KEY in the environment (read into
    Config.adzuna). Returns [] immediately (with a warning) if either is absent.
    """
    app_id  = cfg.adzuna.app_id
    app_key = cfg.adzuna.app_key
    if not app_id or not app_key:
        logger.warning(
            "Adzuna: ADZUNA_APP_ID and/or ADZUNA_APP_KEY not set — skipping source. "
            "Register at https://developer.adzuna.com to get credentials."
        )
        return []

    queries          = cfg.search_queries or ["AI Engineer"]
    title_keywords   = cfg.title_keywords
    lookback_days    = cfg.lookback_days
    country          = cfg.adzuna.country or "us"
    where            = cfg.adzuna.where
    results_per_page = cfg.adzuna.results_per_page
    max_pages        = cfg.adzuna.max_pages
    fetched_at       = iso_ts(utc_now())
    jobs: list[Job] = []
    seen_keys: set[str] = set()

    base_url = f"https://api.adzuna.com/v1/api/jobs/{country}/search"
    salary_symbol = _COUNTRY_SYMBOL.get(country, "$")

    async with build_client(cfg.http.timeout_seconds, cfg.http.user_agent) as client:
        for query in queries:
            logger.info("Adzuna: searching '%s' (country=%s)", query, country)

            for page in range(1, max_pages + 1):
                params = {
                    "app_id":           app_id,
                    "app_key":          app_key,
                    "what":             query,
                    "max_days_old":     lookback_days,
                    "sort_by":          "date",
                    "results_per_page": results_per_page,
                }
                if where:
                    params["where"] = where
                try:
                    # SECURITY: app_id/app_key go in the query string (Adzuna API
                    # design). Keep them in `params=` so httpx never logs them, and
                    # never log the resolved request URL — that would leak the key.
                    resp = await client.get(f"{base_url}/{page}", params=params)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    # SECURITY: on a non-2xx response httpx's HTTPStatusError text
                    # embeds the full request URL — which carries app_id/app_key in
                    # the query string. Redact both before logging so credentials
                    # never reach the log file (both are guaranteed non-empty here).
                    msg = str(e).replace(app_id, "***").replace(app_key, "***")
                    logger.error("Adzuna error page %d for '%s': %s", page, query, msg)
                    break

                raw_jobs = data.get("results") or []
                if not raw_jobs:
                    logger.info("Adzuna '%s': empty page %d — done", query, page)
                    break

                skipped_title = 0
                for raw in raw_jobs:
                    if not title_matches(raw.get("title", ""), "", title_keywords):
                        skipped_title += 1
                        continue

                    job = _normalise(raw, fetched_at, salary_symbol)
                    if job is None:
                        continue
                    if job.canonical_key in seen_keys:
                        continue
                    seen_keys.add(job.canonical_key)
                    jobs.append(job)

                if skipped_title:
                    logger.info(
                        "Adzuna '%s' page %d: skipped %d off-topic titles",
                        query, page, skipped_title,
                    )

                # If fewer results than a full page, we've exhausted this query
                if len(raw_jobs) < results_per_page:
                    break

    logger.info("Adzuna: collected %d jobs", len(jobs))
    return jobs


def _normalise(raw: dict, fetched_at: str, salary_symbol: str = "$") -> Optional[Job]:
    job_id = str(raw.get("id") or "")
    title  = raw.get("title") or ""
    if not job_id or not title:
        return None

    company = (raw.get("company") or {}).get("display_name") or ""

    # location.display_name is e.g. "Boston, Massachusetts" — keep city only
    loc_display = (raw.get("location") or {}).get("display_name") or ""
    city = loc_display.split(",")[0].strip() if loc_display else ""

    date_str    = raw.get("created") or ""
    dt          = parse_iso(date_str)
    date_posted = iso_date(dt) if dt else date_str

    apply_url   = raw.get("redirect_url") or ""
    description = raw.get("description") or None

    # Adzuna returns salary_min/salary_max on most US postings; salary_is_predicted
    # marks figures Adzuna estimated rather than the employer stating them.
    salary = format_salary(
        raw.get("salary_min"), raw.get("salary_max"),
        symbol=salary_symbol,
        predicted=str(raw.get("salary_is_predicted") or "") in ("1", "true", "True"),
    )

    return Job(
        id            = job_id,
        source        = "adzuna",
        title         = title,
        company       = company,
        location      = city,
        date_posted   = date_posted,
        fetched_at    = fetched_at,
        description   = description,
        apply_url     = apply_url,
        canonical_key = make_canonical_key(title, company, city),
        salary        = salary,
    )
