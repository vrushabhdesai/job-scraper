"""
CLI entry point for the job scraper.

Two modes, composable:
  --silent-scrape   fetch + write all outputs, then exit (headless; the default)
  --dashboard       serve the tracking dashboard on the existing data

Usage (from repo root):
  python -m job_scraper                                 # scrape only (default)
  python -m job_scraper --silent-scrape                 # same, explicit (cron)
  python -m job_scraper --dashboard                     # dashboard only, no scraping
  python -m job_scraper --silent-scrape --dashboard     # scrape, then dashboard
  python -m job_scraper --sources linkedin              # scrape selected sources

`--open` (scrape + dashboard) and the `serve` command (dashboard only) are kept
as aliases for the flag combinations above.
"""
import argparse
import asyncio
import json
import logging
import shutil
import sys
import time
from pathlib import Path

from .src.pipeline import run_pipeline, KNOWN_SOURCES
from .src.server import serve
from .src.state import (
    get_applied_daily_counts, get_daily_counts, get_jobs, get_report_jobs,
    init_db, set_db_path,
)
from .src.helpers import iso_date, utc_now, run_id_now
from .src.report import write_html
from .src.config import DEFAULT_CONFIG_PATH, load_config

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


def _resolve_modes(args: argparse.Namespace) -> tuple[bool, bool]:
    """
    Map the CLI flags onto the two run modes. Returns (scrape, dashboard):

      (no mode flags)              → scrape only (headless default)
      --silent-scrape              → scrape only, explicit
      --dashboard / serve          → dashboard only, on the existing data
      --silent-scrape --dashboard  → scrape, then dashboard
      --open                       → scrape, then dashboard (alias)
    """
    dashboard = args.dashboard or args.open or args.command == "serve"
    scrape = args.silent_scrape or args.open or not dashboard
    return scrape, dashboard


def main() -> None:
    parser = argparse.ArgumentParser(description="Job Scraper")
    parser.add_argument(
        "command",
        nargs="?",
        choices=["serve"],
        default=None,
        help="serve: alias for --dashboard.",
    )
    parser.add_argument(
        "--silent-scrape", action="store_true",
        help="Scrape and write all outputs (report, feed, log), then exit — no "
             "dashboard, no browser. This is also the default when no mode flag "
             "is given; the explicit flag exists for cron clarity and to combine "
             "with --dashboard.",
    )
    parser.add_argument(
        "--dashboard", "--dash-board", action="store_true",
        help="Start the local tracking dashboard on the existing data (no "
             "scraping unless --silent-scrape is also given). Runs until Ctrl+C; "
             "tracking clicks save to state.db.",
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=KNOWN_SOURCES,
        default=None,
        metavar="SOURCE",
        help=(
            f"Sources to fetch (overrides config.yaml). Choices: {', '.join(KNOWN_SOURCES)}. "
            "Default: the config file's `sources` list, or all of them."
        ),
    )
    parser.add_argument(
        "--config",
        default=None,
        metavar="PATH",
        help="Path to the YAML config file (default: config.yaml at the repo root).",
    )
    parser.add_argument(
        "--open", action="store_true",
        help="Alias for --silent-scrape --dashboard: scrape, then open the dashboard.",
    )
    parser.add_argument(
        "--port", type=int, default=8765, metavar="PORT",
        help="Port for the tracking dashboard (default: 8765, loopback only).",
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
    scrape, dashboard = _resolve_modes(args)

    if scrape:
        asyncio.run(_scrape(args))
    elif dashboard:
        # Dashboard-only: no run, no new output files — open the existing store.
        logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s",
                            datefmt="%H:%M:%S")
        cfg = load_config(args.config)
        if cfg.db_path:
            set_db_path(cfg.db_path)
        init_db()

    if dashboard:
        # The server must run synchronously OUTSIDE the asyncio loop: inside
        # asyncio.run(), the runner turns the first Ctrl+C into a task
        # cancellation that a loop blocked in serve_forever() can never
        # process, so stopping would take two Ctrl+C and end in a traceback.
        serve(port=args.port, open_browser=True)


async def _scrape(args: argparse.Namespace) -> None:
    """Run the pipeline and write all outputs (report, latest copy, feed, log)."""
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

    # JSON feed: everything first seen since midnight UTC. The dedup store is
    # shared across configs and keyed by day (first_seen), not by run_id, so
    # running two configs (or the same config twice) on one day means later
    # feeds also carry the earlier same-day jobs. Drop fields not useful in the
    # feed: first_seen / fetched_at (internal) and description (bulky; it stays
    # in state.db and can be queried from there).
    _DROP = {"first_seen", "fetched_at", "description"}
    today = iso_date(utc_now())
    raw_jobs = get_jobs(since=today, limit=100000)
    jobs = [{k: v for k, v in j.items() if k not in _DROP} for j in raw_jobs]

    result = {**summary, "jobs": jobs}
    json_path.write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # HTML report: today's jobs PLUS all tracked jobs (the Applied / Later /
    # Not interested history), with statuses baked in from state.db. The dated
    # file is a read-only archive; live tracking happens via the dashboard.
    write_html({**summary, "jobs": get_report_jobs(since=today),
                "daily_counts": get_daily_counts(),
                "applied_daily_counts": get_applied_daily_counts()}, html_path)

    # Stable path for the newest report, refreshed every run, so the browser can
    # keep ONE bookmark: run the script, hit refresh, review the Inbox. It lives
    # in the same directory as the dated reports because Firefox scopes file://
    # localStorage per directory — same place, same tracking data.
    latest_path = REPORTS_DIR / f"latest_{config_name}.html"
    shutil.copyfile(html_path, latest_path)

    elapsed = time.monotonic() - started
    print(
        f"Run {summary['run_id']}: {summary['new_jobs']} new jobs "
        f"({summary['total_fetched']} fetched, {summary['skipped']} dupes) "
        f"in {elapsed:.1f}s.\n"
        f"Report -> {latest_path}\n"
        f"        ({html_path})\n"
        f"Feed   -> {json_path}\n"
        f"Log    -> {log_path}",
        file=sys.stderr,
    )

if __name__ == "__main__":
    main()
