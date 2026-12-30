"""Integration tests against the docker PostgreSQL, in a throwaway database. Skipped if it is down."""
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest
from de_common import load_dotenv, load_yaml

from retail_etl import db
from retail_etl.client import ExtractionError
from retail_etl.models import ENTITIES
from retail_etl.pipeline import run_entity
from retail_etl.validation import validate_records

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@pytest.fixture
def conn():
    name = f"etl_test_{uuid.uuid4().hex[:8]}"
    try:
        admin = psycopg.connect(host=os.environ.get("PG_HOST", "127.0.0.1"), port=int(os.environ.get("PG_PORT", 5433)),
                                dbname="postgres", user=os.environ["PG_USER"], password=os.environ["PG_PASSWORD"],
                                autocommit=True, connect_timeout=2)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL not available: {exc}")
    admin.execute(f"CREATE DATABASE {name}")
    c = db.connect({"host": os.environ.get("PG_HOST", "127.0.0.1"), "port": os.environ.get("PG_PORT", 5433),
                    "dbname": name, "user": os.environ["PG_USER"], "password": os.environ["PG_PASSWORD"]})
    db.apply_ddl(c, ROOT / "sql" / "001_ddl.sql")
    yield c
    c.close()
    admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    admin.close()


def rec(i, ts, **kw):
    return {"order_id": i, "customer_id": 1, "status": "paid", "total_amount": "5.00", "currency": "INR",
            "created_at": "2026-12-01T00:00:00Z", "updated_at": ts, **kw}


def load(conn, records, run="r1", wm=True):
    ent = ENTITIES["orders"]
    valid, rejects = validate_records(ent, records)
    newest = max((v["updated_at"] for v in valid), default=None)
    return db.load_batch(conn, ent, run, valid, rejects, newest if wm else None)


def test_upsert_is_idempotent_and_updates_in_place(conn):
    load(conn, [rec(1, "2026-12-02T00:00:00Z"), rec(2, "2026-12-02T00:00:00Z")], "r1")
    load(conn, [rec(1, "2026-12-02T00:00:00Z"), rec(2, "2026-12-02T00:00:00Z")], "r2")   # same data again
    assert conn.execute("select count(*) from orders").fetchone()[0] == 2                # no duplicates
    load(conn, [rec(1, "2026-12-03T00:00:00Z", status="shipped")], "r3")                 # changed order
    assert conn.execute("select status from orders where order_id=1").fetchone()[0] == "shipped"


def test_stale_copy_never_overwrites_newer_row(conn):
    load(conn, [rec(1, "2026-12-05T00:00:00Z", status="delivered")], "r1")
    load(conn, [rec(1, "2026-12-01T00:00:00Z", status="placed")], "r2")
    assert conn.execute("select status from orders where order_id=1").fetchone()[0] == "delivered"


def test_watermark_only_moves_forward_and_rejects_are_stored(conn):
    load(conn, [rec(1, "2026-12-02T00:00:00Z"), rec(2, "2026-12-03T00:00:00Z", total_amount="N/A")], "r1")
    wm = db.get_watermark(conn, "orders")
    assert wm == datetime(2026, 12, 2, tzinfo=timezone.utc)
    load(conn, [rec(3, "2026-12-01T00:00:00Z")], "r2")                     # older data must not move it back
    assert db.get_watermark(conn, "orders") == wm
    err = conn.execute("select error, raw_json->>'order_id' from stg_api_rejects").fetchall()
    assert err and err[0][1] == "2"


def test_failed_load_rolls_back_everything_including_watermark(conn):
    load(conn, [rec(1, "2026-12-02T00:00:00Z")], "r1")
    wm = db.get_watermark(conn, "orders")
    ent = ENTITIES["orders"]
    valid, _ = validate_records(ent, [rec(9, "2026-12-09T00:00:00Z")])
    valid[0]["total_amount"] = -5                     # violates the CHECK constraint -> insert fails
    with pytest.raises(psycopg.errors.CheckViolation):
        db.load_batch(conn, ent, "r2", valid, [], valid[0]["updated_at"])
    assert db.get_watermark(conn, "orders") == wm
    assert conn.execute("select count(*) from orders").fetchone()[0] == 1


class FakeClient:
    def __init__(self, pages=None, error=None):
        self.pages, self.error = pages or [], error

    def paginate(self, path, params=None):
        if self.error:
            raise self.error
        yield from self.pages


def cfg(tmp_path):
    c = load_yaml(ROOT / "config.yaml")
    c["paths"]["raw_dir"] = str(tmp_path / "raw")
    return c


def test_run_entity_success_logs_run_and_lands_jsonl(conn, tmp_path):
    client = FakeClient([[rec(1, "2026-12-02T00:00:00Z"), rec(2, "2026-12-03T00:00:00Z", channel="app")]])
    res = run_entity(cfg(tmp_path), conn, client, "orders", "runA")
    assert (res.status, res.extracted, res.loaded, res.rejected) == ("success", 2, 2, 0)
    row = conn.execute("select status, records_extracted, records_loaded, watermark_after from etl_run_log").fetchone()
    assert row[:3] == ("success", 2, 2) and row[3] == datetime(2026, 12, 3, tzinfo=timezone.utc)
    files = list((tmp_path / "raw" / "orders").rglob("runA.jsonl"))
    assert len(files) == 1 and len(files[0].read_text().splitlines()) == 2


def test_run_entity_extraction_failure_keeps_watermark_and_is_logged(conn, tmp_path):
    run_entity(cfg(tmp_path), conn, FakeClient([[rec(1, "2026-12-02T00:00:00Z")]]), "orders", "ok")
    wm = db.get_watermark(conn, "orders")
    res = run_entity(cfg(tmp_path), conn, FakeClient(error=ExtractionError("boom after 5 retries")), "orders", "bad")
    assert res.status == "failed"
    assert db.get_watermark(conn, "orders") == wm
    status, err = conn.execute("select status, error_message from etl_run_log where run_id='bad'").fetchone()
    assert status == "failed" and "boom" in err
