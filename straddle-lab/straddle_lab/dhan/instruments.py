"""Underlyings, expiry calendar rules and lot sizes.

Expiry dates and lot sizes are NOT returned by the rolling-option API, so they come from here. The
weekday rules and lot sizes below are best-effort and unverified: check them against NSE/BSE circulars
or bhavcopy files, and override with --expiries-csv / --lot-sizes-csv / --lot-size where they are wrong.
The data-quality report cross-checks every expiry against roll points detected in the data itself.
"""
from __future__ import annotations

import calendar as _cal
import csv
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path


@dataclass(frozen=True)
class Underlying:
    symbol: str
    security_id: str
    fno_segment: str
    option_instrument: str
    index_segment: str
    index_instrument: str
    strike_step: float | None  # informational; the converter always uses the per-candle strike


INDICES = {
    "NIFTY": Underlying("NIFTY", "13", "NSE_FNO", "OPTIDX", "IDX_I", "INDEX", 50),
    "BANKNIFTY": Underlying("BANKNIFTY", "25", "NSE_FNO", "OPTIDX", "IDX_I", "INDEX", 100),
    "FINNIFTY": Underlying("FINNIFTY", "27", "NSE_FNO", "OPTIDX", "IDX_I", "INDEX", 50),
    "MIDCPNIFTY": Underlying("MIDCPNIFTY", "442", "NSE_FNO", "OPTIDX", "IDX_I", "INDEX", 25),
    "SENSEX": Underlying("SENSEX", "51", "BSE_FNO", "OPTIDX", "IDX_I", "INDEX", 100),
}


def resolve_underlying(symbol: str, security_id: str | None = None) -> Underlying:
    symbol = symbol.upper()
    if symbol in INDICES and not security_id:
        return INDICES[symbol]
    if not security_id:
        raise SystemExit(f"{symbol} is not a known index; pass --security-id (Dhan's id for the stock, from "
                         "api-scrip-master.csv) to download stock options")
    if symbol in INDICES:
        u = INDICES[symbol]
        return Underlying(symbol, security_id, u.fno_segment, u.option_instrument, u.index_segment, u.index_instrument, u.strike_step)
    return Underlying(symbol, security_id, "NSE_FNO", "OPTSTK", "NSE_EQ", "EQUITY", None)


def max_offset(u: Underlying, expiry_code: int) -> int:
    """Dhan: up to ATM+-10 for index options near expiry, ATM+-3 for all other contracts. 'Near expiry' is
    read as the nearest expiry (code 0 or 1 depending on Dhan's numbering; see the probe command)."""
    return 10 if u.option_instrument == "OPTIDX" and expiry_code <= 1 else 3


def labels(n_below: int, n_above: int) -> list[str]:
    return [("ATM" if o == 0 else f"ATM{o:+d}") for o in range(-n_below, n_above + 1)]


def parse_strikes(spec: str, u: Underlying, expiry_code: int) -> list[str]:
    """'ATM' | 'ATM+-5' | '-3:+7' | 'ATM,ATM+1,ATM-1'"""
    spec = spec.replace(" ", "")
    lim = max_offset(u, expiry_code)
    if spec.upper().startswith("ATM+-") or spec.upper().startswith("ATM±"):
        n = int(spec.split("-", 1)[1] if "+-" in spec else spec[4:])
        out = labels(n, n)
    elif ":" in spec:
        a, b = spec.split(":")
        out = labels(-int(a), int(b))
    else:
        out = [x.upper() for x in spec.split(",") if x]
    for x in out:
        off = 0 if x == "ATM" else int(x[3:])
        if not x.startswith("ATM") or abs(off) > lim:
            raise SystemExit(f"strike label {x} is outside Dhan's documented window ATM+-{lim} for this series")
    return out


# --- expiry rules ---------------------------------------------------------------------------------
# (from, to_inclusive, weekday) with Monday=0. Monthly expiry = last such weekday of the month.
_TUE, _WED, _THU, _FRI = 1, 2, 3, 4
WEEKLY_RULES = {
    "NIFTY": [("2000-01-01", "2025-08-31", _THU), ("2025-09-01", "2099-12-31", _TUE)],
    "BANKNIFTY": [("2000-01-01", "2023-09-03", _THU), ("2023-09-04", "2024-11-13", _WED)],  # weeklies discontinued Nov 2024
    "FINNIFTY": [("2021-01-01", "2024-11-19", _TUE)],
    "MIDCPNIFTY": [("2023-01-01", "2024-11-18", 0)],
    "SENSEX": [("2023-05-01", "2024-12-31", _FRI), ("2025-01-01", "2025-08-31", _TUE), ("2025-09-01", "2099-12-31", _THU)],
}
MONTHLY_RULES = {
    "NIFTY": [("2000-01-01", "2025-08-31", _THU), ("2025-09-01", "2099-12-31", _TUE)],
    "BANKNIFTY": [("2000-01-01", "2024-02-29", _THU), ("2024-03-01", "2024-12-31", _WED),
                  ("2025-01-01", "2025-08-31", _THU), ("2025-09-01", "2099-12-31", _TUE)],
    "FINNIFTY": [("2021-01-01", "2024-12-31", _TUE), ("2025-01-01", "2025-08-31", _THU), ("2025-09-01", "2099-12-31", _TUE)],
    "MIDCPNIFTY": [("2023-01-01", "2024-12-31", 0), ("2025-01-01", "2025-08-31", _THU), ("2025-09-01", "2099-12-31", _TUE)],
    "SENSEX": [("2023-05-01", "2024-12-31", _FRI), ("2025-01-01", "2025-08-31", _TUE), ("2025-09-01", "2099-12-31", _THU)],
    "_STOCK": [("2000-01-01", "2025-08-31", _THU), ("2025-09-01", "2099-12-31", _TUE)],
}


