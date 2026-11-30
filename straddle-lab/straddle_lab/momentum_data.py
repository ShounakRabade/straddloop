"""Strategy 4 data: CSV import, validation and quality report, and an ILLUSTRATIVE synthetic generator.

Three CSV files (one row per bar or per daily record; date ISO yyyy-mm-dd; time HH:MM = bar start, IST):

  daily   date, symbol, close, turnover[, band_pct][, in_fo]
          close is split/bonus adjusted; turnover in rupees on that day; band_pct is the circuit band in %
          (blank if unknown); in_fo 1/0 marks F&O eligibility on that day (absent = every symbol is F&O).
  stock   date, symbol, time, open, high, low, close, volume       intraday stock bars, same grid as options
  option  date, symbol, expiry, strike, option_type, time, open, high, low, close, volume, lot_size
          intraday option bars for every listed strike you may trade; lot_size is the contract lot that day.

Optional: a bhavcopy CSV with date, symbol, close (NSE column names DATE1, SYMBOL, CLOSE_PRICE also accepted)
to cross-check the daily closes.

`validate_momentum` returns a report with PASS / INFO / WARN / FAIL checks and a verdict. A FAIL verdict
means the backtest must not be read; the CLI refuses to run it unless you pass --allow-flagged, and then
every result is labelled. Rows with unusable prices are dropped and counted, never estimated.

`synthetic_frames` builds a labelled model series in the same three formats (dates in 2099). It is a
model, not market data, and it exists to exercise the rules and the validator.
"""
from __future__ import annotations

import math
import os
from collections import Counter, defaultdict
from datetime import date as _date, timedelta

import pandas as pd

from .momentum import (WEEKDAYS, _hm, atm_strike, make_mom_config, pick_expiry, rank_universe)
from .synthetic import bs, mulberry32

COLUMNS = {
    "daily": ["date", "symbol", "close", "turnover"],
    "stock": ["date", "symbol", "time", "open", "high", "low", "close", "volume"],
    "option": ["date", "symbol", "expiry", "strike", "option_type", "time", "open", "high", "low", "close",
               "volume", "lot_size"],
}
BHAV_RENAME = {"DATE1": "date", "SYMBOL": "symbol", "CLOSE_PRICE": "close", "CLOSE": "close", "DATE": "date"}
# A day-on-day close ratio this close to a split or bonus ratio, with a move over 20%, is treated as an
# unadjusted corporate action (FAIL): these are the ratios of common 1:1 bonus, 1:2 bonus and 2-10 splits.
SPLIT_RATIOS = [0.5, 1 / 3, 0.25, 0.2, 0.1, 2.0, 3.0, 4.0, 5.0, 10.0]
DROP_WARN_SHARE = 0.005       # up to 0.5% of rows unusable: WARN; more: FAIL
BAR_MINUTES_DEFAULT = 5


class Report:
    def __init__(self):
        self.checks: list[dict] = []
        self.counts: dict = {}

    def add(self, level: str, name: str, detail: str):
        self.checks.append({"level": level, "check": name, "detail": detail})

    def verdict(self) -> str:
        levels = {c["level"] for c in self.checks}
        return "FAIL" if "FAIL" in levels else "WARN" if "WARN" in levels else "PASS"

    def as_dict(self) -> dict:
        return {"verdict": self.verdict(), "checks": self.checks, "counts": self.counts}


def _drop(rep: Report, name: str, bad, total: int) -> int:
    n = int(bad.sum())
    if n == 0:
        rep.add("PASS", name, f"0 of {total} rows unusable")
    else:
        share = n / max(1, total)
        level = "WARN" if share <= DROP_WARN_SHARE else "FAIL"
        rep.add(level, name, f"{n} of {total} rows unusable ({100 * share:.2f}%), dropped; never estimated")
    return n


def _iso(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, errors="coerce").dt.strftime("%Y-%m-%d")


def _tmin(x):
    try:
        h, m = str(x).strip().split(":")
        v = int(h) * 60 + int(m)
        return v if 0 <= v < 24 * 60 else None
    except (ValueError, AttributeError):
        return None


