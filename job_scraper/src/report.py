"""
Render a scraped-jobs run as a self-contained HTML page.

No external dependencies, no network — one static .html file you open in a browser.
All job-derived text is HTML-escaped and apply URLs are scheme-validated, because
scraped postings are untrusted input.

The page doubles as a local application tracker. Each row has three quick
actions — ✓ applied, ✕ not interested, ? decide later — and a notes box, all
persisted in the browser's localStorage keyed by the job's canonical_key. Rows
are grouped into tabs (Inbox / Applied / Later / Not interested), where Inbox
holds only jobs not yet acted on, so reviewing each day's report means clearing
the Inbox once and never seeing those postings again.

When a job is marked, a snapshot of its row data is stored alongside the status,
and every future report rebuilds the tracked tabs from those snapshots. The
Applied / Later / Not interested history therefore persists across reports
indefinitely, even after a job has left the daily feed and the dedup window —
fully local, no server.
"""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path


def _safe_url(url: str | None) -> str:
    """Return the URL only if it is a plain http(s) link, else ''."""
    u = (url or "").strip()
    low = u.lower()
    if low.startswith("https://") or low.startswith("http://"):
        return html.escape(u, quote=True)
    return ""


def _esc(v) -> str:
    return html.escape("" if v is None else str(v))


def _age_days(date_str: str | None) -> int | None:
    """Whole days between a YYYY-MM-DD posting date and today (UTC). None if unparseable."""
    s = (date_str or "").strip()[:10]
    if not s:
        return None
    try:
        d = datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None
    return (datetime.now(timezone.utc).date() - d).days


def _posted_cell(date_str: str | None) -> str:
    """A 'Posted' cell showing relative age, colour-coded by freshness."""
    n = _age_days(date_str)
    if n is None:
        return f'<td class="nowrap">{_esc(date_str) or "—"}</td>'
    if n <= 0:
        label = "today"
    elif n == 1:
        label = "1d ago"
    else:
        label = f"{n}d ago"
    cls = "posted-fresh" if n <= 2 else "posted-recent" if n <= 7 else "posted-old"
    # data-age lets the JS sort the column numerically (smaller = fresher).
    return f'<td class="nowrap {cls}" data-age="{n}" title="{_esc(date_str)}">{label}</td>'


def _status_cell() -> str:
    """Quick actions: ✓ applied, ✕ not interested, ? decide later.

    The buttons carry the status in data-act; a single delegated click handler
    in the page JS routes them (works for rebuilt history rows too).
    """
    return (
        '<td class="track"><span class="actions">'
        '<button class="sbtn yes" data-act="applied" title="Applied">&#10003;</button>'
        '<button class="sbtn no" data-act="rejected" title="Not interested">&#10005;</button>'
        '<button class="sbtn idk" data-act="maybe" title="Decide later">?</button>'
        '</span><span class="when"></span></td>'
    )


