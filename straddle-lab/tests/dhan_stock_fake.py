"""A fake Dhan API for the stock pull: /charts/historical (daily), /charts/intraday (1-minute, equities) and
/charts/rollingoption (ATM stock options), plus a tiny scrip master. Deterministic; no network.
Daily close of the day is the last 1-minute close of that day, as on the exchange."""
from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
SYMS = [f"S{i:02d}" for i in range(1, 15)]
IDS = {s: str(1000 + i) for i, s in enumerate(SYMS, 1)}
SYM_OF = {v: k for k, v in IDS.items()}
LOTS = {s: 100 + 25 * i for i, s in enumerate(SYMS)}
ORIGIN = date(2025, 9, 1)


def trading(d: date) -> bool:
    return d.weekday() < 5


def days_between(frm: str, to_excl: str):
    d, e = date.fromisoformat(frm[:10]), date.fromisoformat(to_excl[:10])
    while d < e:
        if trading(d):
            yield d
        d += timedelta(days=1)


_close: dict = {}


def close_of(sym: str, d: date) -> float:
    """Close on trading day d (a seeded walk from ORIGIN)."""
    key = (sym, d)
    if key in _close:
        return _close[key]
    i = SYMS.index(sym)
    px, x = 500.0 + 130 * i, ORIGIN
    while x <= d:
        if trading(x):
            px *= 1 + random.Random(f"{sym}{x}").gauss(0, 0.02)
            _close[(sym, x)] = round(px, 2)
        x += timedelta(days=1)
    return _close[key]


def prev_trading(d: date) -> date:
    d -= timedelta(days=1)
    while not trading(d):
        d -= timedelta(days=1)
    return d


def volume_of(sym: str, d: date) -> float:
    i = SYMS.index(sym)
    return round(200000 * (1 + 0.6 * ((i * 7) % 14)) * (1 + random.Random(f"v{sym}{d}").random()), 0)


def minute_path(sym: str, d: date):
    """375 (open, high, low, close, volume) tuples; the last close equals the day's close."""
    a, b = close_of(sym, prev_trading(d)), close_of(sym, d)
    rnd = random.Random(f"m{sym}{d}")
    out, prev = [], a
    for i in range(375):
        target = a + (b - a) * (i + 1) / 375
        c = b if i == 374 else target * (1 + rnd.gauss(0, 0.0004))
        out.append((prev, max(prev, c) * 1.0002, min(prev, c) * 0.9998, c, 100.0))
        prev = c
    return out


def stamp(d: date, minute: int) -> int:
    return int(datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).timestamp()) + 60 * minute


def scrip_master_csv() -> str:
    head = ["SEM_EXM_EXCH_ID", "SEM_SEGMENT", "SEM_SMST_SECURITY_ID", "SEM_INSTRUMENT_NAME", "SEM_TRADING_SYMBOL", "SEM_LOT_UNITS", "SEM_SERIES"]
    rows = [",".join(head)]
    for s in SYMS:
        rows.append(f"NSE,E,{IDS[s]},EQUITY,{s},1,EQ")
        rows.append(f"NSE,D,{50000 + int(IDS[s])},OPTSTK,{s}-Dec2025-{int(close_of(s, date(2025, 10, 1)))}-CE,{LOTS[s]},")
    rows.append("NSE,E,999,EQUITY,NOTFO,1,EQ")                      # a stock with no F&O: must be ignored
    rows.append("BSE,E,998,EQUITY,BSEONLY,1,A")                     # another exchange: must be ignored
    return "\n".join(rows) + "\n"


class FakeStockDhan:
    def __init__(self, fail_auth_after: int | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.fail_auth_after = fail_auth_after
        self.headers_seen = []

    def __call__(self, url, body, headers, timeout):
        self.headers_seen.append(dict(headers))
        if self.fail_auth_after is not None and len(self.calls) >= self.fail_auth_after:
            return 401, json.dumps({"errorType": "Invalid_Authentication", "errorCode": "DH-901", "errorMessage": "expired"})
        b = json.loads(body)
        ep = url.split("/v2")[-1]
        self.calls.append((ep, b))
        if ep == "/charts/historical":
            return 200, json.dumps(self.daily(b))
        if ep == "/charts/intraday":
            return 200, json.dumps(self.intraday(b))
        if ep == "/charts/rollingoption":
            return 200, json.dumps(self.rolling(b))
        return 404, "{}"

    def daily(self, b):
        sym = SYM_OF[str(b["securityId"])]
        out = {k: [] for k in ("open", "high", "low", "close", "volume", "timestamp")}
        for d in days_between(b["fromDate"], b["toDate"]):
            c = close_of(sym, d)
            out["open"].append(close_of(sym, prev_trading(d)))
            out["high"].append(c * 1.01)
            out["low"].append(c * 0.99)
            out["close"].append(c)
            out["volume"].append(volume_of(sym, d))
            out["timestamp"].append(int(datetime(d.year, d.month, d.day, tzinfo=IST).timestamp()))
        return out

    def intraday(self, b):
        sym = SYM_OF[str(b["securityId"])]
        out = {k: [] for k in ("open", "high", "low", "close", "volume", "timestamp")}
        for d in days_between(b["fromDate"], b["toDate"]):
            for i, (o, h, l, c, v) in enumerate(minute_path(sym, d)):
                for k, x in zip(("open", "high", "low", "close", "volume"), (o, h, l, c, v)):
                    out[k].append(round(x, 2))
                out["timestamp"].append(stamp(d, i))
        return out

    def rolling(self, b):
        sym = SYM_OF[str(b["securityId"])]
        cp = "CE" if b["drvOptionType"] == "CALL" else "PE"
        blk = {k: [] for k in ("open", "high", "low", "close", "volume", "oi", "iv", "strike", "spot", "timestamp")}
        d = date.fromisoformat(b["fromDate"])
        if trading(d):
            path = minute_path(sym, d)
            K = round(path[0][0] / 10) * 10
            prev = None
            for i, (o, h, l, c, v) in enumerate(path):
                intrinsic = max(c - K, 0) if cp == "CE" else max(K - c, 0)
                px = round(0.02 * K + intrinsic, 2)
                o_px = px if prev is None else prev
                blk["open"].append(o_px); blk["close"].append(px)
                blk["high"].append(max(o_px, px)); blk["low"].append(min(o_px, px))
                blk["volume"].append(500); blk["oi"].append(10000); blk["iv"].append(25.0)
                blk["strike"].append(float(K)); blk["spot"].append(round(c, 2)); blk["timestamp"].append(stamp(d, i))
                prev = px
        return {"data": {"ce": blk if cp == "CE" else None, "pe": blk if cp == "PE" else None}}
