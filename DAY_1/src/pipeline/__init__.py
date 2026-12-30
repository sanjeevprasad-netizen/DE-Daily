"""RetailCo daily sales ingestion pipeline."""

import logging

from pipeline.cli import parse_args
from pipeline.config import ConfigError, load_config
from de_common.logging_setup import new_run_id, setup_logging
from pipeline.readers import iter_chunks, read_store_master
from pipeline.validation import validate
from pipeline.writers import CleanWriter, RejectWriter

log = logging.getLogger("pipeline")


def run(cfg: dict, business_date) -> dict:
    """Execute one pipeline run. Returns counts, for tests and for logging.

    Streams chunk by chunk: read -> validate -> write, so memory stays bounded.
    """
    date_compact = business_date.strftime("%Y%m%d")
    stores = read_store_master(cfg)
    read = 0

    with CleanWriter(cfg, business_date) as clean, RejectWriter(cfg, business_date) as rejects:
        for rows, pre_rejects in iter_chunks(cfg, date_compact):
            valid, rejected = validate(rows, cfg, stores, business_date)
            clean.write(valid)
            rejects.write(rejected)
            rejects.write(pre_rejects)
            read += len(rows) + len(pre_rejects)

    stats = {
        "read": read,
        "written": clean.rows,
        "rejected": rejects.rows,
        "partitions": clean.partitions,
    }
    log.info(
        "ROW COUNTS | read=%d written=%d rejected=%d partitions=%d",
        stats["read"], stats["written"], stats["rejected"], stats["partitions"],
    )
    return stats


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    run_id = new_run_id()
    setup_logging(run_id, args.log_level)

    log.info("pipeline start | date=%s config=%s", args.date, args.config)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        log.error("config error: %s", exc)
        return 2

    try:
        run(cfg, args.date)
    except FileNotFoundError as exc:
        log.error("input file missing: %s", exc)
        return 3

    log.info("pipeline end | status=ok")
    return 0
