"""PostgreSQL access: control tables, staging load, upsert. All SQL lives here."""

import logging
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from retail_etl.models import Entity

log = logging.getLogger("retail_etl.db")


def connect(db_cfg: dict) -> psycopg.Connection:
    return psycopg.connect(
        host=db_cfg["host"], port=int(db_cfg["port"]), dbname=db_cfg["dbname"],
        user=db_cfg["user"], password=db_cfg["password"],
        autocommit=True,  # so every `with conn.transaction()` is a real, committed transaction
    )


def apply_ddl(conn: psycopg.Connection, ddl_path: str | Path) -> None:
    with conn.transaction():
        conn.execute(Path(ddl_path).read_text(encoding="utf-8"))


def get_watermark(conn, entity: str) -> datetime | None:
    row = conn.execute("SELECT last_updated_at FROM etl_watermark WHERE entity = %s", (entity,)).fetchone()
    return row[0] if row else None


def start_run(conn, run_id: str, entity: str, started_at: datetime, wm_before: datetime) -> None:
    with conn.transaction():
        conn.execute(
            "INSERT INTO etl_run_log (run_id, entity, started_at, watermark_before, status)"
            " VALUES (%s,%s,%s,%s,'running')", (run_id, entity, started_at, wm_before))


def finish_run(conn, run_id: str, entity: str, *, status: str, extracted: int, loaded: int,
               rejected: int, wm_after: datetime | None, error: str | None = None) -> None:
    with conn.transaction():
        conn.execute(
            "UPDATE etl_run_log SET ended_at = now(), status=%s, records_extracted=%s, records_loaded=%s,"
            " records_rejected=%s, watermark_after=%s, error_message=%s WHERE run_id=%s AND entity=%s",
            (status, extracted, loaded, rejected, wm_after, error, run_id, entity))


def load_batch(conn, entity: Entity, run_id: str, valid: list[dict], rejects: list[tuple[dict, str]],
               new_watermark: datetime | None) -> int:
    """Stage, upsert, record rejects and advance the watermark - ONE transaction.

    If anything fails everything rolls back, so the watermark can never move past data that was
    not loaded. Returns the number of rows inserted or updated in the target table.
    """
    cols = entity.columns
    with conn.transaction():
        # staging is a per-run workspace: clear this entity's previous contents
        conn.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(entity.staging)))

        if valid:
            insert = sql.SQL("INSERT INTO {} (run_id, {}, raw) VALUES ({})").format(
                sql.Identifier(entity.staging),
                sql.SQL(", ").join(map(sql.Identifier, cols)),
                sql.SQL(", ").join(sql.Placeholder() for _ in range(len(cols) + 2)),
            )
            with conn.cursor() as cur:
                cur.executemany(insert, [
                    [run_id, *[r[c] for c in cols], Jsonb(r["raw"])] for r in valid])

        if rejects:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO stg_api_rejects (run_id, entity, raw_json, error) VALUES (%s,%s,%s,%s)",
                    [(run_id, entity.name, Jsonb(raw), err) for raw, err in rejects])

        # Upsert: INSERT ... ON CONFLICT DO UPDATE. The WHERE guard stops an older copy of a
        # record from overwriting a newer one (re-runs and overlapping windows are harmless).
        col_ids = sql.SQL(", ").join(map(sql.Identifier, cols))
        updates = sql.SQL(", ").join(
            sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(c)) for c in cols if c != entity.key)
        upsert = sql.SQL(
            "INSERT INTO {t} ({cols}, raw) SELECT {cols}, raw FROM {s} WHERE run_id = %s "
            "ON CONFLICT ({k}) DO UPDATE SET {upd}, raw = EXCLUDED.raw, loaded_at = now() "
            "WHERE EXCLUDED.updated_at >= {t}.updated_at"
        ).format(t=sql.Identifier(entity.table), s=sql.Identifier(entity.staging), cols=col_ids,
                 k=sql.Identifier(entity.key), upd=updates)
        loaded = conn.execute(upsert, (run_id,)).rowcount

        if new_watermark is not None:
            conn.execute(
                "INSERT INTO etl_watermark (entity, last_updated_at, updated_by_run) VALUES (%s,%s,%s)"
                " ON CONFLICT (entity) DO UPDATE SET last_updated_at = EXCLUDED.last_updated_at,"
                " updated_by_run = EXCLUDED.updated_by_run, updated_at = now()"
                " WHERE EXCLUDED.last_updated_at > etl_watermark.last_updated_at",
                (entity.name, new_watermark, run_id))
    return loaded
