# Customer Data Onboarding Kit

A command-line tool for the unglamorous part of bringing a customer onto a data platform: taking whatever they send (CSV exports in odd encodings, JSON, Parquet, a paginated API that rate-limits you), checking it against what was agreed, loading what's good, setting aside what isn't, proving the numbers add up, and telling the customer in plain words what they need to fix.

**Result:** in the demo it reads 4,813 messy rows, sets aside exactly the 59 bad ones planted in them, and loads nothing twice when run again.

[![CI](https://github.com/superrrCode/customer-data-onboarding-kit/actions/workflows/tests.yml/badge.svg)](https://github.com/superrrCode/customer-data-onboarding-kit/actions)

![Summary of the demo run](docs/run_summary.png)

## Why I built it

Most data onboarding problems aren't hard algorithms. They're a file saved from Excel in Windows-1252, a column called `e_mail` this month, a date that says `31/02/2026`, an API that returns a 503 on page 4, and the question "did everything arrive?" that nobody can answer with confidence. I wanted a small, tested tool that handles those cases on purpose and leaves a clear record of what happened.

## What it does

1. **Intake.** Reads a drop folder (standing in for a bucket prefix) with CSV, JSON, JSON Lines and Parquet files. Detects the encoding (UTF-8, falling back to Windows-1252/Latin-1) and the delimiter, and keeps the original line number of every row. Also pulls from a paginated REST API with retries, backoff and a checkpoint so an interrupted pull resumes where it stopped.
2. **Contract.** One YAML file per dataset (`contracts/`): columns, aliases, types, required fields, primary key, allowed values, ranges, patterns, and which columns are personal data.
3. **Normalize and validate.** Maps renamed headers, trims text, coerces types, parses dates only in the agreed formats, normalizes case for allowed values, hashes or masks PII, and removes exact duplicates. Each row is loaded or set aside with one or more reason codes.
4. **Load.** Into DuckDB: a staging table, then an upsert into the target, in one transaction per file. A file missing an optional column never blanks existing values for it.
5. **Verify.** Inside the transaction: counts balance, target rows from the file match, and a checksum of the rows read back matches the validated rows, or the file is rolled back. After the run: ledger balance against the manifest, key uniqueness, null-rate limits, orphaned foreign keys.
6. **Idempotent and resumable.** A manifest of processed files keyed by content hash. Re-running loads nothing new; a renamed re-upload is recognised; a crashed run picks up after the last committed file.
7. **Reports.** `customer_update.md` for the customer, `internal_log.md` as a runbook entry for the team, `summary.json`, a chart, and `quarantine/<dataset>.csv` with every set-aside row (PII redacted).

## Quick start

Python 3.11 or newer.

```bash
pip install -r requirements.txt

# All in one: generate the demo data, start the flaky mock API, run twice
python -m onboard demo

# Or step by step
python scripts/generate_demo_data.py --out demo      # writes demo/drop and demo/planted_problems.json
python -m onboard mock-api --workdir demo            # terminal 1: flaky API on :8765
export ONBOARD_PII_SALT='use-a-real-secret-here'     # terminal 2
python -m onboard run --drop demo/drop --api-base http://127.0.0.1:8765 \
    --api-token demo-token-not-a-secret --db output/warehouse.duckdb --out output
python -m onboard status --db output/warehouse.duckdb

pytest -q
```

The demo data is a fictional home-goods retailer, Larkspur & Pine. Names are invented, emails use `example.com`/`example.org`, and phone numbers come from ranges reserved for fiction. It is generated from a fixed seed, so the same command always produces the same files.

## Example output

This is a real run of `python -m onboard demo` (about 7 seconds end to end in my test environment, including data generation and the deliberate API retry waits):

```
Run demo-run-1: completed in 3.16s
dataset    files  loaded  rows_read  inserted  updated  quarantined  dupes_removed  in_table
---------  -----  ------  ---------  --------  -------  -----------  -------------  --------
products       2       2        322       312        2            8              0       312
customers      3       2       1062      1028        5           26              3      1028
orders         1       1       3009      2984        0           20              5      2984
returns        1       1        420       415        0            5              0       415
TOTAL          7       6       4813      4739        7           59              8      4739

  skipped_duplicate_content  customers_2026-12-01_copy.csv: same content as 'customers_2026-12-01.csv' loaded in demo-run-1
  unrecognized               README_from_customer.txt: unsupported file type '.txt'
  API returns: complete, 9 pages, 420 records, 14 requests, 5 retries {'200': 10, '429': 2, '500': 1, '503': 1, 'bad_body': 1}
  checks: 10 passed, 2 warnings, 0 failed
    WARN customers.null_rate:loyalty_tier: 24.0% empty (limit 5%, 247 of 1028)
    WARN orders.fk:customer_id: 7 rows have a customer_id with no matching row in customers (e.g. 99001, 99002, 99003, 99004, 99005)
```

And the second run on the same inputs:

```
Run demo-run-2: completed in 0.69s
TOTAL          7       0          0         0        0            0              0      4739
  skipped_already_loaded     products.parquet: already loaded in demo-run-1
  ...
```

The 59 set-aside rows are exactly the problems the generator planted (`examples/sample_run/planted_problems.json`), and the test suite checks that for every dataset and reason code. The two warnings are planted too: seven orders reference customers that don't exist, and the EU export has no `loyalty_tier` column.

Full outputs from that run are in [`examples/sample_run/`](examples/sample_run/):
[customer update](examples/sample_run/customer_update.md),
[internal log](examples/sample_run/internal_log.md),
[summary.json](examples/sample_run/summary.json),
[quarantine files](examples/sample_run/quarantine/).

A short excerpt of what the customer receives:

> - **Date or time could not be read** (7 rows). A date doesn't exist or is in a format we didn't agree on.
>   - customers_2026-12-01.csv line 78 (customer_id 10077): signup_date: expected a date written as 2026-12-31, 31/12/2026, got '2026-13-01'
>
> - `customers_eu_export.csv`: uses semicolons between columns; we detected that; we read `customer_name` as `full_name`, `e_mail` as `email`; has column(s) `marketing_opt_in` that aren't in the agreed layout, so we didn't load them. Tell us if you need them.

## How it fits together

```mermaid
flowchart LR
    A[Drop folder<br/>CSV / JSON / JSONL / Parquet] --> D[Discover + hash<br/>match to contract]
    B[Customer API<br/>paginated, flaky] -->|retry, backoff,<br/>checkpoint| L[Landing JSONL] --> D
    D -->|hash in manifest?| S[Skip]
    D --> R[Read<br/>encoding, delimiter,<br/>line numbers]
    C[(YAML contracts)] --> V
    R --> V[Map headers<br/>coerce, validate,<br/>hash/mask PII, dedupe]
    V -->|bad rows + reason| Q[Quarantine]
    V -->|good rows| T
    subgraph T[One transaction per file]
      ST[staging.table] --> UP[upsert target] --> CK[count + checksum<br/>read-back] --> MF[manifest + quarantine rows]
    end
    T --> X[Dataset checks<br/>ledger, keys, nulls, FKs]
    X --> O[customer_update.md<br/>internal_log.md<br/>summary.json, chart]
```

## Project layout

```
onboard/
  contract.py     YAML contracts, header/alias mapping
  intake.py       file discovery, hashing, CSV/JSON/JSONL/Parquet readers
  api_client.py   paginated client: retries, backoff, Retry-After, checkpoints
  normalize.py    type coercion, dates, PII hashing and masking
  validate.py     row validation, reason codes, duplicate handling
  load.py         DuckDB staging -> target, manifest, transactions
  reconcile.py    checksums and post-load checks
  report.py       customer update, internal log, quarantine CSVs, chart
  pipeline.py     one run, start to finish
  mock_api.py     the deliberately unreliable API used by the demo and tests
  demo_data.py    deterministic messy demo data
  cli.py          python -m onboard ...
contracts/        one YAML per dataset, plus _project.yaml
docs/             RUNBOOK.md, run_summary.png
examples/         outputs from a real demo run
tests/            67 tests
```

## Tests

`pytest -q` runs 67 tests in about 20 seconds. They cover contract parsing, every coercion rule, each quarantine reason code, encoding and delimiter detection, retries against the flaky API (429, 500, 503, cut-off body, Retry-After, giving up, not retrying 401), resuming an API pull after an outage, idempotent re-runs, renamed re-uploads, resuming after an interrupted run, rollback when a crash happens mid-file, reconciliation catching a dropped row and a changed value, schema drift being refused, and a scan of every table and report for any raw email or phone number. GitHub Actions runs lint, tests and the demo on Python 3.11 and 3.13.

## Limitations

- Each file is read fully into memory. Fine for exports up to a few hundred MB; larger files would need chunked validation.
- Only DuckDB as a target, and only a local folder as a source. S3/GCS would sit behind the same `discover()`/`read_file()` boundary.
- Contracts check one column at a time. There are no cross-column rules like "ship date after order date".
- Updates are last-write-wins in file order, and previous values aren't kept.
- The mock API uses cursor pagination. Real APIs vary (page numbers, link headers), so the client would need small adapters.
- The demo salt is public. Real runs must set `ONBOARD_PII_SALT` (and can enforce it with `--require-salt`).

## Docs

- [docs/RUNBOOK.md](docs/RUNBOOK.md): how to run an onboarding, and what to do for each kind of failure.

## License

MIT. See [LICENSE](LICENSE).
