import pandas as pd

from pipeline.readers import iter_india_csv, read_store_master, read_uae_json
from pipeline.config import resolve_source_path


def test_store_master_xlsx_keeps_leading_zeros(cfg):
    assert "0012" in read_store_master(cfg)


def test_india_csv_is_read_in_chunks_with_clean_types(cfg):
    path = resolve_source_path(cfg, "india", "20261124")
    chunks = list(iter_india_csv(path, cfg))
    assert len(chunks) > 1 and all(len(c) <= 4 for c in chunks)
    df = pd.concat(chunks)
    assert len(df) == 13
    assert df["store_id"].iloc[0] == "0012"                 # leading zero survived
    assert df["sku"].isna().sum() == 1                       # 'NULL' string became a real null
    assert df["order_date"].iloc[0] == pd.Timestamp("2026-11-24")  # DD/MM parsed explicitly


def test_uae_json_flattens_to_one_row_per_line_and_uses_local_business_date(cfg):
    path = resolve_source_path(cfg, "uae", "20261124")
    lines, empty_orders = read_uae_json(path, cfg)
    assert lines.groupby("order_id").size()["AE-9003"] == 3   # 3 line items -> 3 rows
    assert empty_orders["order_id"].tolist() == ["AE-9007"]   # empty line_items detected pre-flatten
    r = lines[lines["order_id"] == "AE-9001"].iloc[0]
    # 01:30+04:00 on the 24th is 21:30Z on the 23rd; business date stays the 24th
    assert str(r["order_ts_utc"]) == "2026-11-23 21:30:00+00:00"
    assert r["order_date"] == pd.Timestamp("2026-11-24")
