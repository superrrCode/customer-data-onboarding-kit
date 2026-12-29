# Runbook: running a customer data onboarding

This is the checklist I follow when a new customer's data has to land in the platform. The section numbers match the "Follow-ups" list that every run writes into `internal_log.md`.

## 1. Before the first load

1. **Get a sample and agree the contract.** Ask for 50 to 100 real rows of each dataset and write one YAML file per dataset in `contracts/`. Settle these with the customer in writing:
   - the unique key for each dataset (what makes a row "the same record")
   - which columns are required
   - date format, and in particular day-first or month-first (`03/04/2026`)
   - allowed values for status-like columns
   - which columns hold personal data, and whether they are hashed or masked
2. **Set the PII salt.** `export ONBOARD_PII_SALT=...` from the secret store. Never use the demo default for a real customer; run with `--require-salt` so the tool refuses to start without it. Keep the salt for the life of the customer: changing it changes every hash and breaks joins.
3. **Check access.** Confirm you can list the customer's bucket prefix (here, the drop folder) and that the API token works:
   `curl -H "Authorization: Bearer $ONBOARD_API_TOKEN" "$API_BASE/v1/returns?limit=1"`
4. **Dry run on the sample** into a scratch database (`--db /tmp/scratch.duckdb --out /tmp/scratch`). Read the customer update as if you were the customer. If it's confusing, fix the contract or the wording before the real load.

## 2. Running a load

```bash
python -m onboard run \
  --drop /path/to/customer/drop \
  --api-base https://api.customer.example \
  --db output/warehouse.duckdb --out output --require-salt
```

Exit codes: `0` the run finished (set-aside rows are normal), `1` the run could not start or was interrupted, `3` the run finished but a check failed, a file couldn't be loaded, or the API pull is incomplete.

Then:

1. Read `output/runs/<run_id>/internal_log.md` first. Status, file table, checks, follow-ups.
2. If any check is **FAIL**, stop. Do not send the customer update. Go to section 5.
3. Look at the quarantine reasons (section 4). Decide which are the customer's to fix and which are ours (a contract that's too strict is our problem, not theirs).
4. Send `customer_update.md` with the `quarantine/` CSVs attached.
5. Run `python -m onboard status --db output/warehouse.duckdb` and paste the table into the ticket.

Re-running is always safe. Files are tracked by the SHA-256 of their content, so a file that was already loaded is skipped, even if the customer renames it and uploads it again.

## 3. When the customer sends corrections

Ask them to send **only the corrected rows** as a new file (for example `orders_2026-12_fixes.jsonl`). It has a new hash, so it gets loaded; its keys already exist or are new, and the upsert handles both. Never edit a file that was already loaded: it would get a new hash and every row in it would be processed again as updates.

## 4. Quarantine reasons and what to do

### 4.1 Missing or renamed columns (`MISSING_COLUMN`)
Usually the column was renamed in their export. Check the file header in the internal log ("header X mapped to Y" or "unknown column"). If it's the same data under a new name, add the name to `aliases` in the contract and re-run. Don't rename the customer's file by hand.

### 4.2 Empty required fields (`MISSING_REQUIRED`)
First ask: is the field really required? If the business can live without it, make it optional and add `max_null_rate` so we still notice if it gets worse. Otherwise the customer fixes the rows.

### 4.3 Wrong types (`BAD_TYPE`)
Look at the actual values in the quarantine CSV. Text like `"abc"` in an amount is theirs to fix. A decimal comma (`12,50`) is a locale problem: agree a format with them rather than guessing, because `1,234` could be one thousand or one point two.

### 4.4 Dates that won't parse (`BAD_DATE`)
If many rows fail, the format is probably different from what we agreed (for example `15.03.2025`). Confirm with the customer, then add the format to `formats`. If only a few fail (`2026-02-30`), those are real bad values.

### 4.5 Values outside the agreed list (`NOT_ALLOWED`, `OUT_OF_RANGE`)
A new status value can be a real business change ("pending_review" was introduced last week). Ask before adding it to `allowed`. Negative amounts are often refunds coded differently; ask rather than flipping the sign.

### 4.6 Format problems (`BAD_FORMAT`)
Email addresses without an `@`, product codes that don't match the pattern. The customer fixes them. Note the quarantine file hides personal data, so refer them to the line number.

### 4.7 Duplicate keys (`DUPLICATE_KEY`)
Two rows with the same key and different values in one file. We keep the first and set the rest aside. The customer has to tell us which version is right; don't pick one yourself. Exact duplicates (all values the same) are just dropped and counted.

### 4.8 Broken lines (`BAD_RECORD`)
Truncated JSON or a CSV row with the wrong number of columns. Often from an export that was cut off. If it's the last line of the file, ask whether the export finished; the rest of the file may be incomplete too.

## 5. Reconciliation failures

Every file is loaded inside one transaction. Before commit the tool checks:

- rows read = loaded + set aside + duplicates removed
- the number of rows in the target from this file equals what we meant to load
- a checksum of the rows read back from the target equals the checksum of the validated rows

If any of these fails, the transaction is rolled back, the file is marked `failed`, and it is **not** written to the manifest, so the next run tries again. After the run, dataset checks compare the table row count with the manifest (`ledger_balance`) and check key uniqueness.

What to do: re-run once. If it fails again, it's a bug or a storage problem, not customer data. Keep the database file and the input file, open an issue with the internal log attached, and tell the customer the load is delayed (don't say it's done).

## 6. Files that failed or couldn't be read

- `unreadable`: the whole file can't be parsed (corrupt Parquet, JSON that isn't valid at all). Ask for a fresh export. Check the file size in the internal log against what they think they sent.
- `failed` with `SchemaDriftError`: see section 7.
- `unrecognized`: the file name doesn't match any contract, or it's not a data format we read. Ask what it is. Add a `file_patterns` entry if it should be loaded.

## 7. Schema drift

If a contract changes after a table exists (new column, renamed column), the loader refuses to load that dataset instead of guessing. To change it on purpose:

1. Agree the change with the customer.
2. `ALTER TABLE main.<dataset> ADD COLUMN ...` (or create a new table and copy) in a reviewed script. The lineage columns (`_source_file`, `_source_sha256`, `_run_id`, `_loaded_at`) must stay last.
3. Update the contract, re-run.

## 8. API problems

- `429` and `5xx` are retried automatically with exponential backoff and jitter, honouring `Retry-After`. The internal log lists every retry.
- If the API stays down longer than the retries, the extraction is marked `incomplete`, the files in the drop folder still load, and a checkpoint is kept in `output/state/api/<dataset>/`. The next run continues from the saved page.
- `401` or `403` is never retried: the token is wrong or lacks permission. Ask the customer to check it.
- If you need to start an API pull from scratch, delete `output/state/api/<dataset>/`.

## 9. Personal data rules

- Columns marked `pii: hash` are stored only as HMAC-SHA256 with the salt. Columns marked `pii: mask` keep the last two digits.
- The quarantine CSVs and reports never show the raw value. They show a short hash prefix, so we can match a row internally without seeing it.
- Columns that aren't in the contract are dropped and not stored anywhere, because we don't know what they contain.
- Don't paste customer rows into tickets, chat, or AI tools. Refer to file name and line number.
- Files in the drop folder are read in place and never copied. API pulls are written to `output/landing/` and `output/state/` before loading, so treat the `output/` folder as customer data (access-controlled, deleted when the engagement ends).
