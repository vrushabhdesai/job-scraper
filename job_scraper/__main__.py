"""
CLI entry point for the job scraper.

Usage (from repo root):
  python -m job_scraper                              # default sources
  python -m job_scraper --sources linkedin           # one source
  python -m job_scraper --sources linkedin adzuna    # two sources
"""
import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from .src.pipeline import run_pipeline, ALL_SOURCES, KNOWN_SOURCES
from .src.state import get_jobs
from .src.helpers import iso_date, utc_now, run_id_now
from .src.report import write_html
from .src.config import DEFAULT_CONFIG_PATH

# Load .env (Adzuna credentials) before anything reads the environment.
load_dotenv(Path(__file__).parent / ".env")

PACKAGE_DIR = Path(__file__).parent
OUTPUT_DIR  = PACKAGE_DIR.parent / "output"     # ALL generated files live here (repo-root /output)
REPORTS_DIR = OUTPUT_DIR / "reports"            # dated HTML reports accumulate here
LOGS_DIR    = OUTPUT_DIR / "logs"               # dated detail logs accumulate here


class _HighLevelOnly(logging.Filter):
    """
    Console filter: pass pipeline milestones (run started, per-source done, run
    finished) and anything at WARNING or above, and drop the noisy per-page /
    per-query detail. That detail still reaches the log file.
    """
    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= logging.WARNING or record.name.endswith(".pipeline")


def _configure_logging(log_path: Path, verbose: bool = False, quiet: bool = False) -> None:
    """
    Split logging two ways:

    * a dated log FILE gets the full detail (every search, page, and skip),
    * the TERMINAL gets only high-level progress, so a run stays readable.

    ``-v`` makes the terminal show the full detail too (and the file drops to
    DEBUG). ``-q`` quiets the terminal to warnings and errors only.
    """
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    for h in list(root.handlers):      # idempotent if ever called twice
        root.removeHandler(h)

    # Full detail -> dated file.
    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setLevel(logging.DEBUG if verbose else logging.INFO)
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s | %(message)s", "%H:%M:%S"))
    root.addHandler(fh)

    # High-level -> terminal (stderr).
    ch = logging.StreamHandler(sys.stderr)
    ch.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
    ch.setLevel(logging.WARNING if quiet else logging.INFO)
    if not quiet and not verbose:
        ch.addFilter(_HighLevelOnly())
    root.addHandler(ch)


async def main() -> None:
    parser = argparse.ArgumentParser(description="Job Scraper")
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=KNOWN_SOURCES,
        default=None,
        metavar="SOURCE",
        help=(
            f"Sources to fetch (overrides config.yaml). Choices: {', '.join(KNOWN_SOURCES)}. "
            f"Config default: {', '.join(ALL_SOURCES)}."
        ),
    )
    parser.add_argument(
        "--config",
        default=None,
        metavar="PATH",
        help="Path to the YAML config file (default: config.yaml at the repo root).",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true",
        help="Show DEBUG-level logs (very chatty).",
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true",
        help="Only show warnings and errors.",
    )
    args = parser.parse_args()

    # Name every output file after the config used, so runs from different configs
    # (e.g. config.yaml vs robotics_config.yaml) never collide or overwrite.
    config_name = Path(args.config).stem if args.config else DEFAULT_CONFIG_PATH.stem
    run_id = run_id_now()
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path  = LOGS_DIR / f"run_{config_name}_{run_id}.log"
    html_path = REPORTS_DIR / f"report_{config_name}_{run_id}.html"
    json_path = OUTPUT_DIR / f"last_run_{config_name}.json"

    _configure_logging(log_path, verbose=args.verbose, quiet=args.quiet)

    started = time.monotonic()
    summary = await run_pipeline(sources=args.sources, config_path=args.config, run_id=run_id)

    # Collect the jobs to embed in the feed. The dedup store is shared across
    # configs and keyed by day (first_seen), not by run_id, so this is "everything
    # first seen since midnight UTC", not strictly this run: running two configs
    # (or the same config twice) on one day means later feeds also carry the
    # earlier same-day jobs. Always embed (even with 0 new jobs this run) — the
    # report's tracked tabs (Applied / Later / Not interested) rebuild from the
    # browser's localStorage, so the page is useful regardless.
    # Drop fields not useful in the feed: first_seen / fetched_at (internal) and
    # description (bulky; it stays in state.db and can be queried from there).
    _DROP = {"first_seen", "fetched_at", "description"}
    today = iso_date(utc_now())
    raw_jobs = get_jobs(since=today, limit=100000)
    jobs = [{k: v for k, v in j.items() if k not in _DROP} for j in raw_jobs]

    result = {**summary, "jobs": jobs}
    json_path.write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    write_html(result, html_path)

    elapsed = time.monotonic() - started
    print(
        f"Run {summary['run_id']}: {summary['new_jobs']} new jobs "
        f"({summary['total_fetched']} fetched, {summary['skipped']} dupes) "
        f"in {elapsed:.1f}s.\n"
        f"Report -> {html_path}\n"
        f"Feed   -> {json_path}\n"
        f"Log    -> {log_path}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    asyncio.run(main())
