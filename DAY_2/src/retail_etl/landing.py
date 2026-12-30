"""Land raw API responses as JSON Lines: raw/api/<entity>/dt=<date>/<run_id>.jsonl

One file per run, one JSON object per line, written exactly as received (before validation), so any
load can be replayed and schema changes are never lost.
"""

import json
import logging
from datetime import date
from pathlib import Path

log = logging.getLogger("retail_etl.landing")


class RawLanding:
    def __init__(self, raw_dir: str | Path, entity: str, run_id: str, run_date: date):
        folder = Path(raw_dir) / entity / f"dt={run_date.isoformat()}"
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / f"{run_id}.jsonl"
        self._fh = self.path.open("w", encoding="utf-8")
        self.count = 0

    def write_page(self, records: list[dict]) -> None:
        for rec in records:
            self._fh.write(json.dumps(rec, separators=(",", ":"), ensure_ascii=False) + "\n")
        self._fh.flush()
        self.count += len(records)

    def close(self) -> None:
        self._fh.close()
        log.info("raw landed | path=%s records=%d", self.path, self.count)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def read_jsonl(path: str | Path) -> list[dict]:
    with Path(path).open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]
