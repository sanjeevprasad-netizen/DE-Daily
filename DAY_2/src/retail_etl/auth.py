"""OAuth2 client-credentials token manager.

Tokens live 15 minutes. We refresh *before* expiry (margin) and also on demand after a 401, so a
long run never dies because the token ran out mid-pagination.
"""

import logging
import time
from typing import Callable

import requests

log = logging.getLogger("retail_etl.auth")


class AuthError(Exception):
    pass


class TokenManager:
    def __init__(self, token_url: str, client_id: str, client_secret: str, *,
                 margin_seconds: int = 60, timeout: float = 10,
                 clock: Callable[[], float] = time.monotonic,
                 session: requests.Session | None = None):
        self._url, self._id, self._secret = token_url, client_id, client_secret
        self._margin, self._timeout, self._clock = margin_seconds, timeout, clock
        self._session = session or requests.Session()
        self._token: str | None = None
        self._expires_at = 0.0
        self.refresh_count = 0

    def get(self) -> str:
        if self._token is None or self._clock() >= self._expires_at - self._margin:
            self.refresh()
        return self._token

    def invalidate(self) -> None:
        self._token = None

    def refresh(self) -> None:
        try:
            r = self._session.post(
                self._url,
                data={"grant_type": "client_credentials",
                      "client_id": self._id, "client_secret": self._secret},
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise AuthError(f"token request failed: {exc}") from exc
        if r.status_code != 200:
            # never log the secret or response body verbatim
            raise AuthError(f"token endpoint returned HTTP {r.status_code}")
        body = r.json()
        self._token = body["access_token"]
        self._expires_at = self._clock() + int(body.get("expires_in", 900))
        self.refresh_count += 1
        log.info("access token acquired | expires_in=%ss refresh_count=%d",
                 body.get("expires_in"), self.refresh_count)
