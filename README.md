# Job Scraper

A standalone Python job scraper that fetches postings from several job boards,
deduplicates them against a local SQLite store, and writes a JSON feed plus a
self-contained HTML report. Everything you tune lives in one file, `config.yaml`.

It runs the same way on Windows and Linux/macOS. It is pure Python, with no
browser, no database server, and no account required for the default sources.

## Purpose and scope

The goal is a small, dependable daily job feed you own end to end. A run is a
single process that starts, fetches each source, removes postings it has already
seen, writes two output files, and exits.

In scope:

- Fetching and normalising postings from LinkedIn and hiring.cafe.
- Cross-run deduplication so a posting is reported once, not every day.
- A browsable HTML report and a machine-readable JSON feed per run.

Out of scope (by design):

- No public server and no scheduler inside the repo. Scheduling is left to the
  OS (cron or Task Scheduler), with two wrapper scripts provided. The only
  network code is the tracking dashboard, which binds to 127.0.0.1 only.
- No applicant automation. The report includes a lightweight application
  tracker (✓ applied / ✕ not interested / ? later, plus notes) stored in the
  local SQLite database, nothing more.

## Features

- Multiple sources behind one uniform `Job` shape, so the pipeline, dedup store,
  and report never care which board a posting came from.
- Cross-run dedup keyed by `sha1(title|company|city)`, with a configurable
  retention window before a posting can resurface as new.
- A title-keyword filter applied to every source, so broad search terms keep
  recall high while only relevant titles survive.
- An inbox-style tracking dashboard: tabs for Inbox / Applied / Later /
  Not interested, search and source filters, sortable columns, salary, and a
  colour-coded posting age. Marking a row ✓ / ✕ / ? files it into its tab and
  keeps it out of the Inbox in every future report. Tracking and notes are
  stored in the local SQLite database (not the browser), written via a
  loopback-only dashboard server — so they work from any browser and survive
  everything. A dated, dependency-free HTML copy is archived every run.
- Multiple config profiles side by side. Output files are named after the config,
  so `config.yaml` and `robotics_config.yaml` never collide.
- Per-run detail logged to a file, with the terminal kept to high-level progress.

### Sources

| Source | Auth | Notes |
|--------|------|-------|
| **LinkedIn** | none | Public guest jobs API (HTML fragments, parsed with BeautifulSoup) |
| **hiring.cafe** | none | Parses the public server-rendered search page (strong US coverage) |

Both run by default (set in `config.yaml`).

## Requirements

- Python 3.10 or newer (declared in `pyproject.toml`).
- These packages, pinned to compatible-release ranges in
  [requirements.txt](requirements.txt) and [pyproject.toml](pyproject.toml):
  `httpx`, `beautifulsoup4`, `lxml`, `PyYAML`, `markdownify`.

No credentials, no browser, and no database server are required.

## Installation

Run everything **from the repo root** (the directory containing this README) so
that `job_scraper` is importable as a package.

**Linux / macOS**

```bash
# 1. Edit config.yaml to taste (queries, locations, lookback, ...)

# 2a. Run with uv (recommended, creates an isolated env automatically)
uv run python -m job_scraper

# 2b. ...or with pip + a virtualenv
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m job_scraper
```

**Windows (PowerShell)**

```powershell
# 1. Edit config.yaml to taste

# 2a. Run with uv (recommended)
uv run python -m job_scraper

# 2b. ...or with pip + a virtualenv
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m job_scraper
```

## Usage

```bash
python -m job_scraper --silent-scrape         # fetch + write all outputs, then exit
python -m job_scraper --dashboard             # review/track the existing data, no scraping
python -m job_scraper --silent-scrape --dashboard   # fetch fresh, then review
python -m job_scraper                         # bare = --silent-scrape (cron-friendly)
python -m job_scraper --sources linkedin     # override: one source
python -m job_scraper --config robotics_config.yaml   # a different profile / config
python -m job_scraper -v                      # verbose: full detail on the terminal too
python -m job_scraper -q                      # quiet: warnings and errors only
```

Two modes, cleanly separated: `--silent-scrape` is the headless data collector
(what cron runs), `--dashboard` is the interactive reviewer — it opens
`http://127.0.0.1:8765/` and runs until Ctrl+C. Mark each Inbox row ✓ / ✕ / ?;
clicks save instantly to `state.db`, and anything you mark never returns to the
Inbox. They share only the database, so they compose: scrape on a schedule,
review whenever. (`--open` is an alias for both together; `serve` for
`--dashboard` alone.) The full architecture and data flow are documented in
[DESIGN.md](DESIGN.md).

