from retail_etl.models import ENTITIES
from retail_etl.validation import validate_records

ORDERS = ENTITIES["orders"]


def order(**over):
    base = {"order_id": 1, "customer_id": 7, "status": "paid", "total_amount": "10.50",
            "currency": "INR", "created_at": "2026-12-01T10:00:00Z", "updated_at": "2026-12-01T10:00:00Z"}
    return {**base, **over}


def test_valid_order_passes_and_keeps_raw_payload():
    valid, rejects = validate_records(ORDERS, [order()])
    assert not rejects and valid[0]["order_id"] == 1 and valid[0]["raw"] == order()
    assert valid[0]["channel"] is None            # old payload without the new field still validates


def test_schema_change_new_channel_field_is_accepted():
    valid, rejects = validate_records(ORDERS, [order(channel="web")])
    assert not rejects and valid[0]["channel"] == "web"


def test_unknown_future_fields_do_not_break_and_are_kept_in_raw(caplog):
    valid, rejects = validate_records(ORDERS, [order(loyalty_tier="gold")])
    assert not rejects and valid[0]["raw"]["loyalty_tier"] == "gold"
    assert "loyalty_tier" in caplog.text           # drift is flagged for a human


def test_bad_records_are_rejected_with_a_reason_not_raised():
    bad = [order(order_id=2, total_amount="N/A"), order(order_id=3, customer_id=None),
           order(order_id=4, total_amount="-1"), order(order_id=5, updated_at="2026-12-01T10:00:00"),
           order(order_id=6, currency="RUPEES")]
    valid, rejects = validate_records(ORDERS, [order(), *bad])
    assert [v["order_id"] for v in valid] == [1]
    assert len(rejects) == 5 and all(err for _, err in rejects)
    assert "timezone" in dict((r["order_id"], e) for r, e in rejects)[5]


def test_duplicate_keys_in_a_batch_keep_the_newest():
    older = order(status="placed", updated_at="2026-12-01T10:00:00Z")
    newer = order(status="shipped", updated_at="2026-12-02T10:00:00Z")
    valid, _ = validate_records(ORDERS, [newer, older])
    assert len(valid) == 1 and valid[0]["status"] == "shipped"