# Page style. A plain (non-f) string so braces need no doubling.
_CSS = """
  :root { color-scheme: light; }
  body { font-family: -apple-system, Segoe UI, Roboto, Helvetica, Arial, sans-serif;
         margin: 0; background: #f7f8fa; color: #111827; }
  header { background: #0f172a; color: #fff; padding: 20px 28px; }
  header h1 { margin: 0 0 6px; font-size: 20px; }
  header .meta { font-size: 13px; opacity: .85; }
  .stats { display: flex; flex-wrap: wrap; gap: 10px; padding: 16px 28px; }
  .stat { background: #fff; border: 1px solid #e5e7eb; border-radius: 10px;
          padding: 10px 16px; font-size: 14px; }
  .stat b { font-size: 20px; display: block; }
  .tabs { padding: 0 28px 10px; display: flex; gap: 8px; flex-wrap: wrap; }
  .tab { border: 1px solid #d1d5db; background: #fff; color: #111827; border-radius: 8px;
         padding: 7px 14px; cursor: pointer; font-size: 13px; font-weight: 600; }
  .tab:hover { background: #f3f4f6; }
  .tab.active { background: #111827; color: #fff; border-color: #111827; }
  .tab .cnt { background: rgba(17,24,39,.08); border-radius: 999px; padding: 1px 7px;
              font-size: 11px; margin-left: 4px; }
  .tab.active .cnt { background: rgba(255,255,255,.22); }
  .controls { padding: 0 28px 12px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  #q { flex: 1; min-width: 220px; padding: 9px 12px; border: 1px solid #d1d5db;
        border-radius: 8px; font-size: 14px; background: #fff; color: #111827; }
  #q::placeholder { color: #9ca3af; }
  .srcbtn { border: 1px solid #d1d5db; background: #fff; color: #111827; border-radius: 999px;
             padding: 6px 12px; cursor: pointer; font-size: 13px; }
  .srcbtn:hover { background: #f3f4f6; }
  .srcbtn.active { background: #111827; color: #fff; border-color: #111827; }
  table { width: calc(100% - 56px); margin: 0 28px 40px; border-collapse: collapse;
          background: #fff; border: 1px solid #e5e7eb; border-radius: 10px; overflow: hidden; }
  th, td { text-align: left; padding: 10px 12px; font-size: 14px; border-bottom: 1px solid #f0f1f3; vertical-align: top; }
  th { background: #f3f4f6; position: sticky; top: 0; font-size: 12px; text-transform: uppercase; letter-spacing: .03em; color: #374151; }
  th.sortable { cursor: pointer; user-select: none; white-space: nowrap; }
  th.sortable:hover { background: #e5e7eb; }
  th .arrow { color: #9ca3af; font-size: 10px; }
  td.title a { color: #1d4ed8; text-decoration: none; font-weight: 600; }
  td.title a:hover { text-decoration: underline; }
  .src { background: #eef2ff; color: #3730a3; border-radius: 6px; padding: 2px 8px; font-size: 12px; }
  .nowrap { white-space: nowrap; }
  .empty { text-align: center; color: #9ca3af; padding: 28px; }
  .errors { margin: 0 28px 16px; background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; padding: 10px 16px; border-radius: 8px; font-size: 13px; }
  .note { margin: 0 28px 24px; color: #6b7280; font-size: 12px; max-width: 900px; }
  .posted-fresh { color: #047857; font-weight: 600; }
  .posted-recent { color: #374151; }
  .posted-old { color: #9ca3af; }
  td.track { vertical-align: middle; }
  .actions { display: inline-flex; gap: 4px; }
  .sbtn { width: 26px; height: 26px; border: 1px solid #d1d5db; border-radius: 6px;
          background: #fff; color: #6b7280; cursor: pointer; font-size: 13px; line-height: 1; padding: 0; }
  .sbtn:hover { background: #f3f4f6; }
  .sbtn.yes.active { background: #047857; border-color: #047857; color: #fff; }
  .sbtn.no.active  { background: #b91c1c; border-color: #b91c1c; color: #fff; }
  .sbtn.idk.active { background: #b45309; border-color: #b45309; color: #fff; }
  .when { display: block; font-size: 11px; color: #6b7280; margin-top: 3px; white-space: nowrap; }
  .note-input { width: 150px; font-size: 12px; padding: 5px 7px; border: 1px solid #d1d5db; border-radius: 6px; background: #fff; color: #111827; }
  tr.st-applied { background: #ecfdf5; }
  tr.st-maybe { background: #fffbeb; }
  tr.st-rejected { opacity: .5; }
"""

