# Design

A local-first job scraper and application tracker. It watches job boards,
collects new postings that match a search profile, and gives one place to
review them, apply, and remember what happened. You run it; it is not a
service. Setup and usage live in [README.md](README.md).

![Design flow](docs/design-flow.svg)

## The idea in one paragraph

Scraping and reviewing are different activities with different rhythms, so they
are separate modes that share exactly one thing: a SQLite file. The **scrape**
(`--silent-scrape`, also the default) is a headless batch job cron can own. The
**review** (`--dashboard`) is an interactive, loopback-only web page whose
✓ / ✕ / ? clicks write straight back into that same database. Because tracking
lives in the database rather than in any browser, every render already knows
what you've acted on — a posting you mark once never appears in your Inbox
again, anywhere, ever.

## Principles

- **Local first.** No cloud, no accounts, no API keys, no telemetry. The only
  listener binds to 127.0.0.1.
- **One source of truth per concern.** All tunables in `config.yaml`, all
  state in `state.db`.
- **Uniform shape at the boundary.** Every board is reduced to the same `Job`
  record by its fetcher; nothing downstream knows or cares where a posting
  came from.
- **Show a posting once, ever.** Dedup by `sha1(title|company|city)` keeps
  reposts out; database-backed tracking keeps reviewed jobs out.
- **Boring technology.** Stdlib SQLite, stdlib HTTP server, one static HTML
  page. Nothing to operate, nothing to update, nothing to break.

## The two modes

| Invocation | Does |
|---|---|
| `python -m job_scraper` (or `--silent-scrape`) | fetch all sources, dedup, write outputs, exit |
| `python -m job_scraper --dashboard` (or `serve`) | serve the review dashboard on the existing data |
| `--silent-scrape --dashboard` (or `--open`) | both: fetch fresh, then review |

## How a scrape works

1. Load `config.yaml` over built-in defaults → one `Config`.
2. All configured sources fetch **concurrently** (`asyncio.gather`), so a run
   costs as much as the slowest board, not the sum. Each fetcher paginates
   within `lookback_days`, applies the shared title-keyword filter, and
   normalises to `Job`s. A fetcher failure is logged and contributes zero jobs;
   it never sinks the run.
3. The whole batch is inserted in one transaction with `INSERT OR IGNORE` on
   the canonical key — the per-row result *is* the dedup verdict.
4. Outputs are written, named after the config profile so several profiles
   coexist: a dated HTML report plus `latest_<config>.html` (read-only
   archives with statuses baked in), a JSON feed, and a detail log.

LinkedIn dominates the runtime by design: its guest API rate-limits, so every
LinkedIn request — across pages, queries, and locations alike — is spaced at
least `inter_page_sleep_seconds` apart (default 2 s; 1 s drew 429s, and so do
bursts of back-to-back searches). A search still ends early on a date cutoff,
an empty page, or a short page. If a 429 arrives anyway, the fetcher cools
down once (60 s) and retries; a second 429 stops LinkedIn for the run and
keeps whatever was already fetched, because hammering a rate limiter only
extends the block.

## How the dashboard works

`server.py` renders the page fresh from the database on every request: today's
postings (the Inbox candidates) plus every tracked job regardless of age (the
Applied / Later / Not interested history), each row's status baked in. Clicks
and note edits POST to `/api/track`; `/api/export.csv` downloads the tracked
history.

The page shows two per-day trend charts, each a one-query `GROUP BY`:
**New roles per day** (indigo, over `seen_jobs.first_seen`) and **Applied per
day** (green, over `tracking.updated_at` where status is applied). Every bar
is a link: a discovery day reloads as `/?day=YYYY-MM-DD` showing everything
found that day (opened on the All tab), an applied day reloads as
`/?applied=YYYY-MM-DD` showing what you applied to that day (opened on the
Applied tab), and both offer a "show all" link back. Note edits deliberately
do not bump `updated_at` — that timestamp means "when you acted", and it is
what the applied chart counts.

