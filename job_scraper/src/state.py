"""
SQLite-backed state: deduplication store and run log.

Tables
------
seen_jobs   — canonical_key → first_seen date; prevents re-fetching duplicates
run_log     — one row per run with aggregate stats
error_log   — individual errors from any run
"""
import sqlite3
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Default: state.db under the repo-root output/ dir, so the source package stays
# clean. Override via config (Config.db_path) by calling set_db_path() before the
# first DB operation; a relative path resolves under output/ as well.
_OUTPUT_DIR = Path(__file__).resolve().parents[2] / "output"
DB_PATH = _OUTPUT_DIR / "state.db"


def set_db_path(path: str | Path) -> None:
    """Point the dedup store at ``path``. A relative path resolves under output/."""
    global DB_PATH
    p = Path(path)
    DB_PATH = p if p.is_absolute() else (_OUTPUT_DIR / p)


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)   # ensure output/ exists
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db() -> None:
    """Create tables if they don't exist. Safe to call on every startup."""
    with _conn() as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS seen_jobs (
                canonical_key TEXT PRIMARY KEY,
                title         TEXT,
                company       TEXT,
                location      TEXT,
                source        TEXT,
                apply_url     TEXT,
                date_posted   TEXT,
                first_seen    TEXT NOT NULL,
                description   TEXT,
                fetched_at    TEXT,
                company_size  TEXT,
                salary        TEXT
            );

            CREATE TABLE IF NOT EXISTS run_log (
                run_id            TEXT PRIMARY KEY,
                started_at        TEXT NOT NULL,
                finished_at       TEXT,
                total_fetched     INTEGER DEFAULT 0,
                new_jobs          INTEGER DEFAULT 0,
                skipped           INTEGER DEFAULT 0,
                sources_json      TEXT,
                errors_json       TEXT,
                status            TEXT DEFAULT 'running'
            );

            CREATE TABLE IF NOT EXISTS error_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id     TEXT,
                source     TEXT,
                message    TEXT,
                ts         TEXT NOT NULL
            );
        """)
        # Migrate existing databases that predate description/fetched_at columns.
        existing = {row[1] for row in con.execute("PRAGMA table_info(seen_jobs)")}
        if "description" not in existing:
            con.execute("ALTER TABLE seen_jobs ADD COLUMN description TEXT")
        if "fetched_at" not in existing:
            con.execute("ALTER TABLE seen_jobs ADD COLUMN fetched_at TEXT")
        if "company_size" not in existing:
            con.execute("ALTER TABLE seen_jobs ADD COLUMN company_size TEXT")
        if "salary" not in existing:
            con.execute("ALTER TABLE seen_jobs ADD COLUMN salary TEXT")


def prune_old(days: int = 30) -> int:
    """Delete seen_jobs rows older than `days` days. Returns number of rows deleted."""
    with _conn() as con:
        cur = con.execute("""
            DELETE FROM seen_jobs
            WHERE first_seen < datetime('now', ? || ' days')
        """, (f"-{days}",))
        pruned = cur.rowcount
    if pruned:
        logger.info("state: pruned %d seen_jobs older than %d days", pruned, days)
    return pruned


def mark_seen_if_new(canonical_key: str, title: str, company: str,
                     location: str, source: str, apply_url: str,
                     date_posted: str, description: Optional[str] = None,
                     fetched_at: Optional[str] = None,
                     company_size: Optional[str] = None,
                     salary: Optional[str] = None) -> bool:
    """Insert the job atomically. Returns True if inserted (new), False if already seen."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as con:
        cur = con.execute("""
            INSERT OR IGNORE INTO seen_jobs
              (canonical_key, title, company, location, source, apply_url,
               date_posted, first_seen, description, fetched_at, company_size, salary)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (canonical_key, title, company, location, source,
              apply_url, date_posted, now, description, fetched_at, company_size, salary))
        return cur.rowcount > 0


def start_run(run_id: str, started_at: str) -> None:
    with _conn() as con:
        con.execute("""
            INSERT INTO run_log (run_id, started_at, status)
            VALUES (?, ?, 'running')
        """, (run_id, started_at))


def finish_run(run_id: str, finished_at: str, total_fetched: int,
               new_jobs: int, skipped: int,
               sources: dict, errors: list[str]) -> None:
    with _conn() as con:
        con.execute("""
            UPDATE run_log
            SET finished_at   = ?,
                total_fetched = ?,
                new_jobs      = ?,
                skipped       = ?,
                sources_json  = ?,
                errors_json   = ?,
                status        = 'done'
            WHERE run_id = ?
        """, (finished_at, total_fetched, new_jobs, skipped,
              json.dumps(sources), json.dumps(errors), run_id))


def log_error(run_id: str, source: str, message: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as con:
        con.execute("""
            INSERT INTO error_log (run_id, source, message, ts)
            VALUES (?, ?, ?, ?)
        """, (run_id, source, message, now))


def get_jobs(
    since: Optional[str] = None,
    source: Optional[str] = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict]:
    """
    Query seen_jobs with optional filters.

    since  — ISO 8601 date string, e.g. '2026-03-01'; filters on first_seen
    source — 'linkedin' | 'hiringcafe' | 'adzuna'
    limit  — max rows to return (default 200)
    offset — pagination offset
    """
    clauses: list[str] = []
    params:  list      = []

    if since:
        clauses.append("first_seen >= ?")
        params.append(since)
    if source:
        clauses.append("source = ?")
        params.append(source)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params += [limit, offset]

    with _conn() as con:
        rows = con.execute(f"""
            SELECT canonical_key, title, company, location, source,
                   apply_url, date_posted, first_seen, description, fetched_at,
                   company_size, salary
            FROM seen_jobs
            {where}
            ORDER BY first_seen DESC
            LIMIT ? OFFSET ?
        """, params).fetchall()
        return [dict(r) for r in rows]