def _schema(df, name: str, rep: Report) -> bool:
    missing = [c for c in COLUMNS[name] if c not in df.columns]
    if missing:
        rep.add("FAIL", f"{name}: schema", f"missing columns {missing}")
        return False
    rep.add("PASS", f"{name}: schema", f"{len(df)} rows, required columns present")
    return True


def _ohlc_bad(df):
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    return (df[["open", "high", "low", "close"]].isna().any(axis=1) | (df[["open", "high", "low", "close"]] <= 0).any(axis=1)
            | (h < pd.concat([o, c], axis=1).max(axis=1) - 1e-9) | (l > pd.concat([o, c], axis=1).min(axis=1) + 1e-9)
            | (h < l))


# ------------------------------------------------------------------ daily
def _clean_daily(raw: pd.DataFrame, rep: Report):
    df = raw.copy()
    df["date"] = _iso(df["date"])
    df["symbol"] = df["symbol"].astype(str).str.strip().str.upper()
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["turnover"] = pd.to_numeric(df["turnover"], errors="coerce")
    bad = df["date"].isna() | df["symbol"].eq("") | df["close"].isna() | (df["close"] <= 0)
    _drop(rep, "daily: prices", bad, len(df))
    df = df[~bad].copy()
    n_nt = int(df["turnover"].isna().sum())
    rep.add("WARN" if n_nt else "PASS", "daily: turnover", f"{n_nt} rows without turnover are ranked as zero turnover")
    if "band_pct" in df.columns:
        df["band_pct"] = pd.to_numeric(df["band_pct"], errors="coerce")
        n_nb = int(df["band_pct"].isna().sum())
        rep.add("WARN" if n_nb else "PASS", "daily: circuit band",
                f"{n_nb} of {len(df)} rows without a band: circuit-limited days cannot be detected there")
    else:
        df["band_pct"] = float("nan")
        rep.add("WARN", "daily: circuit band", "no band_pct column: circuit-limited stocks cannot be excluded")
    if "in_fo" in df.columns:
        df["in_fo"] = df["in_fo"].astype(str).str.strip().str.lower().isin(["1", "true", "yes", "y"])
        rep.add("PASS", "daily: F&O flag", f"{int(df['in_fo'].sum())} of {len(df)} rows are F&O eligible")
    else:
        df["in_fo"] = True
        rep.add("WARN", "daily: F&O flag", "no in_fo column: every symbol treated as F&O eligible")
    dup = df.duplicated(["date", "symbol"], keep="first")
    rep.add("FAIL" if dup.any() else "PASS", "daily: duplicates", f"{int(dup.sum())} duplicate (date, symbol) rows, dropped")
    df = df[~dup]
    return df.sort_values(["symbol", "date"]).reset_index(drop=True)