`--sources` overrides the `sources:` list in `config.yaml`. Everything else always
comes from the config file. Output files are named after the config used, so you
can keep several profiles side by side (the repo ships `config.yaml` for AI/ML
roles and `robotics_config.yaml` for robotics, embedded, and computer-vision
roles). By default the terminal shows only high-level progress. The full
per-search detail of every run is always written to
`output/logs/run_<config>_<run_id>.log`.

## Configuration

**`config.yaml` is the single source of truth** for every tunable parameter. It is
heavily commented, so open it and edit. Key settings:

| Key | Purpose |
|-----|---------|
| `sources` | Which boards to fetch by default |
| `search_queries` | Search terms, used by every source |
| `title_keywords` | Title filter applied to **all** sources |
| `lookback_days` | Only consider jobs posted within the last N days |
| `dedup_retention_days` | How long a seen job is remembered before it can resurface (default 30) |
| `db_path` | Override the SQLite dedup store path |
| `max_description_chars` | Cap on stored description length (default 20000) |
| `http.timeout_seconds` / `http.user_agent` | Shared HTTP client settings |
| `linkedin.*` | Locations (with work-type), page_size, max_pages, sleep |
| `hiringcafe.*` | Seniority, company-size bands, location filter, geocoder locations |

Anything you omit from `config.yaml` falls back to a built-in default, so the
scraper runs even with a minimal (or missing) file. No environment variables
or API keys are needed.

## Output

Everything the scraper generates goes into a git-ignored **`output/`** directory at
the repo root, created on first run. Output files are named after the **config**
used (`<config>` is the config filename without its extension, so `config.yaml`
gives `config` and `robotics_config.yaml` gives `robotics_config`) and the
**run id** (`<run_id>` is a readable UTC date-time, `YYYY-MM-DD_HH-MM-SS`, for
example `2026-06-10_05-15-42`). This keeps runs from different configs from
colliding, and lets a run's report and log line up.

- **The tracking dashboard** (`python -m job_scraper serve`, or `--open` right
  after a run): the live report, served at `http://127.0.0.1:8765/` (loopback
  only). The **Inbox** tab holds new roles you have not acted on yet; marking a
  row **✓** (applied), **✕** (not interested) or **?** (decide later) files it
  into the matching tab and writes straight into `state.db` — the same database
  the dedup store uses, NOT browser storage. Tracking therefore works from any
  browser, survives re-runs, reboots, and cleared browser data, and tracked
  jobs are exempt from dedup pruning, so the Applied tab is a permanent record
  of where you applied. A **Notes** box per row saves the same way, and
  **Export CSV** downloads the whole tracked history. Two clickable charts sit
  in the header: **New roles per day** (pick a day to see everything discovered
  that day) and **Applied per day** (pick a day to see where you applied that
  day). Each row has a **delete** button that (after a confirmation, since it also
  erases the dedup memory) removes the entry from the local database. Rows can
  be **multi-selected** (checkbox per row, select-all in the header for the
  visible rows) and a floating bar applies batch operations: mark applied /
  not interested / later, clear, or delete with a single confirmation for the
  whole batch. Rows are newest-first with **Salary** and a colour-coded
  **Posted** age; there is a search box, source filters, and sortable columns.
- **`output/reports/report_<config>_<run_id>.html`** and
  **`output/reports/latest_<config>.html`**: static, dependency-free archive
  copies of the report — one dated file per run plus a stable "latest" copy.
  Statuses are baked in at generation time so they display correctly anywhere,
  but opened as plain files they are read-only (a banner says so); tracking
  clicks need the dashboard.
- **`output/logs/run_<config>_<run_id>.log`**: a dated log with the full
  per-search, per-page detail of that run. The terminal shows only high-level
  progress, so the detailed firehose goes here.
- **`output/last_run_<config>.json`**: the latest run's summary for that config
  (`run_id`, counts, errors, per-source totals) plus the **new** jobs from that
  run. Each job has `title`, `company`, `company_size`, `salary`, `location`,
  `source`, `apply_url`, `date_posted`, `canonical_key`. (`salary` is null where
  the board gives no pay. Descriptions live in `state.db`, not the feed.)
- **`output/state.db`**: the SQLite dedup store, shared across configs.

