"""Orchestration of one run for one entity.

extract (paginate, land raw JSONL) -> validate (Pydantic) -> one DB transaction:
stage + rejects + upsert + advance watermark -> run log row.
"""

import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone

from retail_etl import db
from retail_etl.client import ApiClient, ExtractionError
from retail_etl.landing import RawLanding
from retail_etl.models import ENTITIES
from retail_etl.validation import validate_records

log = logging.getLogger("retail_etl.pipeline")


@dataclass
class RunResult:
    entity: str
    status: str
    extracted: int = 0
    loaded: int = 0
    rejected: int = 0
    watermark_before: datetime | None = None
    watermark_after: datetime | None = None
    error: str | None = None


def run_entity(cfg: dict, conn, client: ApiClient, entity_name: str, run_id: str,
               run_date: date | None = None) -> RunResult:
    entity = ENTITIES[entity_name]
    run_date = run_date or datetime.now(timezone.utc).date()
    initial = datetime.fromisoformat(cfg["initial_watermark"])
    wm_before = db.get_watermark(conn, entity_name) or initial
    res = RunResult(entity_name, "running", watermark_before=wm_before)

    db.start_run(conn, run_id, entity_name, datetime.now(timezone.utc), wm_before)
    log.info("start | entity=%s watermark=%s", entity_name, wm_before.isoformat())
    try:
        records: list[dict] = []
        with RawLanding(cfg["paths"]["raw_dir"], entity_name, run_id, run_date) as landing:
            # inclusive (>=) so records sharing the watermark timestamp are never skipped;
            # the idempotent upsert makes the overlap harmless
            for page in client.paginate(cfg["entities"][entity_name]["endpoint"],
                                        {"updated_since": wm_before.isoformat()}):
                landing.write_page(page)
                records.extend(page)
        res.extracted = len(records)

        valid, rejects = validate_records(entity, records)
        res.rejected = len(rejects)
        newest = max((r["updated_at"] for r in valid), default=None)
        new_wm = newest if newest and newest > wm_before else None

        res.loaded = db.load_batch(conn, entity, run_id, valid, rejects, new_wm)
        res.watermark_after = new_wm or wm_before
        res.status = "success"
    except Exception as exc:  # noqa: BLE001 - we must record any failure in the run log
        res.status, res.error = "failed", f"{type(exc).__name__}: {exc}"
        res.watermark_after = wm_before  # unchanged: load transaction rolled back
        if isinstance(exc, ExtractionError):
            log.error("extraction failed - watermark NOT advanced | %s", exc)
        else:
            log.exception("run failed - watermark NOT advanced")
    finally:
        db.finish_run(conn, run_id, entity_name, status=res.status, extracted=res.extracted,
                      loaded=res.loaded, rejected=res.rejected, wm_after=res.watermark_after,
                      error=res.error)
    log.info("end | entity=%s status=%s extracted=%d loaded=%d rejected=%d watermark %s -> %s",
             entity_name, res.status, res.extracted, res.loaded, res.rejected,
             wm_before.isoformat(), res.watermark_after.isoformat() if res.watermark_after else None)
    return res
