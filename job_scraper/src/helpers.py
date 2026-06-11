"""
Shared utilities: HTTP client factory, HTML→Markdown, date helpers, title filter.
"""
import httpx
from datetime import datetime, timezone, timedelta
from typing import Optional

from markdownify import markdownify as _markdownify


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

# Single source of truth for the default UA; config.HttpConfig imports this so the
# string is not duplicated. All real calls pass cfg.http.user_agent; this is the
# fallback when build_client is called without one.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/123.0.0.0 Safari/537.36"
)


def build_client(
    timeout: float = 15.0, user_agent: str = DEFAULT_USER_AGENT
) -> httpx.AsyncClient:
    """Return a pre-configured async HTTP client."""
    return httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

# Default upper bound on stored/forwarded description length. Job descriptions
# are untrusted scraped content; capping their size bounds DB growth and the
# volume of attacker-controlled text carried downstream. Overridable per call
# (the pipeline passes Config.max_description_chars).
MAX_DESCRIPTION_CHARS = 20000


def _clamp(text: Optional[str], max_chars: int = MAX_DESCRIPTION_CHARS) -> Optional[str]:
    """Truncate overly long untrusted text to ``max_chars``."""
    if text and len(text) > max_chars:
        return text[:max_chars] + " …[truncated]"
    return text


def html_to_md(html: Optional[str], max_chars: int = MAX_DESCRIPTION_CHARS) -> Optional[str]:
    """Convert HTML to Markdown. Returns None if result is empty."""
    if not html:
        return html
    md = _markdownify(html, heading_style="ATX", strip=["script", "style"]).strip()
    return _clamp(md, max_chars) or None


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def run_id_now() -> str:
    """
    Generate a run ID from the current UTC date and time: YYYY-MM-DD_HH-MM-SS.

    Date-first and human-readable, and filename-safe on every OS (no colons). The
    time keeps each run's report and log unique even when run several times a day.
    """
    return utc_now().strftime("%Y-%m-%d_%H-%M-%S")


def iso_date(dt: datetime) -> str:
    """Return ISO 8601 date string: YYYY-MM-DD"""
    return dt.strftime("%Y-%m-%d")


def iso_ts(dt: datetime) -> str:
    """Return ISO 8601 timestamp with Z suffix."""
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: Optional[str]) -> Optional[datetime]:
    """Parse an ISO 8601 string to a UTC datetime.

    Handles:
      - Trailing Z          → UTC
      - +HH:MM offset       → converted to UTC
      - Bare date YYYY-MM-DD → treated as UTC midnight
    """
    if not s:
        return None
    # Normalise Z suffix to +00:00 so fromisoformat handles it uniformly
    s = s.strip().replace("Z", "+00:00")
    # Try full ISO 8601 with offset (Python 3.7+)
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    # Bare date
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def is_within_days(date_str: Optional[str], days: int = 14) -> bool:
    """Return True if date_str is within the last N days.

    Compared by CALENDAR DATE, not exact timestamp: job postings often carry a
    date with no time (interpreted as midnight UTC), so a now-minus-N-hours
    cutoff would wrongly drop a job posted "N days ago". With days=1 this means
    "today or yesterday".
    """
    dt = parse_iso(date_str)
    if dt is None:
        return True   # include if unknown
    return dt.date() >= (utc_now() - timedelta(days=days)).date()


# ---------------------------------------------------------------------------
# Title keyword filter (shared by all fetchers)
# ---------------------------------------------------------------------------
# The keyword list itself lives in config (Config.title_keywords); this is just
# the matcher.

def title_matches(title: str, function_title: str, keywords: list[str]) -> bool:
    """Return True if either title field contains at least one keyword."""
    haystack = f"{title} {function_title}".lower()
    return any(kw in haystack for kw in keywords)


# ---------------------------------------------------------------------------
# Salary
# ---------------------------------------------------------------------------

def format_salary(
    min_value, max_value, symbol: str = "$", predicted: bool = False
) -> Optional[str]:
    """
    Format a pay range like ``$120k-$150k`` from raw min/max numbers.

    Returns None when neither bound is a usable positive number, so a job with no
    pay data simply has ``salary = None``. Uses a plain hyphen for the range and
    appends ``(est)`` when the figure is a site estimate rather than employer-stated.
    """
    def _one(v) -> Optional[str]:
        try:
            n = float(v)
        except (TypeError, ValueError):
            return None
        if n <= 0:
            return None
        return f"{symbol}{round(n / 1000)}k" if n >= 1000 else f"{symbol}{round(n)}"

    lo, hi = _one(min_value), _one(max_value)
    if not lo and not hi:
        return None
    text = f"{lo}-{hi}" if (lo and hi and lo != hi) else (lo or hi)
    return f"{text} (est)" if predicted else text
