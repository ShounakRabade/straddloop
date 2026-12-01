"""Resumable downloader: plans API windows, skips days already in the cache, stores each window
atomically, rate-limits, retries with backoff, prints progress and stops cleanly on an auth failure."""
from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from .cache import Cache, Series
from .client import AuthError, DailyLimitReached, DhanClient, DhanError, RequestError
from .instruments import Underlying

IST = timezone(timedelta(hours=5, minutes=30))
OPT_FIELDS = ["open", "high", "low", "close", "volume", "oi", "iv", "strike", "spot"]
# Measured against the live API (19 Nov 2026): rollingoption accepts one day per call, sent as
# fromDate = toDate = that day (toDate is inclusive, despite the docs). Any longer span returns DH-905.
# Weekends return an empty 200. expiryCode 0 is rejected; 1 = nearest, 2 = next. ATM+-10 works, ATM+11 is empty.
IDX_WINDOW_DAYS = 90   # documented max per intraday call
DAILY_BUDGET = 95_000  # documented 100,000/day; stop a little short


def ist_day(ts: int) -> str:
    return datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d")


def weekdays(start: date, end_incl: date) -> list[str]:
    out, d = [], start
    while d <= end_incl:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def option_series(u: Underlying, flag: str, code: int, labels: list[str], interval: int, types=("CE", "PE")):
    return [Series("opt", u.symbol, u.fno_segment, u.security_id, u.option_instrument, interval, flag, code, lab, t)
            for lab in labels for t in types]


def index_series(u: Underlying, interval: int) -> Series:
    return Series("idx", u.symbol, u.index_segment, u.security_id, u.index_instrument, interval)


def plan_windows(missing_days: list[str], max_days: int) -> list[tuple[str, str, list[str]]]:
    """Group missing weekdays into [from, to_exclusive) windows of at most max_days calendar days."""
    out = []
    i = 0
    while i < len(missing_days):
        a = date.fromisoformat(missing_days[i])
        limit = a + timedelta(days=max_days)
        j = i
        while j + 1 < len(missing_days) and date.fromisoformat(missing_days[j + 1]) < limit:
            j += 1
        last = date.fromisoformat(missing_days[j])
        out.append((a.isoformat(), (last + timedelta(days=1)).isoformat(), missing_days[i:j + 1]))
        i = j + 1
    return out


@dataclass(frozen=True)
class BodyStyle:
    """How numbers are sent. Dhan's docs show securityId as a string and interval as a string; its support
    sample sends securityId as a number. `diagnose` finds the combination the server accepts."""
    security_id: str = "str"   # str | int
    interval: str = "str"      # str | int

    def sid(self, v: str):
        return int(v) if self.security_id == "int" else str(v)

    def iv(self, v: int):
        return int(v) if self.interval == "int" else str(v)

    @classmethod
    def parse(cls, text: str | None) -> "BodyStyle":
        return cls(**json.loads(text)) if text else cls()

    def dump(self) -> str:
        return json.dumps({"security_id": self.security_id, "interval": self.interval})


def option_body(s: Series, day: str, style: BodyStyle = BodyStyle()) -> dict:
    return {"exchangeSegment": s.segment, "interval": style.iv(s.interval), "securityId": style.sid(s.security_id),
            "instrument": s.instrument, "expiryFlag": s.expiry_flag, "expiryCode": int(s.expiry_code),
            "strike": s.label, "drvOptionType": "CALL" if s.opt_type == "CE" else "PUT",
            "requiredData": OPT_FIELDS, "fromDate": day, "toDate": day}


def index_body(s: Series, frm: str, to_excl: str, style: BodyStyle = BodyStyle()) -> dict:
    return {"securityId": style.sid(s.security_id), "exchangeSegment": s.segment, "instrument": s.instrument,
            "interval": style.iv(s.interval), "oi": False,
            "fromDate": f"{frm} 09:00:00", "toDate": f"{to_excl} 09:00:00"}


def daily_body(s: Series, frm: str, to_excl: str, style: BodyStyle = BodyStyle()) -> dict:
    """POST /charts/historical: one daily candle per trading day (interval 0 marks a daily series in the cache)."""
    return {"securityId": style.sid(s.security_id), "exchangeSegment": s.segment, "instrument": s.instrument,
            "expiryCode": 0, "oi": False, "fromDate": frm, "toDate": to_excl}


def _col(block: dict, key: str, n: int):
    v = block.get(key)
    if v is None or len(v) == 0:
        return [None] * n
    if len(v) != n:
        raise DhanError(f"response field {key!r} has {len(v)} values for {n} timestamps")
    return v


def parse_option(payload: dict, opt_type: str) -> dict[str, list[tuple]]:
    data = (payload or {}).get("data") or {}
    block = data.get("ce" if opt_type == "CE" else "pe") or {}
    ts = block.get("timestamp") or []
    n = len(ts)
    cols = [_col(block, k, n) for k in OPT_FIELDS]
    out: dict[str, list[tuple]] = {}
    for i in range(n):
        t = int(ts[i])
        out.setdefault(ist_day(t), []).append((t, *[None if c[i] is None else float(c[i]) for c in cols]))
    return out