Every row also has a delete button. Deleting always asks for confirmation
first, because it does more than hide the row: `/api/delete` removes the
posting from `seen_jobs` *and* `tracking`, so its dedup memory is gone and the
same posting can legitimately reappear as new on a future scrape. The confirm
dialog says exactly that.

Rows are also multi-selectable: a checkbox per row plus a select-all header
checkbox that grabs every *visible* row (it respects the active tab, source
filter, and search, and rows hidden by a filter drop out of the selection). A
floating action bar then applies one operation to the whole batch — mark
applied / not interested / later, clear status, or delete (one confirmation
for the entire batch). Both API endpoints accept a `keys` list alongside the
single `key`, and the writes happen in one transaction.

The server exists because a browser page cannot write to disk; a loopback HTTP
server is the smallest trustworthy bridge between a click and SQLite. Defences,
since it is the repo's only network-facing code: loopback-only bind, localhost
`Host`-header check (DNS rebinding), and a per-session write token sent in a
custom header — unreadable cross-origin, and unsendable without a CORS
preflight the server never approves. The only write endpoint touches tracking
rows; nothing can trigger a scrape remotely.

## Data model

```sql
seen_jobs   -- one row per posting ever seen; the dedup memory
tracking    -- canonical_key → status (applied/rejected/maybe), note, updated_at
run_log     -- one row per run: counts, sources, errors
error_log   -- individual fetch errors, per run
```

`canonical_key = sha1(lower(title)|lower(company)|lower(city))` is a posting's
identity across boards and across runs. `seen_jobs` rows expire after
`dedup_retention_days` (default 30) so genuinely reposted roles can resurface —
**except tracked rows, which never expire**: they are your application history.

The full decision logic for one posting, from discovery to your verdict:

![Logic flow](docs/logic-flow.svg)

## Components

| File | Responsibility |
|---|---|
| `__main__.py` | CLI: flags → modes, logging, output naming |
| `src/config.py` | YAML over built-in defaults → one `Config` object |
| `src/types.py` | the `Job` record and its canonical key |
| `src/fetchers/` | one module per board + the `FETCHERS` registry |
| `src/pipeline.py` | one run: concurrent fetch → dedup → accounting |
| `src/state.py` | everything SQLite: dedup, tracking, run log, queries |
| `src/report.py` | renders the dashboard/report HTML (live and archive) |
| `src/server.py` | the loopback dashboard server |
| `src/helpers.py` | shared HTTP client, dates, title filter, salary |

Each file is one responsibility, which is why there are nine of them: merging
any two would couple unrelated concerns (e.g. fetchers importing DB code) and
make the next change harder, not easier.

## Trust model

Scraped text is untrusted input everywhere: length-capped at ingestion,
HTML-escaped at render, apply URLs must be plain `http(s)`, CSV export
neutralises spreadsheet formulas. No source needs credentials; if one ever
does, keys belong in environment variables read by `config.py`, must travel
only in request params, and must be redacted from logged errors.

## Adding a board

1. Write `fetchers/<name>.py` with `async def fetch_<name>(cfg) -> list[Job]`.
2. Add one line to `FETCHERS` in `fetchers/__init__.py`.
3. Optionally give it a config section in `config.py`.

CLI choices, config validation, pipeline, dedup, report, and dashboard all pick
the new board up from the registry.

## Testing

No test touches the network. Fetcher parsers run against synthetic fixtures
(the code most likely to break when a board redesigns), state and tracking
semantics run on a temp database, the renderer is checked for escaping and
baked statuses, the dashboard is exercised over real HTTP on an ephemeral port
including its token and Host protections, and CLI mode mapping is pinned.
`python -m pytest` runs everything.

## Future features

Ideas explored but not yet built. Notes are detailed enough to resume cold.

### ATS direct fetching (Greenhouse / Lever / Ashby) — validated, not integrated

**Why.** Most companies post to their applicant tracking system, which exposes
a public, no-auth JSON board per company. Fetching these directly gives
postings the moment they go live (no aggregator indexing lag), exact publish
dates, full descriptions, and often structured salary — strictly better data
than the aggregator sources for companies we care about.

