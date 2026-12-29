# Data onboarding update for Larkspur & Pine Home Goods (fictional)

Run `demo-run-1`, 2026-12-29 09:14:02 UTC

Hi Larkspur & Pine Home Goods (fictional) team,

Here's where your data load stands. We received 4,813 rows across 6 new files. **4,746 rows are loaded**, 59 are set aside for you to check, and 8 were exact duplicates we removed.

## Summary

| Data | Files received | Rows received | Loaded | Set aside for your review | Exact duplicates removed |
|---|---:|---:|---:|---:|---:|
| products | 2 | 322 | 314 | 8 | 0 |
| customers | 3 | 1,062 | 1,033 | 26 | 3 |
| orders | 1 | 3,009 | 2,984 | 20 | 5 |
| returns | 1 | 420 | 415 | 5 | 0 |
| **Total** | 7 | 4,813 | 4,746 | 59 | 8 |

Of the rows loaded, 4,739 are new records and 7 updated records we already had.

## What we need from you

Some rows had problems, so we set them aside instead of loading them. That way one bad row doesn't hold up everything else. Each one is listed in the attached `quarantine/` files with the line number from your original file and the reason.

### products: 8 rows (see `quarantine/products.csv`)

- **Same key as an earlier row, different values** (2 rows). Two rows share the same ID but disagree. We kept the first one; please tell us which is right.
  - products.parquet record 301 (sku LP-10105): sku=LP-10105 also used earlier in this file (row 105) with different values
  - products.parquet record 302 (sku LP-10195): sku=LP-10195 also used earlier in this file (row 195) with different values
- **Required value is empty** (2 rows). A field we need is blank. Please fill it in and resend those rows.
  - products.parquet record 47: sku: required but empty
  - products.parquet record 77: sku: required but empty
- **Value not in the allowed list** (2 rows). A value isn't one of the agreed options (the allowed list is in the details).
  - products.parquet record 75 (sku LP-10075): category: 'lamps' is not one of ['furniture', 'lighting', 'textiles', 'kitchen', 'decor', 'outdoor']
  - products.parquet record 240 (sku LP-10240): category: 'misc' is not one of ['furniture', 'lighting', 'textiles', 'kitchen', 'decor', 'outdoor']
- **Value has the wrong type** (1 row). A value isn't the kind we expected, for example text in a number field.
  - products_addendum.json record 8 (sku LP-20008): active: expected yes/no or true/false, got 'maybe'
- **Number outside the allowed range** (1 row). A number is outside the agreed range, for example a negative amount.
  - products.parquet record 9 (sku LP-10009): unit_price: -19.99 is below the minimum 0

### customers: 26 rows (see `quarantine/customers.csv`)

- **Required value is empty** (9 rows). A field we need is blank. Please fill it in and resend those rows.
  - customers_2026-12-01.csv line 42 (customer_id 10041): email: required but empty
  - customers_2026-12-01.csv line 148 (customer_id 10147): full_name: required but empty
  - customers_2026-12-01.csv line 398 (customer_id 10397): email: required but empty
  - ...and 6 more in the file
- **Date or time could not be read** (7 rows). A date doesn't exist or is in a format we didn't agree on.
  - customers_2026-12-01.csv line 78 (customer_id 10077): signup_date: expected a date written as 2026-12-31, 31/12/2026, got '2026-13-01'
  - customers_2026-12-01.csv line 158 (customer_id 10157): signup_date: expected a date written as 2026-12-31, 31/12/2026, got 'yesterday'
  - customers_2026-12-01.csv line 582 (customer_id 10581): signup_date: expected a date written as 2026-12-31, 31/12/2026, got '12/31/2025'
  - ...and 4 more in the file