def _daily_checks(df: pd.DataFrame, cal: list, rep: Report):
    g = df.groupby("symbol")
    prev = g["close"].shift()
    ratio = df["close"] / prev
    # gaps between trading dates
    ds_ = sorted(set(cal))
    gaps = [(a, b) for a, b in zip(ds_, ds_[1:]) if (_date.fromisoformat(b) - _date.fromisoformat(a)).days > 4]
    rep.add("WARN" if gaps else "PASS", "daily: calendar gaps",
            f"{len(gaps)} gaps longer than 4 calendar days" + (f", first {gaps[:3]}" if gaps else ""))
    # missing days per symbol
    per = g["date"].nunique()
    short = per[per < len(ds_)]
    rep.add("WARN" if len(short) else "PASS", "daily: missing days per symbol",
            f"{len(short)} of {len(per)} symbols have fewer trading days than the calendar"
            + (f", e.g. {dict(short.head(5))}" if len(short) else ""))
    # stale closes (same close for 5 or more consecutive days)
    stale = []
    for sym, sub in g:
        run = 1
        cl = sub["close"].tolist()
        for a, b in zip(cl, cl[1:]):
            run = run + 1 if a == b else 1
            if run == 5:
                stale.append(sym)
                break
    rep.add("WARN" if stale else "PASS", "daily: stale closes", f"{len(stale)} symbols with 5+ identical consecutive closes"
            + (f": {stale[:8]}" if stale else ""))
    # unadjusted corporate actions and large moves
    r = ratio.dropna()
    big = r[(r - 1).abs() > 0.20]
    split_like = [(df.loc[i, "symbol"], df.loc[i, "date"], round(float(x), 4)) for i, x in big.items()
                  if any(abs(x / t - 1) < 0.02 for t in SPLIT_RATIOS)]
    rep.add("FAIL" if split_like else "PASS", "daily: unadjusted split or bonus",
            f"{len(split_like)} day moves match a split/bonus ratio (symbol, date, ratio)" + (f": {split_like[:5]}" if split_like else ""))
    other = len(big) - len(split_like)
    rep.add("WARN" if other else "PASS", "daily: moves over 20%",
            f"{other} day moves over 20% not matching a split ratio; check against the exchange circuit band")
    # circuit-limit days (F&O rows with a band)
    fo = df["in_fo"] & df["band_pct"].notna()
    pct = (ratio - 1) * 100
    at_band = fo & pct.notna() & (pct.abs() >= df["band_pct"] - 0.25)
    rep.add("INFO", "daily: circuit-limit days", f"{int(at_band.sum())} F&O symbol-days moved to within 0.25 points of their band")
    rep.counts["circuit_days"] = int(at_band.sum())


# ------------------------------------------------------------------ intraday
def _clean_bars(raw: pd.DataFrame, name: str, rep: Report):
    df = raw.copy()
    df["date"] = _iso(df["date"])
    df["symbol"] = df["symbol"].astype(str).str.strip().str.upper()
    df["m"] = df["time"].map(_tmin)
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    bad_t = df["date"].isna() | df["m"].isna()
    if name == "option":
        df["expiry"] = _iso(df["expiry"])
        df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
        df["lot_size"] = pd.to_numeric(df["lot_size"], errors="coerce")
        df["option_type"] = df["option_type"].astype(str).str.strip().str.upper()
        bad_t = bad_t | df["strike"].isna() | ~df["option_type"].isin(["CE", "PE"])
    _drop(rep, f"{name}: timestamps" + (", strikes and option types" if name == "option" else ""), bad_t, len(df))
    df = df[~bad_t]
    bad_px = _ohlc_bad(df)
    _drop(rep, f"{name}: OHLC (missing, non-positive or inconsistent)", bad_px, len(df))
    df = df[~bad_px]
    df["volume"] = df["volume"].fillna(0)
    dup = df.duplicated(["date", "symbol", "m"] + (["expiry", "strike", "option_type"] if name == "option" else []), keep="first")
    rep.add("FAIL" if dup.any() else "PASS", f"{name}: duplicates", f"{int(dup.sum())} duplicate bars, dropped")
    zero = (df["volume"] <= 0).mean() * 100 if len(df) else 0.0
    rep.add("INFO", f"{name}: zero-volume bars", f"{zero:.2f}% of bars have zero volume (prices may be stale)")
    return df[~dup]


def _bar_minutes(df: pd.DataFrame) -> int:
    diffs = Counter()
    for _, sub in df.groupby(["symbol", "date"])["m"]:
        ms = sorted(set(sub))
        diffs.update(b - a for a, b in zip(ms, ms[1:]))
    return diffs.most_common(1)[0][0] if diffs else BAR_MINUTES_DEFAULT


def _grid_checks(bm: int, cfg: dict, rep: Report):
    ok = all((_hm(cfg[k]) - (9 * 60 + 15)) % bm == 0 for k in ("entry_time", "exit_time"))
    rep.add("PASS" if ok else "FAIL", "bars: entry and exit on the bar grid",
            f"bar interval {bm} min; entry {cfg['entry_time']} and exit {cfg['exit_time']} "
            + ("are on it" if ok else "are NOT on it: no bars can match"))


