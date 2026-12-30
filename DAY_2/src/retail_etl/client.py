"""REST client: auth header, client-side rate limiting, retry with exponential backoff, pagination."""

import logging
import random
import time
from collections import deque
from typing import Callable, Iterator

import requests

from retail_etl.auth import TokenManager

log = logging.getLogger("retail_etl.client")


class ExtractionError(Exception):
    """Raised when a request still fails after all retries."""


class RateLimiter:
    """Sliding window: at most `limit` calls in any 60 seconds."""

    def __init__(self, limit: int, clock=time.monotonic, sleep=time.sleep, window: float = 60.0):
        self.limit, self.window, self._clock, self._sleep = limit, window, clock, sleep
        self._calls: deque[float] = deque()

    def acquire(self) -> None:
        now = self._clock()
        while self._calls and now - self._calls[0] >= self.window:
            self._calls.popleft()
        if len(self._calls) >= self.limit:
            wait = self.window - (now - self._calls[0])
            log.info("client-side rate limit reached | sleeping %.1fs", wait)
            self._sleep(wait)
            return self.acquire()
        self._calls.append(self._clock())


RETRYABLE = {429, 500, 502, 503, 504}


class ApiClient:
    def __init__(self, base_url: str, tokens: TokenManager, *, page_size: int = 50,
                 timeout: float = 10, rate_limit_per_minute: int = 60,
                 max_retries: int = 5, base_delay: float = 0.5, max_delay: float = 30,
                 session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self.base_url = base_url.rstrip("/")
        self.tokens, self.page_size, self.timeout = tokens, page_size, timeout
        self.max_retries, self.base_delay, self.max_delay = max_retries, base_delay, max_delay
        self.session = session or requests.Session()
        self._sleep = sleep
        self.limiter = RateLimiter(rate_limit_per_minute, clock=clock, sleep=sleep)
        self.requests_made = 0

    def _delay(self, attempt: int, resp: requests.Response | None) -> float:
        if resp is not None and resp.headers.get("Retry-After"):
            try:
                return min(float(resp.headers["Retry-After"]), self.max_delay)
            except ValueError:
                pass
        return min(self.base_delay * 2 ** attempt, self.max_delay) * random.uniform(1.0, 1.25)

    def get(self, path: str, params: dict | None = None) -> dict:
        url = f"{self.base_url}{path}"
        reauthed = False
        attempt = 0  # number of retries used so far
        while True:
            self.limiter.acquire()
            self.requests_made += 1
            resp, err = None, None
            try:
                resp = self.session.get(
                    url, params=params, timeout=self.timeout,
                    headers={"Authorization": f"Bearer {self.tokens.get()}"},
                )
            except requests.RequestException as exc:  # timeouts / connection resets are retryable
                err = exc

            if resp is not None and resp.status_code == 200:
                return resp.json()
            if resp is not None and resp.status_code == 401 and not reauthed:
                log.warning("401 from API - refreshing token and retrying once")
                self.tokens.invalidate()
                reauthed = True
                continue
            if resp is not None and resp.status_code not in RETRYABLE:
                raise ExtractionError(f"GET {path} failed with non-retryable HTTP {resp.status_code}")

            reason = f"HTTP {resp.status_code}" if resp is not None else f"{type(err).__name__}"
            if attempt >= self.max_retries:
                msg = f"GET {path} failed after {self.max_retries} retries (last error: {reason})"
                log.error(msg)
                raise ExtractionError(msg)
            delay = self._delay(attempt, resp)
            attempt += 1
            log.warning("retryable error on GET %s | %s | retry %d/%d in %.2fs",
                        path, reason, attempt, self.max_retries, delay)
            self._sleep(delay)

    def paginate(self, path: str, params: dict | None = None) -> Iterator[list[dict]]:
        """Yield one list of records per page, until the last page."""
        page = 1
        while True:
            body = self.get(path, {**(params or {}), "page": page, "page_size": self.page_size})
            data = body.get("data", [])
            log.info("page fetched | path=%s page=%d/%s records=%d",
                     path, page, body.get("total_pages", "?"), len(data))
            yield data
            total = body.get("total_pages")
            if not data or (total is not None and page >= total):
                return
            page += 1
