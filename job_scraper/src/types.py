"""
Core data types for the job scraper.
"""
from dataclasses import dataclass
from typing import Optional
import hashlib


@dataclass
class Job:
    """Normalised job posting from any source."""
    id: str                      # source-specific ID (string)
    source: str                  # "linkedin" | "hiringcafe" | "adzuna"
    title: str
    company: str
    location: str                # city, or city + province
    date_posted: str             # ISO 8601 date  e.g. "2026-03-22"
    fetched_at: str              # ISO 8601 timestamp e.g. "2026-03-23T07:00:00Z"
    description: Optional[str]   # HTML or plain text
    apply_url: str
    canonical_key: str           # SHA1(title.lower + company.lower + city.lower)
    company_size: Optional[str] = None   # employee count/band where available (hiring.cafe)
    salary: Optional[str] = None         # pay range where available (Adzuna; sometimes hiring.cafe)


def make_canonical_key(title: str, company: str, city: str) -> str:
    """SHA1 fingerprint for cross-source deduplication."""
    raw = f"{title.lower().strip()}|{company.lower().strip()}|{city.lower().strip()}"
    return hashlib.sha1(raw.encode()).hexdigest()