def _stock_checks(sb: pd.DataFrame, cfg: dict, rep: Report):
    em, xm = _hm(cfg["entry_time"]), _hm(cfg["exit_time"])
    days = sb.groupby(["symbol", "date"])
    have = days["m"].agg(lambda s: (em in set(s), xm in set(s)))
    total = len(have)
    ok = sum(1 for a, b in have if a and b)
    share = ok / total if total else 0.0
    level = "PASS" if share >= 0.999 else "WARN" if share >= 0.95 else "FAIL"
    rep.add(level, "stock: entry and exit bars present", f"{ok} of {total} symbol-days have both bars")
    last = days.apply(lambda s: s.sort_values("m").iloc[-1]["close"])
    rep.counts["stock_symbol_days"] = total
    return last


def _close_match(last: pd.Series, daily: pd.DataFrame, rep: Report):
    d = daily.set_index(["symbol", "date"])["close"]
    j = pd.concat([last.rename("bar"), d.rename("daily")], axis=1).dropna()
    if not len(j):
        rep.add("WARN", "stock vs daily close", "no symbol-days in both files to compare")
        return
    rel = (j["bar"] - j["daily"]).abs() / j["daily"]
    frac = float((rel > 0.01).mean())
    level = "PASS" if frac == 0 else "WARN" if frac <= 0.05 else "FAIL"
    rep.add(level, "stock vs daily close", f"{len(j)} symbol-days compared; {100 * frac:.2f}% differ by over 1% "
                                           f"(median {100 * float(rel.median()):.3f}%)")


def _option_checks(ob: pd.DataFrame, rep: Report):
    lot_bad = ob["lot_size"].isna() | (ob["lot_size"] <= 0)
    rep.add("FAIL" if lot_bad.any() else "PASS", "options: lot size", f"{int(lot_bad.sum())} rows without a positive lot size")
    ob = ob[~lot_bad]
    exp_bad = ob["expiry"].isna() | (ob["expiry"] < ob["date"])
    rep.add("FAIL" if exp_bad.any() else "PASS", "options: expiry on or after the trade date",
            f"{int(exp_bad.sum())} rows with a missing expiry or an expiry before the trade date, dropped")
    ob = ob[~exp_bad]
    lots = ob.groupby(["symbol", "expiry"])["lot_size"].nunique()
    changed = int((lots > 1).sum())
    rep.add("WARN" if changed else "PASS", "options: lot size constant per contract",
            f"{changed} contracts show more than one lot size across dates (a revision, or an error)")
    steps = {}
    odd = 0
    for (sym, exp, dt), sub in ob.groupby(["symbol", "expiry", "date"]):
        ks = sorted(set(sub["strike"].dropna()))
        if len(ks) > 1:
            st = min(b - a for a, b in zip(ks, ks[1:]))
            steps.setdefault(sym, set()).add(st)
            if any(abs((k - ks[0]) / st - round((k - ks[0]) / st)) > 1e-6 for k in ks):
                odd += 1
    varying = [s for s, v in steps.items() if len(v) > 1]
    rep.add("WARN" if odd or varying else "PASS", "options: strike grid",
            f"{odd} symbol-days with strikes off their grid; strike step changes for {varying[:5]}")
    return ob


def _options_frame(ob: pd.DataFrame, cfg: dict) -> dict:
    """Builds ds['opts'] and the lot-size and expiry tables from clean option bars."""
    opts: dict = defaultdict(lambda: defaultdict(dict))
    for row in ob.itertuples(index=False):
        rec = opts[row.symbol][row.date].get(row.expiry)
        if rec is None:
            rec = {"lot": int(row.lot_size), "strikes": {}}
            opts[row.symbol][row.date][row.expiry] = rec
        k = float(row.strike)
        srec = rec["strikes"].setdefault(k, {"CE": {}, "PE": {}})
        srec[row.option_type][int(row.m)] = [float(row.open), float(row.high), float(row.low), float(row.close), float(row.volume)]
    return {s: dict(v) for s, v in opts.items()}


