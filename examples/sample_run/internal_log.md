# Runbook entry: demo-run-1

- Customer: Larkspur & Pine Home Goods (fictional)
- Status: **completed**
- Started: 2026-12-29T09:14:02Z, took 3.16s
- Tool 0.1.0, Python 3.13.18, DuckDB 2.0.1
- Drop folder: `demo/drop`; database: `demo/output/warehouse.duckdb`; API: `http://127.0.0.1:33453`
- Operator: (fill in)

> **WARNING:** PII hashes used the built-in demo salt. Set `ONBOARD_PII_SALT` from the secret store before any real customer load, and re-run with `--require-salt`.

## Files

| File | Dataset | Status | sha256 | Enc / delim | Read | Inserted | Updated | Set aside | Dupes |
|---|---|---|---|---|---:|---:|---:|---:|---:|
| products.parquet | products | loaded | `704f43d6c1b4` | - / - | 302 | 295 | 0 | 7 | 0 |
| products_addendum.json | products | loaded | `37d6a7f9ad95` | utf-8 / - | 20 | 17 | 2 | 1 | 0 |
| customers_2026-12-01.csv | customers | loaded | `9daea7cedbf8` | cp1252 / comma | 807 | 781 | 0 | 23 | 3 |
| customers_2026-12-01_copy.csv | customers | skipped_duplicate_content | `9daea7cedbf8` | - / - | 0 | 0 | 0 | 0 | 0 |
| customers_eu_export.csv | customers | loaded | `18921d8ab5d4` | utf-8 / semicolon | 255 | 247 | 5 | 3 | 0 |
| orders_2026-12.jsonl | orders | loaded | `3418c8efce42` | utf-8 / - | 3,009 | 2,984 | 0 | 20 | 5 |
| returns_api.jsonl | returns | loaded | `fbc72c2827c2` | utf-8 / - | 420 | 415 | 0 | 5 | 0 |
| README_from_customer.txt | - | unrecognized | `db93b5b20415` | - / - | 0 | 0 | 0 | 0 | 0 |

### File notes

- `products_addendum.json`: header `product_name` mapped to `name`
- `products_addendum.json`: header `price` mapped to `unit_price`
- `products_addendum.json`: header `is_active` mapped to `active`
- `customers_2026-12-01_copy.csv`: same content as 'customers_2026-12-01.csv' loaded in demo-run-1
- `customers_eu_export.csv`: header `Customer ID` mapped to `customer_id`
- `customers_eu_export.csv`: header `customer_name` mapped to `full_name`
- `customers_eu_export.csv`: header `e_mail` mapped to `email`
- `customers_eu_export.csv`: unknown column `marketing_opt_in` dropped (not loaded, not stored)
- `customers_eu_export.csv`: optional column `loyalty_tier` absent; upsert leaves existing values alone
- `README_from_customer.txt`: unsupported file type '.txt'

## Checks

| Dataset | Check | Result | Detail |
|---|---|---|---|
| products | ledger_balance | PASS | 312 rows in table, manifest says 312 inserted |
| products | key_unique | PASS | 0 duplicated values of (sku) |
| customers | ledger_balance | PASS | 1028 rows in table, manifest says 1028 inserted |
| customers | key_unique | PASS | 0 duplicated values of (customer_id) |
| customers | null_rate:phone_masked | PASS | 8.4% empty (limit 20%, 86 of 1028) |
| customers | null_rate:loyalty_tier | WARN | 24.0% empty (limit 5%, 247 of 1028) |
| orders | ledger_balance | PASS | 2984 rows in table, manifest says 2984 inserted |
| orders | key_unique | PASS | 0 duplicated values of (order_id) |
| orders | fk:customer_id | WARN | 7 rows have a customer_id with no matching row in customers (e.g. 99001, 99002, 99003, 99004, 99005) |
| returns | ledger_balance | PASS | 415 rows in table, manifest says 415 inserted |
| returns | key_unique | PASS | 0 duplicated values of (return_id) |
| returns | fk:order_id | PASS | 0 rows have a order_id with no matching row in orders |

## API extraction

- returns: **complete**, 9 pages, 420 records, 14 requests, 5 retries, waited 1.06s, statuses {'200': 10, '429': 2, '500': 1, '503': 1, 'bad_body': 1}
  - HTTP 429 on /v1/returns cursor=eyJvIjogNTB9; retry 1 in 0.20s
  - HTTP 500 on /v1/returns cursor=eyJvIjogMTAwfQ; retry 1 in 0.17s
  - unreadable response body (JSONDecodeError) on /v1/returns cursor=eyJvIjogMTAwfQ; retry 2 in 0.29s
  - HTTP 503 on /v1/returns cursor=eyJvIjogMTUwfQ; retry 1 in 0.21s
  - HTTP 429 on /v1/returns cursor=eyJvIjogMjAwfQ; retry 1 in 0.20s

## Follow-ups

- MISSING_REQUIRED x16: see RUNBOOK 4.2 Empty required fields
- NOT_ALLOWED x10: see RUNBOOK 4.5 Values outside the agreed list
- BAD_DATE x10: see RUNBOOK 4.4 Dates that won't parse
- DUPLICATE_KEY x9: see RUNBOOK 4.7 Duplicate keys
- BAD_TYPE x6: see RUNBOOK 4.3 Wrong types
- OUT_OF_RANGE x4: see RUNBOOK 4.5 Values outside the agreed list
- BAD_FORMAT x3: see RUNBOOK 4.6 Format problems (emails, codes)
- BAD_RECORD x1: see RUNBOOK 4.8 Broken lines
- warning customers.null_rate:loyalty_tier: 24.0% empty (limit 5%, 247 of 1028)
- warning orders.fk:customer_id: 7 rows have a customer_id with no matching row in customers (e.g. 99001, 99002, 99003, 99004, 99005)

## Log

- API returns: complete, 9 pages, 420 records, 5 retries
