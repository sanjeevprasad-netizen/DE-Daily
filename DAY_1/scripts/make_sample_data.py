"""Generate sample input files for the Day 1 pipeline exercise.

Run:  uv run python scripts/make_sample_data.py

Creates data/ with:
  - sales_orders_20261124.csv    India  (flat, DD/MM/YYYY dates, messy headers)
  - sales_orders_20261124.json   UAE    (nested line_items, ISO dates +04:00)
  - store_master.csv             store lookup

The data deliberately contains BAD ROWS so every validation rule has
something to catch. See the README table for which row breaks which rule.
"""

import csv
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
RUN_DATE = "20261124"

# --------------------------------------------------------------------------
# store master  (note: STORE CODES HAVE LEADING ZEROS - read them as strings!)
# --------------------------------------------------------------------------
STORES = [
    {"StoreCode": "0012", "StoreName": "Connaught Place", "Country": "IN", "City": "Delhi"},
    {"StoreCode": "0045", "StoreName": "Koramangala",     "Country": "IN", "City": "Bengaluru"},
    {"StoreCode": "0107", "StoreName": "Bandra West",     "Country": "IN", "City": "Mumbai"},
    {"StoreCode": "9001", "StoreName": "Dubai Mall",      "Country": "AE", "City": "Dubai"},
    {"StoreCode": "9002", "StoreName": "Marina Walk",     "Country": "AE", "City": "Dubai"},
    {"StoreCode": "7501", "StoreName": "Riyadh Park",     "Country": "SA", "City": "Riyadh"},
]

# --------------------------------------------------------------------------
# India - CSV.  PascalCase headers, DD/MM/YYYY dates, 'NULL'/'N/A' for nulls.
# --------------------------------------------------------------------------
INDIA_ROWS = [
    # --- good rows ---
    ["IN-5001", "1", "24/11/2026", "0012", "SKU-RICE-5KG",  "2",  "450.00",  "IN"],
    ["IN-5001", "2", "24/11/2026", "0012", "SKU-OIL-1L",    "1",  "180.50",  "IN"],
    ["IN-5002", "1", "24/11/2026", "0045", "SKU-SOAP-3PK",  "5",  "120.00",  "IN"],
    ["IN-5003", "1", "24/11/2026", "0107", "SKU-TEA-500G",  "3",  "299.99",  "IN"],
    ["IN-5003", "2", "24/11/2026", "0107", "SKU-RICE-5KG",  "1",  "450.00",  "IN"],
    ["IN-5004", "1", "24/11/2026", "0045", "SKU-OIL-1L",   "10",  "180.50",  "IN"],
    # --- BAD: quantity is zero ---
    ["IN-5005", "1", "24/11/2026", "0012", "SKU-SOAP-3PK",  "0",  "120.00",  "IN"],
    # --- BAD: quantity is negative ---
    ["IN-5006", "1", "24/11/2026", "0045", "SKU-TEA-500G", "-3",  "299.99",  "IN"],
    # --- BAD: store 8888 is not in the store master ---
    ["IN-5007", "1", "24/11/2026", "8888", "SKU-RICE-5KG",  "2",  "450.00",  "IN"],
    # --- BAD: order date is in the future ---
    ["IN-5008", "1", "25/12/2027", "0012", "SKU-OIL-1L",    "1",  "180.50",  "IN"],
    # --- BAD: mandatory field (sku) is null ---
    ["IN-5009", "1", "24/11/2026", "0107", "NULL",          "4",  "99.00",   "IN"],
    # --- BAD: invalid country code ---
    ["IN-5010", "1", "24/11/2026", "0045", "SKU-TEA-500G",  "2",  "299.99",  "US"],
    # --- BAD: mandatory field (store) is blank ---
    ["IN-5011", "1", "24/11/2026", "",     "SKU-SOAP-3PK",  "1",  "120.00",  "IN"],
]

INDIA_HEADER = ["OrderID", "LineNo", "OrderDt", "StoreCode", "SKU", "Qty", "Price", "Country"]

