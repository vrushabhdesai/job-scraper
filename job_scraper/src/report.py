"""
Render the jobs dashboard as a self-contained HTML page.

No external dependencies — one static .html artifact per run, plus the same
renderer drives the live dashboard served by server.py. All job-derived text is
HTML-escaped and apply URLs are scheme-validated, because scraped postings are
untrusted input.

Tracking model: every row carries three quick actions — ✓ applied, ✕ not
interested, ? decide later — plus a notes box. The data lives in state.db (the
``tracking`` table), NOT in the browser, so it survives any browser or viewer
and is already applied when this page is rendered. Rows are grouped into tabs
(Inbox / Applied / Later / Not interested); the Inbox holds only jobs not yet
acted on.

Served live (``python -m job_scraper serve`` or ``--open``), the buttons POST
straight to the local server, which writes to state.db. Opened as a plain file
(the dated archive copies), the page is read-only and says so — statuses still
display correctly because they were baked in at render time.
"""
from __future__ import annotations

import html
from datetime import datetime, timezone
from pathlib import Path

# Statuses the tracker understands; anything else renders as untracked.
_STATUSES = ("applied", "rejected", "maybe")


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


def _trend_card(title: str, daily: list, unit: str, param: str,
                selected: str, is_live: bool, css: str = "") -> str:
    """
    A small dependency-free bar chart card: one bar per day. On the live
    dashboard each bar links to ``/?{param}={day}`` and the selected day is
    highlighted; in the static archive the bars are inert.
    """
    if not daily:
        return ""
    peak = max((n for _, n in daily), default=0) or 1
    bars = []
    for day, n in daily:
        bar_px = max(4, round(n / peak * 64)) if n else 2
        label = _esc(day[5:].replace("-", "/"))     # MM/DD
        active = " active" if day == selected else ""
        inner = f'<b>{n}</b><i style="height:{bar_px}px"></i><span>{label}</span>'
        if is_live:
            bars.append(
                f'<a class="bar{active}" href="/?{param}={_esc(day)}" '
                f'title="{_esc(day)}: {n} {unit} — click to view">{inner}</a>'
            )
        else:
            bars.append(f'<div class="bar{active}" title="{_esc(day)}: {n} {unit}">{inner}</div>')
    showing = (
        f' · showing {_esc(selected)} &nbsp;<a class="clear" href="/">show all</a>'
        if selected and is_live else ""
    )
    cls = f" {css}" if css else ""
    return (
        f'<div class="trend{cls}"><div class="trend-title">{title}{showing}</div>'
        f'<div class="bars">{"".join(bars)}</div></div>'
    )


def _status_cell(status: str = "", updated_at: str = "") -> str:
    """Quick actions: ✓ applied, ✕ not interested, ? decide later.

    The active button and acted-on date are baked in at render time from the
    tracking table; clicks are routed by a delegated handler in the page JS.
    """
    def btn(act: str, cls: str, label: str, title: str) -> str:
        active = " active" if status == act else ""
        return (f'<button class="sbtn {cls}{active}" data-act="{act}" '
                f'title="{title}">{label}</button>')

    when = _esc(updated_at[:10]) if status and updated_at else ""
    return (
        '<td class="track"><span class="actions">'
        + btn("applied", "yes", "&#10003;", "Applied")
        + btn("rejected", "no", "&#10005;", "Not interested")
        + btn("maybe", "idk", "?", "Decide later")
        + '<button class="dbtn" title="Delete this entry from the local database '
          '(asks for confirmation)">&#128465;</button>'
        + f'</span><span class="when">{when}</span></td>'
    )


