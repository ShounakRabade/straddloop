"""HTTP client for the two Dhan v2 chart endpoints this loader uses.

Docs (read 19 Nov 2026, https://dhanhq.co/docs/v2/):
* POST /v2/charts/rollingoption  expired options relative to ATM; up to 30 days per call; toDate is
  exclusive; ATM+-10 for index options near expiry, ATM+-3 otherwise; last 5 years.
* POST /v2/charts/intraday       index/stock candles; up to 90 days per call.
* Data API limits: 5 requests/second, 100,000/day.
* Errors: JSON {errorType, errorCode, errorMessage}. Auth/subscription codes: DH-901, DH-902, 806-810.
  Rate limit: DH-904, 805. The HTTP status of a bad token is not documented; 401/403 are treated as auth.

The token goes into the `access-token` header and nowhere else. Errors never echo request headers.
"""
from __future__ import annotations

import json
import random
import sys
import time
import urllib.error
import urllib.request
from typing import Callable

from .envfile import Redactor

BASE_URL = "https://api.dhan.co/v2"
AUTH_CODES = {"DH-901", "DH-902", "DH-903", "806", "807", "808", "809", "810"}
RATE_CODES = {"DH-904", "805"}
TRANSIENT_CODES = {"DH-908", "DH-909", "DH-910", "800"}
NO_DATA_CODES = {"DH-907"}
# (status, text) <- transport(url, body_bytes, headers, timeout)
Transport = Callable[[str, bytes, dict, float], tuple[int, str]]

AUTH_HELP = ("Dhan refused the request as unauthorised ({detail}). Usual causes: the token expired (tokens from web.dhan.co "
             "last about 24 hours), it was copied incompletely, or the account has no active Data API subscription "
             "(DH-902 / 806). Generate a new token, put it "
             "in .env as DHAN_ACCESS_TOKEN=..., and run the same command again: everything already downloaded "
             "is cached and will be skipped.")


class DhanError(RuntimeError):
    pass


class AuthError(DhanError):
    """Token missing, expired, invalid, or no Data API subscription. The download stops cleanly."""


class RequestError(DhanError):
    """This request was refused (bad parameters, no data). Other requests can continue."""

    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


class DailyLimitReached(DhanError):
    pass


def urllib_transport(url: str, body: bytes, headers: dict, timeout: float) -> tuple[int, str]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


class RateLimiter:
    def __init__(self, per_second: float, clock=time.monotonic, sleep=time.sleep):
        self.gap = 1.0 / per_second if per_second > 0 else 0.0
        self.clock, self.sleep, self.last = clock, sleep, -1e18

    def wait(self):
        d = self.clock() - self.last
        if d < self.gap:
            self.sleep(self.gap - d)
        self.last = self.clock()


def _error_code(text: str) -> tuple[str | None, str]:
    try:
        j = json.loads(text)
    except (ValueError, TypeError):
        return None, (text or "")[:200]
    if isinstance(j, dict):
        inner = j.get("data") if isinstance(j.get("data"), dict) else {}
        code = j.get("errorCode") or j.get("code") or inner.get("errorCode")
        msg = j.get("errorMessage") or j.get("message") or j.get("remarks") or inner.get("errorMessage") or ""
        return (str(code) if code is not None else None), str(msg)[:200]
    return None, (text or "")[:200]


class DhanClient:
    def __init__(self, token: str, client_id: str = "", requests_per_second: float = 4.0,
                 transport: Transport | None = None, max_retries: int = 6, timeout: float = 60.0,
                 sleep=time.sleep, on_request: Callable[[], None] | None = None, debug: bool = False):
        if not token:
            raise AuthError("No Dhan access token found. Put DHAN_ACCESS_TOKEN=<your token> in a .env file "
                            "(see .env.example) or set it in the environment.")
        if requests_per_second > 5:
            raise DhanError("Dhan's Data API allows 5 requests per second; use 5 or less")
        self._headers = {"Accept": "application/json", "Content-Type": "application/json", "access-token": token}
        if client_id:
            self._headers["client-id"] = client_id
        self._redact = Redactor(token, client_id)
        self.transport = transport or urllib_transport
        self.limiter = RateLimiter(requests_per_second, sleep=sleep)
        self.max_retries, self.timeout, self.sleep = max_retries, timeout, sleep
        self.on_request = on_request
        self.requests_made = 0
        self.debug = debug
        self.last: tuple[int, str] | None = None

    def __repr__(self):  # never show headers
        return "DhanClient(token=***)"

    def post(self, endpoint: str, body: dict) -> dict:
        url = BASE_URL + endpoint
        data = json.dumps(body).encode()
        last = ""
        for attempt in range(self.max_retries + 1):
            self.limiter.wait()
            if self.on_request:
                self.on_request()
            self.requests_made += 1
            if self.debug:
                print(f"  -> POST {endpoint} {json.dumps(body)}", file=sys.stderr)
            try:
                status, text = self.transport(url, data, dict(self._headers), self.timeout)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                last = f"network error: {self._redact(type(e).__name__)}: {self._redact(e)}"
                self._backoff(attempt)
                continue
            self.last = (status, (text or "")[:600])
            if self.debug:
                print(self._redact(f"  <- HTTP {status}: {(text or '')[:300]}"), file=sys.stderr)
            code, msg = _error_code(text) if status != 200 else (None, "")
            if status == 200:
                try:
                    payload = json.loads(text)
                except ValueError:
                    last = "unparseable 200 response: " + self._redact((text or "")[:200])
                    self._backoff(attempt)
                    continue
                if isinstance(payload, dict) and payload.get("errorCode"):
                    code, msg = str(payload["errorCode"]), str(payload.get("errorMessage", ""))[:200]
                else:
                    return payload
            detail = self._redact(f"HTTP {status}" + (f", {code}" if code else "") + (f": {msg}" if msg else "")
                                  + f" | Dhan's response: {(text or '').strip()[:500] or '(empty body)'}")
            if status in (401, 403) or code in AUTH_CODES:
                raise AuthError(AUTH_HELP.format(detail=detail))
            if status == 429 or code in RATE_CODES or status >= 500 or code in TRANSIENT_CODES:
                last = detail
                self._backoff(attempt, rate=status == 429 or code in RATE_CODES)
                continue
            if code in NO_DATA_CODES:
                return {"data": None, "_no_data": True, "_detail": detail}
            raise RequestError(detail, code)
        raise DhanError(f"gave up after {self.max_retries + 1} attempts ({last})")

    def _backoff(self, attempt: int, rate: bool = False):
        base = 2.0 if rate else 1.0
        self.sleep(min(60.0, base * 2 ** attempt) + random.uniform(0, 0.5))