A job's canonical key is `sha1(title|company|city)`. Seen keys are remembered for
`dedup_retention_days` (default 30) before a posting can resurface as new. The
whole `output/` directory is git-ignored, since it is local runtime state, not
source.

## Testing

The unit tests use the standard library's `unittest` (no extra dependencies) and
make no network calls. They exercise the pure logic: the canonical dedup key,
date parsing and the lookback window, the title filter, salary formatting, config
loading, and the report renderer's URL/HTML escaping. Run them from the repo root:

```bash
python -m unittest discover -s tests
```

## Project structure

```
job-scraper/                 repo root
├── config.yaml              ← ALL settings live here (edit this)
├── robotics_config.yaml     a second profile (robotics / embedded / CV)
├── DESIGN.md                architecture, data flow, and the why (with diagram)
├── pyproject.toml           dependencies (uv / pip)
├── requirements.txt         same deps, pip-installable
├── run_daily.sh             Linux/macOS cron wrapper
├── run_daily.ps1            Windows Task Scheduler wrapper
├── docs/                    design-flow diagram
├── job_scraper/             the runnable package  → python -m job_scraper
│   ├── __main__.py          CLI entry point (modes: --silent-scrape / --dashboard)
│   └── src/
│       ├── config.py        loads config.yaml → Config (defaults + validation)
│       ├── pipeline.py      orchestrates fetch → dedup → summary
│       ├── state.py         SQLite: dedup store, tracking, run/error logs
│       ├── report.py        dashboard/report HTML renderer
│       ├── server.py        loopback-only tracking dashboard server
│       ├── helpers.py       HTTP client, HTML→Markdown, date utils, title filter
│       ├── types.py         Job dataclass + canonical key
│       └── fetchers/        one module per source + the FETCHERS registry
├── tests/                   unit tests (no network)
└── output/                  ALL generated files (git-ignored, created on first run)
    ├── last_run_<config>.json   latest feed, one per config
    ├── state.db                 SQLite store (dedup + tracking + run logs)
    ├── reports/                 report_<config>_<run_id>.html + latest_<config>.html
    └── logs/                    detail logs: run_<config>_<run_id>.log
```

Nothing the scraper generates is written inside the `job_scraper/` package. Every
runtime artifact lands under `output/`, which keeps the source tree clean.

### Module responsibilities

| Module | Responsibility |
|--------|----------------|
| [`__main__.py`](job_scraper/__main__.py) | CLI: parse args, configure logging, call the pipeline, write the JSON feed + dated HTML report |
| [`pipeline.py`](job_scraper/src/pipeline.py) | Orchestration: run each fetcher, dedup, record run/error logs, return a summary |
| [`config.py`](job_scraper/src/config.py) | Load `config.yaml` over built-in defaults into one `Config` object |
| [`fetchers/`](job_scraper/src/fetchers/) | One module per source, each exposing `async fetch_<source>(cfg) -> list[Job]` |
| [`state.py`](job_scraper/src/state.py) | SQLite: dedup store (`seen_jobs`), application `tracking`, `run_log` + `error_log` |
| [`report.py`](job_scraper/src/report.py) | Render the dashboard/report HTML (live and archive use the same renderer) |
| [`server.py`](job_scraper/src/server.py) | Loopback-only dashboard server: renders live, writes ✓/✕/? clicks into `state.db` |
| [`helpers.py`](job_scraper/src/helpers.py) | Shared HTTP client, HTML→Markdown, date parsing, salary formatting, the title filter |
| [`types.py`](job_scraper/src/types.py) | The `Job` dataclass and the canonical-key hash |

## How it works

Three ideas shape the design:

1. **One source of truth for configuration.** Every tunable lives in `config.yaml`
   and is loaded once into a single `Config` dataclass
   ([config.py](job_scraper/src/config.py)). Fetchers never read environment
   variables or carry their own constants. They receive the `Config` and read from
   it. (If a future source ever needs credentials, read them from the environment
   in `config.py`, never from the committed YAML.)
2. **A uniform `Job` shape.** Every source normalises its raw response into the
   same `Job` dataclass ([types.py](job_scraper/src/types.py)), so the pipeline,
   dedup store, and report renderer never care which board a posting came from.
3. **Untrusted input is treated as untrusted.** Scraped job text is
   attacker-influenced, so descriptions are length-capped, all job-derived text is
   HTML-escaped, apply URLs are scheme-validated before reaching the report, and
   API keys and response bodies are never written to logs.

A single run flows through these steps:

