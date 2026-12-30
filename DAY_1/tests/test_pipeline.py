from datetime import date

import pandas as pd
import pyarrow.dataset as ds

from pipeline import run

D = date(2026, 11, 24)


def read_clean(cfg) -> pd.DataFrame:
    return ds.dataset(cfg["paths"]["output_clean"], partitioning="hive").to_table().to_pandas()


def test_counts_match_the_documented_sample(cfg):
    stats = run(cfg, D)
    assert (stats["written"], stats["rejected"]) == (13, 11)


def test_output_layout_and_schema(cfg):
    run(cfg, D)
    out = cfg["paths"]["output_clean"]
    import pathlib
    files = sorted(str(p.relative_to(out)) for p in pathlib.Path(out).rglob("*.parquet"))
    assert files == [f"country={c}/dt=2026-11-24/sales.parquet" for c in ("AE", "IN", "SA")]
    df = read_clean(cfg)
    assert df["quantity"].dtype == "int64"


def test_rerun_is_idempotent(cfg):
    run(cfg, D)
    first = read_clean(cfg).sort_values(["order_id", "order_line_id"]).reset_index(drop=True)
    run(cfg, D)
    second = read_clean(cfg).sort_values(["order_id", "order_line_id"]).reset_index(drop=True)
    assert len(second) == 13                      # not 26
    assert not second.duplicated(["order_id", "order_line_id"]).any()
    pd.testing.assert_frame_equal(first, second)
    rejects = pd.read_csv(f"{cfg['paths']['output_rejected']}/dt=2026-11-24/rejects.csv")
    assert len(rejects) == 11                     # rejects replaced too, not appended


def test_failed_run_leaves_previous_output_intact(cfg, monkeypatch):
    run(cfg, D)
    import pipeline.readers as readers
    def boom(*a, **k):
        raise RuntimeError("disk on fire")
    monkeypatch.setattr("pipeline.iter_chunks", boom)
    try:
        run(cfg, D)
    except RuntimeError:
        pass
    assert len(read_clean(cfg)) == 13
