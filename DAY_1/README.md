# Day 1 — RetailCo file ingestion pipeline

Reads daily sales files (India CSV + UAE nested JSON), validates and cleans them,
writes partitioned Parquet plus a rejected-records file. Idempotent re-runs.

```bash
uv run python -m pipeline --date 2026-11-24
```

---

## 1. Grain

> One row in the clean output = **one line item of one order**.

Why it matters: the grain decides which columns are additive. If an order-level
measure (like `order_total`) is repeated onto each line and then summed, revenue
is multiplied by the number of items per order — a bug that ships silently
because the numbers still look plausible.

---

## 2. Data contract

Notation: `store.id` = nested object, `line_items[].sku` = field inside the array
that gets exploded into one row per element.

| output column   | type    | from IN csv (`sales_orders_*.csv`) | from AE json (`sales_orders_*.json`) | rule |
|-----------------|---------|------------------------------------|--------------------------------------|------|
| `order_id`      | string  | `OrderID`                          | `order_id`                           | mandatory |
| `order_line_id` | string  | `LineNo`                           | array index (0,1,2…)                 | mandatory |
| `order_date`    | date    | `OrderDt` — format `%d/%m/%Y`      | `order_date` — ISO, has `+04:00`     | → `YYYY-MM-DD`; not in the future |
| `store_id`      | string  | `StoreCode`                        | `store.id`                           | mandatory; must exist in store master |
| `country_code`  | string  | `Country`                          | `country`                            | mandatory; one of `IN`, `AE`, `SA` |
| `sku`           | string  | `SKU`                              | `line_items[].sku`                   | mandatory |
| `quantity`      | int     | `Qty`                              | `line_items[].qty`                   | mandatory; must be > 0 |
| `unit_price`    | float   | `Price`                            | `line_items[].unit_price`            | mandatory; must be >= 0 |
| `dt`            | string  | derived from `order_date`          | derived from `order_date`            | partition key, `YYYY-MM-DD` |

**All ID columns are read as strings, never inferred.** `StoreCode` values like
`0012` look numeric and pandas will infer them as `int64`, silently turning
`0012` into `12`. Pass `dtype=str` explicitly for `OrderID`, `StoreCode`, `SKU`.

**Lookup (not a source of rows):** `store_master.csv` → `StoreCode`, used to validate `store_id`.
It never adds or removes orders other than by rejecting unmatched ones.

---

## 3. Decisions

**3.1 Order-level vs line-level fields**

This is a classification, not a choice — every output row carries both kinds.

- **Order level** — repeats on every line of the order, and that repetition is
  correct: `order_id`, `order_date`, `store_id`, `country_code`, `dt`
- **Line level** — unique per row: `order_line_id`, `sku`, `quantity`, `unit_price`

Repetition is only dangerous for order-level **measures** (numbers someone might
`SUM()`). Repeating `store_id` is harmless; repeating `order_total` is a landmine.

**3.2 What happens to `order_total`?**

The UAE JSON carries `order_total` at order level. After flattening, `AE-9001`'s
total of `412.75` would appear on **both** of its line rows.

- **Decision:** drop it from the line-grain output.
- **Reason:** it is non-additive at this grain — summing it multiplies revenue by
  items-per-order. It belongs in a separate order-grain table, and at line grain
  it can always be recomputed as `SUM(quantity * unit_price)`.

**3.3 Partial rejects**

Order `AE-9004` has two line items: one with `qty: 0`, one valid.

- **Decision:** reject only the bad line; the valid line goes to clean output.
- **Reason:** throwing away good data because a sibling row is bad loses
  information the business needs.
- **Cost, accepted:** `AE-9004` now has 1 of 2 lines in clean output, so its
  reconstructed total will not reconcile against the source `order_total`.
- **Mitigation:** log the order IDs that were *partially* rejected, so finance can
  see which orders are incomplete rather than discovering it in a report.

**3.4 Orders with no line items**

Order `AE-9007` has `line_items: []`. After flattening it produces **0 rows**.

- **Decision:** reject it explicitly with reason `no_line_items`.
- **Reason:** silent disappearance is never acceptable in a finance pipeline. An
  order that vanishes with no trace cannot be investigated.
- **⚠️ Implementation consequence:** `json_normalize(record_path="line_items")`
  drops such orders *before* validation ever sees them — there is no row to
  reject. Empty `line_items` must therefore be detected **on the raw order
  objects, before flattening**. Build this into the JSON reader in Block 5.

---

## 4. Source differences spotted