def _atm_check(ds: dict, cfg: dict, rep: Report):
    """Every F&O symbol-day with a stock entry bar is a candidate leg. A symbol-day with no options listed, or whose
    ATM call or put is not priced at both entry and exit, counts against the share that is usable."""
    if cfg["instrument"] == "stock":
        rep.add("INFO", "options: ATM strike available at entry and exit", "not needed: instrument is stock")
        return
    em, xm = _hm(cfg["entry_time"]), _hm(cfg["exit_time"])
    total = ok = no_options = 0
    for sym, days in ds["bars"].items():
        for d, bars in days.items():
            bar = bars.get(em)
            rec = ds["daily"].get(sym, {}).get(d)
            if bar is None or rec is None or not rec["in_fo"]:
                continue
            total += 1
            e, why = pick_expiry(ds, sym, d, cfg)
            if e is None:
                no_options += 1
                continue
            ex = ds["opts"][sym][d][e]
            good = True
            for cp in ("CE", "PE"):
                k, why = atm_strike(ex["strikes"], bar[0], cp, em)
                if k is None or ex["strikes"][k][cp].get(xm) is None:
                    good = False
                    break
            ok += good
    share = ok / total if total else 0.0
    level = "PASS" if share >= 0.98 else "WARN" if share >= 0.90 else "FAIL"
    rep.add(level, "options: ATM strike available at entry and exit",
            f"{ok} of {total} F&O symbol-days with an entry bar have both ATM legs priced at entry and exit; "
            f"{no_options} have no usable expiry listed")
    rep.counts["atm_symbol_days"] = total
    rep.counts["atm_ok"] = ok


def _bhav_check(df: pd.DataFrame, bhav_raw: pd.DataFrame | None, rep: Report):
    if bhav_raw is None:
        rep.add("INFO", "daily vs bhavcopy", "not cross-checked: no bhavcopy file supplied")
        return
    b = bhav_raw.rename(columns={k: v for k, v in BHAV_RENAME.items() if k in bhav_raw.columns}).copy()
    if not {"date", "symbol", "close"} <= set(b.columns):
        rep.add("FAIL", "daily vs bhavcopy", "bhavcopy file needs date, symbol and close columns")
        return
    b["date"] = _iso(b["date"])
    b["symbol"] = b["symbol"].astype(str).str.strip().str.upper()
    b["close"] = pd.to_numeric(b["close"], errors="coerce")
    j = df.merge(b[["date", "symbol", "close"]].rename(columns={"close": "bhav"}), on=["date", "symbol"])
    if not len(j):
        rep.add("WARN", "daily vs bhavcopy", "no overlapping symbol-days")
        return
    rel = (j["close"] - j["bhav"]).abs() / j["bhav"]
    frac = float((rel > 0.001).mean())
    level = "PASS" if frac == 0 else "WARN" if frac <= 0.01 else "FAIL"
    rep.add(level, "daily vs bhavcopy", f"{len(j)} symbol-days compared; {100 * frac:.2f}% differ by more than 0.1%")


