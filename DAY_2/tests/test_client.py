import pytest
import responses as R

from conftest import BASE, add_token
from retail_etl.client import ApiClient, ExtractionError, RateLimiter


def page(rsps, n, total, ids, status=200, **kw):
    rsps.add(R.GET, f"{BASE}/orders", status=status,
             json={"data": [{"order_id": i} for i in ids], "page": n, "total_pages": total}, **kw)


def test_pagination_walks_every_page_until_the_last(rsps, client):
    add_token(rsps)
    page(rsps, 1, 3, [1, 2]); page(rsps, 2, 3, [3, 4]); page(rsps, 3, 3, [5])
    pages = list(client.paginate("/orders", {"updated_since": "x"}))
    assert [[r["order_id"] for r in p] for p in pages] == [[1, 2], [3, 4], [5]]
    gets = [c.request for c in rsps.calls if c.request.method == "GET"]
    assert [g.params["page"] for g in gets] == ["1", "2", "3"]
    assert all(g.params["updated_since"] == "x" for g in gets)


def test_retries_500_with_exponential_backoff_then_succeeds(rsps, client, clock):
    add_token(rsps)
    rsps.add(R.GET, f"{BASE}/orders", status=500)
    rsps.add(R.GET, f"{BASE}/orders", status=500)
    rsps.add(R.GET, f"{BASE}/orders", status=500)
    page(rsps, 1, 1, [1])
    assert list(client.paginate("/orders"))[0] == [{"order_id": 1}]
    assert len(clock.sleeps) == 3
    # 1s, 2s, 4s base delays (+ up to 25% jitter)
    for slept, base in zip(clock.sleeps, [1, 2, 4]):
        assert base <= slept <= base * 1.25


def test_429_honours_retry_after(rsps, client, clock):
    add_token(rsps)
    rsps.add(R.GET, f"{BASE}/orders", status=429, headers={"Retry-After": "7"})
    page(rsps, 1, 1, [1])
    list(client.paginate("/orders"))
    assert clock.sleeps == [7.0]


def test_fails_cleanly_after_five_retries(rsps, client, clock, caplog):
    add_token(rsps)
    for _ in range(10):
        rsps.add(R.GET, f"{BASE}/orders", status=503)
    with pytest.raises(ExtractionError, match="after 5 retries"):
        list(client.paginate("/orders"))
    assert len(clock.sleeps) == 5                       # 5 retries...
    assert client.requests_made == 6                    # ...= 1 attempt + 5 retries, then stop
    assert "failed after 5 retries" in caplog.text      # clear log message


def test_non_retryable_error_fails_immediately(rsps, client, clock):
    add_token(rsps)
    rsps.add(R.GET, f"{BASE}/orders", status=404)
    with pytest.raises(ExtractionError, match="non-retryable HTTP 404"):
        list(client.paginate("/orders"))
    assert clock.sleeps == []


def test_connection_errors_are_retried(rsps, client, clock):
    import requests
    add_token(rsps)
    rsps.add(R.GET, f"{BASE}/orders", body=requests.ConnectionError("reset"))
    page(rsps, 1, 1, [1])
    assert list(client.paginate("/orders"))
    assert len(clock.sleeps) == 1


def test_401_triggers_token_refresh_and_retry(rsps, client):
    add_token(rsps, token="old")
    rsps.add(R.GET, f"{BASE}/orders", status=401)
    add_token(rsps, token="new")
    page(rsps, 1, 1, [1])
    assert list(client.paginate("/orders"))
    auth_headers = [c.request.headers["Authorization"] for c in rsps.calls if c.request.method == "GET"]
    assert auth_headers[0] == "Bearer old" and auth_headers[-1] == "Bearer new"


def test_client_side_rate_limit_sleeps_when_window_is_full(clock):
    rl = RateLimiter(3, clock=clock, sleep=clock.sleep)
    for _ in range(3):
        rl.acquire()
    assert clock.sleeps == []
    rl.acquire()                                         # 4th call within 60s must wait
    assert clock.sleeps and clock.sleeps[0] == pytest.approx(60.0)