# Page behaviour. A plain (non-f) string so braces need no doubling. Everything
# is static — per-run data lives only in the table rows' data-* attributes.
_SCRIPT = """
  var sourceFilter = "all";
  var currentTab = "inbox";

  function setSource(btn) {
    sourceFilter = btn.getAttribute("data-s");
    document.querySelectorAll(".srcbtn").forEach(function(b){ b.classList.remove("active"); });
    btn.classList.add("active");
    applyFilters();
  }
  function setTab(btn) {
    currentTab = btn.getAttribute("data-tab");
    document.querySelectorAll(".tab").forEach(function(b){ b.classList.remove("active"); });
    btn.classList.add("active");
    applyFilters();
  }
  function applyFilters() {
    var q = document.getElementById("q").value.toLowerCase();
    var visible = 0, placeholder = null;
    document.querySelectorAll("#jobs tbody tr").forEach(function(tr){
      if (tr.classList.contains("placeholder")) { placeholder = tr; return; }
      var status = tr.getAttribute("data-status") || "";
      var okTab = (currentTab === "all") || (currentTab === "inbox" ? !status : status === currentTab);
      var okSrc = (sourceFilter === "all") || (tr.getAttribute("data-source") === sourceFilter);
      var okText = !q || (tr.getAttribute("data-text") || "").indexOf(q) !== -1;
      var show = okTab && okSrc && okText;
      tr.style.display = show ? "" : "none";
      if (show) visible++;
    });
    if (placeholder) {
      placeholder.style.display = visible ? "none" : "";
      placeholder.firstElementChild.textContent = (currentTab === "inbox")
        ? "Inbox empty — every new job has been reviewed."
        : "Nothing here yet.";
    }
  }
  function updateCounts() {
    var c = { inbox: 0, maybe: 0, applied: 0, rejected: 0, all: 0 };
    document.querySelectorAll("#jobs tbody tr").forEach(function(tr){
      if (tr.classList.contains("placeholder")) return;
      var s = tr.getAttribute("data-status") || "";
      c.all++;
      if (!s) c.inbox++; else if (c[s] !== undefined) c[s]++;
    });
    ["inbox", "maybe", "applied", "rejected", "all"].forEach(function(k){
      var el = document.getElementById("cnt-" + k);
      if (el) el.textContent = c[k];
    });
  }

  // ---- Tracker (localStorage; shared by every report in this browser) -------
  var TRACK_KEY = "jobScraperTracker";
  // Records from the old dropdown UI are migrated on first load.
  var LEGACY_STATUS = { "Applied": "applied", "Rejected": "rejected", "Interested": "maybe" };
  var SAFE_URL = /^https?:\\/\\//i;

  function loadTrack() {
    var t;
    try { t = JSON.parse(localStorage.getItem(TRACK_KEY)) || {}; }
    catch (e) { return {}; }
    var changed = false;
    Object.keys(t).forEach(function(k){
      var rec = t[k] || {};
      if (rec.status && LEGACY_STATUS[rec.status]) {
        rec.status = LEGACY_STATUS[rec.status]; t[k] = rec; changed = true;
      }
    });
    if (changed) saveTrack(t);
    return t;
  }
  function saveTrack(t) {
    try { localStorage.setItem(TRACK_KEY, JSON.stringify(t)); } catch (e) {}
  }
  function applyRowState(tr, rec) {
    var status = (rec && rec.status) || "";
    tr.classList.remove("st-applied", "st-rejected", "st-maybe");
    if (status) tr.classList.add("st-" + status);
    tr.setAttribute("data-status", status);
    tr.querySelectorAll(".sbtn").forEach(function(b){ b.classList.remove("active"); });
    if (status) {
      var b = tr.querySelector('.sbtn[data-act="' + status + '"]');
      if (b) b.classList.add("active");
    }
    var when = tr.querySelector(".when");
    if (when) when.textContent = (status && rec && rec.ts) ? rec.ts.slice(0, 10) : "";
  }
  function setStatus(btn, status) {
    var tr = btn.closest("tr"), k = tr.getAttribute("data-key");
    var t = loadTrack(), rec = t[k] || {};
    if (rec.status === status) {
      // Second click on the same button clears the status (back to Inbox).
      delete rec.status; delete rec.ts; delete rec.snap;
      if (rec.note) { t[k] = rec; } else { delete t[k]; }
      saveTrack(t);
      // A rebuilt history row has no place outside its tab — remove it.
      if (tr.getAttribute("data-built")) { tr.parentNode.removeChild(tr); }
      else { applyRowState(tr, rec); }
    } else {
      rec.status = status;
      rec.ts = new Date().toISOString();
      try {
        var snap = JSON.parse(tr.getAttribute("data-snap"));
        if (snap) rec.snap = snap;
      } catch (e) {}
      t[k] = rec; saveTrack(t);
      applyRowState(tr, rec);
    }
    applyFilters(); updateCounts();
  }
  function setNote(inp) {
    var tr = inp.closest("tr"), k = tr.getAttribute("data-key");
    var t = loadTrack(); var rec = t[k] || {};
    rec.note = inp.value; t[k] = rec; saveTrack(t);
  }
  // One delegated listener serves the buttons in every row, including rebuilt ones.
  document.addEventListener("click", function(ev){
    var b = ev.target && ev.target.closest ? ev.target.closest(".sbtn") : null;
    if (b) setStatus(b, b.getAttribute("data-act"));
  });

  // ---- History rows ----------------------------------------------------------
  // Tracked jobs that are not in today's feed are rebuilt from their stored
  // snapshot, so Applied / Later / Not interested always show the full history.
  function buildArchivedRow(key, rec) {
    var snap = rec.snap || {};
    var tr = document.createElement("tr");
    tr.setAttribute("data-key", key);
    tr.setAttribute("data-source", snap.source || "");
    tr.setAttribute("data-status", "");
    tr.setAttribute("data-built", "1");
    tr.setAttribute("data-snap", JSON.stringify(snap));
    tr.setAttribute("data-text",
      ((snap.title || "") + " " + (snap.company || "") + " " + (snap.location || "")).toLowerCase());
    tr.innerHTML =
      '<td class="track"><span class="actions">' +
      '<button class="sbtn yes" data-act="applied" title="Applied">\\u2713</button>' +
      '<button class="sbtn no" data-act="rejected" title="Not interested">\\u2715</button>' +
      '<button class="sbtn idk" data-act="maybe" title="Decide later">?</button>' +
      '</span><span class="when"></span></td>' +
      '<td class="title"></td><td></td><td class="nowrap"></td><td class="nowrap"></td>' +
      '<td></td><td class="nowrap"></td><td><span class="src"></span></td>' +
      '<td class="track"><input class="note-input" type="text" placeholder="notes…" oninput="setNote(this)"></td>';
    var cells = tr.children;
    // Snapshot data is untrusted scraped text: insert via textContent only, and
    // only link out when the stored URL is plain http(s).
    var u = String(snap.url || "");
    if (SAFE_URL.test(u)) {
      var a = document.createElement("a");
      a.href = u; a.target = "_blank"; a.rel = "noopener noreferrer";
      a.textContent = snap.title || "(untitled)";
      cells[1].appendChild(a);
    } else {
      cells[1].textContent = snap.title || "(untitled)";
    }
    cells[2].textContent = snap.company || "";
    cells[3].textContent = snap.size || "—";
    cells[4].textContent = snap.salary || "—";
    cells[5].textContent = snap.location || "";
    var age = null;
    if (snap.date) {
      var d = new Date(snap.date + "T00:00:00Z");
      if (!isNaN(d)) age = Math.floor((Date.now() - d.getTime()) / 86400000);
    }
    if (age !== null) {
      cells[6].setAttribute("data-age", age);
      cells[6].title = snap.date;
      cells[6].textContent = (age <= 0) ? "today" : (age === 1) ? "1d ago" : age + "d ago";
      cells[6].className = "nowrap " + (age <= 2 ? "posted-fresh" : age <= 7 ? "posted-recent" : "posted-old");
    } else {
      cells[6].textContent = snap.date || "—";
    }
    cells[7].firstElementChild.textContent = snap.source || "";
    applyRowState(tr, rec);
    if (rec.note) tr.querySelector(".note-input").value = rec.note;
    return tr;
  }
  function restoreTrack() {
    var t = loadTrack();
    // Apply saved state to today's rows.
    document.querySelectorAll("#jobs tbody tr[data-key]").forEach(function(tr){
      var rec = t[tr.getAttribute("data-key")];
      if (!rec) return;
      applyRowState(tr, rec);
      if (rec.note) { var n = tr.querySelector(".note-input"); if (n) n.value = rec.note; }
    });
    // Rebuild tracked jobs missing from today's feed, most recently acted first.
    var tbody = document.querySelector("#jobs tbody");
    var keys = Object.keys(t).filter(function(k){
      var rec = t[k];
      if (!rec || !rec.status || !rec.snap) return false;
      return !document.querySelector('#jobs tbody tr[data-key="' + k + '"]');
    });
    keys.sort(function(a, b){ return (t[b].ts || "").localeCompare(t[a].ts || ""); });
    keys.forEach(function(k){ tbody.appendChild(buildArchivedRow(k, t[k])); });
  }

  // ---- Column sorting --------------------------------------------------------
  var sortState = { col: -1, dir: 1 };
  function sortBy(th) {
    var col = parseInt(th.getAttribute("data-col"), 10);
    if (sortState.col === col) { sortState.dir = -sortState.dir; }
    else { sortState.col = col; sortState.dir = 1; }
    var tbody = document.querySelector("#jobs tbody");
    var rows = Array.prototype.slice.call(tbody.querySelectorAll("tr"))
      .filter(function(r){ return !r.classList.contains("placeholder"); });
    rows.sort(function(a, b) {
      var ca = a.children[col], cb = b.children[col];
      // Posted column carries a numeric data-age for reliable date sorting.
      var aa = ca ? ca.getAttribute("data-age") : null;
      var ba = cb ? cb.getAttribute("data-age") : null;
      if (aa !== null && ba !== null) return (parseFloat(aa) - parseFloat(ba)) * sortState.dir;
      var x = (ca ? ca.innerText : "").trim();
      var y = (cb ? cb.innerText : "").trim();
      var xn = parseFloat(x.replace(/[^0-9.]/g, ""));
      var yn = parseFloat(y.replace(/[^0-9.]/g, ""));
      if (!isNaN(xn) && !isNaN(yn)) return (xn - yn) * sortState.dir;
      x = x.toLowerCase(); y = y.toLowerCase();
      if (x < y) return -1 * sortState.dir;
      if (x > y) return 1 * sortState.dir;
      return 0;
    });
    rows.forEach(function(r) { tbody.appendChild(r); });
    updateSortIndicators();
  }
  function updateSortIndicators() {
    document.querySelectorAll("#jobs th.sortable").forEach(function(th) {
      var col = parseInt(th.getAttribute("data-col"), 10);
      var label = th.getAttribute("data-label");
      var arrow = (col === sortState.col) ? (sortState.dir > 0 ? " ▲" : " ▼") : "";
      th.innerHTML = label + '<span class="arrow">' + arrow + "</span>";
    });
  }

  restoreTrack();
  updateCounts();
  applyFilters();
  updateSortIndicators();
"""


