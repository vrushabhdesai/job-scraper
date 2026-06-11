"""
Main pipeline: orchestrates all fetchers, deduplicates, and writes output.

Entry point: invoked on demand via the CLI (`python -m job_scraper`), which
calls run_pipeline(). There is no network-exposed server or scheduler in this
repo; if one is ever added, the run-trigger endpoints must require
authentication and CSRF protection before they are exposed.
"""
import asyncio
import logging
import time
from typing import Literal

from .config import Config, load_config
from .helpers import run_id_now, iso_ts, utc_now
from .state import (
    init_db, mark_seen_if_new, prune_old, start_run, finish_run, log_error,
    set_db_path,
)
from .types import Job

logger = logging.getLogger(__name__)

Source = Literal["linkedin", "hiringcafe", "adzuna"]
# Every source the pipeline knows how to fetch (valid for --sources).
KNOWN_SOURCES: list[Source] = ["linkedin", "hiringcafe", "adzuna"]
# Sources fetched by default when config.yaml does not set its own `sources` list.
ALL_SOURCES: list[Source] = ["linkedin", "hiringcafe", "adzuna"]


async def _fetch_source(source: Source, cfg: Config) -> tuple[list[Job], str | None]:
    """
    Run one fetcher with the shared config. Returns (jobs, error_message_or_None).
    Never raises — errors are returned as a string.
    """
    try:
        if source == "linkedin":
            from .fetchers.linkedin import fetch_linkedin
            return await fetch_linkedin(cfg), None

        if source == "hiringcafe":
            from .fetchers.hiringcafe import fetch_hiringcafe
            return await fetch_hiringcafe(cfg), None

        if source == "adzuna":
            from .fetchers.adzuna import fetch_adzuna
            return await fetch_adzuna(cfg), None

    except Exception as e:
        return [], f"{source} fetch failed: {e}"

    return [], f"Unknown source: {source}"


async def run_pipeline(
    sources: list[Source] | None = None,
    config_path: str | None = None,
    run_id: str | None = None,
) -> dict:
    """
    Execute a fetch cycle.

    Loads configuration (config.yaml by default, or ``config_path``). An explicit
    ``sources`` list — e.g. from the CLI ``--sources`` flag — overrides the
    ``sources`` set in the config file.

    Returns a summary dict.
    """
    cfg = load_config(config_path)
    if sources:
        cfg.sources = sources
    run_sources = cfg.sources or ALL_SOURCES

    if cfg.db_path:
        set_db_path(cfg.db_path)
    init_db()
    prune_old(cfg.dedup_retention_days)

    run_id  = run_id or run_id_now()
    started = iso_ts(utc_now())
    start_run(run_id, started)

    label = "+".join(run_sources)
    logger.info("Pipeline run %s started (sources: %s)", run_id, label)

    # Fetch every source concurrently. They hit independent services, so running
    # them in parallel makes a run take about as long as the single slowest source
    # instead of the sum of all of them. Each fetcher already swallows its own
    # errors (see _fetch_source), so gather never has to handle exceptions, and
    # the per-source pacing inside each fetcher (e.g. LinkedIn's polite page
    # sleeps) is preserved.
    async def _timed_fetch(source: Source) -> tuple[Source, list[Job], str | None]:
        t0 = time.monotonic()
        logger.info("[%s] fetching...", source)
        jobs, err = await _fetch_source(source, cfg)
        logger.info("[%s] done: %d jobs in %.1fs", source, len(jobs), time.monotonic() - t0)
        return source, jobs, err

    results = await asyncio.gather(*(_timed_fetch(s) for s in run_sources))

    all_jobs: list[Job] = []
    errors:   list[str] = []
    source_counts: dict[str, int] = {}
    for source, jobs, err in results:
        source_counts[source] = len(jobs)
        all_jobs.extend(jobs)
        if err:
            logger.error(err)
            errors.append(err)
            log_error(run_id, source, err)

    # ---- Deduplication --------------------------------------------------
    total_fetched = len(all_jobs)
    new_jobs_list: list[Job] = []
    skipped = 0

    for job in all_jobs:
        inserted = mark_seen_if_new(
            canonical_key=job.canonical_key,
            title=job.title,
            company=job.company,
            location=job.location,
            source=job.source,
            apply_url=job.apply_url,
            date_posted=job.date_posted,
            description=job.description,
            fetched_at=job.fetched_at,
            company_size=job.company_size,
            salary=job.salary,
        )
        if inserted:
            new_jobs_list.append(job)
        else:
            skipped += 1

    new_count = len(new_jobs_list)
    if not new_jobs_list:
        logger.info("No new jobs this run")

    finished = iso_ts(utc_now())
    finish_run(
        run_id=run_id,
        finished_at=finished,
        total_fetched=total_fetched,
        new_jobs=new_count,
        skipped=skipped,
        sources=source_counts,
        errors=errors,
    )

    summary = {
        "run_id":        run_id,
        "started_at":    started,
        "finished_at":   finished,
        "total_fetched": total_fetched,
        "new_jobs":      new_count,
        "skipped":       skipped,
        "sources":       source_counts,
        "errors":        errors,
    }
    logger.info("Pipeline run %s done — %s", run_id, summary)
    return summary