def _weekday_for(rules, d: date):
    for a, b, wd in rules:
        if date.fromisoformat(a) <= d <= date.fromisoformat(b):
            return wd
    return None


def _last_weekday(y: int, m: int, wd: int) -> date:
    last = date(y, m, _cal.monthrange(y, m)[1])
    return last - timedelta(days=(last.weekday() - wd) % 7)


class ExpiryCalendar:
    """Maps a trading day to the expiry of the nearest (or n-th) contract of a series.

    trading_days: the days with data (holidays are inferred as weekdays without data inside the data range).
    overrides: explicit expiry dates (from --expiries-csv) that replace the rules entirely when given.
    """

    def __init__(self, symbol: str, flag: str, trading_days: set[str], overrides: list[str] | None = None):
        self.symbol, self.flag = symbol.upper(), flag
        self.td = set(trading_days)
        self.last_data_day = max(self.td) if self.td else "0000-00-00"
        self.overrides = sorted(overrides) if overrides else None
        self.unverified: set[str] = set()

    def _is_trading(self, d: date) -> bool:
        s = d.isoformat()
        if s > self.last_data_day:
            if d.weekday() < 5:
                self.unverified.add(s)
            return d.weekday() < 5
        return s in self.td

    def _shift(self, d: date) -> date:
        while not self._is_trading(d):
            d -= timedelta(days=1)
        return d

    def _nominal_after(self, d: date) -> date | None:
        if self.flag == "WEEK":
            rules = WEEKLY_RULES.get(self.symbol)
            if rules is None:
                raise SystemExit(f"no weekly expiry rule for {self.symbol}; use --expiry-flag MONTH or --expiries-csv")
            wd = _weekday_for(rules, d)
            if wd is None:
                return None
            return d + timedelta(days=(wd - d.weekday()) % 7)
        rules = MONTHLY_RULES.get(self.symbol, MONTHLY_RULES["_STOCK"])
        y, m = d.year, d.month
        for _ in range(3):
            wd = _weekday_for(rules, date(y, m, 15))
            if wd is None:
                return None
            cand = _last_weekday(y, m, wd)
            if self._shift(cand) >= d:
                return cand
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return None

    def expiry_for(self, day: str, n: int = 1) -> str | None:
        """Expiry of the n-th contract (1 = nearest) live on `day`."""
        if self.overrides is not None:
            later = [e for e in self.overrides if e >= day]
            return later[n - 1] if len(later) >= n else None
        d = date.fromisoformat(day)
        out = None
        for _ in range(n):
            nom = self._nominal_after(d)
            if nom is None:
                return None
            act = self._shift(nom)
            if act < d:  # nominal expiry was a holiday before today: take the next one
                nom = self._nominal_after(nom + timedelta(days=1))
                if nom is None:
                    return None
                act = self._shift(nom)
            out = act
            d = act + timedelta(days=1)
        return out.isoformat() if out else None


def read_expiries_csv(path: str, symbol: str | None = None) -> tuple[list[str], dict]:
    """A CSV with an `expiry` column (YYYY-MM-DD); optional `symbol` (rows for other symbols are skipped)
    and `lot_size`. Returns (expiries, {(symbol, expiry): (lot, source)})."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    col = "expiry" if rows and "expiry" in rows[0] else list(rows[0].keys())[0]
    exps, lots = set(), {}
    for r in rows:
        if not (r.get(col) or "").strip():
            continue
        if symbol and r.get("symbol") and r["symbol"].strip().upper() != symbol.upper():
            continue
        e = date.fromisoformat(r[col].strip()[:10]).isoformat()
        exps.add(e)
        if (r.get("lot_size") or "").strip() and symbol:
            lots[(symbol.upper(), e)] = (int(float(r["lot_size"])), f"your table {Path(path).name}")
    return sorted(exps), lots


class LotSizes:
    def __init__(self, path: str | None = None, fixed: int | None = None, exact: dict | None = None):
        self.fixed = fixed
        self.exact = exact or {}          # {(symbol, expiry): (lot, source)}: bhavcopy or your table
        self.used: Counter = Counter()
        self.rows: dict[str, list[tuple[str, int]]] = {}
        self.unverified = False
        p = Path(path) if path else Path(__file__).with_name("data") / "lot_sizes.csv"
        if fixed is None:
            with open(p, newline="") as f:
                for r in csv.DictReader(f):
                    self.rows.setdefault(r["symbol"].strip().upper(), []).append((r["from_expiry"].strip(), int(r["lot_size"])))
                    if "UNVERIFIED" in (r.get("note") or "").upper():
                        self.unverified = True
            for v in self.rows.values():
                v.sort()
        self.source = f"fixed {fixed}" if fixed is not None else str(p)

    def for_expiry(self, symbol: str, expiry: str) -> int | None:
        return self.lookup(symbol, expiry)[0]

    def lookup(self, symbol: str, expiry: str) -> tuple[int | None, str]:
        if self.fixed is not None:
            return self.fixed, f"--lot-size {self.fixed}"
        hit = self.exact.get((symbol.upper(), expiry))
        if hit and hit[0]:
            self.used[hit[1]] += 1
            return hit
        rows = self.rows.get(symbol.upper())
        lot = None
        for frm, n in rows or []:
            if expiry >= frm:
                lot = n
        src = "bundled table (UNVERIFIED)" if self.unverified else f"table {self.source}"
        if lot:
            self.used[src] += 1
        return lot, src if lot else "none"
