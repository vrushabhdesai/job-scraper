"""
SQLite-backed state: deduplication store, application tracking, and run log.

Tables
------
seen_jobs   — canonical_key → first_seen date; prevents re-fetching duplicates
tracking    — canonical_key → ✓/✕/? status and note, written by the dashboard
run_log     — one row per run with aggregate stats
error_log   — individual errors from any run

Tracking lives HERE (not in the browser) so it survives any browser, any
viewer, and any re-run: reports are generated with statuses already applied.
"""
import sqlite3
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections.abc import Sequence

from .types import Job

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

            CREATE TABLE IF NOT EXISTS tracking (
                canonical_key TEXT PRIMARY KEY,
                status        TEXT,               -- applied | rejected | maybe | NULL
                note          TEXT,
                updated_at    TEXT NOT NULL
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
    """
    Delete seen_jobs rows older than `days` days. Returns number of rows deleted.

    Tracked jobs are exempt: a row the user marked ✓/✕/? is application history
    and must outlive the dedup window.
    """
    with _conn() as con:
        cur = con.execute("""
            DELETE FROM seen_jobs
            WHERE first_seen < datetime('now', ? || ' days')
              AND canonical_key NOT IN (SELECT canonical_key FROM tracking)
        """, (f"-{days}",))
        pruned = cur.rowcount
    if pruned:
        logger.info("state: pruned %d seen_jobs older than %d days", pruned, days)
    return pruned


def mark_seen_batch(jobs: Sequence[Job]) -> list[bool]:
    """
    Insert all jobs in ONE connection and transaction. Returns a per-job list:
    True if that job was newly inserted (not seen before), False if a job with
    the same canonical_key was already in the store (including earlier in this
    same batch — first occurrence wins, matching INSERT OR IGNORE).
    """
    now = datetime.now(timezone.utc).isoformat()
    out: list[bool] = []
    with _conn() as con:
        for job in jobs:
            cur = con.execute("""
                INSERT OR IGNORE INTO seen_jobs
                  (canonical_key, title, company, location, source, apply_url,
                   date_posted, first_seen, description, fetched_at, company_size, salary)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (job.canonical_key, job.title, job.company, job.location,
                  job.source, job.apply_url, job.date_posted, now,
                  job.description, job.fetched_at, job.company_size, job.salary))
            out.append(cur.rowcount > 0)
    return out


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


# ---------------------------------------------------------------------------
# Application tracking (written by the local dashboard, read at render time)
# ---------------------------------------------------------------------------

def set_status_many(canonical_keys: Sequence[str], status: str) -> None:
    """
    Set the tracked status ('applied' | 'rejected' | 'maybe') for many jobs in
    one transaction, or clear it with ''. Cleared rows with no note are removed
    entirely.
    """
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as con:
        for key in canonical_keys:
            if status:
                con.execute("""
                    INSERT INTO tracking (canonical_key, status, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(canonical_key) DO UPDATE
                    SET status = excluded.status, updated_at = excluded.updated_at
                """, (key, status, now))
            else:
                con.execute("""
                    UPDATE tracking SET status = NULL, updated_at = ?
                    WHERE canonical_key = ?
                """, (now, key))
                con.execute("""
                    DELETE FROM tracking
                    WHERE canonical_key = ? AND status IS NULL
                      AND (note IS NULL OR note = '')
                """, (key,))


def set_status(canonical_key: str, status: str) -> None:
    """Single-job convenience wrapper around set_status_many()."""
    set_status_many([canonical_key], status)


def set_note(canonical_key: str, note: str) -> None:
    """
    Set (or clear) the free-text note for a job. Deliberately does NOT bump
    updated_at on existing rows: that timestamp is "when you acted" (it feeds
    the per-day applied chart and the date shown on the row), and editing a
    note is not acting on the job.
    """
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as con:
        con.execute("""
            INSERT INTO tracking (canonical_key, note, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(canonical_key) DO UPDATE
            SET note = excluded.note
        """, (canonical_key, note, now))
        con.execute("""
            DELETE FROM tracking
            WHERE canonical_key = ? AND status IS NULL
              AND (note IS NULL OR note = '')
        """, (canonical_key,))


def get_report_jobs(since: str, limit: int = 100000) -> list[dict]:
    """
    Rows for the report/dashboard: every job first seen since ``since`` (the
    Inbox candidates) plus every tracked job regardless of age (the Applied /
    Later / Not interested history), each carrying its status, note, and the
    time it was acted on. Descriptions are excluded (bulky, not rendered).
    """
    with _conn() as con:
        rows = con.execute("""
            SELECT s.canonical_key, s.title, s.company, s.location, s.source,
                   s.apply_url, s.date_posted, s.first_seen, s.company_size,
                   s.salary, t.status, t.note, t.updated_at
            FROM seen_jobs s
            LEFT JOIN tracking t USING (canonical_key)
            WHERE s.first_seen >= ? OR t.canonical_key IS NOT NULL
            ORDER BY s.first_seen DESC
            LIMIT ?
        """, (since, limit)).fetchall()
        return [dict(r) for r in rows]


def get_jobs_for_day(day: str) -> list[dict]:
    """
    Every job first seen on ``day`` (UTC date, 'YYYY-MM-DD'), with its tracking
    joined — the dashboard's per-day drill-down behind the trend chart.
    """
    with _conn() as con:
        rows = con.execute("""
            SELECT s.canonical_key, s.title, s.company, s.location, s.source,
                   s.apply_url, s.date_posted, s.first_seen, s.company_size,
                   s.salary, t.status, t.note, t.updated_at
            FROM seen_jobs s
            LEFT JOIN tracking t USING (canonical_key)
            WHERE substr(s.first_seen, 1, 10) = ?
            ORDER BY s.first_seen DESC
        """, (day,)).fetchall()
        return [dict(r) for r in rows]


def delete_jobs(canonical_keys: Sequence[str]) -> int:
    """
    Remove postings and their tracking entirely, in one transaction. Returns
    how many postings existed.

    Deleting erases the dedup memory too, so the same postings can reappear as
    new on a future scrape — the dashboard warns about this before calling.
    """
    params = [(k,) for k in canonical_keys]
    with _conn() as con:
        cur = con.executemany(
            "DELETE FROM seen_jobs WHERE canonical_key = ?", params
        )
        con.executemany("DELETE FROM tracking WHERE canonical_key = ?", params)
        return cur.rowcount


def delete_job(canonical_key: str) -> bool:
    """Single-job convenience wrapper around delete_jobs()."""
    return delete_jobs([canonical_key]) > 0


def get_tracked_jobs() -> list[dict]:
    """Every job with a tracked status, joined with its details (for CSV export)."""
    with _conn() as con:
        rows = con.execute("""
            SELECT t.status, t.note, t.updated_at,
                   s.title, s.company, s.location, s.salary, s.source, s.apply_url
            FROM tracking t
            LEFT JOIN seen_jobs s USING (canonical_key)
            WHERE t.status IS NOT NULL
            ORDER BY t.updated_at DESC
        """).fetchall()
        return [dict(r) for r in rows]


def _zero_filled(counts: dict[str, int], days: int) -> list[tuple[str, int]]:
    """Expand a {day: n} map to the full last-`days` window, oldest→newest."""
    today = datetime.now(timezone.utc).date()
    return [
        (day, counts.get(day, 0))
        for day in ((today - timedelta(days=i)).isoformat()
                    for i in range(days - 1, -1, -1))
    ]


def get_daily_counts(days: int = 14) -> list[tuple[str, int]]:
    """
    New jobs discovered per calendar day (UTC, by first_seen) over the last
    ``days`` days, returned oldest→newest with zero-filled gaps — ready to
    chart.
    """
    with _conn() as con:
        rows = con.execute("""
            SELECT substr(first_seen, 1, 10) AS day, COUNT(*) AS n
            FROM seen_jobs
            WHERE first_seen >= date('now', ? || ' days')
            GROUP BY day
        """, (f"-{days - 1}",)).fetchall()
    return _zero_filled({r["day"]: r["n"] for r in rows}, days)


def get_applied_daily_counts(days: int = 14) -> list[tuple[str, int]]:
    """
    Roles marked ✓ applied per calendar day (UTC, by the day you clicked —
    tracking.updated_at) over the last ``days`` days, zero-filled.
    """
    with _conn() as con:
        rows = con.execute("""
            SELECT substr(updated_at, 1, 10) AS day, COUNT(*) AS n
            FROM tracking
            WHERE status = 'applied'
              AND updated_at >= date('now', ? || ' days')
            GROUP BY day
        """, (f"-{days - 1}",)).fetchall()
    return _zero_filled({r["day"]: r["n"] for r in rows}, days)


def get_applied_for_day(day: str) -> list[dict]:
    """
    Every job you marked ✓ applied on ``day`` (UTC date, 'YYYY-MM-DD') — the
    drill-down behind the applied-per-day chart.
    """
    with _conn() as con:
        rows = con.execute("""
            SELECT s.canonical_key, s.title, s.company, s.location, s.source,
                   s.apply_url, s.date_posted, s.first_seen, s.company_size,
                   s.salary, t.status, t.note, t.updated_at
            FROM tracking t
            JOIN seen_jobs s USING (canonical_key)
            WHERE t.status = 'applied' AND substr(t.updated_at, 1, 10) = ?
            ORDER BY t.updated_at DESC
        """, (day,)).fetchall()
        return [dict(r) for r in rows]


def get_last_run() -> dict | None:
    """The most recent run_log row, or None if no run has happened yet."""
    with _conn() as con:
        row = con.execute(
            "SELECT * FROM run_log ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None


def get_jobs(
    since: str | None = None,
    source: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict]:
    """
    Query seen_jobs with optional filters.

    since  — ISO 8601 date string, e.g. '2026-03-01'; filters on first_seen
    source — 'linkedin' | 'hiringcafe'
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
