from datetime import date

import pandas as pd
import pytest

from pipeline.validation import validate

AS_OF = date(2026, 11, 24)
STORES = {"0012", "9001"}


def row(**over):
    base = dict(
        order_id="O1", order_line_id="1", order_date=pd.Timestamp("2026-11-24"),
        order_ts_utc=pd.NaT, store_id="0012", country_code="IN", sku="SKU-A",
        quantity=2.0, unit_price=10.0, source="india",
    )
    base.update(over)
    return base


def run(cfg, **over):
    valid, rejected = validate(pd.DataFrame([row(**over)]), cfg, STORES, AS_OF)
    return valid, rejected


def test_good_row_passes(cfg):
    valid, rejected = run(cfg)
    assert len(valid) == 1 and rejected.empty


@pytest.mark.parametrize(
    "override, reason",
    [
        ({"quantity": 0.0}, "quantity_not_positive"),
        ({"quantity": -3.0}, "quantity_not_positive"),
        ({"quantity": 1.5}, "quantity_not_integer"),
        ({"country_code": "US"}, "invalid_country_code"),
        ({"store_id": "8888"}, "store_not_found"),
        ({"sku": None}, "missing_mandatory_field"),
        ({"store_id": None}, "missing_mandatory_field"),
        ({"order_date": pd.Timestamp("2027-12-25")}, "future_order_date"),
        ({"order_date": pd.NaT}, "missing_mandatory_field"),
    ],
)
def test_each_rule_rejects_with_its_reason(cfg, override, reason):
    valid, rejected = run(cfg, **override)
    assert valid.empty
    assert rejected["reject_reason"].tolist() == [reason]


def test_one_bad_row_does_not_affect_good_rows(cfg):
    df = pd.DataFrame([row(), row(order_id="O2", quantity=0.0), row(order_id="O3")])
    valid, rejected = validate(df, cfg, STORES, AS_OF)
    assert valid["order_id"].tolist() == ["O1", "O3"]
    assert rejected["order_id"].tolist() == ["O2"]


def test_future_date_is_relative_to_run_date_not_today(cfg):
    # deterministic: the same input gives the same answer whenever the test runs
    valid, _ = validate(pd.DataFrame([row(order_date=pd.Timestamp("2026-11-25"))]), cfg, STORES, AS_OF)
    assert valid.empty
