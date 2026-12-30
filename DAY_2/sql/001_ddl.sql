-- RetailCo Day 2 DDL. Idempotent (IF NOT EXISTS); also run automatically by docker-compose on first start.

-- Control table: one watermark per entity = last updated_at successfully loaded.
CREATE TABLE IF NOT EXISTS etl_watermark (
    entity          TEXT PRIMARY KEY,
    last_updated_at TIMESTAMPTZ NOT NULL,
    updated_by_run  TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per run per entity.
CREATE TABLE IF NOT EXISTS etl_run_log (
    run_id             TEXT NOT NULL,
    entity             TEXT NOT NULL,
    started_at         TIMESTAMPTZ NOT NULL,
    ended_at           TIMESTAMPTZ,
    records_extracted  INTEGER NOT NULL DEFAULT 0,
    records_loaded     INTEGER NOT NULL DEFAULT 0,
    records_rejected   INTEGER NOT NULL DEFAULT 0,
    watermark_before   TIMESTAMPTZ,
    watermark_after    TIMESTAMPTZ,
    status             TEXT NOT NULL CHECK (status IN ('running','success','failed')),
    error_message      TEXT,
    PRIMARY KEY (run_id, entity)
);

-- Records that failed the Pydantic schema: raw JSON + why.
CREATE TABLE IF NOT EXISTS stg_api_rejects (
    reject_id    BIGSERIAL PRIMARY KEY,
    run_id       TEXT NOT NULL,
    entity       TEXT NOT NULL,
    raw_json     JSONB NOT NULL,
    error        TEXT NOT NULL,
    rejected_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------- orders ----------------
CREATE TABLE IF NOT EXISTS stg_orders (
    run_id        TEXT NOT NULL,
    order_id      BIGINT NOT NULL,
    customer_id   BIGINT NOT NULL,
    status        TEXT NOT NULL,
    total_amount  NUMERIC(12,2) NOT NULL,
    currency      CHAR(3) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL,
    channel       TEXT,                 -- added by the API mid-day; nullable so old rows/payloads still load
    raw           JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_stg_orders_run ON stg_orders (run_id);

CREATE TABLE IF NOT EXISTS orders (
    order_id      BIGINT PRIMARY KEY,
    customer_id   BIGINT NOT NULL,
    status        TEXT NOT NULL,
    total_amount  NUMERIC(12,2) NOT NULL CHECK (total_amount >= 0),
    currency      CHAR(3) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL,
    channel       TEXT,
    raw           JSONB NOT NULL,       -- full payload: unknown future fields are never lost
    loaded_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_orders_updated_at ON orders (updated_at);

-- ---------------- customers ----------------
CREATE TABLE IF NOT EXISTS stg_customers (
    run_id        TEXT NOT NULL,
    customer_id   BIGINT NOT NULL,
    name          TEXT NOT NULL,
    email         TEXT,
    city          TEXT,
    created_at    TIMESTAMPTZ NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL,
    raw           JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_stg_customers_run ON stg_customers (run_id);

CREATE TABLE IF NOT EXISTS customers (
    customer_id   BIGINT PRIMARY KEY,
    name          TEXT NOT NULL,
    email         TEXT,
    city          TEXT,
    created_at    TIMESTAMPTZ NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL,
    raw           JSONB NOT NULL,
    loaded_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_customers_updated_at ON customers (updated_at);
