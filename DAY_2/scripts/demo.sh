#!/usr/bin/env bash
# End-to-end demo: fresh DB + fresh mock API -> full load -> incremental -> schema change -> no-op.
# Usage: bash scripts/demo.sh        (needs docker; run from DAY_2/)
set -euo pipefail
cd "$(dirname "$0")/.."
PSQL="docker exec retailco-pg psql -U retail -d retailco"
API=http://127.0.0.1:8099

docker compose --env-file .env down -v >/dev/null 2>&1 || true
docker compose --env-file .env up -d --wait >/dev/null
[ -f .mock.pid ] && kill "$(cat .mock.pid)" 2>/dev/null || true; sleep 1
MOCK_ERROR_RATE=0.30 .venv/bin/python -m mock_api >/dev/null 2>&1 &   # 30% HTTP 500s so retries are visible
echo $! > .mock.pid
sleep 2
trap 'kill "$(cat .mock.pid)" 2>/dev/null || true; rm -f .mock.pid' EXIT
show() { $PSQL -c "select entity, last_updated_at from etl_watermark order by 1" \
               -c "select run_id, entity, status, records_extracted ext, records_loaded loaded, records_rejected rej, watermark_before, watermark_after from etl_run_log order by started_at"; }

echo "=== 1. FULL LOAD (no watermark yet) ==="
uv run python -m retail_etl; show

echo; echo "=== 2. API changes: 5 new orders, 3 updated orders ==="
curl -s -X POST $API/admin/simulate -d '{"new_orders":5,"update_orders":3}'; echo
echo "=== 2b. INCREMENTAL RUN: only new/changed orders are pulled ==="
uv run python -m retail_etl --entity orders; show

echo; echo "=== 3. SCHEMA CHANGE: API starts sending a new 'channel' field ==="
curl -s -X POST $API/admin/schema -d '{"channel":true}'; echo
curl -s -X POST $API/admin/simulate -d '{"new_orders":4,"update_orders":2}'; echo
uv run python -m retail_etl --entity orders
$PSQL -c "select order_id, status, channel from orders where channel is not null order by updated_at desc limit 5"

echo; echo "=== 4. RE-RUN with nothing new: no duplicates, watermark stays ==="
uv run python -m retail_etl --entity orders
$PSQL -c "select count(*) orders, count(distinct order_id) distinct_orders from orders" -c "select entity, error from stg_api_rejects order by reject_id limit 3"
show
echo; echo "=== API fault counters ==="; curl -s $API/admin/state; echo