- **Same key as an earlier row, different values** (4 rows). Two rows share the same ID but disagree. We kept the first one; please tell us which is right.
  - customers_2026-12-01.csv line 802 (customer_id 10317): customer_id=10317 also used earlier in this file (row 318) with different values
  - customers_2026-12-01.csv line 803 (customer_id 10561): customer_id=10561 also used earlier in this file (row 562) with different values
  - customers_2026-12-01.csv line 804 (customer_id 10090): customer_id=10090 also used earlier in this file (row 91) with different values
  - ...and 1 more in the file
- **Value does not match the expected pattern** (3 rows). A value doesn't look right, for example an email address without an @.
  - customers_2026-12-01.csv line 215 (customer_id 10214): email: (value hidden: personal data) doesn't match the expected format
  - customers_2026-12-01.csv line 246 (customer_id 10245): email: (value hidden: personal data) doesn't match the expected format
  - customers_2026-12-01.csv line 627 (customer_id 10626): email: (value hidden: personal data) doesn't match the expected format
- **Value not in the allowed list** (3 rows). A value isn't one of the agreed options (the allowed list is in the details).
  - customers_2026-12-01.csv line 17 (customer_id 10016): country: 'U.S.' is not one of ['IN', 'US', 'GB', 'DE', 'FR', 'ES', 'IE', 'AE', 'AU', 'CA']
  - customers_2026-12-01.csv line 101 (customer_id 10100): country: 'Atlantis' is not one of ['IN', 'US', 'GB', 'DE', 'FR', 'ES', 'IE', 'AE', 'AU', 'CA']
  - customers_2026-12-01.csv line 511 (customer_id 10510): country: 'XX' is not one of ['IN', 'US', 'GB', 'DE', 'FR', 'ES', 'IE', 'AE', 'AU', 'CA']

### orders: 20 rows (see `quarantine/orders.csv`)

- **Value has the wrong type** (5 rows). A value isn't the kind we expected, for example text in a number field.
  - orders_2026-12.jsonl line 6 (order_id 500006): amount: expected a number like 49.90, got 'twelve'
  - orders_2026-12.jsonl line 110 (order_id 500110): amount: expected a number like 49.90, got 'abc'
  - orders_2026-12.jsonl line 803 (order_id 500803): amount: expected a number like 49.90, got '12,50'
  - ...and 2 more in the file
- **Same key as an earlier row, different values** (3 rows). Two rows share the same ID but disagree. We kept the first one; please tell us which is right.
  - orders_2026-12.jsonl line 3002 (order_id 501549): order_id=501549 also used earlier in this file (row 1550) with different values
  - orders_2026-12.jsonl line 3003 (order_id 501252): order_id=501252 also used earlier in this file (row 1253) with different values
  - orders_2026-12.jsonl line 3004 (order_id 501934): order_id=501934 also used earlier in this file (row 1935) with different values
- **Required value is empty** (3 rows). A field we need is blank. Please fill it in and resend those rows.
  - orders_2026-12.jsonl line 1587 (order_id 501586): ordered_at: required but empty
  - orders_2026-12.jsonl line 2939 (order_id 502938): ordered_at: required but empty
  - orders_2026-12.jsonl line 2986 (order_id 502985): ordered_at: required but empty
- **Value not in the allowed list** (3 rows). A value isn't one of the agreed options (the allowed list is in the details).
  - orders_2026-12.jsonl line 137 (order_id 500137): status: 'lost' is not one of ['placed', 'paid', 'shipped', 'delivered', 'cancelled', 'refunded']
  - orders_2026-12.jsonl line 1372 (order_id 501371): status: 'pending_review' is not one of ['placed', 'paid', 'shipped', 'delivered', 'cancelled', 'refunded']
  - orders_2026-12.jsonl line 1739 (order_id 501738): status: 'shipped?' is not one of ['placed', 'paid', 'shipped', 'delivered', 'cancelled', 'refunded']
