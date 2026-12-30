import responses as R

from conftest import BASE, add_token


def token_calls(rsps):
    return [c for c in rsps.calls if c.request.method == "POST"]


def test_token_is_fetched_lazily_and_cached(rsps, tokens):
    add_token(rsps)
    assert tokens.get() == tokens.get() == "tok"
    assert len(token_calls(rsps)) == 1
    body = token_calls(rsps)[0].request.body
    assert "grant_type=client_credentials" in body and "client_id=id" in body


def test_token_refreshes_before_the_15_minute_expiry(rsps, tokens, clock):
    add_token(rsps, expires_in=900, token="t1")
    add_token(rsps, expires_in=900, token="t2")
    assert tokens.get() == "t1"
    clock.now += 900 - 61          # still outside the 60s safety margin
    assert tokens.get() == "t1"
    clock.now += 2                 # inside the margin -> refresh BEFORE it actually expires
    assert tokens.get() == "t2"
    assert tokens.refresh_count == 2


def test_failed_token_request_raises_without_leaking_secret(rsps, tokens):
    import pytest
    from retail_etl.auth import AuthError
    rsps.add(R.POST, f"{BASE}/oauth/token", status=401, json={"error": "invalid_client"})
    with pytest.raises(AuthError) as e:
        tokens.get()
    assert "secret" not in str(e.value)
