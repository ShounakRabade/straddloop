"""Cache -> the lab's CSV formats.

Intraday (straddle, ORB): underlying.csv (timestamp, open, high, low, close, symbol) and options.csv
(timestamp, expiry, strike, option_type, open, high, low, close, lot_size, volume, oi, iv). There is no
bid/ask in this source, so the engines fill at bar open +- the configured slippage (slip_pct, slip_ticks).

Daily (four-leg): one row per contract per day: date, symbol, expiry, strike, option_type, open, high,
low, close, lot_size, volume, oi, underlying.

Strikes are the per-candle `strike` field Dhan returns, never ATM + n x step. Rows that come back
under different labels for the same (minute, strike, type) are merged; conflicting prices are counted.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd

from .cache import Cache, Series
from .download import IST, index_series, option_series, weekdays
from .instruments import ExpiryCalendar, LotSizes, Underlying

SESSION_START, SESSION_END = 9 * 60 + 15, 15 * 60 + 30


def _epoch(d: str) -> int:
    return int(datetime.fromisoformat(d).replace(tzinfo=IST).timestamp())


def cached_option_series(cache: Cache, u: Underlying, flag: str, code: int, interval: int) -> list[tuple[int, Series]]:
    return [(sid, s) for sid, s in cache.all_series()
            if s.kind == "opt" and s.security_id == u.security_id and s.segment == u.fno_segment
            and s.expiry_flag == flag and s.expiry_code == code and s.interval == interval]


def raw_frames(cache: Cache, u: Underlying, flag: str, code: int, interval: int, start: str, end: str):
    """Returns (options_df with label/opt_type columns, index_df or None) for [start, end] inclusive."""
    a, b = _epoch(start), _epoch((date.fromisoformat(end) + timedelta(days=1)).isoformat())
    parts = []
    for sid, s in cached_option_series(cache, u, flag, code, interval):
        rows = cache.opt_rows(sid, a, b)
        if rows:
            df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume", "oi", "iv", "strike", "spot"])
            df["label"], df["option_type"] = s.label, s.opt_type
            parts.append(df)
    o = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
        columns=["ts", "open", "high", "low", "close", "volume", "oi", "iv", "strike", "spot", "label", "option_type"])
    isid = cache.series_id(index_series(u, interval))
    irows = cache.idx_rows(isid, a, b)
    i = pd.DataFrame(irows, columns=["ts", "open", "high", "low", "close", "volume"]) if irows else None
    for df in (o, i):
        if df is not None and len(df):
            t = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
            df["dt"] = t
            df["date"] = t.dt.strftime("%Y-%m-%d")
            df["m"] = t.dt.hour * 60 + t.dt.minute
    return o, i


def merge_labels(o: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """One row per (ts, strike, type). Returns (merged, stats)."""
    stats = {"rows_in": int(len(o)), "missing_strike": 0, "label_overlaps": 0, "label_conflicts": 0}
    if not len(o):
        return o, stats
    miss = o["strike"].isna()
    stats["missing_strike"] = int(miss.sum())
    o = o[~miss].copy()
    o["is_atm"] = o["label"] == "ATM"
    o["abs_off"] = o["label"].map(lambda x: 0 if x == "ATM" else abs(int(x[3:])))
    o = o.sort_values(["ts", "option_type", "strike", "abs_off"])
    key = ["ts", "option_type", "strike"]
    dup = o.duplicated(key, keep=False)
    if dup.any():
        g = o[dup].groupby(key)
        stats["label_overlaps"] = int(g.ngroups)
        spread = g["close"].agg(lambda x: x.max() - x.min())
        stats["label_conflicts"] = int((spread > 0.051).sum())
    o = o.drop_duplicates(key, keep="first").drop(columns=["is_atm", "abs_off"])
    stats["rows_out"] = int(len(o))
    return o, stats


def resample(df: pd.DataFrame, minutes: int, by: list[str]) -> tuple[pd.DataFrame, int]:
    """1-minute -> N-minute bars on the 09:15 grid; buckets missing any minute are dropped (counted)."""
    if minutes <= 1 or not len(df):
        return df, 0
    df = df.copy()
    df["bucket"] = SESSION_START + ((df["m"] - SESSION_START) // minutes) * minutes
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "ts": "first", "m": "count"}
    for c in ("volume",):
        if c in df.columns:
            agg[c] = "sum"
    for c in ("oi", "iv", "spot"):
        if c in df.columns:
            agg[c] = "last"
    g = df.sort_values("ts").groupby(by + ["date", "bucket"], as_index=False).agg(agg)
    full = g["m"] == minutes
    dropped = int((~full).sum())
    g = g[full].copy()
    g["m"] = g["bucket"]
    g["dt"] = pd.to_datetime(g["date"]) + pd.to_timedelta(g["m"], unit="m")
    return g.drop(columns=["bucket"]), dropped


class Conversion:
    def __init__(self, cache: Cache, u: Underlying, flag: str, code: int, interval: int,
                 expiry_rank: int, lots: LotSizes, expiries_override: list[str] | None = None,
                 bar_minutes: int | None = None, underlying_source: str = "auto", expiry_source: str = "weekday rules"):
        self.cache, self.u, self.flag, self.code, self.interval = cache, u, flag, code, interval
        self.rank, self.lots, self.override = expiry_rank, lots, expiries_override
        self.bar = bar_minutes or interval
        self.usrc = underlying_source
        self.expiry_source = expiry_source

    def frames(self, start: str, end: str, calendar_days: set[str] | None = None):
        """Returns (underlying_df, options_df, info) in the lab's intraday column layout."""
        o, i = raw_frames(self.cache, self.u, self.flag, self.code, self.interval, start, end)
        o, stats = merge_labels(o)
        info = {"merge": stats, "underlying_source": None, "bar_minutes": self.bar, "resample_dropped": {}}
        if len(o):
            o = o[(o["m"] >= SESSION_START) & (o["m"] < SESSION_END)]
        # underlying: index candles when present, else the option rows' spot field (close only)
        if i is not None and len(i) and self.usrc in ("auto", "index"):
            und = i[(i["m"] >= SESSION_START) & (i["m"] < SESSION_END)].copy()
            info["underlying_source"] = "index candles (/charts/intraday)"
        elif self.usrc in ("auto", "spot") and len(o):
            sp = o.dropna(subset=["spot"]).assign(_atm=lambda x: x["label"] != "ATM").sort_values(["ts", "_atm"])
            sp = sp.drop_duplicates("ts")[["ts", "dt", "date", "m", "spot"]]
            und = sp.rename(columns={"spot": "close"})
            und["open"] = und["high"] = und["low"] = und["close"]
            info["underlying_source"] = "option spot field (open=high=low=close; opening-range rules see no intrabar range)"
        else:
            und = pd.DataFrame(columns=["ts", "dt", "date", "m", "open", "high", "low", "close"])
            info["underlying_source"] = "none"
        if self.bar != self.interval:
            if self.interval != 1:
                raise SystemExit("--bar-minutes needs 1-minute data in the cache")
            und, du = resample(und, self.bar, [])
            o, do = resample(o, self.bar, ["option_type", "strike"])
            info["resample_dropped"] = {"underlying": du, "options": do}
        days = set(und["date"]) | set(o["date"]) if len(o) or len(und) else set()
        cal = ExpiryCalendar(self.u.symbol, self.flag, calendar_days or days, self.override)
        exp = {d: cal.expiry_for(d, self.rank) for d in sorted(days)}
        info["expiry_by_day"] = exp
        info["expiries_unverified"] = sorted(cal.unverified)
        if len(o):
            o["expiry"] = o["date"].map(exp)
            o["lot_size"] = o["expiry"].map(lambda e: self.lots.for_expiry(self.u.symbol, e) if e else None)
        looked = {e: self.lots.lookup(self.u.symbol, e) for e in sorted({x for x in exp.values() if x})}
        info["lot_sizes"] = {e: v[0] for e, v in looked.items()}
        info["lot_sources"] = {e: v[1] for e, v in looked.items()}
        srcs = sorted(set(info["lot_sources"].values()))
        info["lot_source"] = ", ".join(srcs) if srcs else "none"
        info["expiry_source"] = self.expiry_source
        return und, o, info

    @staticmethod
    def to_lab_intraday(und: pd.DataFrame, o: pd.DataFrame, symbol: str):
        U = pd.DataFrame({"timestamp": und["dt"].dt.strftime("%Y-%m-%d %H:%M"), "open": und["open"], "high": und["high"],
                          "low": und["low"], "close": und["close"], "symbol": symbol}) if len(und) else \
            pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "symbol"])
        if len(o):
            o = o[o["expiry"].notna() & o["lot_size"].notna()]
            O = pd.DataFrame({"timestamp": o["dt"].dt.strftime("%Y-%m-%d %H:%M"), "expiry": o["expiry"],
                              "strike": o["strike"].map(lambda k: int(k) if float(k).is_integer() else k),
                              "option_type": o["option_type"], "open": o["open"], "high": o["high"], "low": o["low"],
                              "close": o["close"], "lot_size": o["lot_size"].astype(int),
                              "volume": o["volume"], "oi": o["oi"], "iv": o["iv"]})
            O = O.sort_values(["timestamp", "option_type", "strike"])
        else:
            O = pd.DataFrame(columns=["timestamp", "expiry", "strike", "option_type", "open", "high", "low", "close", "lot_size"])
        return U.sort_values("timestamp"), O

    @staticmethod
    def to_lab_daily(o: pd.DataFrame, symbol: str):
        if not len(o):
            return pd.DataFrame(columns=["date", "symbol", "expiry", "strike", "option_type", "close", "lot_size"])
        o = o[o["expiry"].notna() & o["lot_size"].notna()].sort_values("ts")
        g = o.groupby(["date", "expiry", "strike", "option_type"], as_index=False).agg(
            open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
            lot_size=("lot_size", "last"), volume=("volume", "sum"), oi=("oi", "last"), underlying=("spot", "last"))
        g.insert(1, "symbol", symbol)
        g["lot_size"] = g["lot_size"].astype(int)
        return g


def month_chunks(start: str, end: str) -> list[tuple[str, str]]:
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    out = []
    while a <= b:
        nxt = (a.replace(day=1) + timedelta(days=32)).replace(day=1)
        out.append((a.isoformat(), min(b, nxt - timedelta(days=1)).isoformat()))
        a = nxt
    return out


def cached_days(cache: Cache, u: Underlying, flag: str, code: int, interval: int) -> set[str]:
    """Days on which any cached series of this underlying has candles: the trading-day calendar."""
    sids = [sid for sid, _ in cached_option_series(cache, u, flag, code, interval)]
    sids.append(cache.series_id(index_series(u, interval)))
    q = f"SELECT DISTINCT day FROM fetch_log WHERE status='ok' AND series_id IN ({','.join('?' * len(sids))})"
    return {r[0] for r in cache.db.execute(q, sids)}


__all__ = ["Conversion", "month_chunks", "cached_days", "weekdays", "option_series"]
