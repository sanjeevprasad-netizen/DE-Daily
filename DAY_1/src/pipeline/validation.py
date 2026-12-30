"""Validation: split contract-shaped rows into valid and rejected.

Design: every rule is a PURE FUNCTION of (df, cfg, ctx) returning a boolean
Series where True means "this row passes". No rule reads a file, writes a file,
or logs. That is what makes them testable in isolation -- a test builds a
three-row DataFrame and asserts on the Series, with no pipeline run involved.

Rejection, not exception: a bad row never stops the run. It is quarantined with
a reason so someone can fix the source. This is the dead-letter pattern.
"""

import logging
from datetime import date

import pandas as pd

log = logging.getLogger("pipeline.validation")


# ---------------------------------------------------------------------------
# rules -- each returns a boolean Series: True = row passes
# ---------------------------------------------------------------------------
def rule_mandatory_fields(df: pd.DataFrame, cfg: dict, ctx: dict) -> pd.Series:
    """Every configured mandatory field must be non-null.

    notna().all(axis=1) collapses one boolean per field into one per ROW.
    Note this works only because the readers already turned 'NULL', 'N/A' and
    '' into real nulls -- a literal 'NULL' string would pass notna().
    """
    fields = [f for f in cfg["validation"]["mandatory_fields"] if f in df.columns]
    return df[fields].notna().all(axis=1)


def rule_quantity_positive(df: pd.DataFrame, cfg: dict, ctx: dict) -> pd.Series:
    minimum = cfg["validation"]["min_quantity"]
    # fillna(0) so a null quantity fails here too rather than producing NA,
    # which would make the boolean mask unusable. It is already caught by the
    # mandatory rule, which runs first, so the reason stays accurate.
    return df["quantity"].fillna(0) >= minimum


def rule_quantity_integer(df: pd.DataFrame, cfg: dict, ctx: dict) -> pd.Series:
    """Whole units only: 2.5 bags of rice is a data error, not a sale."""
    q = df["quantity"]
    return q.isna() | (q == q.round())


def rule_unit_price_valid(df: pd.DataFrame, cfg: dict, ctx: dict) -> pd.Series:
    minimum = cfg["validation"].get("min_unit_price", 0)
    return df["unit_price"].fillna(-1) >= minimum


def rule_valid_country(df: pd.DataFrame, cfg: dict, ctx: dict) -> pd.Series:
    allowed = set(cfg["validation"]["allowed_countries"])
    return df["country_code"].isin(allowed)


def rule_store_exists(df: pd.DataFrame, cfg: dict, ctx: dict) -> pd.Series:
    """Membership test against a set, not a join.

    A merge would risk a fan-out: a duplicate StoreCode in the master would
    silently multiply rows. isin() cannot change the row count.
    """
    return df["store_id"].isin(ctx["stores"])


def rule_date_not_future(df: pd.DataFrame, cfg: dict, ctx: dict) -> pd.Series:
    if cfg["validation"].get("allow_future_dates", False):
        return pd.Series(True, index=df.index)
    # Compared against the BUSINESS DATE being processed, not today's date.
    # That keeps the rule deterministic: the same input always gives the same
    # result, so a test written today still passes next year.
    cutoff = pd.Timestamp(ctx["as_of"])
    return df["order_date"].notna() & (df["order_date"] <= cutoff)


# Order matters: the FIRST rule a row fails becomes its reject_reason.
# Mandatory fields run first so "quantity is null" reports as a missing field
# rather than as a quantity problem.
RULES: list[tuple[str, callable]] = [
    ("missing_mandatory_field", rule_mandatory_fields),
    ("invalid_country_code", rule_valid_country),
    ("store_not_found", rule_store_exists),
    ("quantity_not_positive", rule_quantity_positive),
    ("quantity_not_integer", rule_quantity_integer),
    ("invalid_unit_price", rule_unit_price_valid),
    ("future_order_date", rule_date_not_future),
]


# ---------------------------------------------------------------------------
# driver
# ---------------------------------------------------------------------------
def validate(
    df: pd.DataFrame,
    cfg: dict,
    stores: set[str],
    as_of: date,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Apply every rule and split the frame.

    Returns (valid_rows, rejected_rows). rejected_rows carries a reject_reason
    column holding the first rule each row failed.
    """
    if df.empty:
        return df.copy(), df.assign(reject_reason=pd.Series(dtype="string"))

    ctx = {"stores": stores, "as_of": as_of}

    # Start with every row unexplained; the first failing rule fills it in.
    reason = pd.Series(pd.NA, index=df.index, dtype="string")

    for name, rule in RULES:
        passes = rule(df, cfg, ctx).fillna(False)
        newly_failed = reason.isna() & ~passes
        reason[newly_failed] = name
        if newly_failed.any():
            log.info("rule %-24s rejected %d row(s)", name, int(newly_failed.sum()))

    is_valid = reason.isna()

    valid = df[is_valid].copy()
    rejected = df[~is_valid].copy()
    rejected["reject_reason"] = reason[~is_valid]

    log.info(
        "validation done | input=%d valid=%d rejected=%d",
        len(df), len(valid), len(rejected),
    )
    return valid, rejected
