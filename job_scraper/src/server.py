"""
Local-only tracking dashboard.

``python -m job_scraper serve`` (or ``--open`` after a run) starts a small HTTP
server that renders the live report from state.db and writes ✓ / ✕ / ? clicks
and notes straight back into it. Tracking therefore lives on disk with the rest
of the scraper's state — it works from any browser and survives re-runs,
reboots, and cleared browser data.

Security posture (this is the only network-facing code in the repo):
* the socket binds to 127.0.0.1 only — nothing is reachable from the network;
* every request must carry a localhost Host header (DNS-rebinding protection);
* writes additionally require a per-session token embedded in the served page —
  a hostile website can neither read the token (cross-origin) nor send the
  custom header without a CORS preflight, which this server never approves;
* the only write endpoint updates tracking status/notes — there is no endpoint
  that triggers scraping or anything else.
"""
import csv
import io
import json
import logging
import re
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import state
from .helpers import iso_date, utc_now
from .report import render_html

logger = logging.getLogger(__name__)

VALID_STATUSES = {"", "applied", "rejected", "maybe"}
_MAX_BODY_BYTES = 256 * 1024        # fits a select-all batch of a few thousand keys
_MAX_KEY_CHARS = 64
_MAX_NOTE_CHARS = 2000
_MAX_BATCH_KEYS = 5000
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def build_live_result(track_token: str, day: str | None = None,
                      applied_day: str | None = None) -> dict:
    """
    Assemble the render_html() input from the current DB state. The chart
    drill-downs replace the usual today-plus-tracked-history table: ``day``
    shows that day's discoveries, ``applied_day`` shows what you marked
    applied that day (``applied_day`` wins if both are given).
    """
    last = state.get_last_run() or {}
    if applied_day:
        jobs = state.get_applied_for_day(applied_day)
    elif day:
        jobs = state.get_jobs_for_day(day)
    else:
        jobs = state.get_report_jobs(since=iso_date(utc_now()))
    return {
        "run_id": last.get("run_id", ""),
        "sources": json.loads(last.get("sources_json") or "{}"),
        "errors": json.loads(last.get("errors_json") or "[]"),
        "jobs": jobs,
        "daily_counts": state.get_daily_counts(),
        "applied_daily_counts": state.get_applied_daily_counts(),
        "day_filter": "" if applied_day else (day or ""),
        "applied_filter": applied_day or "",
        "track_token": track_token,
    }


def _csv_safe(v) -> str:
    s = "" if v is None else str(v)
    # Scraped text is untrusted: neutralise spreadsheet formula injection.
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


def _tracked_csv() -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["status", "acted_on", "title", "company", "location",
                     "salary", "source", "url", "note"])
    for r in state.get_tracked_jobs():
        writer.writerow([_csv_safe(v) for v in (
            r["status"], (r["updated_at"] or "")[:10], r["title"], r["company"],
            r["location"], r["salary"], r["source"], r["apply_url"], r["note"],
        )])
    return buf.getvalue()


class _Handler(BaseHTTPRequestHandler):
    server_version = "JobScraperDashboard"

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("127.0.0.1", "localhost", "[::1]")

    def _send(self, code: int, body: bytes = b"",
              ctype: str = "text/plain; charset=utf-8", extra=()) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def log_message(self, fmt, *args):     # quiet: route to logging, not stderr
        logger.debug("dashboard: " + fmt, *args)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, b"forbidden")
        parsed = urlparse(self.path)
        if parsed.path == "/":
            qs = parse_qs(parsed.query)
            day = (qs.get("day") or [""])[0]
            applied_day = (qs.get("applied") or [""])[0]
            for value in (day, applied_day):
                if value and not _DAY_RE.fullmatch(value):
                    return self._send(400, b"bad day")
            html = render_html(build_live_result(
                self.server.track_token, day=day or None,
                applied_day=applied_day or None,
            ))
            return self._send(200, html.encode(), "text/html; charset=utf-8")
        if self.path == "/api/export.csv":
            body = _tracked_csv().encode("utf-8-sig")   # BOM: Excel reads UTF-8
            return self._send(200, body, "text/csv; charset=utf-8", extra=[
                ("Content-Disposition", 'attachment; filename="job-tracker.csv"'),
            ])
        return self._send(404, b"not found")

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, b"forbidden")
        if self.path not in ("/api/track", "/api/delete"):
            return self._send(404, b"not found")
        if self.headers.get("X-Track-Token") != self.server.track_token:
            return self._send(403, b"bad token")
        try:
            length = min(int(self.headers.get("Content-Length") or 0), _MAX_BODY_BYTES)
            data = json.loads(self.rfile.read(length) or b"{}")
            # Single `key` or batch `keys` — the dashboard's select-all sends a list.
            raw_keys = data.get("keys") if "keys" in data else [data.get("key")]
            if not isinstance(raw_keys, list) or not 0 < len(raw_keys) <= _MAX_BATCH_KEYS:
                raise ValueError("bad keys")
            keys = []
            for k in raw_keys:
                k = str(k or "")
                if not k or len(k) > _MAX_KEY_CHARS:
                    raise ValueError("bad key")
                keys.append(k)
            if self.path == "/api/delete":
                # The page confirms with the user before calling this.
                state.delete_jobs(keys)
            else:
                if "status" in data:
                    status = str(data.get("status") or "")
                    if status not in VALID_STATUSES:
                        raise ValueError("bad status")
                    state.set_status_many(keys, status)
                if "note" in data:
                    if len(keys) != 1:
                        raise ValueError("note takes exactly one key")
                    state.set_note(keys[0], str(data.get("note") or "")[:_MAX_NOTE_CHARS])
        except (ValueError, json.JSONDecodeError) as e:
            return self._send(400, f"bad request: {e}".encode())
        return self._send(204)


def make_server(port: int = 8765) -> ThreadingHTTPServer:
    """Build the dashboard server (bound to loopback) with a fresh write token."""
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    httpd.track_token = secrets.token_urlsafe(16)
    return httpd


def serve(port: int = 8765, open_browser: bool = True) -> None:
    """Run the dashboard until Ctrl+C."""
    import webbrowser
    httpd = make_server(port)
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    print(f"Tracking dashboard: {url}  (Ctrl+C to stop)", file=sys.stderr)
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.", file=sys.stderr)
    finally:
        httpd.server_close()