# ------------------------------------------------------------------ build
def build_dataset(daily_raw, stock_raw, option_raw, cfg: dict | None = None, bhav_raw=None):
    """Clean the three tables, run every check and build the dataset the engine reads. Returns (ds, report)."""
    cfg = cfg or make_mom_config({})
    rep = Report()
    for name, df in (("daily", daily_raw), ("stock", stock_raw), ("option", option_raw)):
        if df is None or not _schema(df, name, rep):
            return None, rep.as_dict()
    daily = _clean_daily(daily_raw, rep)
    cal = sorted(daily["date"].unique())
    _daily_checks(daily, cal, rep)
    sb = _clean_bars(stock_raw, "stock", rep)
    ob = _clean_bars(option_raw, "option", rep)
    bm = _bar_minutes(sb) if len(sb) else BAR_MINUTES_DEFAULT
    _grid_checks(bm, cfg, rep)
    last = _stock_checks(sb, cfg, rep)
    _close_match(last, daily, rep)
    ob = _option_checks(ob, rep)

    ds = {"calendar": cal, "bar_minutes": bm, "daily": {}, "bars": {}, "opts": {}}
    for r in daily.itertuples(index=False):
        ds["daily"].setdefault(r.symbol, {})[r.date] = {
            "close": float(r.close), "turnover": None if pd.isna(r.turnover) else float(r.turnover),
            "band_pct": None if pd.isna(r.band_pct) else float(r.band_pct), "in_fo": bool(r.in_fo)}
    for r in sb.itertuples(index=False):
        ds["bars"].setdefault(r.symbol, {}).setdefault(r.date, {})[int(r.m)] = [
            float(r.open), float(r.high), float(r.low), float(r.close), float(r.volume)]
    ds["opts"] = _options_frame(ob, cfg)
    _atm_check(ds, cfg, rep)

    # the ranking itself: days where the universe is too small to take k gainers and k losers
    short_days = 0
    for i in range(2, len(cal)):
        ranked, _, _ = rank_universe(ds, cal[i - 1], cal[i - 2], cfg)
        if len(ranked) < 2 * cfg["k"]:
            short_days += 1
    rep.add("WARN" if short_days else "PASS", "ranking: enough stocks each day",
            f"{short_days} of {max(0, len(cal) - 2)} ranked days have fewer than {2 * cfg['k']} eligible stocks")
    _bhav_check(daily, bhav_raw, rep)
    rep.counts.update({"days": len(cal), "symbols": len(ds["daily"]), "bar_minutes": bm,
                       "option_symbols": len(ds["opts"]),
                       "lot_sizes": sorted({int(v["lot"]) for s in ds["opts"].values() for d in s.values() for v in d.values()})})
    return ds, rep.as_dict()


def load_momentum(daily_csv: str, stock_csv: str, option_csv: str | None, cfg: dict | None = None, bhavcopy_csv: str | None = None):
    """option_csv may be None in stock mode (no option legs are ever opened)."""
    def read(p):
        return pd.read_csv(p, dtype=str, keep_default_na=True)
    opt = read(option_csv) if option_csv else pd.DataFrame(columns=COLUMNS["option"])
    bhav = read(bhavcopy_csv) if bhavcopy_csv else None
    return build_dataset(read(daily_csv), read(stock_csv), opt, cfg, bhav)


# ------------------------------------------------------------------ synthetic (ILLUSTRATIVE)
def _r2(x: float) -> float:
    """Half-up to 2 places (same rule in web/momentum_engine.js; Python's round() is banker's)."""
    return math.floor(x * 100 + 0.5) / 100


def _last_thursday(y: int, m: int) -> _date:
    last = (_date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1))
    while last.weekday() != 3:
        last -= timedelta(days=1)
    return last