1. **Load config.** [`load_config()`](job_scraper/src/config.py) reads
   `config.yaml` (or `--config PATH`) and merges it over the built-in defaults. A
   missing or partial file still works because every field has a default.
2. **Prepare state.** [`pipeline.py`](job_scraper/src/pipeline.py) opens the
   SQLite store, creates tables if needed, and prunes `seen_jobs` rows older than
   `dedup_retention_days`.
3. **Fetch each source concurrently.** For every selected source the pipeline
   calls its `fetch_*` function. Each fetcher builds requests from the `Config`,
   paginates within the `lookback_days` window, applies the shared title filter,
   and normalises each record into a `Job`. Fetchers **never raise** out to the
   pipeline. An error is caught, logged, and that source contributes zero jobs, so
   one flaky board never sinks the whole run.
4. **Deduplicate across runs.** The whole batch is passed to
   [`mark_seen_batch()`](job_scraper/src/state.py) — one transaction of
   `INSERT OR IGNORE` on the `canonical_key`. A new key is inserted and counted as
   new. A key already present (from any earlier run within the retention window) is
   skipped as a duplicate.
5. **Write output.** The pipeline returns a summary.
   [`__main__.py`](job_scraper/__main__.py) writes it, with this run's new jobs, to
   `output/last_run_<config>.json`, and [`report.py`](job_scraper/src/report.py)
   renders the same data into a dated HTML report. Full per-page detail goes to the
   log file, while the terminal shows only high-level progress.

## Scheduling

Both wrapper scripts run the scraper and archive the HTML/JSON report into a
dated folder, with a top-level `latest.html` pointing at the most recent run.
Edit the variables at the top of whichever script you use (`PYTHON` / `$Python`
and the output directory) for your machine.

**Linux / macOS (cron)**

```bash
chmod +x run_daily.sh          # once
./run_daily.sh                 # test it manually first

crontab -e                     # then schedule, e.g. daily at 08:00:
# 0 8 * * *  /full/path/to/job-scraper/run_daily.sh
```

Reports default to `~/job-scraper-reports/` (override with the `OUT_DIR` env var).

**Windows (Task Scheduler)**

```powershell
powershell -ExecutionPolicy Bypass -File "run_daily.ps1"   # test it manually first
```

Then create a Basic Task (daily, your preferred time) whose action runs:

```
powershell.exe -ExecutionPolicy Bypass -File "C:\path\to\job-scraper\run_daily.ps1"
```

Reports default to `%USERPROFILE%\job-scraper-reports\`.

## Security notes

Scraped job text is **untrusted input**. The scraper:

- caps stored and forwarded description length (`max_description_chars`) to bound
  DB growth and downstream context size,
- HTML-escapes all job-derived text and scheme-validates apply URLs in the HTML
  report,
- keeps API keys in query `params` (never logs resolved request URLs, and
  redacts credentials from logged errors),
- never logs HTTP response bodies.

The tracking dashboard is the only network-facing code. It binds to 127.0.0.1
only, rejects requests without a localhost `Host` header (DNS-rebinding
protection), and requires a per-session token on every write — sent in a custom
header, so a hostile web page can neither read it cross-origin nor send it
without a CORS preflight the server never approves. Its only write endpoint
updates tracking status/notes; nothing can trigger scraping remotely.

Dependencies are pinned to compatible-release ranges (`~=`) so a compromised
future major or minor release is not pulled in automatically. See the note in
[requirements.txt](requirements.txt) for generating a fully hash-pinned lockfile.

## Contributing

1. Make changes from the repo root and keep the source tree clean. Nothing the
   scraper generates should be committed (the whole `output/` directory is
   git-ignored).
2. Run the tests before sending a change: `python -m unittest discover -s tests`.
   Add tests for new pure logic where practical.

To **add a new source**:

1. Add a `fetchers/<name>.py` exposing
   `async def fetch_<name>(cfg: Config) -> list[Job]`. Read every tunable from
   `cfg`, build jobs with `make_canonical_key(title, company, city)`, and let
   errors raise — the pipeline catches and logs them per source.
2. Register it with one line in the `FETCHERS` dict in
   [fetchers/\_\_init\_\_.py](job_scraper/src/fetchers/__init__.py). The CLI
   `--sources` choices, the config `sources` list, and the pipeline all pick the
   new name up from there.
3. Add an optional `<name>:` section and dataclass in
   [config.py](job_scraper/src/config.py) if it needs its own settings.

Nothing else changes. The dedup store, report, and CLI work on the uniform `Job`
shape automatically.
