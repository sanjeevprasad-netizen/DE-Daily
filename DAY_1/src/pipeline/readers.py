"""Readers: three source shapes in, one contract-shaped DataFrame out.

Each reader does exactly two things:
  1. get the rows out of the file
  2. rename them to the contract column names (README section 2)

Everything else -- type coercion, date normalisation, validation -- happens
downstream. A reader that also validates is a reader you cannot test alone.
"""

import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pandas as pd

log = logging.getLogger("pipeline.readers")

# The output column order, straight from README section 2.
CONTRACT_COLUMNS = [
    "order_id",
    "order_line_id",
    "order_date",
    "order_ts_utc",
    "store_id",
    "country_code",
    "sku",
    "quantity",
    "unit_price",
]

# Columns that must NEVER be type-inferred: leading zeros and overflow live here.
ID_COLUMNS = ["OrderID", "LineNo", "StoreCode", "SKU", "Country"]


# ---------------------------------------------------------------------------
# store master (a lookup, not a source of rows)
# ---------------------------------------------------------------------------
def read_store_master(cfg: dict) -> set[str]:
    """Return the set of valid store IDs.

    A set, not a DataFrame: the only question we ask is "is this id present?",
    and set membership is O(1). Using a merge here would risk a fan-out if the
    master ever contained duplicate codes.
    """
    path = Path(cfg["paths"]["store_master"])
    # dtype=str or '0012' silently becomes the integer 12 and the lookup breaks.
    if path.suffix.lower() in (".xlsx", ".xls"):
        df = pd.read_excel(path, dtype=str, sheet_name=cfg["paths"].get("store_master_sheet", 0))
    else:
        df = pd.read_csv(path, dtype=str)
    stores = set(df["StoreCode"].str.strip())
    log.info("store master loaded | path=%s stores=%d", path, len(stores))
    return stores


# ---------------------------------------------------------------------------
# India - flat CSV
# ---------------------------------------------------------------------------
def iter_india_csv(path: Path, cfg: dict) -> Iterator[pd.DataFrame]:
    """Yield the India CSV as contract-shaped chunks.

    chunksize makes read_csv return an iterator of DataFrames of at most
    run.chunk_size rows, so memory is bounded by the chunk, not the file --
    the CSV may be bigger than RAM.
    """
    src = cfg["sources"]["india"]
    chunk_size = cfg["run"]["chunk_size"]

    reader = pd.read_csv(
        path,
        encoding=src.get("encoding", "utf-8"),
        # Force every ID column to string. pandas would infer StoreCode as
        # int64 and turn '0012' into 12 (README section 4.2).
        dtype={c: "string" for c in ID_COLUMNS},
        # 'NULL' and 'N/A' are plain strings in this file; without this a row
        # with no SKU passes the mandatory-field check (README section 4.3).
        na_values=src.get("na_values", []),
        keep_default_na=True,
        chunksize=chunk_size,
    )
    total = 0
    for i, chunk in enumerate(reader, start=1):
        total += len(chunk)
        log.info("india csv chunk | path=%s chunk=%d rows=%d", path.name, i, len(chunk))
        yield _prepare_india(chunk, src)
    log.info("india csv read | path=%s rows=%d chunk_size=%d", path, total, chunk_size)


def _prepare_india(df: pd.DataFrame, src: dict) -> pd.DataFrame:
    df = df.rename(columns=src["column_map"])
    # DD/MM/YYYY, declared explicitly. Letting pandas guess makes 01/12/2026
    # ambiguous (README section 4.1).
    df["order_date"] = pd.to_datetime(
        df["order_date"], format=src["date_format"], errors="coerce"
    )
    # The file only has a local date, no clock time, so there is no instant to
    # convert to UTC. Leave order_ts_utc null rather than invent a time.
    df["order_ts_utc"] = pd.NaT
    return _finalise(df, source_name="india")


