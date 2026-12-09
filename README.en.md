# IstatPressReleases

[Italiano](README.md) | [English](README.en.md)

Monitor Istat press releases: collect items from RSS feeds, extract article
text, check for copied content with Copyscape over a configurable schedule,
store results in SQLite, and expose them through a REST API.

## Contents

- [Workflow](#workflow)
- [Requirements and installation](#requirements-and-installation)
- [1. Update RSS feeds — `rss_latest_hash.py`](#1-update-rss-feeds--rss_latest_hashpy)
- [2. Extract article text — `get_print_reviews.py`](#2-extract-article-text--get_print_reviewspy)
- [3. Copyscape checks](#3-copyscape-checks)
  - [3a. Immediate checks — `copyscape_check.py`](#3a-immediate-checks--copyscape_checkpy)
  - [3b. Scheduled checks — `copyscape_scheduler.py`](#3b-scheduled-checks--copyscape_schedulerpy)
  - [Press release filter — `filter.txt`](#press-release-filter--filtertxt)
  - [Shared code — `copyscape_common.py`](#shared-code--copyscape_commonpy)
  - [3c. Publication dates — `check_date.py`](#3c-publication-dates--check_datepy)
- [4. Merge results — `merge_copyscape_results.py`](#4-merge-results--merge_copyscape_resultspy)
- [5. Load into SQLite — `upload_sqlite.py`](#5-load-into-sqlite--upload_sqlitepy)
- [Full pipeline — `run_pipeline.py`](#full-pipeline--run_pipelinepy)
- [Windows Task Scheduler](#automatic-scheduling-with-windows-task-scheduler)
- [GitHub Actions](#automatic-runs-with-github-actions)
- [REST API — `api/main.py`](#rest-api--apimainpy)
- [Project files](#project-files)

## Workflow

```text
rss_feeds.txt
     │
     ▼
1. rss_latest_hash.py          → rss_latest_hash_output.csv
     │                            (date, title, code, id_hash, link)
     ▼
2. get_print_reviews.py        → get_print_reviews.csv
     │                            (+ "testo" [text] column)
     ▼
3. copyscape_scheduler.py      → copyscape_results_<timestamp>.csv
     │                            + copyscape_log.csv
     │ (due checks only;             (only releases that are due, optionally
     │  optionally filtered)          filtered using filter.txt)
     ▼
3c. check_date.py              → copyscape_results_<timestamp>_date.csv
     │                            (adds published_date and before_cutoff)
     ▼
4. merge_copyscape_results.py  → output_cumulativo.csv
     │                            (only before_cutoff = no;
     │                             deduplicated by id_hash + day + URL)
     ▼
5. upload_sqlite.py            → db/copyscape_results.db
                                      │
                                      ▼
                                api/main.py (FastAPI service)
                                → REST API /results, /health
```

Run pipeline steps 1–5 in order, typically once a day. Use
[`run_pipeline.py`](#full-pipeline--run_pipelinepy) to run them with one
command. The API is a separate long-running service and should not be
scheduled with each pipeline run.

## Requirements and installation

- Python 3.10 or later
- Copyscape Premium account (username and API key)

Install all dependencies for the pipeline and REST API:

```powershell
pip install -r requirements.txt
```

### Copyscape credentials

`copyscape_check.py` and `copyscape_scheduler.py` use `copyscape_common.py`
to obtain credentials. The following options are checked in order of
precedence:

1. **Command-line options**:
   ```powershell
   python .\copyscape_check.py --username "username" --api-key "key"
   ```
2. **Environment variables** (recommended for automation):
   ```powershell
   $env:COPYSCAPE_USERNAME = "your_username"
   $env:COPYSCAPE_API_KEY = "your_api_key"
   ```
3. **Constants in the script**: `DEFAULT_COPYSCAPE_USERNAME` and
   `DEFAULT_COPYSCAPE_API_KEY` in `copyscape_common.py`. They are empty by
   default; this option is not recommended, and real credentials must never
   be committed.

GitHub Actions reads the credentials from the repository secrets
`COPYSCAPE_USERNAME` and `COPYSCAPE_API_KEY`.

## 1. Update RSS feeds — `rss_latest_hash.py`

Reads feed URLs from `rss_feeds.txt` (one URL per line), processes all items
in each feed, and updates `rss_latest_hash_output.csv`:

- Each release is identified by its `link`. Existing links are not inserted
  again or overwritten.
- New releases are appended.
- The output is sorted by `data`, newest first. Rows without a known date
  remain at the end.

The CSV columns are `data, titolo, codice, id_hash, link`. `id_hash` is the
MD5 hash of the release URL. `codice` is derived from the source feed, release
type, and month/year in the title. For example, annual releases in
`natalita-e-fecondita` use the year in the title (`NATFEC2024`), as do
`poverta-relativa-e-assoluta` releases (`POVPOV2024`). If the title does not
specify a period, the RSS publication date is used. Items in
`produzione-editoriale` use the `EDI` prefix, RSS publication month and year,
and a two-digit sequence number to distinguish items published in the same
month (for example, `EDIOTT202601`, `EDIOTT202602`). Existing sequence
numbers remain unchanged; new items receive the next number. Unclassified
titles use `NCL`. For a year range such as `Anni 2022-2025`, the ending year
is used (for example, `PRENCL2025`); otherwise the RSS publication month and
year are used.

```powershell
python .\rss_latest_hash.py
```

Legacy output files with three or four columns and no `data` column are read
for backward compatibility on the first run.

## 2. Extract article text — `get_print_reviews.py`

Reads `rss_latest_hash_output.csv`, downloads each linked HTML page, and
extracts the text from `<div class="guid-article">`. The result is written to
`get_print_reviews.csv`, containing all input columns plus `testo` (text).

This step is incremental: non-empty text already present in
`get_print_reviews.csv` is reused. Only new pages, or pages whose previous
download returned no text, are downloaded again. Releases without text are
skipped by the scheduler and retried on the next run. A summary of reused,
downloaded, and textless releases is printed at the end.

```powershell
python .\get_print_reviews.py
```

## 3. Copyscape checks

There are two ways to query Copyscape for extracted text:
`copyscape_check.py` runs checks immediately, while `copyscape_scheduler.py`
spreads them over time. Both read `get_print_reviews.csv` and produce
compatible result files for the following pipeline steps.

### 3a. Immediate checks — `copyscape_check.py`

Makes one Copyscape query for every input row (default:
`get_print_reviews.csv`), submitting the `testo` field as a text search via
POST, not as a URL search.

```powershell
python .\copyscape_check.py
```

Useful options:

- `--input path.csv` — alternate input file.
- `--full-comparisons 1..10` — request full comparisons.
- `--ignore-sites "domain1.com,domain2.com"` — exclude domains from results.
- `--spend-limit 0.50` — set the maximum request cost.
- `--example-test` — use Copyscape's official, non-billable test.
- `--output results.csv` / `--log-output log.csv` — alternate output paths.
  Defaults are `copyscape_results_<timestamp>.csv` and `copyscape_log.csv`.

### 3b. Scheduled checks — `copyscape_scheduler.py`

Checking every press release at once cannot detect copied content that
appears only some time after publication. The scheduler assigns each release
in `get_print_reviews.csv` a series of checks spread over time (by default,
one per day from 1 to 30 days after release), rather than querying all texts
in one run.

Offsets are calculated from the release's `data` field, not from the date
when the scheduler first sees it. For example, if a release is dated today
and its offsets are `[7, 30]`, its checks are due in 7 and 30 days. If it is
dated two days ago and has an offset of `15`, the check is due in 13 days.
If `data` is missing or cannot be parsed, the date it is first registered is
used as the base date.

#### Schedule configuration — `copyscape_schedule_config.json`

The schedule can be customized in this file. It is created automatically
with default values on the first run:

```jsonc
{
  "default_offsets_days": [1, 2, 3, ..., 30],
  "overrides": {
    // Key: an exact full "codice" value or the "id_hash" of one release
    "PROINDGIU2026": [1, 3, 10, 30]
  }
}
```

Override priority is: `id_hash` > exact `codice` > `default_offsets_days`.

#### Scheduler state — `copyscape_schedule_state.json`

For each release (`id_hash`), this file records when it was first registered
(`first_seen`), the release date used to calculate due dates
(`release_date`), the text to check (a snapshot saved on registration, so it
remains available if the release disappears from the latest RSS feed), and
the status of each scheduled check (`pending`, `done`, `skipped`, or
`failed`).

#### Running the scheduler

Run periodically, for example once a day with Windows Task Scheduler or
cron. Each run registers new releases and performs only the checks due that
day. Overdue pending checks are marked `skipped` and are not caught up.
Failed requests are marked `failed` and are not retried.

```powershell
python .\copyscape_scheduler.py
```

Useful options:

- `--dry-run` — show which releases would be registered and which checks are
  due, without calling Copyscape or changing state.
- `--ignore-schedule` — immediately run all pending checks that have not
  expired, regardless of their scheduled date (useful for testing).
- `--example-test` — use Copyscape's official, non-billable test.
- `--config`, `--state`, `--input` — use alternate file paths.
- `--filter filter.txt` — monitor and check only releases listed in the
  filter file (see below).

### Press release filter — `filter.txt`

Use this file to restrict which releases from `get_print_reviews.csv` are
checked by Copyscape. It contains one `link,codice_man` entry per line.
Headers and blank lines are ignored; commas, semicolons, and tabs are
accepted as separators:

```text
link,codice_man
https://www.istat.it/comunicato-stampa/prezzi-al-consumo-agosto-2026/,PRECONAGO2026
https://www.istat.it/comunicato-stampa/produzione-industriale-luglio-2026/,PROINDLUG2026
```

For a matching link, `codice_man` replaces the `codice` from
`get_print_reviews.csv`. The replacement is used for schedule overrides,
saved in scheduler state (including for releases already registered), and
written to Copyscape results. If `codice_man` is omitted, the original code
is retained.

When `--filter filter.txt` is passed to `copyscape_scheduler.py` (or
`run_pipeline.py`, which forwards it), only listed links are registered and
checked. All other releases are ignored, including those already in the
scheduler state. Without this option, all releases are monitored by default.

```powershell
python .\copyscape_scheduler.py --filter filter.txt
```

### Shared code — `copyscape_common.py`

`copyscape_check.py` and `copyscape_scheduler.py` use
`copyscape_common.py` for shared Copyscape request logic, input CSV handling,
and result/log CSV output. Default credentials and the list of domains to
ignore are also defined there.

The module defines `RESULT_COLUMNS`, the result CSV schema imported by
`merge_copyscape_results.py` and `upload_sqlite.py` to keep columns
consistent throughout the pipeline. Both checking scripts produce
`copyscape_results_<timestamp>.csv` and `copyscape_log.csv`, compatible with
the subsequent merge and database-loading steps.

`copyscape_log.csv` is a cumulative log of Copyscape API calls, with one row
per call: ISO date/time, query URL, total results, cost in USD, and query
words. The scheduler writes each row immediately after its call, so completed
requests and their cost remain recorded if execution is interrupted. Failed
calls are logged with `ERROR` as the result count and an empty cost. If the
scheduler is interrupted (for example, with Ctrl+C), results collected so far
and scheduler state are saved, preventing completed checks from being
repeated and billed again on the next run. Forced process termination is not
covered.

### 3c. Publication dates — `check_date.py`

Copyscape does not return the publication date of matched pages. This script
downloads each distinct result URL once and attempts to find its publication
date using, in order, HTML metadata (`article:published_time`, JSON-LD
`datePublished`, and `<time>` elements) and text next to labels such as
"published on". The `Last-Modified` header is not used because it indicates
modification time, not publication time. No AI models are used.

The pipeline runs this script immediately after the scheduler on the results
CSV produced during that run (`copyscape_results_<timestamp>.csv`, named by
`run_pipeline.py`) and passes `get_print_reviews.csv` as the release-date
source. If the scheduler did not run any checks, no results file is created
and this step is skipped.

```powershell
python .\check_date.py .\copyscape_results_20261010_084828.csv --release-dates .\get_print_reviews.csv
python .\check_date.py .\copyscape_results_20261010_084828.csv --before 2026-10-09
```

The output file (`<input>_date.csv`) adds `published_date`, `date_source`,
`date_status` (`ok`, `not_found`, `fetch_error`), and `before_cutoff`.
The cutoff is the release date for each row (`--release-dates`, using the
`id_hash` and `data` columns), or a fixed date (`--before`, which takes
precedence). `before_cutoff` is `yes` when the matched page predates the
release, and `no` otherwise, including when the page date could not be found.
Use `--exclude-before` to omit rows marked `yes`.

## 4. Merge results — `merge_copyscape_results.py`

Combines all `copyscape_results_*_date.csv` files in the current directory
into `output_cumulativo.csv`, retaining only rows where `before_cutoff` is
`no`. Result files without the `_date` suffix (for example, files created
before `check_date.py` was introduced) are not merged; run `check_date.py` on
them first if they should be included.

Files are processed in chronological filename order. To prevent duplicates
across repeated Copyscape checks, rows with the same `id_hash`, date (day,
month, and year in `data`), and `URL` are discarded after their first
occurrence.

```powershell
python .\merge_copyscape_results.py
```

Useful options:

- `--input-glob "copyscape_results_*_date.csv"` — use another file pattern.
- `--output output_cumulativo.csv` — use another output path.

## 5. Load into SQLite — `upload_sqlite.py`

Loads `output_cumulativo.csv` into the `copyscape_results` table in
`db\copyscape_results.db`. The database and its associated files are stored
in the `db` directory. Each run compares rows using a deduplication hash and
appends only rows that are not already in the database.

```powershell
python .\upload_sqlite.py
```

Useful options:

- `--input output_cumulativo.csv` — use another input file.
- `--db-dir db` / `--db-name copyscape_results.db` — use another database
  directory or filename.

## Full pipeline — `run_pipeline.py`

Runs all pipeline steps (RSS update, text extraction, scheduled Copyscape
checks, date lookup, merge, and SQLite loading) in sequence using the current
Python interpreter. By default, execution stops at the first failure to
avoid passing incomplete data to later steps.

```powershell
python .\run_pipeline.py
```

Useful options:

- `--skip rss_latest_hash.py,get_print_reviews.py` — skip one or more steps
  (comma-separated script filenames).
- `--scheduler-args "--ignore-schedule --example-test"` — pass extra
  arguments to `copyscape_scheduler.py`.
- `--filter filter.txt` — restrict Copyscape checks to listed releases.
  Without it, all releases in `get_print_reviews.csv` are processed.
- `--continue-on-error` — continue with later steps after a failure instead
  of stopping immediately.

## Automatic scheduling with Windows Task Scheduler

Schedule a single daily run of `run_pipeline.py`. The scheduler in step 3
decides which Copyscape checks are due, so you do not need separate Task
Scheduler jobs for each release offset.

Example: register a daily task at 6:00 AM in PowerShell, running as the
current user:

```powershell
$action = New-ScheduledTaskAction -Execute "python.exe" `
    -Argument "run_pipeline.py" `
    -WorkingDirectory "C:\path\to\IstatPressReleases"
$trigger = New-ScheduledTaskTrigger -Daily -At 6:00am
Register-ScheduledTask -TaskName "IstatPressReleasesPipeline" `
    -Action $action -Trigger $trigger -Description "Istat press release monitoring pipeline"
```

Alternatively, create a task in the Windows Task Scheduler GUI that runs
`python.exe` with `run_pipeline.py` as its argument and the project root as
the working directory.

## Automatic runs with GitHub Actions

The [`.github/workflows/pipeline.yml`](.github/workflows/pipeline.yml)
workflow runs daily at 16:00 UTC (17:00 in Italy in winter, 18:00 in summer)
and can also be started manually from the *Actions* tab. It runs
`python run_pipeline.py --filter filter.txt` on the `main` branch and commits
updated files (CSVs, scheduler state, and SQLite database). It requires the
`COPYSCAPE_USERNAME` and `COPYSCAPE_API_KEY` repository secrets. To change
which releases are monitored, update `filter.txt` (format
`link,codice_man`) on `main`.

## REST API — `api/main.py`

FastAPI application for querying the SQLite database
`db/copyscape_results.db` created by `upload_sqlite.py`. It is a
long-running service: start it once and leave it running; do not schedule it
with the pipeline.

```powershell
pip install -r requirements.txt
cd api
uvicorn main:app --host 0.0.0.0 --port 8000
```

Interactive API documentation (Swagger UI) is available at
`http://localhost:8000/docs`. Set `COPYSCAPE_DB_PATH` to use a different
database path. The default is `db/copyscape_results.db` in the project root.

### Endpoints

- `GET /health` — checks that the service is running and reports the
  configured database path and whether the file exists.
- `GET /results` — queries `copyscape_results` with optional filters,
  combined using AND:
  - `id_hash` — exact match.
  - `codice` — exact match.
  - `data` — `DD/MM/YYYY` format; matches only the date portion of the
    `data` ISO 8601 timestamp.

At least one of `id_hash` or `codice` is required; otherwise, the API returns
HTTP 400. If no records match, it returns an empty list with HTTP 200.

Examples using curl:

```powershell
# Filter by id_hash
curl "http://localhost:8000/results?id_hash=20ad3c563b6f0d9356a7ce061235a3bc"

# Filter by code
curl "http://localhost:8000/results?codice=PROINDGIU2026"

# Combined filter: id_hash + date (day/month/year)
curl "http://localhost:8000/results?id_hash=20ad3c563b6f0d9356a7ce061235a3bc&data=17/09/2026"
```

## Project files

| File / directory | Description |
| --- | --- |
| `rss_feeds.txt` | RSS feed URLs to monitor, one per line. |
| `rss_latest_hash.py` | Step 1: updates `rss_latest_hash_output.csv` from RSS feeds. |
| `rss_latest_hash_output.csv` | Step 1 output (`data, titolo, codice, id_hash, link`). |
| `get_print_reviews.py` | Step 2: extracts press release text. |
| `get_print_reviews.csv` | Step 2 output and input to step 3. |
| `copyscape_common.py` | Shared Copyscape request functions and CSV handling. |
| `copyscape_check.py` | Step 3a: immediate Copyscape checks for all texts. |
| `copyscape_scheduler.py` | Step 3b: schedules Copyscape checks over time. |
| `copyscape_schedule_config.json` | Scheduler check schedule configuration. |
| `copyscape_schedule_state.json` | Persistent scheduler state (generated automatically). |
| `filter.txt` | Optional `link,codice_man` filter for Copyscape checks. |
| `.github/workflows/pipeline.yml` | Daily automated pipeline on GitHub Actions. |
| `check_date.py` | Step 3c: adds matched-page publication dates and `before_cutoff`. |
| `copyscape_results_*.csv` / `copyscape_results_*_date.csv` / `copyscape_log.csv` | Per-run scheduler output / date-enriched results / cumulative API-call log. |
| `merge_copyscape_results.py` | Step 4: merges `_date` results where `before_cutoff = no`. |
| `output_cumulativo.csv` | Step 4 output and input to step 5. |
| `upload_sqlite.py` | Step 5: loads cumulative results into SQLite. |
| `db/` | Directory containing the `copyscape_results.db` SQLite database. |
| `run_pipeline.py` | Orchestrates pipeline steps 1–5, including step 3c. |
| `api/main.py` | FastAPI REST API for querying the SQLite database. |
| `requirements.txt` | Python dependencies for the pipeline and API. |
