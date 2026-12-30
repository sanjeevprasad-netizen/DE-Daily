# Day 2 - Incremental REST API ingestion into PostgreSQL

Pulls `/orders` and `/customers` from the RetailCo mock API and loads them incrementally into
PostgreSQL (Docker): OAuth2 token refresh, pagination, rate limiting, retry with backoff, Pydantic
validation, raw JSONL landing, staging + upsert, a watermark control table and a run log.

## Quick start

```bash
cp .env.example .env                     # already present for local dev; edit the secrets
uv sync
docker compose --env-file .env up -d --wait          # PostgreSQL 16 on 127.0.0.1:5433, DDL auto-applied
uv run python -m mock_api &                          # mock API on :8099 (token TTL 900s, 10% HTTP 500)
uv run python -m retail_etl                          # full load; run again for an incremental load
uv run python -m retail_etl --entity orders          # one entity
uv run pytest -q                                     # 22 tests (HTTP is mocked; DB tests use a throwaway database)
bash scripts/demo.sh                                 # the whole demo, scripted (see logs/sample_run.log)
```

Demo knobs against the mock: `curl -X POST :8099/admin/simulate -d '{"new_orders":5,"update_orders":3}'`
creates/changes orders; `curl -X POST :8099/admin/schema -d '{"channel":true}'` makes the API start
sending the new `channel` field (the "mentor adds a field mid-day" case).

## How one run works

```mermaid
sequenceDiagram
    participant CLI as retail_etl (cli)
    participant Tok as TokenManager
    participant API as RetailCo API
    participant Raw as raw/api/<entity>/dt=<date>/<run>.jsonl
    participant PG as PostgreSQL
    CLI->>PG: read watermark (etl_watermark) - none => 1970-01-01
    CLI->>PG: INSERT etl_run_log (status=running)
    loop every page until total_pages
        CLI->>Tok: get token (refresh if <60s to expiry)
        Tok->>API: POST /oauth/token (client_id/secret from env)
        CLI->>API: GET /orders?updated_since=<watermark>&page=n  (rate-limited)
        API-->>CLI: 200 page | 429/5xx => backoff 0.5,1,2,4,8s, max 5 retries | 401 => refresh once
        CLI->>Raw: append page exactly as received
    end
    CLI->>CLI: validate each record with Pydantic -> valid / rejects (+ reason)
    rect rgb(235,245,235)
    Note over CLI,PG: ONE transaction
    CLI->>PG: DELETE+INSERT stg_orders (this run's valid rows)
    CLI->>PG: INSERT stg_api_rejects (raw JSON + error)
    CLI->>PG: INSERT ... ON CONFLICT (order_id) DO UPDATE  (stg_orders -> orders)
    CLI->>PG: advance watermark to max(updated_at) loaded
    end
    CLI->>PG: UPDATE etl_run_log (success|failed, extracted/loaded/rejected, watermark_after)
```

Failure semantics: any error (e.g. still failing after 5 retries) rolls the load back, leaves the
watermark where it was, marks the run `failed` in `etl_run_log`, logs
`GET /orders failed after 5 retries (last error: HTTP 503)` and exits with code 1. The next run
starts from the same watermark, so nothing is missed.

## Design decisions

| Concern | Decision |
|---|---|
| No missed orders | Watermark filter is **inclusive** (`updated_since` = `>=`). The boundary record is re-fetched on purpose (e.g. the incremental demo pulls 9 rows for 8 changes). |
| No duplicate orders | Upsert on the primary key; `WHERE EXCLUDED.updated_at >= orders.updated_at` so a stale copy can never overwrite a newer row. Re-runs are harmless. |
| Watermark safety | Moves only inside the same transaction as the upsert, only forward, only to the max `updated_at` of rows actually loaded. |
| Auth | Client-credentials; token refreshed 60 s before its 15-minute expiry and once on any 401. Client ID/secret come from `.env` / environment via `${API_CLIENT_ID}` references in `config.yaml`; `.env` is git-ignored. |
| Rate limit | Sliding-window limiter (60/min) in the client; if the server still sends 429 its `Retry-After` is honoured. |
| Schema change | `channel` is an optional column (`NULL` for old rows). Unknown fields are ignored by the model but preserved in the JSONL files and in `orders.raw` (JSONB), and logged as a warning, so a new field never breaks a run. |
| Bad records | Pydantic failures go to `stg_api_rejects` (raw JSON + error text); the run continues. |
| Reuse of Day 1 | `../common` (`de_common`): run-ID logging, YAML config with `${ENV}` expansion, `.env` loader. Day 1 imports the same code. Reject-don't-raise validation is the same pattern as Day 1. |

## Layout

```
sql/001_ddl.sql          DDL: etl_watermark, etl_run_log, stg_api_rejects, stg_/orders, stg_/customers
src/retail_etl/          auth, client (retry/pagination/rate limit), landing, validation, db, pipeline, cli
src/mock_api/            stdlib mock API: OAuth, pagination, 429/500 injection, admin endpoints
tests/                   mocked-HTTP tests (pagination, token refresh, retry) + validation + DB integration
scripts/demo.sh          scripted demo -> logs/sample_run.log
```

## Handy queries for the demo

```sql
select * from etl_watermark;
select run_id, entity, status, records_extracted, records_loaded, records_rejected,
       watermark_before, watermark_after from etl_run_log order by started_at;
select entity, error, raw_json from stg_api_rejects;
select order_id, status, channel from orders where channel is not null;
```
(`docker exec -it retailco-pg psql -U retail -d retailco`)

Not done: async extraction stretch (httpx/asyncio).