def _expiries_from(d: _date, n: int = 2) -> list:
    out, y, m = [], d.year, d.month
    while len(out) < n:
        e = _last_thursday(y, m)
        if e >= d:
            out.append(e)
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def synthetic_frames(n_symbols: int = 6, n_days: int = 40, seed: int = 3, start: str = "2099-01-05",
                     n_strikes: int = 2, vol: float = 0.35, daily_sd: float = 0.018):
    """Three raw DataFrames (strings, as read from CSV) for an illustrative universe. Stock and option bars are
    5-minute bars from 09:15 to 15:25. Option prices are Black-Scholes at the stock's bar closes."""
    rnd = mulberry32(seed)

    def gauss():
        u1, u2 = max(rnd(), 1e-12), rnd()
        return math.sqrt(-2 * math.log(u1)) * math.cos(2 * math.pi * u2)

    cal, d = [], _date.fromisoformat(start)
    while len(cal) < n_days:
        if d.weekday() < 5:
            cal.append(d)
        d += timedelta(days=1)
    bar_min = [555 + 5 * j for j in range(75)]
    sb_bar = daily_sd / math.sqrt(len(bar_min))
    daily_rows, stock_rows, opt_rows = [], [], []
    for s in range(n_symbols):
        sym = f"SYN{s + 1:02d}"
        px = 200 + rnd() * 2800
        step = 5.0 if px < 1000 else 10.0
        lot = [250, 500, 1000][int(rnd() * 3)]
        for dt in cal:
            iso = dt.isoformat()
            o_prev = px
            path = []
            for j, m in enumerate(bar_min):
                o = o_prev
                c = o * math.exp(sb_bar * gauss())
                h = max(o, c) * (1 + abs(gauss()) * sb_bar * 0.3)
                lo = min(o, c) * (1 - abs(gauss()) * sb_bar * 0.3)
                v = float(int(rnd() * 5000) + 1000)
                path.append((m, o, h, lo, c, v))
                stock_rows.append({"date": iso, "symbol": sym, "time": f"{m // 60:02d}:{m % 60:02d}",
                                   "open": _r2(o), "high": _r2(h), "low": _r2(lo),
                                   "close": _r2(c), "volume": v})
                o_prev = c
            turnover = sum(p[4] * p[5] for p in path)
            daily_rows.append({"date": iso, "symbol": sym, "close": _r2(path[-1][4]),
                               "turnover": _r2(turnover), "band_pct": 20.0, "in_fo": 1})
            spot_open = path[0][1]
            base = math.floor(spot_open / step + 0.5) * step
            strikes = [base + j * step for j in range(-n_strikes, n_strikes + 1)]
            for e in _expiries_from(dt):
                days_left = (e - dt).days
                prev = {}
                for m, o, h, lo, c, v in path:
                    T = max(1e-6, (days_left + (930 - m) / 1440) / 365)
                    for k in strikes:
                        for cp in ("CE", "PE"):
                            p = max(0.05, math.floor(bs(cp, c, k, T, vol) * 20 + 0.5) / 20)
                            key = (k, cp)
                            po = prev.get(key, p)
                            prev[key] = p
                            opt_rows.append({"date": iso, "symbol": sym, "expiry": e.isoformat(), "strike": k,
                                             "option_type": cp, "time": f"{m // 60:02d}:{m % 60:02d}",
                                             "open": po, "high": _r2(max(po, p) * 1.001), "low": _r2(min(po, p) * 0.999),
                                             "close": p, "volume": 1000.0, "lot_size": lot})
            px = path[-1][4]
    return (pd.DataFrame(daily_rows), pd.DataFrame(stock_rows), pd.DataFrame(opt_rows))


def write_frames(out_dir: str, daily: pd.DataFrame, stock: pd.DataFrame, option: pd.DataFrame, prefix: str = "") -> dict:
    os.makedirs(out_dir, exist_ok=True)
    paths = {"daily": os.path.join(out_dir, f"{prefix}data_daily.csv"),
             "stock": os.path.join(out_dir, f"{prefix}data_stock_bars.csv"),
             "option": os.path.join(out_dir, f"{prefix}data_option_bars.csv")}
    daily.to_csv(paths["daily"], index=False)
    stock.to_csv(paths["stock"], index=False)
    option.to_csv(paths["option"], index=False)
    return paths


# ------------------------------------------------------------------ browser export
def slice_dataset(ds: dict, date_from: str | None = None, date_to: str | None = None) -> dict:
    """The dates in [date_from, date_to] plus the two trading days before date_from (they feed the first ranking)."""
    cal = ds["calendar"]
    keep = [d for d in cal if (date_from is None or d >= date_from) and (date_to is None or d <= date_to)]
    if not keep:
        raise ValueError("no trading days in that range")
    i0 = cal.index(keep[0])
    keep = cal[max(0, i0 - 2): i0] + keep
    ks = set(keep)
    out = {"calendar": keep, "bar_minutes": ds["bar_minutes"]}
    out["daily"] = {s: {d: v for d, v in days.items() if d in ks} for s, days in ds["daily"].items()}
    out["bars"] = {s: {d: v for d, v in days.items() if d in ks} for s, days in ds["bars"].items()}
    out["opts"] = {s: {d: v for d, v in days.items() if d in ks} for s, days in ds["opts"].items()}
    return out


def dataset_to_json(ds: dict, report: dict, label: str) -> str:
    """Compact JSON the dashboard's Data tab imports: the dataset exactly as the engine reads it, and the report
    the Python validator produced for it. The browser does not re-validate."""
    import json
    return json.dumps({"label": label, "ds": ds, "report": report}, separators=(",", ":"), default=str)