**Status.** A throwaway experiment (since removed) probed all three APIs
against the company slugs already present in `state.db`. Verdict: data quality
clears the bar, Ashby especially. Worth integrating.

Public endpoints, no key, one request per company:

| ATS | Endpoint | Salary | Date field |
|-----|----------|--------|------------|
| Greenhouse | `boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true` | only inside `content` (US pay-transparency posts) | `first_published` |
| Lever | `api.lever.co/v0/postings/{slug}?mode=json` | structured `salaryRange` (~8% of posts) | `createdAt` (ms epoch) |
| Ashby | `api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true` | structured `compensationTierSummary` (~14%) | `publishedAt` |

Experiment numbers (57 slugs mined from one `state.db`, 14-day window): ~3,986
live postings fetched in ~1 min of polite paced requests; **every posting had a
real publish date** (vs. estimates from hiring.cafe / relative ages from
LinkedIn); 38 fresh title-matches. Only ~13% of title-matched posts were within
14 days — ATS boards keep stale jobs live for months, so the reliable date
field is what makes the source usable, not just nice.

**Key design decision — self-growing reach, not a curated list.** There is no
public directory of "all Greenhouse/Lever/Ashby companies"; these APIs are
per-company. But the existing aggregator sources already surface ATS apply
URLs. So:

1. The pipeline harvests Greenhouse/Lever/Ashby company slugs out of every
   scrape's `apply_url`s into a new `ats_companies` table (regexes below).
2. One `ats` fetcher then watches *every* company ever discovered, not a fixed
   set. Once any aggregator surfaces one matching role from a company, that
   company's whole board is monitored directly thereafter.

This answers the "wider reach" requirement: the watched set expands on its own
each run, no manual maintenance. Dedup (`canonical_key`) collapses the overlap
with hiring.cafe automatically.

Slug-extraction patterns:

```
greenhouse  (?:boards|job-boards)\.greenhouse\.io/([A-Za-z0-9_-]+)
lever       jobs\.lever\.co/([A-Za-z0-9_-]+)
ashby       jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)
```

**Open issues to handle at integration (found during the experiment):**

- **Location filter.** The experiment matched on title only, so foreign roles
  (Lviv, Sofia, Seoul, Barcelona) leaked in. The real fetcher must apply a
  location-keyword filter like the other sources; ~⅓ of raw title-matches drop.
- **Greenhouse salary.** Not in the list payload; parse it from the returned
  `content` HTML (US pay-transparency posts include a range). Lever and Ashby
  give it structured.
- **Slug drift.** Boards rename or close (one Ashby slug 404'd mid-run). Log and
  skip per company; never fail the run. Consider aging out slugs that 404 for N
  consecutive runs.
- **Pacing.** One request per company with light spacing was ample; no rate
  limiting seen. Still, cap companies-per-run or spread across runs as the
  discovered set grows.

**Integration shape.** A single `fetchers/ats.py` exposing
`async def fetch_ats(cfg)`, registered with one `FETCHERS` line; an
`ats_companies` table + harvest step in the pipeline; an `ats:` config section
(per-vendor slug allow/deny lists, max companies per run); and parser tests
against captured JSON fixtures for each vendor. Nothing else changes — the
registry carries it into the CLI, dedup, report, and dashboard.

### Other sources considered

- **Tier 1 (drop-in, public JSON, no key):** Remotive, RemoteOK, The Muse,
  We Work Remotely (RSS). Each is roughly a one-file fetcher.
- **Workday tenants** (`*.myworkdayjobs.com`) appear often in apply URLs
  (Capital One, PepsiCo, Microsoft, …) and have a queryable JSON endpoint, but
  the per-tenant host + payload shape is messier than the big-3 ATS pattern.
- **Poor fits — do not pursue:** Indeed (API retired, anti-bot), Glassdoor
  (no API, hostile), ZipRecruiter (partner-only), Wellfound (auth + DataDome).
  All fail the "robust without a browser" bar.
