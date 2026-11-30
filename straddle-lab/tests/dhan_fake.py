"""A fake Dhan API for offline tests. It answers /charts/rollingoption and /charts/intraday in the
documented response shape from a deterministic model: a per-day random-walk spot, strikes on a 50 grid,
Black-Scholes prices (r = 0) and NIFTY's weekday expiry rules with a holiday list.

Behaviour measured on the live API (19 Nov 2026): rollingoption takes one day per call with fromDate = toDate
(inclusive) and answers DH-905 to any longer span; weekends/holidays give an empty 200; expiryCode 0 is
rejected, 1 = nearest, 2 = next; ATM+11 and beyond come back empty.
"""
from __future__ import annotations

import json
import math
import random
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
HOLIDAYS = {"2024-03-08", "2024-03-25", "2024-03-29", "2025-10-02", "2025-10-21"}


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(S, K, T, vol, cp):
    if T <= 0:
        return max(0.0, S - K) if cp == "CE" else max(0.0, K - S)
    d1 = (math.log(S / K) + 0.5 * vol * vol * T) / (vol * math.sqrt(T))
    d2 = d1 - vol * math.sqrt(T)
    return S * _ncdf(d1) - K * _ncdf(d2) if cp == "CE" else K * _ncdf(-d2) - S * _ncdf(-d1)


def trading(d: date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in HOLIDAYS


def expiries_after(d: date, n: int) -> date:
    out, x = [], d
    while len(out) < n:
        wd = 3 if x < date(2025, 9, 1) else 1
        nom = x + timedelta(days=(wd - x.weekday()) % 7)
        act = nom
        while not trading(act):
            act -= timedelta(days=1)
        if act >= d and (not out or act > out[-1]):
            out.append(act)
        x = nom + timedelta(days=1)
    return out[n - 1]


class FakeDhan:
    def __init__(self, fail_auth_after: int | None = None, rate_limit_once: bool = False, drop_minutes=None,
                 strict: dict | None = None):
        # strict: {"security_id": int|str, "interval": int|str, "max_days": n} -> 400 DH-905 when violated
        self.strict = strict or {}
        self.bodies = []
        self.calls = []
        self.fail_auth_after = fail_auth_after
        self.rate_limit_once = rate_limit_once
        self.drop_minutes = drop_minutes or set()  # (day, minute) pairs missing from option responses
        self.headers_seen = []
        self._paths = {}

    def path(self, day: str):
        if day not in self._paths:
            rnd = random.Random(day)
            s = 22000 + 40 * (date.fromisoformat(day) - date(2024, 1, 1)).days ** 0.5 * 10
            open_ = s * (1 + rnd.gauss(0, 0.004))
            pts = []
            x = open_
            for _ in range(375):
                x *= 1 + rnd.gauss(0, 0.0006)
                pts.append(x)
            self._paths[day] = pts
        return self._paths[day]

    def __call__(self, url, body, headers, timeout):
        self.calls.append(url)
        self.headers_seen.append(dict(headers))
        if self.rate_limit_once:
            self.rate_limit_once = False
            return 429, json.dumps({"errorType": "Rate", "errorCode": "DH-904", "errorMessage": "Too many requests"})
        if self.fail_auth_after is not None and len(self.calls) > self.fail_auth_after:
            return 401, json.dumps({"errorType": "Invalid_Authentication", "errorCode": "DH-901",
                                    "errorMessage": "Client ID or user generated access token is invalid or expired."})
        b = json.loads(body)
        self.bodies.append(b)
        st = self.strict
        bad = None
        if "security_id" in st and not isinstance(b["securityId"], st["security_id"]):
            bad = "Invalid SecurityId"
        elif "interval" in st and not isinstance(b["interval"], st["interval"]):
            bad = "Invalid interval"
        elif url.endswith("rollingoption") and b["toDate"] != b["fromDate"]:
            bad = "Invalid Request"
        elif url.endswith("rollingoption") and int(b["expiryCode"]) < 1:
            bad = "Invalid Expiry"
        if bad:
            return 400, json.dumps({"errorType": "Input_Exception", "errorCode": "DH-905", "errorMessage": bad})
        if url.endswith("/charts/intraday"):
            return 200, json.dumps(self.intraday(b))
        return 200, json.dumps(self.rolling(b))

    def _days(self, frm, to_excl):
        d, e = date.fromisoformat(frm[:10]), date.fromisoformat(to_excl[:10])
        while d < e:
            if trading(d):
                yield d
            d += timedelta(days=1)

    def intraday(self, b):
        out = {k: [] for k in ("open", "high", "low", "close", "volume", "timestamp")}
        step = int(b["interval"])
        for d in self._days(b["fromDate"], b["toDate"]):
            p = self.path(d.isoformat())
            prev = p[0] / (1 + 0.0003)
            for i in range(0, 375, step):
                seg = p[i:i + step]
                o = prev
                out["open"].append(round(o, 2))
                out["high"].append(round(max(o, *seg), 2))
                out["low"].append(round(min(o, *seg), 2))
                out["close"].append(round(seg[-1], 2))
                out["volume"].append(0)
                out["timestamp"].append(int(datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).timestamp()) + 60 * i)
                prev = seg[-1]
        return out

    def rolling(self, b):
        lab, cp, code = b["strike"], "CE" if b["drvOptionType"] == "CALL" else "PE", int(b["expiryCode"])
        off = 0 if lab == "ATM" else int(lab[3:])
        step = int(b["interval"])
        blk = {k: [] for k in ("open", "high", "low", "close", "volume", "oi", "iv", "strike", "spot", "timestamp")}
        if abs(off) > 10:
            return {"data": {"ce": None, "pe": None}}
        to_excl = (date.fromisoformat(b["toDate"]) + timedelta(days=1)).isoformat()
        for d in self._days(b["fromDate"], to_excl):
            exp = expiries_after(d, code)
            p = self.path(d.isoformat())
            for i in range(0, 375, step):
                if (d.isoformat(), 555 + i) in self.drop_minutes:
                    continue
                S = p[i]
                K = round(S / 50) * 50 + off * 50
                mins_left = (exp - d).days * 375 + (375 - i)
                T = mins_left / 375 / 365 + 1e-6
                px = [bs(x, K, T - j / 375 / 365, 0.14, cp) for j, x in enumerate([p[max(0, i - 1)], *p[i:i + step]])]
                o, c = px[0], px[-1]
                blk["open"].append(round(max(0.05, o), 2))
                blk["high"].append(round(max(0.05, *px), 2))
                blk["low"].append(round(max(0.05, min(px)), 2))
                blk["close"].append(round(max(0.05, c), 2))
                blk["volume"].append(1000)
                blk["oi"].append(50000)
                blk["iv"].append(14.0)
                blk["strike"].append(float(K))
                blk["spot"].append(round(S, 2))
                blk["timestamp"].append(int(datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).timestamp()) + 60 * i)
        return {"data": {"ce": blk if cp == "CE" else None, "pe": blk if cp == "PE" else None}}
