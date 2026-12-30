"""Generate a large India CSV to demonstrate chunked reading.

Run: uv run python scripts/make_large_csv.py 2000000 data_large/sales_orders_20261124.csv
"""
import random
import sys
from pathlib import Path

rows = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000
out = Path(sys.argv[2] if len(sys.argv) > 2 else "data_large/sales_orders_20261124.csv")
out.parent.mkdir(parents=True, exist_ok=True)
stores = ["0012", "0045", "0107", "8888"]
random.seed(1)
with out.open("w") as fh:
    fh.write("OrderID,LineNo,OrderDt,StoreCode,SKU,Qty,Price,Country\n")
    for i in range(rows):
        fh.write(f"IN-{i // 3},{i % 3 + 1},24/11/2026,{random.choice(stores)},SKU-{i % 500},{random.randint(-1, 9)},{random.uniform(10, 900):.2f},IN\n")
print(f"wrote {rows} rows to {out}")