# Page style. A plain (non-f) string so braces need no doubling.
_CSS = """
  :root {
    color-scheme: light;
    --ink: #0f172a; --muted: #64748b; --line: #e2e8f0;
    --bg: #f1f5f9; --card: #ffffff; --accent: #4f46e5;
    --good: #059669; --bad: #dc2626; --warn: #d97706;
    --shadow: 0 1px 2px rgba(15,23,42,.05);
  }
  * { box-sizing: border-box; }
  body { font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
         margin: 0; background: var(--bg); color: var(--ink); }
  header { background: linear-gradient(135deg, #0f172a 0%, #312e81 100%);
           color: #fff; padding: 26px 32px; }
  header h1 { margin: 0 0 4px; font-size: 21px; letter-spacing: -.01em; }
  header .meta { font-size: 13px; opacity: .75; }
  .banner { margin: 14px 32px 0; background: #fffbeb; border: 1px solid #fde68a;
            color: #92400e; padding: 10px 16px; border-radius: 10px; font-size: 13px; }
  .stats { display: flex; flex-wrap: wrap; gap: 12px; padding: 18px 32px 6px; align-items: stretch; }
  .stat { background: var(--card); border: 1px solid var(--line); border-radius: 14px;
          padding: 12px 18px; font-size: 13px; color: var(--muted); box-shadow: var(--shadow); }
  .stat b { font-size: 22px; display: block; color: var(--ink); letter-spacing: -.02em; }
  .trend { background: var(--card); border: 1px solid var(--line); border-radius: 14px;
           padding: 12px 18px 10px; box-shadow: var(--shadow); }
  .trend-title { font-size: 12px; color: var(--muted); margin-bottom: 8px;
                 text-transform: uppercase; letter-spacing: .06em; }
  .bars { display: flex; align-items: flex-end; gap: 7px; height: 104px; }
  .bar { display: flex; flex-direction: column; align-items: center;
         justify-content: flex-end; gap: 3px; min-width: 26px; }
  .bar i { display: block; width: 100%; background: linear-gradient(180deg, #818cf8, #4f46e5);
           border-radius: 4px 4px 2px 2px; }
  .bar b { font-size: 10px; color: var(--ink); font-weight: 600; }
  .bar span { font-size: 9px; color: var(--muted); white-space: nowrap; }
  a.bar { text-decoration: none; color: inherit; cursor: pointer; }
  a.bar:hover i { filter: brightness(1.18); }
  .bar.active i { outline: 2px solid var(--ink); outline-offset: 1px; }
  .trend.applied .bar i { background: linear-gradient(180deg, #34d399, #059669); }
  .trend-title a.clear { color: var(--accent); text-decoration: none;
                         text-transform: none; letter-spacing: 0; font-weight: 600; }
  .tabs { padding: 12px 32px 10px; display: flex; gap: 8px; flex-wrap: wrap; }
  .tab { border: 1px solid var(--line); background: var(--card); color: var(--ink);
         border-radius: 999px; padding: 8px 16px; cursor: pointer; font-size: 13px;
         font-weight: 600; transition: all .15s ease; box-shadow: var(--shadow); }
  .tab:hover { border-color: #c7d2fe; background: #eef2ff; }
  .tab.active { background: var(--accent); color: #fff; border-color: var(--accent); }
  .tab .cnt { background: rgba(15,23,42,.07); border-radius: 999px; padding: 1px 8px;
              font-size: 11px; margin-left: 5px; }
  .tab.active .cnt { background: rgba(255,255,255,.25); }
  .controls { padding: 0 32px 14px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  #q { flex: 1; min-width: 240px; padding: 10px 14px; border: 1px solid var(--line);
       border-radius: 10px; font-size: 14px; background: var(--card); color: var(--ink);
       box-shadow: var(--shadow); }
  #q:focus { outline: 2px solid #c7d2fe; border-color: var(--accent); }
  #q::placeholder { color: #94a3b8; }
  .srcbtn { border: 1px solid var(--line); background: var(--card); color: var(--ink);
            border-radius: 999px; padding: 7px 14px; cursor: pointer; font-size: 13px;
            transition: all .15s ease; }
  .srcbtn:hover { border-color: #c7d2fe; background: #eef2ff; }
  .srcbtn.active { background: var(--ink); color: #fff; border-color: var(--ink); }
  table { width: calc(100% - 64px); margin: 0 32px 44px; border-collapse: separate;
          border-spacing: 0; background: var(--card); border: 1px solid var(--line);
          border-radius: 14px; overflow: hidden; box-shadow: 0 1px 3px rgba(15,23,42,.06); }
  th, td { text-align: left; padding: 11px 14px; font-size: 14px;
           border-bottom: 1px solid #f1f5f9; vertical-align: top; }
  tbody tr:last-child td { border-bottom: none; }
  tbody tr { transition: background .12s ease; }
  tbody tr:hover { background: #f8fafc; }
  th { background: #f8fafc; position: sticky; top: 0; font-size: 11px;
       text-transform: uppercase; letter-spacing: .06em; color: var(--muted);
       border-bottom: 1px solid var(--line); }
  th.sortable { cursor: pointer; user-select: none; white-space: nowrap; }
  th.sortable:hover { background: #eef2ff; color: var(--accent); }
  th .arrow { color: #94a3b8; font-size: 10px; }
  td.title a { color: var(--accent); text-decoration: none; font-weight: 600; }
  td.title a:hover { text-decoration: underline; }
  .src { background: #eef2ff; color: #4338ca; border-radius: 999px; padding: 3px 10px;
         font-size: 12px; font-weight: 500; }
  .nowrap { white-space: nowrap; }
  .empty { text-align: center; color: #94a3b8; padding: 32px; }
  .errors { margin: 0 32px 16px; background: #fef2f2; border: 1px solid #fecaca;
            color: #991b1b; padding: 10px 16px; border-radius: 10px; font-size: 13px; }
  .note { margin: 0 32px 28px; color: var(--muted); font-size: 12px; max-width: 900px; }
  .posted-fresh { color: var(--good); font-weight: 600; }
  .posted-recent { color: #374151; }
  .posted-old { color: #94a3b8; }
  td.track { vertical-align: middle; }
  .actions { display: inline-flex; gap: 4px; }
  .sbtn { width: 28px; height: 28px; border: 1px solid var(--line); border-radius: 8px;
          background: var(--card); color: var(--muted); cursor: pointer; font-size: 13px;
          line-height: 1; padding: 0; transition: all .15s ease; }
  .sbtn:hover { transform: translateY(-1px); box-shadow: 0 2px 6px rgba(15,23,42,.12); }
  .sbtn.yes.active { background: var(--good); border-color: var(--good); color: #fff; }
  .sbtn.no.active  { background: var(--bad); border-color: var(--bad); color: #fff; }
  .sbtn.idk.active { background: var(--warn); border-color: var(--warn); color: #fff; }
  .dbtn { width: 28px; height: 28px; border: 1px solid var(--line); border-radius: 8px;
          background: var(--card); color: var(--muted); cursor: pointer; font-size: 12px;
          line-height: 1; padding: 0; margin-left: 8px; transition: all .15s ease; }
  .dbtn:hover { color: var(--bad); border-color: #fecaca; background: #fef2f2;
                transform: translateY(-1px); }
  .when { display: block; font-size: 11px; color: var(--muted); margin-top: 3px; white-space: nowrap; }
  .note-input { width: 150px; font-size: 12px; padding: 6px 9px; border: 1px solid var(--line);
                border-radius: 8px; background: var(--card); color: var(--ink); }
  .note-input:focus { outline: 2px solid #c7d2fe; border-color: var(--accent); }
  tr.st-applied { background: #ecfdf5; }
  tr.st-maybe { background: #fffbeb; }
  tr.st-rejected { opacity: .5; }
  body.readonly .sbtn, body.readonly .dbtn, body.readonly .note-input { opacity: .45; cursor: not-allowed; }
  .selcol { width: 30px; text-align: center; }
  .selcol input { width: 15px; height: 15px; accent-color: var(--accent); cursor: pointer; }
  .batchbar { position: fixed; left: 50%; transform: translateX(-50%); bottom: 18px;
              background: var(--ink); color: #fff; border-radius: 14px; padding: 10px 16px;
              display: flex; gap: 8px; align-items: center; flex-wrap: wrap; z-index: 10;
              box-shadow: 0 8px 24px rgba(15,23,42,.35); }
  .batchbar .bcount { font-size: 13px; margin-right: 4px; }
  .bbtn { border: 1px solid rgba(255,255,255,.25); background: rgba(255,255,255,.08);
          color: #fff; border-radius: 8px; padding: 6px 12px; cursor: pointer;
          font-size: 12.5px; transition: all .15s ease; }
  .bbtn:hover { background: rgba(255,255,255,.2); }
  .bbtn.danger { background: #dc2626; border-color: #dc2626; }
  .bbtn.danger:hover { background: #b91c1c; }
  .bbtn.ghost { background: transparent; }
"""

