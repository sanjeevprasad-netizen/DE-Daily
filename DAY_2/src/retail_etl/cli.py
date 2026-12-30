"""CLI: python -m retail_etl [--entity orders|customers|all] [--config config.yaml]"""

import argparse
import logging
import sys

from de_common import ConfigError, load_dotenv, load_yaml, new_run_id, setup_logging

from retail_etl import db
from retail_etl.auth import AuthError, TokenManager
from retail_etl.client import ApiClient
from retail_etl.models import ENTITIES
from retail_etl.pipeline import run_entity

log = logging.getLogger("retail_etl")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="retail_etl", description="Incremental RetailCo API -> PostgreSQL load")
    p.add_argument("--entity", choices=[*ENTITIES, "all"], default="all")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--init-db", action="store_true", help="apply sql/001_ddl.sql before running")
    p.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    run_id = new_run_id()
    setup_logging(run_id, args.log_level)
    load_dotenv()
    try:
        cfg = load_yaml(args.config)
    except ConfigError as exc:
        log.error("config error: %s", exc)
        return 2

    api = cfg["api"]
    tokens = TokenManager(api["base_url"].rstrip("/") + api["token_path"], api["client_id"],
                          api["client_secret"], margin_seconds=api["token_refresh_margin_seconds"],
                          timeout=api["timeout_seconds"])
    r = api["retry"]
    client = ApiClient(api["base_url"], tokens, page_size=api["page_size"], timeout=api["timeout_seconds"],
                       rate_limit_per_minute=api["rate_limit_per_minute"], max_retries=r["max_retries"],
                       base_delay=r["base_delay_seconds"], max_delay=r["max_delay_seconds"])
    try:
        conn = db.connect(cfg["database"])
    except Exception as exc:  # noqa: BLE001
        log.error("cannot connect to PostgreSQL: %s", exc)
        return 3
    if args.init_db:
        db.apply_ddl(conn, "sql/001_ddl.sql")

    names = list(ENTITIES) if args.entity == "all" else [args.entity]
    log.info("run start | entities=%s", names)
    results = []
    try:
        for name in names:
            results.append(run_entity(cfg, conn, client, name, run_id))
    except AuthError as exc:
        log.error("authentication failed: %s", exc)
        return 4
    finally:
        conn.close()

    failed = [x for x in results if x.status != "success"]
    log.info("run end | %s", ", ".join(f"{x.entity}={x.status}" for x in results))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
