"""
Central configuration for the job scraper.

Every tunable parameter lives in a YAML file (default: ``config.yaml`` at the repo
root). This module loads that file, merges it over the built-in defaults below,
and hands a single ``Config`` object to the pipeline and fetchers.

Design rules
------------
* **One source of truth.** Fetchers no longer read environment variables or carry
  their own constants — they read everything from the ``Config`` passed in.
* **Secrets stay out of the config file.** Adzuna API credentials are read from the
  environment (``ADZUNA_APP_ID`` / ``ADZUNA_APP_KEY``, loaded from ``.env``), never
  from the committed ``config.yaml``.
* **The file is optional.** Every field has a default, so the scraper still runs if
  ``config.yaml`` is missing or only partially filled in — the file overrides only
  the keys it sets.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

from .helpers import DEFAULT_USER_AGENT

logger = logging.getLogger(__name__)

# Default config file location: repo root (the parent of the job_scraper package).
#   .../job-scraper/job_scraper/src/config.py  → parents[2] == .../job-scraper
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.yaml"

# Friendly work-type names → LinkedIn f_WT codes (used to parse config.yaml).
_WORK_TYPE_CODES = {"onsite": "1", "remote": "2", "hybrid": "3"}

# Built-in AI/ML title filter, kept in sync with the default search queries.
_DEFAULT_TITLE_KEYWORDS = [
    "ai engineer", "applied ai", "ai architect", "ai solutions", "agentic",
    "generative ai", "genai", "gen ai", "machine learning engineer",
    "ml engineer", "llm", "prompt engineer", "forward deployed", "ai product",
]

# hiring.cafe geocoder location objects (Boston 50mi + US Remote + NYC 50mi).
# Used when ``hiringcafe.locations`` is left empty in config.yaml. To retarget,
# build a search on hiring.cafe and paste its ``searchState`` "locations" array
# into config.yaml (JSON is valid YAML, so it can be pasted verbatim).
_DEFAULT_HIRINGCAFE_LOCATIONS: list[dict] = [
    {
        "id": "6hk1yZQBoEtHp_8UuNAZ",
        "types": ["locality"],
        "address_components": [
            {"long_name": "Boston", "short_name": "Boston", "types": ["locality"]},
            {"long_name": "Massachusetts", "short_name": "MA", "types": ["administrative_area_level_1"]},
            {"long_name": "United States", "short_name": "US", "types": ["country"]},
        ],
        "geometry": {"location": {"lat": 42.35843, "lon": -71.05977}},
        "formatted_address": "Boston, MA, US",
        "population": 675647,
        "workplace_types": [],
        "options": {"radius": 50, "radius_unit": "miles", "ignore_radius": False},
    },
    {
        "types": ["country"],
        "formatted_address": "United States",
        "address_components": [
            {"long_name": "United States", "short_name": "US", "types": ["country"]},
        ],
        "workplace_types": ["Remote"],
        "options": {},
        "id": "United Statescountry",
    },
    {
        "id": "8Bk1yZQBoEtHp_8UuN0b",
        "types": ["locality"],
        "address_components": [
            {"long_name": "New York City", "short_name": "New York City", "types": ["locality"]},
            {"long_name": "New York", "short_name": "NY", "types": ["administrative_area_level_1"]},
            {"long_name": "United States", "short_name": "US", "types": ["country"]},
        ],
        "geometry": {"location": {"lat": 40.71427, "lon": -74.00597}},
        "formatted_address": "New York City, NY, US",
        "population": 8804190,
        "workplace_types": [],
        "options": {"radius": 50, "radius_unit": "miles", "ignore_radius": False},
    },
]


# ---------------------------------------------------------------------------
# Per-source config sections
# ---------------------------------------------------------------------------

@dataclass
class HttpConfig:
    timeout_seconds: float = 15.0
    user_agent: str = DEFAULT_USER_AGENT


@dataclass
class LinkedInConfig:
    # Each entry is (location string, f_WT code or None).
    locations: list[tuple[str, Optional[str]]] = field(default_factory=lambda: [
        ("United States", "2"),                            # nationwide remote
        ("Boston, Massachusetts, United States", None),    # Boston metro
        ("New York, New York, United States", None),       # NYC metro
    ])
    page_size: int = 25
    max_pages: int = 5
    inter_page_sleep_seconds: float = 2.0


@dataclass
class HiringCafeConfig:
    seniority_levels: list[str] = field(default_factory=lambda: ["Mid Level", "Senior Level"])
    company_size_ranges: list[list[Optional[int]]] = field(default_factory=lambda: [
        [51, 200], [201, 500], [501, 1000], [1001, 2000], [2001, 5000],
        [5001, 10000], [10001, None],
    ])
    # Optional client-side location post-filter (server already filters; empty = off).
    location_keywords: list[str] = field(default_factory=list)
    locations: list[dict] = field(
        default_factory=lambda: [dict(loc) for loc in _DEFAULT_HIRINGCAFE_LOCATIONS]
    )


@dataclass
class AdzunaConfig:
    country: str = "us"
    where: str = ""                 # optional location filter, e.g. "Boston"
    results_per_page: int = 50
    max_pages: int = 4
    app_id: str = ""                # from env ADZUNA_APP_ID (never from config.yaml)
    app_key: str = ""               # from env ADZUNA_APP_KEY (never from config.yaml)


@dataclass
class Config:
    # ---- Global ----------------------------------------------------------
    sources: list[str] = field(default_factory=lambda: ["linkedin", "hiringcafe", "adzuna"])
    search_queries: list[str] = field(default_factory=lambda: ["AI Engineer"])
    title_keywords: list[str] = field(default_factory=lambda: list(_DEFAULT_TITLE_KEYWORDS))
    lookback_days: int = 14
    dedup_retention_days: int = 30
    db_path: Optional[str] = None           # None → state.db next to the package
    max_description_chars: int = 20000
    # ---- HTTP + per-source ----------------------------------------------
    http: HttpConfig = field(default_factory=HttpConfig)
    linkedin: LinkedInConfig = field(default_factory=LinkedInConfig)
    hiringcafe: HiringCafeConfig = field(default_factory=HiringCafeConfig)
    adzuna: AdzunaConfig = field(default_factory=AdzunaConfig)


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

def _parse_linkedin_locations(raw: list) -> list[tuple[str, Optional[str]]]:
    """Convert config.yaml linkedin.locations entries to (location, f_WT) tuples."""
    out: list[tuple[str, Optional[str]]] = []
    for entry in raw:
        if isinstance(entry, str):
            out.append((entry, None))
            continue
        location = entry.get("location")
        if not location:
            continue
        wt = (entry.get("work_type") or "").strip().lower()
        out.append((location, _WORK_TYPE_CODES.get(wt)))
    return out


def load_config(path: str | os.PathLike | None = None) -> Config:
    """
    Build a ``Config`` from the YAML file at ``path`` (default: repo-root
    ``config.yaml``), falling back to built-in defaults for anything not set.

    Adzuna credentials are always taken from the environment, regardless of the
    config file.
    """
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    data: dict[str, Any] = {}
    if cfg_path.is_file():
        with open(cfg_path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        logger.info("Loaded config from %s", cfg_path)
    else:
        logger.warning("Config file not found at %s — using built-in defaults", cfg_path)

    cfg = Config()

    # ---- Global ----------------------------------------------------------
    if data.get("sources"):
        cfg.sources = [str(s).strip() for s in data["sources"]]
    if data.get("search_queries"):
        cfg.search_queries = [str(q).strip() for q in data["search_queries"]]
    if data.get("title_keywords"):
        cfg.title_keywords = [str(k).strip().lower() for k in data["title_keywords"]]
    if data.get("lookback_days") is not None:
        cfg.lookback_days = max(1, int(data["lookback_days"]))
    if data.get("dedup_retention_days") is not None:
        cfg.dedup_retention_days = max(1, int(data["dedup_retention_days"]))
    if data.get("db_path"):
        cfg.db_path = str(data["db_path"])
    if data.get("max_description_chars") is not None:
        cfg.max_description_chars = max(1000, int(data["max_description_chars"]))

    # ---- HTTP ------------------------------------------------------------
    http = data.get("http") or {}
    if http.get("timeout_seconds") is not None:
        cfg.http.timeout_seconds = float(http["timeout_seconds"])
    if http.get("user_agent"):
        cfg.http.user_agent = str(http["user_agent"])

    # ---- LinkedIn --------------------------------------------------------
    li = data.get("linkedin") or {}
    if li.get("locations"):
        cfg.linkedin.locations = _parse_linkedin_locations(li["locations"])
    if li.get("page_size") is not None:
        cfg.linkedin.page_size = int(li["page_size"])
    if li.get("max_pages") is not None:
        cfg.linkedin.max_pages = int(li["max_pages"])
    if li.get("inter_page_sleep_seconds") is not None:
        cfg.linkedin.inter_page_sleep_seconds = float(li["inter_page_sleep_seconds"])

    # ---- hiring.cafe -----------------------------------------------------
    hc = data.get("hiringcafe") or {}
    if hc.get("seniority_levels"):
        cfg.hiringcafe.seniority_levels = [str(s) for s in hc["seniority_levels"]]
    if hc.get("company_size_ranges"):
        cfg.hiringcafe.company_size_ranges = [list(r) for r in hc["company_size_ranges"]]
    if "location_keywords" in hc:
        cfg.hiringcafe.location_keywords = [
            str(k).strip().lower() for k in (hc.get("location_keywords") or [])
        ]
    if hc.get("locations"):  # empty list → keep built-in default
        cfg.hiringcafe.locations = list(hc["locations"])

    # ---- Adzuna ----------------------------------------------------------
    az = data.get("adzuna") or {}
    if az.get("country"):
        cfg.adzuna.country = str(az["country"]).strip().lower()
    if "where" in az:
        cfg.adzuna.where = str(az.get("where") or "").strip()
    if az.get("results_per_page") is not None:
        cfg.adzuna.results_per_page = int(az["results_per_page"])
    if az.get("max_pages") is not None:
        cfg.adzuna.max_pages = int(az["max_pages"])
    # Secrets: environment only.
    cfg.adzuna.app_id = os.environ.get("ADZUNA_APP_ID", "").strip()
    cfg.adzuna.app_key = os.environ.get("ADZUNA_APP_KEY", "").strip()

    return cfg
