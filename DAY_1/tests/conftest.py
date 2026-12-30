import shutil
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def cfg(tmp_path):
    """The real config.yaml, with every path redirected into tmp_path and a tiny chunk size."""
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    data = tmp_path / "data"
    shutil.copytree(ROOT / "data", data)
    cfg["paths"].update(
        input_dir=str(data),
        store_master=str(data / "store_master.xlsx"),
        output_clean=str(tmp_path / "out" / "clean"),
        output_rejected=str(tmp_path / "out" / "rejected"),
    )
    cfg["run"]["chunk_size"] = 4  # forces several chunks out of the 13-row CSV
    return cfg