- **Number outside the allowed range** (3 rows). A number is outside the agreed range, for example a negative amount.
  - orders_2026-12.jsonl line 306 (order_id 500306): amount: -351.33 is below the minimum 0
  - orders_2026-12.jsonl line 2115 (order_id 502114): amount: -282.57 is below the minimum 0
  - orders_2026-12.jsonl line 2645 (order_id 502644): amount: -213.87 is below the minimum 0
- **Date or time could not be read** (2 rows). A date doesn't exist or is in a format we didn't agree on.
  - orders_2026-12.jsonl line 1631 (order_id 501630): ordered_at: expected a date and time like 2026-12-01T14:30:00Z, got '2026-12-32T10:00:00Z'
  - orders_2026-12.jsonl line 2225 (order_id 502224): ordered_at: expected a date and time like 2026-12-01T14:30:00Z, got 'last tuesday'
- **Line could not be parsed** (1 row). The line itself is broken (bad JSON or the wrong number of columns), so we couldn't read it.
  - orders_2026-12.jsonl line 1234: invalid JSON: Expecting property name enclosed in double quotes at column 98

### returns: 5 rows (see `quarantine/returns.csv`)

- **Required value is empty** (2 rows). A field we need is blank. Please fill it in and resend those rows.
  - returns_api.jsonl line 167 (return_id R-100167): refund_amount: required but empty
  - returns_api.jsonl line 225 (return_id R-100225): refund_amount: required but empty
- **Value not in the allowed list** (2 rows). A value isn't one of the agreed options (the allowed list is in the details).
  - returns_api.jsonl line 151 (return_id R-100151): reason: 'too_expensive' is not one of ['damaged', 'wrong_item', 'changed_mind', 'late_delivery', 'other']
  - returns_api.jsonl line 376 (return_id R-100376): reason: 'unknown' is not one of ['damaged', 'wrong_item', 'changed_mind', 'late_delivery', 'other']
- **Date or time could not be read** (1 row). A date doesn't exist or is in a format we didn't agree on.
  - returns_api.jsonl line 207 (return_id R-100207): returned_on: expected a date written as 2026-12-31, got '2026/14/02'

## Things we sorted out on our side (please confirm they look right)

- `products_addendum.json`: we read `product_name` as `name`, `price` as `unit_price`, `is_active` as `active`.
- `customers_2026-12-01.csv`: saved in Latin-1 / Windows-1252 encoding rather than UTF-8 (common for Excel exports); we converted it and accented characters came through fine; had 3 exact duplicate rows, removed.
- `customers_eu_export.csv`: uses semicolons between columns; we detected that; we read `customer_name` as `full_name`, `e_mail` as `email`; has column(s) `marketing_opt_in` that aren't in the agreed layout, so we didn't load them. Tell us if you need them; doesn't include optional column(s) `loyalty_tier`; existing values for those were left as they were.
- `orders_2026-12.jsonl`: had 5 exact duplicate rows, removed.
- `customers_2026-12-01_copy.csv`: same content as 'customers_2026-12-01.csv' loaded in demo-run-1, so we skipped it.
- `README_from_customer.txt`: we didn't load this (unsupported file type '.txt'). If it should be loaded, tell us what's in it.

## Worth a look together

- customers.loyalty_tier is 24.0% empty (limit 5%, 247 of 1028). Is that expected?
- orders: 7 rows have a customer_id with no matching row in customers (e.g. 99001, 99002, 99003, 99004, 99005). These rows are loaded. Often the matching record is one of the set-aside rows, so fixing those may clear this up.

## API

We pulled 420 records of returns from your API in 9 pages. The API briefly rate-limited us or returned errors 5 times; we waited and retried automatically, and nothing was missed.

## Personal data

Email addresses are stored only as one-way hashes, and phone numbers are masked except for the last two digits. The set-aside files and this update hide them as well.

## Next steps

1. Fix the set-aside rows and send them back. You only need to send the corrected rows, as a new file in the same folder.
2. Let us know whether the files we didn't recognize should be loaded.
3. Confirm whether the mostly-empty columns above are expected.

Thanks,
The onboarding team
