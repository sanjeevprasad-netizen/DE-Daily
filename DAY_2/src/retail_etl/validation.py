"""Schema validation: split raw API records into valid rows and rejects (never raise per record).

Same philosophy as Day 1: a bad record is quarantined with a reason, the run carries on.
"""

import logging
from typing import Any

from pydantic import ValidationError

from retail_etl.models import Entity

log = logging.getLogger("retail_etl.validation")


def format_error(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or '<record>'}: {e['msg']}" for e in exc.errors()
    )


def validate_records(entity: Entity, records: list[dict]) -> tuple[list[dict[str, Any]], list[tuple[dict, str]]]:
    """Return (valid, rejects).

    valid   -> dicts of typed column values + 'raw' (the original payload)
    rejects -> (raw_payload, error_text)
    A record with the same key twice in one batch keeps only the newest updated_at.
    """
    valid: dict[Any, dict] = {}
    rejects: list[tuple[dict, str]] = []
    known = set(entity.model.model_fields)
    unknown_seen: set[str] = set()

    for raw in records:
        if not isinstance(raw, dict):
            rejects.append(({"value": raw}, "record is not a JSON object"))
            continue
        unknown_seen |= set(raw) - known
        try:
            obj = entity.model.model_validate(raw)
        except ValidationError as exc:
            rejects.append((raw, format_error(exc)))
            continue
        row = obj.model_dump()
        row["raw"] = raw
        key = row[entity.key]
        if key not in valid or row["updated_at"] >= valid[key]["updated_at"]:
            valid[key] = row

    if unknown_seen:
        # schema drift: tolerated, preserved in `raw`, but worth a human look
        log.warning("unknown fields in API payload (kept in raw, not modelled) | entity=%s fields=%s",
                    entity.name, sorted(unknown_seen))
    return list(valid.values()), rejects
