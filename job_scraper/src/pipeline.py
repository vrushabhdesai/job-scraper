"""
Main pipeline: orchestrates all fetchers, deduplicates, and writes output.

Entry point: invoked on demand via the CLI (`python -m job_scraper`), which
calls run_pipeline(). The only server in this repo is the loopback-only
tracking dashboard (see server.py) — it can update tracking statuses but has
no endpoint that triggers a run; keep it that way unless run-triggering gains
authentication and CSRF protection first.
"""
import asyncio
import logging
import time

from .config import Config, load_config
from .fetchers import FETCHERS
from .helpers import run_id_now, iso_ts, utc_now
from .state import (
    init_db, mark_seen_batch, prune_old, start_run, finish_run, log_error,
    set_db_path,
)
from .types import Job

logger = logging.getLogger(__name__)

# Every source the pipeline can fetch (valid for --sources and config `sources`),
# straight from the fetcher registry. Also the default set when config.yaml does
# not set its own `sources` list.
KNOWN_SOURCES: list[str] = list(FETCHERS)


async def _fetch_source(source: str, cfg: Config) -> tuple[list[Job], str | None]:
    """
    Run one fetcher with the shared config. Returns (jobs, error_message_or_None).
    Never raises — errors are returned as a string.
    """
    fetch = FETCHERS.get(source)
    if fetch is None:
        return [], f"Unknown source: {source}"
    try:
        return await fetch(cfg), None
    except Exception as e:
        return [], f"{source} fetch failed: {e}"


async def run_pipeline(
    sources: list[str] | None = None,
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
    run_sources = cfg.sources or KNOWN_SOURCES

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
    async def _timed_fetch(source: str) -> tuple[str, list[Job], str | None]:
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
    # One transaction for the whole batch: faster than a connection per job,
    # and a crash mid-run can't leave the store half-marked.
    total_fetched = len(all_jobs)
    inserted = mark_seen_batch(all_jobs)
    new_jobs_list = [job for job, is_new in zip(all_jobs, inserted, strict=True) if is_new]
    skipped = total_fetched - len(new_jobs_list)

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
