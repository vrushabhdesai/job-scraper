"""
Fetcher registry — the single place a job source is wired into the app.

Every fetcher is an async callable ``fetch(cfg: Config) -> list[Job]`` that owns
all the quirks of its site (auth, pagination, parsing) and returns normalised
``Job`` objects. The pipeline, dedup store, report, and CLI never know which
board a posting came from; they only see this mapping.

Adding a new source
-------------------
1. Create ``fetchers/<name>.py`` with ``async def fetch_<name>(cfg) -> list[Job]``.
   Read every tunable from ``cfg`` (add a section to config.py if it needs one),
   build Jobs with ``make_canonical_key(title, company, city)``, and let errors
   raise — the pipeline catches and logs them per source.
2. Import it below and add a ``"<name>": fetch_<name>`` entry to ``FETCHERS``.

That is the whole change: the CLI ``--sources`` choices, the config ``sources``
list, and the pipeline all pick the new name up from this dict.
"""
from .hiringcafe import fetch_hiringcafe
from .linkedin import fetch_linkedin

FETCHERS = {
    "linkedin":   fetch_linkedin,
    "hiringcafe": fetch_hiringcafe,
}