# --------------------------------------------------------------------------
# UAE - nested JSON.  ISO timestamps with +04:00 offset, line_items array.
# --------------------------------------------------------------------------
UAE_ORDERS = [
    {
        "order_id": "AE-9001",
        "order_date": "2026-11-24T01:30:00+04:00",   # 2026-11-23 in UTC!
        "country": "AE",
        "store": {"id": "9001", "name": "Dubai Mall"},
        "customer": {"id": "C-5501", "name": "A. Rahman"},
        "order_total": 412.75,                        # order level - do NOT sum at line grain
        "line_items": [
            {"sku": "SKU-DATES-1KG", "qty": 3, "unit_price": 55.25},
            {"sku": "SKU-COFFEE-250G", "qty": 2, "unit_price": 123.00},
        ],
    },
    {
        "order_id": "AE-9002",
        "order_date": "2026-11-24T14:05:00+04:00",
        "country": "AE",
        "store": {"id": "9002", "name": "Marina Walk"},
        "customer": {"id": "C-5502", "name": "L. Haddad"},
        "order_total": 96.00,
        "line_items": [
            {"sku": "SKU-WATER-6PK", "qty": 4, "unit_price": 24.00},
        ],
    },
    {
        "order_id": "AE-9003",
        "order_date": "2026-11-24T19:45:00+04:00",
        "country": "SA",
        "store": {"id": "7501", "name": "Riyadh Park"},
        "customer": {"id": "C-5503", "name": "M. Otaibi"},
        "order_total": 220.00,
        "line_items": [
            {"sku": "SKU-DATES-1KG", "qty": 2, "unit_price": 55.00},
            {"sku": "SKU-WATER-6PK", "qty": 1, "unit_price": 24.00},
            {"sku": "SKU-COFFEE-250G", "qty": 1, "unit_price": 110.00},
        ],
    },
    {
        # --- BAD: one line has qty 0, the other is fine (partial reject!) ---
        "order_id": "AE-9004",
        "order_date": "2026-11-24T11:00:00+04:00",
        "country": "AE",
        "store": {"id": "9001", "name": "Dubai Mall"},
        "customer": {"id": "C-5504", "name": "S. Nasser"},
        "order_total": 55.25,
        "line_items": [
            {"sku": "SKU-DATES-1KG", "qty": 0, "unit_price": 55.25},
            {"sku": "SKU-WATER-6PK", "qty": 2, "unit_price": 24.00},
        ],
    },
    {
        # --- BAD: store 9999 not in master ---
        "order_id": "AE-9005",
        "order_date": "2026-11-24T08:20:00+04:00",
        "country": "AE",
        "store": {"id": "9999", "name": "Ghost Store"},
        "customer": {"id": "C-5505", "name": "R. Khoury"},
        "order_total": 48.00,
        "line_items": [
            {"sku": "SKU-WATER-6PK", "qty": 2, "unit_price": 24.00},
        ],
    },
    {
        # --- BAD: sku is null ---
        "order_id": "AE-9006",
        "order_date": "2026-11-24T16:10:00+04:00",
        "country": "AE",
        "store": {"id": "9002", "name": "Marina Walk"},
        "customer": {"id": "C-5506", "name": "F. Zaabi"},
        "order_total": 110.00,
        "line_items": [
            {"sku": None, "qty": 1, "unit_price": 110.00},
        ],
    },
    {
        # --- EDGE CASE: no line items at all. Does this order vanish? ---
        "order_id": "AE-9007",
        "order_date": "2026-11-24T20:00:00+04:00",
        "country": "AE",
        "store": {"id": "9001", "name": "Dubai Mall"},
        "customer": {"id": "C-5507", "name": "H. Balushi"},
        "order_total": 0.0,
        "line_items": [],
    },
]


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)

    csv_path = DATA / f"sales_orders_{RUN_DATE}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(INDIA_HEADER)
        writer.writerows(INDIA_ROWS)

    json_path = DATA / f"sales_orders_{RUN_DATE}.json"
    with json_path.open("w", encoding="utf-8") as fh:
        json.dump({"orders": UAE_ORDERS}, fh, indent=2)

    master_path = DATA / "store_master.csv"
    with master_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["StoreCode", "StoreName", "Country", "City"])
        writer.writeheader()
        writer.writerows(STORES)

    # The brief says the master is an Excel file. StoreCode is written as TEXT so
    # Excel keeps the leading zeros (0012 must not become 12).
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "stores"
    ws.append(["StoreCode", "StoreName", "Country", "City"])
    for st in STORES:
        ws.append([st["StoreCode"], st["StoreName"], st["Country"], st["City"]])
    for cell in ws["A"][1:]:
        cell.number_format = "@"
    xlsx_path = DATA / "store_master.xlsx"
    wb.save(xlsx_path)
    print(f"wrote {xlsx_path}")

    print(f"wrote {csv_path}   ({len(INDIA_ROWS)} rows)")
    print(f"wrote {json_path}  ({len(UAE_ORDERS)} orders)")
    print(f"wrote {master_path} ({len(STORES)} stores)")


if __name__ == "__main__":
    main()