def render_html(result: dict) -> str:
    jobs = list(result.get("jobs", []))
    # Default order: newest first. ISO dates sort lexically; missing dates sink
    # to the bottom. Column headers stay clickable to re-sort.
    jobs.sort(key=lambda j: (j.get("date_posted") or "")[:10], reverse=True)

    run_sources = result.get("sources", {})          # source -> count fetched this run
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    errors = result.get("errors", []) or []

    # Per-source counts of the new jobs actually shown.
    job_source_counts: dict[str, int] = {}
    for j in jobs:
        s = j.get("source") or "—"
        job_source_counts[s] = job_source_counts.get(s, 0) + 1
    present_sources = sorted(job_source_counts)

    fresh_count = sum(1 for j in jobs if (_age_days(j.get("date_posted")) or 99) <= 2)

    rows = []
    for j in jobs:
        source = j.get("source") or ""
        url = _safe_url(j.get("apply_url"))
        title = _esc(j.get("title"))
        title_cell = (
            f'<a href="{url}" target="_blank" rel="noopener noreferrer">{title}</a>'
            if url else title
        )
        text = _esc(
            (str(j.get("title") or "") + " " + str(j.get("company") or "")
             + " " + str(j.get("location") or "")).lower()
        )
        size = _esc(j.get("company_size")) or "—"
        salary = _esc(j.get("salary")) or "—"
        key = _esc(j.get("canonical_key"))
        # Row snapshot: when the row is marked ✓/✕/?, the page stores this in
        # localStorage so future reports can rebuild the row in its tab after
        # the job has left the daily feed. The URL is kept raw here (it is just
        # JSON text in an escaped attribute); the JS re-validates the scheme
        # before ever turning it into a link.
        snap = _esc(json.dumps({
            "title":    str(j.get("title") or ""),
            "company":  str(j.get("company") or ""),
            "location": str(j.get("location") or ""),
            "size":     str(j.get("company_size") or ""),
            "salary":   str(j.get("salary") or ""),
            "source":   source,
            "date":     str(j.get("date_posted") or "")[:10],
            "url":      str(j.get("apply_url") or ""),
        }, ensure_ascii=False))
        rows.append(
            f'<tr data-source="{_esc(source)}" data-text="{text}" '
            f'data-key="{key}" data-status="" data-snap="{snap}">'
            f'{_status_cell()}'
            f'<td class="title">{title_cell}</td>'
            f'<td>{_esc(j.get("company"))}</td>'
            f'<td class="nowrap">{size}</td>'
            f'<td class="nowrap">{salary}</td>'
            f'<td>{_esc(j.get("location"))}</td>'
            f'{_posted_cell(j.get("date_posted"))}'
            f'<td><span class="src">{_esc(source)}</span></td>'
            f'<td class="track"><input class="note-input" type="text" '
            f'placeholder="notes…" oninput="setNote(this)"></td>'
            "</tr>"
        )
    # The placeholder row is always present; the JS shows it (with a per-tab
    # message) whenever the active tab has nothing to display.
    ph_style = "" if not rows else ' style="display:none"'
    placeholder = (
        f'<tr class="placeholder"{ph_style}>'
        '<td colspan="9" class="empty">No jobs in this run.</td></tr>'
    )
    rows_html = "\n".join(rows + [placeholder])

    run_summary = " · ".join(f"{_esc(k)}: {v}" for k, v in run_sources.items()) or "—"

    # Stat cards: today's feed only — the tab counters track the live categories.
    stat_cards = [f'<div class="stat"><b>{len(jobs)}</b>New today</div>']
    stat_cards.append(f'<div class="stat"><b>{fresh_count}</b>Fresh (≤2d)</div>')
    for s in present_sources:
        stat_cards.append(f'<div class="stat"><b>{job_source_counts[s]}</b>{_esc(s)}</div>')
    stats_html = "\n  ".join(stat_cards)

    tabs_html = "\n  ".join([
        '<button class="tab active" data-tab="inbox" onclick="setTab(this)">'
        'Inbox <span class="cnt" id="cnt-inbox">0</span></button>',
        '<button class="tab" data-tab="applied" onclick="setTab(this)">'
        'Applied &#10003; <span class="cnt" id="cnt-applied">0</span></button>',
        '<button class="tab" data-tab="maybe" onclick="setTab(this)">'
        'Later ? <span class="cnt" id="cnt-maybe">0</span></button>',
        '<button class="tab" data-tab="rejected" onclick="setTab(this)">'
        'Not interested &#10005; <span class="cnt" id="cnt-rejected">0</span></button>',
        '<button class="tab" data-tab="all" onclick="setTab(this)">'
        'All <span class="cnt" id="cnt-all">0</span></button>',
    ])

    # Source filter buttons: All + each source present today.
    src_buttons = ['<button class="srcbtn active" data-s="all" onclick="setSource(this)">All</button>']
    for s in present_sources:
        src_buttons.append(
            f'<button class="srcbtn" data-s="{_esc(s)}" onclick="setSource(this)">{_esc(s)}</button>'
        )
    src_buttons_html = "\n  ".join(src_buttons)

    err_html = ""
    if errors:
        items = "".join(f"<li>{_esc(e)}</li>" for e in errors)
        err_html = f'<div class="errors"><strong>Errors:</strong><ul>{items}</ul></div>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Job Scraper — {_esc(result.get("run_id", ""))}</title>
