"""Writers: partitioned Parquet for clean rows, a flat file for rejects.

Two properties matter here.

IDEMPOTENCY. Running the pipeline twice for the same date must leave the output
exactly as one run would. Append cannot do that. Strategy: stream rows into a
staging area during the run, and only at the very end *replace* each target
partition (delete, then move the finished file in). A re-run therefore swaps
the partition rather than adding to it, and a run that crashes half-way leaves
the previous output untouched.

CHUNKING. Rows arrive chunk by chunk; one open ParquetWriter per partition
appends row groups, so the whole dataset is never in memory.
"""

import logging
import os
import shutil
from datetime import date
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

log = logging.getLogger("pipeline.writers")

CLEAN_SCHEMA = pa.schema(
    [
        ("order_id", pa.string()),
        ("order_line_id", pa.string()),
        ("order_date", pa.date32()),
        ("order_ts_utc", pa.timestamp("us", tz="UTC")),
        ("store_id", pa.string()),
        ("country_code", pa.string()),
        ("sku", pa.string()),
        ("quantity", pa.int64()),
        ("unit_price", pa.float64()),
        ("source", pa.string()),
    ]
)

REJECT_COLUMNS = [f.name for f in CLEAN_SCHEMA] + ["reject_reason"]


def add_partition_columns(df: pd.DataFrame, business_date: date) -> pd.DataFrame:
    """Add the two columns we partition on.

    dt comes from the row's own business date, not from the CLI argument: a
    late-arriving file could legitimately contain rows for another day, and
    they belong in that day's partition.
    """
    df = df.copy()
    df["country"] = df["country_code"]
    if "order_date" in df.columns and pd.api.types.is_datetime64_any_dtype(df["order_date"]):
        df["dt"] = df["order_date"].dt.strftime("%Y-%m-%d")
    else:
        df["dt"] = business_date.isoformat()
    df["dt"] = df["dt"].fillna(business_date.isoformat())
    return df


def _assert_inside(child: Path, parent: Path) -> None:
    """Refuse to delete anything outside the configured output root.

    Partition paths are built from DATA values (country codes, dates); a
    malformed country of '../..' must never reach rmtree.
    """
    child, parent = child.resolve(), parent.resolve()
    if not child.is_relative_to(parent):
        raise ValueError(f"refusing to touch {child}: outside {parent}")


def _to_arrow(df: pd.DataFrame) -> pa.Table:
    df = df[[f.name for f in CLEAN_SCHEMA]].copy()
    df["order_date"] = df["order_date"].dt.date
    return pa.Table.from_pandas(df, schema=CLEAN_SCHEMA, preserve_index=False, safe=False)


class CleanWriter:
    """Streaming, atomic-per-partition Parquet writer. Use as a context manager."""

    def __init__(self, cfg: dict, business_date: date):
        self.root = Path(cfg["paths"]["output_clean"])
        self.part_cols = cfg["output"]["partition_by"]
        self.compression = cfg["output"].get("compression", "snappy")
        self.business_date = business_date
        self.staging = self.root / "_staging"
        self._writers: dict[Path, pq.ParquetWriter] = {}
        self._rows: dict[Path, int] = {}

    def __enter__(self) -> "CleanWriter":
        _assert_inside(self.staging, self.root)
        shutil.rmtree(self.staging, ignore_errors=True)  # leftovers of a crashed run
        self.staging.mkdir(parents=True, exist_ok=True)
        return self

    def write(self, df: pd.DataFrame) -> None:
        if df.empty:
            return
        df = add_partition_columns(df, self.business_date)
        for keys, group in df.groupby(self.part_cols, dropna=False):
            keys = keys if isinstance(keys, tuple) else (keys,)
            rel = Path(*(f"{c}={v}" for c, v in zip(self.part_cols, keys)))
            _assert_inside(self.root / rel, self.root)
            if rel not in self._writers:
                tmp = self.staging / rel / "sales.parquet"
                tmp.parent.mkdir(parents=True, exist_ok=True)
                self._writers[rel] = pq.ParquetWriter(tmp, CLEAN_SCHEMA, compression=self.compression)
                self._rows[rel] = 0
            self._writers[rel].write_table(_to_arrow(group))
            self._rows[rel] += len(group)

    def __exit__(self, exc_type, exc, tb) -> None:
        for w in self._writers.values():
            w.close()
        if exc_type is not None:
            log.error("run failed - discarding staged output, existing partitions untouched")
            shutil.rmtree(self.staging, ignore_errors=True)
            return
        # Commit: swap each finished partition in.
        for rel in self._writers:
            final_dir = self.root / rel
            if final_dir.exists():
                log.info("overwriting existing partition | path=%s", final_dir)
                shutil.rmtree(final_dir)
            final_dir.mkdir(parents=True)
            os.replace(self.staging / rel / "sales.parquet", final_dir / "sales.parquet")
            log.info("wrote partition | path=%s rows=%d", final_dir, self._rows[rel])
        shutil.rmtree(self.staging, ignore_errors=True)

    @property
    def rows(self) -> int:
        return sum(self._rows.values())

    @property
    def partitions(self) -> int:
        return len(self._rows)


class RejectWriter:
    """Appends rejected rows to output/rejected/dt=<run date>/rejects.<fmt>.

    Filed by RUN date, not row date: a row can be rejected precisely because
    its own date is unusable. Written to a temp file and swapped in on success.
    """

    def __init__(self, cfg: dict, business_date: date):
        self.root = Path(cfg["paths"]["output_rejected"])
        self.fmt = cfg["output"].get("rejected_format", "csv")
        if self.fmt != "csv":
            raise ValueError("only csv rejects are supported")
        self.dir = self.root / f"dt={business_date.isoformat()}"
        _assert_inside(self.dir, self.root)
        self.final = self.dir / f"rejects.{self.fmt}"
        self.tmp = self.root / f"_rejects_{business_date.isoformat()}.tmp"
        self.rows = 0

    def __enter__(self) -> "RejectWriter":
        self.root.mkdir(parents=True, exist_ok=True)
        # always write the header, so a run with zero rejects still yields a valid file
        pd.DataFrame(columns=REJECT_COLUMNS).to_csv(self.tmp, index=False)
        return self

    def write(self, df: pd.DataFrame) -> None:
        if df.empty:
            return
        df = df.reindex(columns=REJECT_COLUMNS).copy()
        if pd.api.types.is_datetime64_any_dtype(df["order_date"]):
            df["order_date"] = df["order_date"].dt.strftime("%Y-%m-%d")
        df["order_ts_utc"] = pd.to_datetime(df["order_ts_utc"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        df.to_csv(self.tmp, mode="a", header=False, index=False)
        self.rows += len(df)

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            self.tmp.unlink(missing_ok=True)
            return
        shutil.rmtree(self.dir, ignore_errors=True)
        self.dir.mkdir(parents=True)
        os.replace(self.tmp, self.final)
        log.info("wrote rejects | path=%s rows=%d", self.final, self.rows)