| # | Difference | India | UAE | Risk if ignored |
|---|------------|-------|-----|-----------------|
| 1 | Date format | `24/11/2026` (DD/MM) | `2026-11-24T01:30:00+04:00` (ISO) | `01/12/2026` is ambiguous — parsed as US MM/DD it silently becomes 12 January. Always pass an explicit `format=`. |
| 2 | Store codes with leading zeros | `0012`, `0045`, `0107` | `9001`, `9002` (no leading zeros) | pandas infers the column as `int64`, so `0012` → `12`. Join against the master breaks, or worse, works by luck until one side is read differently. Fix: `dtype=str`. |
| 3 | Null representation | literal string `NULL` (row `IN-5009`), empty string (row `IN-5011`) | JSON `null` → `None` (order `AE-9006`) | `"NULL"` is a non-empty string, so a plain `isna()` check passes it as valid. Pass `na_values=["NULL", "N/A", ""]` to `read_csv`. |
| 4 | Timezone | naive local date, no offset (implied IST) | explicit `+04:00` | `AE-9001` at `01:30+04:00` is **`2026-11-23T21:30Z`** — the UTC *date* is the **23rd**, not the 24th. See the note below. |
| 5 | Structure | flat, one row per line | nested: `store` / `customer` objects + `line_items` array | Objects widen the row (`store.id` → `store_id`); the array multiplies rows. Different handling for each. |

**On #4 — store UTC, partition on business date.** These are two different jobs:

- Store the instant as a **UTC timestamp** so events can be ordered and compared
  across regions. UTC is the single truth for *when*.
- Partition on the **business date** — the local calendar date at the store —
  because that is what finance reports on. Partitioning `AE-9001` on its UTC date
  would file a 24 November sale under `dt=2026-11-23` and make the store's daily
  report wrong.

Knowing where the "UTC everywhere" rule stops is the point here.

---

## 5. Expected rejects in the sample data

This table is the demo script and the source of the test assertions.

| row / order | rule broken | expected `reject_reason` |
|-------------|-------------|--------------------------|
| `IN-5005`   | quantity is `0` | `quantity_not_positive` |
| `IN-5006`   | quantity is `-3` | `quantity_not_positive` |
| `IN-5007`   | store `8888` absent from master | `store_not_found` |
| `IN-5008`   | order date `25/12/2027` is in the future | `future_order_date` |
| `IN-5009`   | `SKU` is the string `NULL` | `missing_mandatory_field` |
| `IN-5010`   | country `US` not in allowed list | `invalid_country_code` |
| `IN-5011`   | `StoreCode` is blank | `missing_mandatory_field` |
| `AE-9004` line 0 | `qty: 0` (line 1 is valid and kept) | `quantity_not_positive` |
| `AE-9005`   | store `9999` absent from master | `store_not_found` |
| `AE-9006`   | `sku` is `null` | `missing_mandatory_field` |
| `AE-9007`   | `line_items: []` — detected pre-flatten | `no_line_items` |

**Expected counts:**

| | rows |
|---|---|
| India valid | 6 |
| UAE valid | 7 (9001→2, 9002→1, 9003→3, 9004→1) |
| **Total valid** | **13** |
| Rejected line-rows | 10 |
| Rejected orders (empty `line_items`) | 1 |
| **Total rejected** | **11** |

`total valid == 13` after both the first and the second run is the idempotency
test assertion.

---

## 6. Implementation notes

- **Chunking.** `run.chunk_size` rows at a time via `read_csv(chunksize=...)`. Each chunk is
  validated and appended to per-partition `ParquetWriter`s, so memory is bounded by the
  chunk. Measured: 2,000,000-row / 95 MB CSV in 4.5 s at ~250 MB peak RSS
  (`scripts/make_large_csv.py`).
- **Idempotency.** Output is streamed into `output/clean/_staging/`; on success each
  partition directory is replaced (delete + move). A re-run swaps partitions instead of
  appending, and a crashed run leaves the previous output untouched (tested).
- **Store master** is `.xlsx` (read with `dtype=str`, zero-padded codes preserved); `.csv` also works.
- **Timestamps.** UAE `order_ts_utc` is the true UTC instant; `order_date` is the store-local
  business date (what partitions use). India has date only, so `order_ts_utc` is null.
- **Shared code.** Logging (run ID on every line) and YAML/env config loading live in
  `../common` (`de_common`) and are reused by Day 2.
- **First failing rule only.** A row gets one `reject_reason`.
- Not done: Polars vs pandas stretch comparison.

## 7. Run, test, demo

```bash
uv sync
uv run python scripts/make_sample_data.py          # mock data (CSV, JSON, xlsx)
uv run python -m pipeline --date 2026-11-24        # run
uv run python -m pipeline --date 2026-11-24        # run again: still 13 rows, no duplicates
uv run pytest -q                                   # 19 tests
```

Sample log: [`logs/sample_run.log`](logs/sample_run.log). Rejects: `output/rejected/dt=2026-11-24/rejects.csv`.