<style>{_CSS}</style>
</head>
<body>
<header>
  <h1>Job Scraper &middot; {len(jobs)} new today</h1>
  <div class="meta">Run {_esc(result.get("run_id", ""))} &middot; generated {generated} &middot; fetched — {run_summary}</div>
</header>

<div class="stats">
  {stats_html}
</div>

{err_html}

<div class="tabs">
  {tabs_html}
</div>

<div class="controls">
  <input id="q" type="search" placeholder="Filter by title, company, or location…" oninput="applyFilters()">
  {src_buttons_html}
</div>

<table id="jobs">
  <thead>
    <tr>
      <th>Track</th>
      <th class="sortable" data-col="1" data-label="Title" onclick="sortBy(this)">Title</th>
      <th class="sortable" data-col="2" data-label="Company" onclick="sortBy(this)">Company</th>
      <th class="sortable" data-col="3" data-label="Size" onclick="sortBy(this)">Size</th>
      <th class="sortable" data-col="4" data-label="Salary" onclick="sortBy(this)">Salary</th>
      <th class="sortable" data-col="5" data-label="Location" onclick="sortBy(this)">Location</th>
      <th class="sortable" data-col="6" data-label="Posted" onclick="sortBy(this)">Posted</th>
      <th class="sortable" data-col="7" data-label="Source" onclick="sortBy(this)">Source</th>
      <th>Notes</th>
    </tr>
  </thead>
  <tbody>
{rows_html}
  </tbody>
</table>

<p class="note">
  <b>Inbox</b> holds today's new roles you have not acted on yet (already de-duplicated
  against previous runs). Mark each one: <b>✓</b> applied, <b>✕</b> not interested,
  <b>?</b> decide later — it moves to that tab and stays out of the Inbox in every
  future report. Click the same button again to undo. Tracked jobs and notes are
  saved in this browser (localStorage) and carried into every new report, so the
  Applied tab is a permanent local record of where you applied. Use one browser
  for reports; clearing site data erases the tracking.
</p>

<script>{_SCRIPT}</script>
</body>
</html>
"""


def write_html(result: dict, path: str | Path) -> None:
    Path(path).write_text(render_html(result), encoding="utf-8")
