import pytest
import requests
import responses as responses_lib

from retail_etl.auth import TokenManager
from retail_etl.client import ApiClient

BASE = "http://api.test"


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def rsps():
    """All HTTP is mocked: any un-mocked request raises ConnectionError (no real network)."""
    with responses_lib.RequestsMock(assert_all_requests_are_fired=False) as r:
        yield r


def add_token(rsps, expires_in=900, token="tok"):
    rsps.add(responses_lib.POST, f"{BASE}/oauth/token",
             json={"access_token": token, "token_type": "Bearer", "expires_in": expires_in})


@pytest.fixture
def tokens(clock, rsps):
    return TokenManager(f"{BASE}/oauth/token", "id", "secret", margin_seconds=60, clock=clock)


@pytest.fixture
def client(tokens, clock):
    return ApiClient(BASE, tokens, page_size=2, max_retries=5, base_delay=1, max_delay=30,
                     sleep=clock.sleep, clock=clock)