# Page behaviour. A RAW non-f string: braces need no doubling and backslashes
# reach the browser exactly as written. Statuses are baked into the rows at
# render time; this script only files rows into tabs and, when the page is
# served by the local dashboard, POSTs changes back to it.
_SCRIPT = r"""
  var IS_LIVE = location.protocol.indexOf("http") === 0;
  var sourceFilter = "all";
  var currentTab = window.INITIAL_TAB || "inbox";

  function setSource(btn) {
    sourceFilter = btn.getAttribute("data-s");
    document.querySelectorAll(".srcbtn[data-s]").forEach(function(b){ b.classList.remove("active"); });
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
      if (!show) {
        // Hidden rows leave the selection so batch actions only ever touch
        // what is on screen.
        var cb = tr.querySelector(".rowsel");
        if (cb) cb.checked = false;
      }
      if (show) visible++;
    });
    if (placeholder) {
      placeholder.style.display = visible ? "none" : "";
      placeholder.firstElementChild.textContent = (currentTab === "inbox")
        ? "Inbox empty — every new job has been reviewed."
        : "Nothing here yet.";
    }
    updateBatchBar();
  }

  // ---- Selection + batch actions ---------------------------------------------
  function visibleRows() {
    return Array.prototype.slice.call(document.querySelectorAll("#jobs tbody tr"))
      .filter(function(tr){
        return !tr.classList.contains("placeholder") && tr.style.display !== "none";
      });
  }
  function selectedKeys() {
    var keys = [];
    document.querySelectorAll("#jobs tbody tr .rowsel:checked").forEach(function(cb){
      keys.push(cb.closest("tr").getAttribute("data-key"));
    });
    return keys;
  }
  function updateBatchBar() {
    var bar = document.getElementById("batchbar");
    if (!bar) return;
    var sel = document.querySelectorAll("#jobs tbody tr .rowsel:checked").length;
    bar.style.display = sel ? "" : "none";
    document.getElementById("selcount").textContent = sel;
    var all = document.getElementById("selAll");
    if (all) {
      var visible = visibleRows().length;
      all.checked = sel > 0 && sel === visible;
      all.indeterminate = sel > 0 && sel < visible;
    }
  }
  function toggleSelectAll(box) {
    visibleRows().forEach(function(tr){
      var cb = tr.querySelector(".rowsel");
      if (cb) cb.checked = box.checked;
    });
    updateBatchBar();
  }
  function deselectAll() {
    document.querySelectorAll("#jobs tbody tr .rowsel:checked").forEach(function(cb){
      cb.checked = false;
    });
    updateBatchBar();
  }
  function batchStatus(status) {
    var keys = selectedKeys();
    if (!keys.length) return;
    postTrack({ keys: keys, status: status }, function(){
      var ts = new Date().toISOString();
      document.querySelectorAll("#jobs tbody tr .rowsel:checked").forEach(function(cb){
        var tr = cb.closest("tr");
        applyRowState(tr, status, ts);
        cb.checked = false;
      });
      applyFilters(); updateCounts();
    });
  }
  function batchDelete() {
    var keys = selectedKeys();
    if (!keys.length) return;
    if (!IS_LIVE) { showBanner(); return; }
    // One confirmation for the whole batch, before anything touches the DB.
    var msg = "Delete " + keys.length + (keys.length === 1 ? " entry" : " entries") +
              " from the local database?\n\nThis removes their tracking AND dedup " +
              "memory, so they can reappear as new on future scrapes.";
    if (!window.confirm(msg)) return;
    postTrack({ keys: keys }, function(){
      document.querySelectorAll("#jobs tbody tr .rowsel:checked").forEach(function(cb){
        var tr = cb.closest("tr");
        if (tr.parentNode) tr.parentNode.removeChild(tr);
      });
      applyFilters(); updateCounts();
    }, "/api/delete");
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

  // ---- Tracking (single source of truth: state.db via the local server) -----
  function showBanner(msg) {
    var el = document.getElementById("banner");
    el.textContent = msg ||
      "Read-only copy — to track applications, run:  python -m job_scraper serve";
    el.style.display = "";
  }
  function postTrack(payload, onOk, path) {
    if (!IS_LIVE) { showBanner(); return; }
    fetch(path || "/api/track", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Track-Token": TRACK_TOKEN },
      body: JSON.stringify(payload)
    }).then(function(r){
      if (r.ok) { if (onOk) onOk(); }
      else { showBanner("Save failed (" + r.status + ") — refresh and try again."); }
    }).catch(function(){
      showBanner("Save failed — is the dashboard still running?");
    });
  }
  function applyRowState(tr, status, ts) {
    tr.classList.remove("st-applied", "st-rejected", "st-maybe");
    if (status) tr.classList.add("st-" + status);
    tr.setAttribute("data-status", status);
    tr.querySelectorAll(".sbtn").forEach(function(b){
      b.classList.toggle("active", !!status && b.getAttribute("data-act") === status);
    });
    var when = tr.querySelector(".when");
    if (when) when.textContent = (status && ts) ? ts.slice(0, 10) : "";
  }
  function setStatus(btn, status) {
    var tr = btn.closest("tr"), key = tr.getAttribute("data-key");
    var current = tr.getAttribute("data-status") || "";
    var next = (current === status) ? "" : status;   // same button again = undo
    postTrack({ key: key, status: next }, function(){
      applyRowState(tr, next, new Date().toISOString());
      applyFilters(); updateCounts();
    });
  }
  var noteTimers = {};
  function setNote(inp) {
    var tr = inp.closest("tr"), key = tr.getAttribute("data-key");
    clearTimeout(noteTimers[key]);
    noteTimers[key] = setTimeout(function(){
      postTrack({ key: key, note: inp.value });
    }, 600);
  }
  function exportCsv() {
    if (IS_LIVE) { location.href = "/api/export.csv"; } else { showBanner(); }
  }
  function deleteJob(btn) {
    var tr = btn.closest("tr"), key = tr.getAttribute("data-key");
    if (!IS_LIVE) { showBanner(); return; }
    var titleCell = tr.querySelector("td.title");
    var title = titleCell ? titleCell.innerText.trim() : "this job";
    // Always confirm before touching the local database — deletion also erases
    // the dedup memory, so the posting can come back as new on a future scrape.
    var msg = 'Delete "' + title + '" from the local database?\n\n' +
              'This removes its tracking AND its dedup memory, so the same ' +
              'posting can reappear as new on a future scrape.';
    if (!window.confirm(msg)) return;
    postTrack({ key: key }, function(){
      if (tr.parentNode) tr.parentNode.removeChild(tr);
      applyFilters(); updateCounts();
    }, "/api/delete");
  }
  // One delegated listener serves every row's buttons: ✓/✕/? and delete.
  document.addEventListener("click", function(ev){
    var t = ev.target;
    var b = t && t.closest ? t.closest(".sbtn") : null;
    if (b) { setStatus(b, b.getAttribute("data-act")); return; }
    var d = t && t.closest ? t.closest(".dbtn") : null;
    if (d) deleteJob(d);
  });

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

  if (!IS_LIVE) {
    document.body.classList.add("readonly");
    showBanner();
  }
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
    track_token = str(result.get("track_token") or "")
    is_live = bool(track_token)          # served by the dashboard vs static file
    day_filter = str(result.get("day_filter") or "")
    applied_filter = str(result.get("applied_filter") or "")

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    job_source_counts: dict[str, int] = {}
    new_today = 0
    for j in jobs:
        s = j.get("source") or "—"
        job_source_counts[s] = job_source_counts.get(s, 0) + 1
        # Rows without first_seen (e.g. test fixtures) count as new.
        fs = str(j.get("first_seen") or "")[:10]
        if not fs or fs == today:
            new_today += 1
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
        # Tracking baked in from state.db at render time.
        status = j.get("status") or ""
        if status not in _STATUSES:
            status = ""
        updated_at = str(j.get("updated_at") or "")
        note = _esc(j.get("note"))
        row_cls = f' class="st-{status}"' if status else ""
        rows.append(
            f'<tr{row_cls} data-source="{_esc(source)}" data-text="{text}" '
            f'data-key="{key}" data-status="{status}">'
            '<td class="selcol"><input type="checkbox" class="rowsel" '
            'onclick="updateBatchBar()" aria-label="select row"></td>'
            f'{_status_cell(status, updated_at)}'
            f'<td class="title">{title_cell}</td>'
            f'<td>{_esc(j.get("company"))}</td>'
            f'<td class="nowrap">{size}</td>'
            f'<td class="nowrap">{salary}</td>'
            f'<td>{_esc(j.get("location"))}</td>'
            f'{_posted_cell(j.get("date_posted"))}'
            f'<td><span class="src">{_esc(source)}</span></td>'
            f'<td class="track"><input class="note-input" type="text" '
            f'placeholder="notes…" value="{note}" oninput="setNote(this)"></td>'
            "</tr>"
        )
    # The placeholder row is always present; the JS shows it (with a per-tab
    # message) whenever the active tab has nothing to display.
    ph_style = "" if not rows else ' style="display:none"'
    placeholder = (
        f'<tr class="placeholder"{ph_style}>'
        '<td colspan="10" class="empty">No jobs in this run.</td></tr>'
    )
    rows_html = "\n".join(rows + [placeholder])

    run_summary = " · ".join(f"{_esc(k)}: {v}" for k, v in run_sources.items()) or "—"

    # Per-day trend charts. On the live dashboard each bar links to that day's
    # drill-down view (?day=… for discoveries, ?applied=… for applications).
    trend_html = _trend_card(
        "New roles per day", result.get("daily_counts") or [],
        unit="new", param="day", selected=day_filter, is_live=is_live,
    )
    applied_trend_html = _trend_card(
        "Applied per day", result.get("applied_daily_counts") or [],
        unit="applied", param="applied", selected=applied_filter,
        is_live=is_live, css="applied",
    )

    # Stat cards: feed freshness — the tab counters track the live categories.
    if applied_filter:
        stat_cards = [f'<div class="stat"><b>{len(jobs)}</b>Applied {_esc(applied_filter)}</div>']
    elif day_filter:
        stat_cards = [f'<div class="stat"><b>{len(jobs)}</b>Found {_esc(day_filter)}</div>']
    else:
        stat_cards = [f'<div class="stat"><b>{new_today}</b>New today</div>']
    stat_cards.append(f'<div class="stat"><b>{fresh_count}</b>Fresh (≤2d)</div>')
    for s in present_sources:
        stat_cards.append(f'<div class="stat"><b>{job_source_counts[s]}</b>{_esc(s)}</div>')
    stats_html = "\n  ".join(stat_cards)

    # Drill-downs land on the matching tab: a discovery day shows everything
    # that day (All), an applied day shows applications (Applied); the normal
    # view starts on the Inbox.
    active_tab = "applied" if applied_filter else "all" if day_filter else "inbox"

    def tab(tab_id: str, label: str) -> str:
        cls = " active" if tab_id == active_tab else ""
        return (f'<button class="tab{cls}" data-tab="{tab_id}" onclick="setTab(this)">'
                f'{label} <span class="cnt" id="cnt-{tab_id}">0</span></button>')

    tabs_html = "\n  ".join([
        tab("inbox", "Inbox"),
        tab("applied", "Applied &#10003;"),
        tab("maybe", "Later ?"),
        tab("rejected", "Not interested &#10005;"),
        tab("all", "All"),
    ])

    # Source filter buttons: All + each source present.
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
  <h1>Job Scraper &middot; {new_today} new today</h1>
  <div class="meta">Run {_esc(result.get("run_id", ""))} &middot; generated {generated} &middot; fetched — {run_summary}</div>
</header>

<div id="banner" class="banner" style="display:none"></div>

<div class="stats">
  {stats_html}
  {trend_html}
  {applied_trend_html}
</div>

{err_html}

<div class="tabs">
  {tabs_html}
</div>

<div class="controls">
  <input id="q" type="search" placeholder="Filter by title, company, or location…" oninput="applyFilters()">
  {src_buttons_html}
  <button class="srcbtn" onclick="exportCsv()"
    title="Download all tracked jobs (applied / later / not interested) with notes as CSV">Export CSV</button>
</div>

<table id="jobs">
  <thead>
    <tr>
      <th class="selcol"><input type="checkbox" id="selAll" onclick="toggleSelectAll(this)"
          title="Select all visible rows" aria-label="select all"></th>
      <th>Track</th>
      <th class="sortable" data-col="2" data-label="Title" onclick="sortBy(this)">Title</th>
      <th class="sortable" data-col="3" data-label="Company" onclick="sortBy(this)">Company</th>
      <th class="sortable" data-col="4" data-label="Size" onclick="sortBy(this)">Size</th>
      <th class="sortable" data-col="5" data-label="Salary" onclick="sortBy(this)">Salary</th>
      <th class="sortable" data-col="6" data-label="Location" onclick="sortBy(this)">Location</th>
      <th class="sortable" data-col="7" data-label="Posted" onclick="sortBy(this)">Posted</th>
      <th class="sortable" data-col="8" data-label="Source" onclick="sortBy(this)">Source</th>
      <th>Notes</th>
    </tr>
  </thead>
  <tbody>
{rows_html}
  </tbody>
</table>

<div id="batchbar" class="batchbar" style="display:none">
  <span class="bcount"><b id="selcount">0</b>&nbsp;selected</span>
  <button class="bbtn" onclick="batchStatus('applied')">&#10003; Applied</button>
  <button class="bbtn" onclick="batchStatus('rejected')">&#10005; Not interested</button>
  <button class="bbtn" onclick="batchStatus('maybe')">? Later</button>
  <button class="bbtn" onclick="batchStatus('')">Clear status</button>
  <button class="bbtn danger" onclick="batchDelete()">&#128465; Delete</button>
  <button class="bbtn ghost" onclick="deselectAll()">Deselect</button>
</div>

<p class="note">
  <b>Inbox</b> holds new roles you have not acted on yet (already de-duplicated
  against previous runs). Mark each one: <b>✓</b> applied, <b>✕</b> not interested,
  <b>?</b> decide later — it moves to that tab and stays out of the Inbox in every
  future report. Click the same button again to undo. Tracking and notes are saved
  in the scraper's own database (state.db) via the local dashboard
  (<code>python -m job_scraper serve</code>), so they work from any browser and
  survive everything. The Applied tab is your permanent record of where you applied;
  Export CSV downloads it.
</p>

<script>var TRACK_TOKEN = "{_esc(track_token)}"; var INITIAL_TAB = "{active_tab}";</script>
<script>{_SCRIPT}</script>
</body>
</html>
"""


def write_html(result: dict, path: str | Path) -> None:
    Path(path).write_text(render_html(result), encoding="utf-8")