def parse_index(payload: dict) -> dict[str, list[tuple]]:
    block = (payload or {}).get("data", payload) or {}
    ts = block.get("timestamp") or []
    n = len(ts)
    cols = [_col(block, k, n) for k in ("open", "high", "low", "close", "volume")]
    out: dict[str, list[tuple]] = {}
    for i in range(n):
        t = int(ts[i])
        out.setdefault(ist_day(t), []).append((t, *[None if c[i] is None else float(c[i]) for c in cols]))
    return out


class Downloader:
    def __init__(self, cache: Cache, client: DhanClient, keep_raw: bool = True, out=sys.stderr,
                 daily_budget: int = DAILY_BUDGET, refetch_errors: bool = True, refetch_empty: bool = False,
                 style: BodyStyle = BodyStyle()):
        self.cache, self.client, self.keep_raw, self.out = cache, client, keep_raw, out
        self.style = style
        self.refetch_empty = refetch_empty
        self.daily_budget, self.refetch_errors = daily_budget, refetch_errors
        client.on_request = self._count

    def _count(self):
        today = datetime.now(IST).strftime("%Y-%m-%d")
        if self.cache.requests_on(today) >= self.daily_budget:
            raise DailyLimitReached(f"{self.daily_budget} requests made today (Dhan allows 100,000/day). "
                                    "Run the same command tomorrow to continue; nothing is lost.")
        self.cache.bump_requests(today)

    def todo(self, series: list[Series], start: date, end_incl: date,
             only_days: dict[Series, set[str]] | None = None) -> list[tuple[Series, str, str, list[str]]]:
        """only_days: for the named series, request just these weekdays (the stock momentum pull asks for
        a stock's bars only on the days it was picked)."""
        all_days = weekdays(start, end_incl)
        jobs = []
        for s in series:
            days = [d for d in all_days if d in only_days[s]] if only_days and s in only_days else all_days
            st = self.cache.fetch_status(self.cache.series_id(s))
            missing = [d for d in days if d not in st or (self.refetch_errors and st[d][0] == "error")
                       or (self.refetch_empty and st[d][0] == "empty")]
            if s.kind == "opt":   # one weekday per call
                jobs += [(s, d, d, [d]) for d in missing]
            else:
                jobs += [(s, frm, to, ds) for frm, to, ds in plan_windows(missing, IDX_WINDOW_DAYS)]
        return jobs

    def run(self, series: list[Series], start: date, end_incl: date, only_days: dict[Series, set[str]] | None = None) -> dict:
        jobs = self.todo(series, start, end_incl, only_days)
        total = len(jobs)
        summary = {"windows_planned": total, "windows_done": 0, "bars": 0, "request_errors": 0, "stopped": None}
        if not total:
            print("Nothing to download: every requested day is already in the cache.", file=self.out)
            return summary
        print(f"{total} requests to make ({len(series)} series, {start} to {end_incl}, one weekday per option call, "
              f"securityId as {self.style.security_id}, interval as {self.style.interval}). "
              f"Ctrl+C stops safely; re-run the same command to resume.", file=self.out)
        t0 = time.monotonic()
        consecutive_errors = 0
        try:
            for k, (s, frm, to, ds) in enumerate(jobs, 1):
                sid = self.cache.series_id(s)
                daily = s.kind == "idx" and s.interval == 0
                endpoint = "/charts/rollingoption" if s.kind == "opt" else ("/charts/historical" if daily else "/charts/intraday")
                body = (option_body(s, frm, self.style) if s.kind == "opt"
                        else daily_body(s, frm, to, self.style) if daily else index_body(s, frm, to, self.style))
                try:
                    payload = self.client.post(endpoint, body)
                except RequestError as e:
                    self.cache.log_error(sid, ds, str(e))
                    summary["request_errors"] += 1
                    consecutive_errors += 1
                    print(f"[{k}/{total}] {s.describe()} {frm}: REFUSED. {e}\n    request sent: {json.dumps(body)}"
                          "\n    logged as a gap; it is retried on the next run", file=self.out)
                    if consecutive_errors >= 5:
                        summary["stopped"] = (f"5 refused requests in a row. Last one: {e}. Run `python -m straddle_lab.dhan "
                                              "diagnose` to find request settings Dhan accepts.")
                        break
                    continue
                consecutive_errors = 0
                by_day = parse_option(payload, s.opt_type) if s.kind == "opt" else parse_index(payload)
                by_day = {d: r for d, r in by_day.items() if d in set(ds)}
                raw = (endpoint, json.dumps(body), json.dumps(payload).encode()) if self.keep_raw else None
                self.cache.store_window(sid, s.kind, ds, by_day, raw)
                n = sum(len(v) for v in by_day.values())
                summary["windows_done"] += 1
                summary["bars"] += n
                el = time.monotonic() - t0
                eta = el / k * (total - k)
                span = frm if s.kind == "opt" else f"{frm}..{to}"
                cover = "" if s.kind == "opt" else f" on {len(by_day)}/{len(ds)} weekdays"
                print(f"[{k}/{total}] {s.describe()} {span}: {n:,} bars{cover}"
                      f" | {self.client.requests_made / max(el, 1e-9):.1f} req/s | ETA {eta / 60:.1f} min", file=self.out)
        except AuthError as e:
            summary["stopped"] = str(e)
        except DailyLimitReached as e:
            summary["stopped"] = str(e)
        except KeyboardInterrupt:
            summary["stopped"] = "interrupted (Ctrl+C). Completed windows are saved; re-run to resume."
        except DhanError as e:
            summary["stopped"] = f"{e}. Completed windows are saved; re-run to resume."
        return summary