# ---------------------------------------------------------------------------
# UAE - nested JSON
# ---------------------------------------------------------------------------
def read_uae_json(path: Path, cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read the UAE JSON into contract shape.

    Returns (line_rows, empty_order_rejects).

    The second value exists because of README section 3.4: json_normalize with
    record_path drops orders whose line_items array is empty. They never become
    rows, so validation downstream can never reject them -- they would just
    vanish. We detect them HERE, on the raw order objects, while they still
    exist.
    """
    src = cfg["sources"]["uae"]

    with path.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)

    orders = payload[src["root_key"]] if src.get("root_key") else payload
    log.info("uae json read | path=%s orders=%d", path, len(orders))

    # --- split BEFORE flattening -------------------------------------------
    with_lines = [o for o in orders if o.get("line_items")]
    without_lines = [o for o in orders if not o.get("line_items")]

    if without_lines:
        log.warning(
            "uae orders with no line items | count=%d ids=%s",
            len(without_lines),
            [o.get("order_id") for o in without_lines],
        )

    empty_rejects = pd.DataFrame(
        [
            {
                "order_id": o.get("order_id"),
                "order_line_id": None,
                "order_date": (o.get("order_date") or "")[:10] or None,
                "store_id": (o.get("store") or {}).get("id"),
                "country_code": o.get("country"),
                "sku": None,
                "quantity": None,
                "unit_price": None,
                "source": "uae",
                "reject_reason": "no_line_items",
            }
            for o in without_lines
        ]
    )

    if not with_lines:
        return _finalise(pd.DataFrame(columns=CONTRACT_COLUMNS), "uae"), empty_rejects

    # --- flatten -----------------------------------------------------------
    # record_path: the array that EXPLODES into one row per element.
    # meta:        order-level fields COPIED DOWN onto every one of those rows.
    # order_total is deliberately not in meta -- non-additive at line grain
    # (README section 3.2).
    df = pd.json_normalize(
        with_lines,
        record_path=src["record_path"],
        meta=src["meta_fields"],
    )

    df = df.rename(columns=src["column_map"])

    # The JSON has no line number. The array position IS the line id, so
    # number the rows within each order: 0, 1, 2...
    df["order_line_id"] = df.groupby("order_id").cumcount().astype("string")

    # ISO 8601 with an offset. utc=True normalises mixed offsets into one
    # tz-aware column; we then convert BACK to store-local time to recover the
    # business date we partition on (README section 4.4).
    ts_utc = pd.to_datetime(df["order_date"], format="ISO8601", utc=True)
    df["order_ts_utc"] = ts_utc  # the instant, in UTC (timestamps -> UTC)
    df["order_date"] = _business_date(
        ts_utc,
        countries=df["country_code"],
        tz_by_country=src.get("timezone_by_country", {}),
        default_tz=src.get("default_timezone", "UTC"),
    )

    return _finalise(df, source_name="uae"), empty_rejects


def _business_date(
    ts_utc: pd.Series,
    countries: pd.Series,
    tz_by_country: dict[str, str],
    default_tz: str = "UTC",
) -> pd.Series:
    """Local calendar date at the store, per country.

    One file carries more than one country, and they are in different zones
    (AE is UTC+4, SA is UTC+3). Converting everything with a single hard-coded
    timezone puts late-evening orders from the other country on the wrong date.
    The zone is therefore a config lookup keyed by country, not a constant.
    """
    out = pd.Series(pd.NaT, index=ts_utc.index, dtype="datetime64[ns]")
    for code in countries.dropna().unique():
        mask = countries == code
        tz = tz_by_country.get(code, default_tz)
        out[mask] = (
            ts_utc[mask].dt.tz_convert(tz).dt.tz_localize(None).dt.normalize()
        )
    return out


# ---------------------------------------------------------------------------
# shared tail
# ---------------------------------------------------------------------------
def _finalise(df: pd.DataFrame, source_name: str) -> pd.DataFrame:
    """Coerce numerics, add provenance, and enforce the contract columns."""
    for col in CONTRACT_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA

    # errors='coerce' turns junk into NaN rather than raising. The mandatory
    # -field check downstream then rejects the row with a reason, instead of
    # the whole run dying because one cell said 'two'.
    df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce")
    df["unit_price"] = pd.to_numeric(df["unit_price"], errors="coerce")

    for col in ("order_id", "order_line_id", "store_id", "country_code", "sku"):
        df[col] = df[col].astype("string").str.strip()

    df["order_ts_utc"] = pd.to_datetime(df["order_ts_utc"], utc=True)
    df["source"] = source_name
    return df[CONTRACT_COLUMNS + ["source"]]


def iter_chunks(cfg: dict, date_compact: str) -> Iterator[tuple[pd.DataFrame, pd.DataFrame]]:
    """Yield (line_rows, pre_flatten_rejects) for every configured source.

    The caller validates and writes each chunk before asking for the next, so
    only one chunk is ever held in memory.
    """
    from pipeline.config import resolve_source_path

    india_path = resolve_source_path(cfg, "india", date_compact)
    if not india_path.is_file():
        log.error("india source file missing | path=%s", india_path)
        raise FileNotFoundError(india_path)
    uae_path = resolve_source_path(cfg, "uae", date_compact)
    if not uae_path.is_file():
        log.error("uae source file missing | path=%s", uae_path)
        raise FileNotFoundError(uae_path)

    empty = pd.DataFrame()
    for chunk in iter_india_csv(india_path, cfg):
        yield chunk, empty

    uae_df, uae_rejects = read_uae_json(uae_path, cfg)
    yield uae_df, uae_rejects
