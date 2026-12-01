"""Stock data for Strategy 4 (previous-day gainers / losers): daily candles, 1-minute stock candles and ATM
stock-option candles from Dhan, ranked and converted into the lab's momentum CSVs, then checked by the same
validator the website's Lab trusts.

What it asks Dhan for, and why so little:
* daily candles (/charts/historical) for every F&O stock: needed to rank (previous-day turnover and move);
* 1-minute stock candles and ATM CE/PE rolling-option candles (nearest monthly expiry) only for the stocks
  and days the ranking picks (top K gainers and K losers of the top N by turnover). The same ranking code the
  engine uses decides the picks, so nothing is downloaded that the backtest cannot trade.

What it cannot know, and says so in the dataset's label and the report:
* turnover is close x volume of the daily candle, not the exchange's traded value;
* price bands (circuit limits) are not in the data, so circuit exclusion has nothing to work with;
* lot sizes come from the scrip master (the CURRENT lot), unless you pass --lot-sizes-csv or bhavcopies;
* expiry dates follow the monthly weekday rule (last Tuesday from Sep 2025, last Thursday before), unless you
  pass --expiries-csv.
Nothing is estimated silently: a missing bar or option quote leaves a gap that the validator reports and the
engine turns into an excluded day or leg.
"""
from __future__ import annotations

import csv
import io
import json
import os
import urllib.request
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from ..momentum import make_mom_config, rank_universe
from ..momentum_data import build_dataset, dataset_to_json, write_frames
from .cache import Cache, Series
from .client import DhanClient
from .convert import SESSION_END, SESSION_START, merge_labels, raw_frames
from .download import Downloader, BodyStyle, ist_day, option_series, weekdays
from .instruments import ExpiryCalendar, read_expiries_csv, resolve_underlying

SCRIP_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"
EQ_SEGMENT, EQ_INSTRUMENT = "NSE_EQ", "EQUITY"
LOOKBACK_DAYS = 14   # calendar days of daily candles before the first day, so the first day has a previous close pair

COLS = {  # Dhan's scrip master column names; the loader refuses a file that lacks them
    "exch": "SEM_EXM_EXCH_ID", "segment": "SEM_SEGMENT", "secid": "SEM_SMST_SECURITY_ID",
    "inst": "SEM_INSTRUMENT_NAME", "tsym": "SEM_TRADING_SYMBOL", "lot": "SEM_LOT_UNITS", "series": "SEM_SERIES",
}


class StockDataError(SystemExit):
    pass


# ------------------------------------------------------------------ scrip master
def load_scrip_master(path: str | None = None, opener=None) -> pd.DataFrame:
    """Dhan's public instrument list. From a file you downloaded, or fetched from images.dhan.co (no token)."""
    if path:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    else:
        opener = opener or urllib.request.urlopen
        with opener(SCRIP_URL, timeout=120) as r:
            text = r.read().decode("utf-8", "replace")
    df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False, low_memory=False)
    missing = [v for v in COLS.values() if v not in df.columns]
    if missing:
        raise StockDataError(f"The scrip master has no column(s) {missing}. Columns found: {list(df.columns)[:30]}. "
                             "Dhan may have changed the file; download it again or tell the maintainer.")
    return df


@dataclass(frozen=True)
class Stock:
    symbol: str
    security_id: str
    lot: int | None


def fo_stocks(master: pd.DataFrame) -> dict[str, Stock]:
    """F&O stocks: underlyings with NSE stock-option contracts, joined to their cash-equity security id."""
    c = COLS
    opt = master[(master[c["exch"]] == "NSE") & (master[c["segment"]] == "D") & (master[c["inst"]] == "OPTSTK")]
    lots: dict[str, int | None] = {}
    for tsym, lot in zip(opt[c["tsym"]], opt[c["lot"]]):
        sym = str(tsym).split("-")[0].strip().upper()
        if sym and sym not in lots:
            try:
                lots[sym] = int(float(lot))
            except ValueError:
                lots[sym] = None
    eq = master[(master[c["exch"]] == "NSE") & (master[c["segment"]] == "E") & (master[c["inst"]] == EQ_INSTRUMENT)
                & (master[c["series"]].isin(["EQ", ""]))]
    ids = {str(t).strip().upper(): str(i).strip() for t, i in zip(eq[c["tsym"]], eq[c["secid"]])}
    out = {s: Stock(s, ids[s], lots[s]) for s in sorted(lots) if s in ids}
    if not out:
        raise StockDataError("No F&O stock found in the scrip master (looked for NSE OPTSTK rows joined to NSE EQUITY rows).")
    return out


# ------------------------------------------------------------------ series
def daily_series(st: Stock) -> Series:
    return Series("idx", st.symbol, EQ_SEGMENT, st.security_id, EQ_INSTRUMENT, 0)


def minute_series(st: Stock) -> Series:
    return Series("idx", st.symbol, EQ_SEGMENT, st.security_id, EQ_INSTRUMENT, 1)


def _ts_ok(rows: list[tuple]):
    for r in rows[:3]:
        if not 946684800 <= r[0] <= 4102444800:   # 2000-01-01 .. 2100-01-01
            raise StockDataError(f"Dhan returned a timestamp that is not a plain epoch ({r[0]}); the daily "
                                 "candles may use another time base. Nothing was converted.")


# ------------------------------------------------------------------ frames from the cache
def daily_frame(cache: Cache, stocks: dict[str, Stock], start: str, end: str) -> pd.DataFrame:
    a = int(pd.Timestamp(start, tz="Asia/Kolkata").timestamp())
    b = int((pd.Timestamp(end, tz="Asia/Kolkata") + pd.Timedelta(days=1)).timestamp())
    rows = []
    for sym, st in stocks.items():
        r = cache.idx_rows(cache.series_id(daily_series(st)), a, b)
        _ts_ok(r)
        for ts, o, h, l, c, v in r:
            if c is None or v is None:
                continue
            # turnover = close x volume of the daily candle: an approximation of traded value (see module doc)
            rows.append({"date": ist_day(ts), "symbol": sym, "close": c, "turnover": c * v, "band_pct": "", "in_fo": 1})
    return pd.DataFrame(rows, columns=["date", "symbol", "close", "turnover", "band_pct", "in_fo"])


def picks_for(daily: pd.DataFrame, cfg: dict, first: str, last: str) -> dict[str, list[str]]:
    """{date: [symbols]}: the top-K gainers and K losers the engine would trade, by the engine's own ranking."""
    ds = {"daily": {}}
    for r in daily.itertuples(index=False):
        ds["daily"].setdefault(r.symbol, {})[r.date] = {"close": float(r.close), "turnover": float(r.turnover), "band_pct": None, "in_fo": True}
    cal = sorted(daily["date"].unique())
    out: dict[str, list[str]] = {}
    for i in range(2, len(cal)):
        d = cal[i]
        if d < first or d > last:
            continue
        ranked, _, _ = rank_universe(ds, cal[i - 1], cal[i - 2], cfg)
        if len(ranked) >= 2 * cfg["k"]:
            chosen = [r["symbol"] for r in ranked[: cfg["k"]]] + [r["symbol"] for r in ranked[-cfg["k"]:]]
            out[d] = sorted(set(chosen))
    return out


def stock_bars_frame(cache: Cache, stocks: dict[str, Stock], picks: dict[str, list[str]]) -> pd.DataFrame:
    need: dict[str, set[str]] = {}
    for d, syms in picks.items():
        for s in syms:
            need.setdefault(s, set()).add(d)
    parts = []
    for sym, days in need.items():
        st = stocks[sym]
        a, b = min(days), (date.fromisoformat(max(days)) + timedelta(days=1)).isoformat()
        r = cache.idx_rows(cache.series_id(minute_series(st)), int(pd.Timestamp(a, tz="Asia/Kolkata").timestamp()),
                           int(pd.Timestamp(b, tz="Asia/Kolkata").timestamp()))
        if not r:
            continue
        df = pd.DataFrame(r, columns=["ts", "open", "high", "low", "close", "volume"])
        t = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
        df["date"], df["m"] = t.dt.strftime("%Y-%m-%d"), t.dt.hour * 60 + t.dt.minute
        df = df[df["date"].isin(days) & (df["m"] >= SESSION_START) & (df["m"] < SESSION_END)]
        df["symbol"] = sym
        df["time"] = df["m"].map(lambda m: f"{m // 60:02d}:{m % 60:02d}")
        parts.append(df[["date", "symbol", "time", "open", "high", "low", "close", "volume"]])
    cols = ["date", "symbol", "time", "open", "high", "low", "close", "volume"]
    return pd.concat(parts, ignore_index=True).sort_values(["date", "symbol", "time"]) if parts else pd.DataFrame(columns=cols)


def option_bars_frame(cache: Cache, stocks: dict[str, Stock], picks: dict[str, list[str]], calendar_days: set[str],
                      lots: dict[tuple[str, str], int] | None, expiries: list[str] | None):
    """ATM CE/PE bars with the expiry date (monthly rule or your table) and lot size. Returns (frame, info)."""
    need: dict[str, set[str]] = {}
    for d, syms in picks.items():
        for s in syms:
            need.setdefault(s, set()).add(d)
    parts, info = [], {"lot_source": {}, "expiry_source": "monthly weekday rule" if not expiries else "your --expiries-csv"}
    for sym, days in need.items():
        st = stocks[sym]
        u = resolve_underlying(sym, st.security_id)
        o, _ = raw_frames(cache, u, "MONTH", 1, 1, min(days), max(days))
        o, _ = merge_labels(o)
        if not len(o):
            continue
        o = o[o["date"].isin(days) & (o["m"] >= SESSION_START) & (o["m"] < SESSION_END)].copy()
        cal = ExpiryCalendar(sym, "MONTH", calendar_days, expiries)
        exp = {d: cal.expiry_for(d, 1) for d in sorted(set(o["date"]))}
        o["expiry"] = o["date"].map(exp)
        o = o[o["expiry"].notna()]
        def lot_of(e):
            hit = (lots or {}).get((sym, e))
            if hit:
                info["lot_source"][sym] = "your lot table"
                return hit
            info["lot_source"].setdefault(sym, "scrip master (CURRENT lot size)")
            return st.lot
        o["lot_size"] = o["expiry"].map(lot_of)
        o = o[o["lot_size"].notna()]
        o["symbol"] = sym
        o["time"] = o["m"].map(lambda m: f"{m // 60:02d}:{m % 60:02d}")
        parts.append(o)
    cols = ["date", "symbol", "expiry", "strike", "option_type", "time", "open", "high", "low", "close", "volume", "lot_size"]
    if not parts:
        return pd.DataFrame(columns=cols), info
    o = pd.concat(parts, ignore_index=True)
    o["lot_size"] = o["lot_size"].astype(int)
    return o[cols].sort_values(["date", "symbol", "option_type", "strike", "time"]), info


def read_lot_table(path: str) -> dict[tuple[str, str], int]:
    """symbol, expiry, lot_size rows (exact expiry match; nothing is interpolated)."""
    out = {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            out[(r["symbol"].strip().upper(), date.fromisoformat(r["expiry"].strip()[:10]).isoformat())] = int(float(r["lot_size"]))
    return out


# ------------------------------------------------------------------ the pull
def build_stock_dataset(client: DhanClient, cache: Cache, stocks: dict[str, Stock], start: date, end: date, cfg: dict,
                        out_dir: str, label: str | None = None, with_options: bool = True, keep_raw: bool = False,
                        lots: dict | None = None, expiries: list[str] | None = None, style: BodyStyle = BodyStyle(),
                        printer=print) -> dict:
    """Download what the ranking needs, write the three CSVs, validate, write dataset.json. Returns a summary."""
    dl = Downloader(cache, client, keep_raw=keep_raw, style=style)
    summary = {"stopped": None}
    lookback = start - timedelta(days=LOOKBACK_DAYS)
    printer(f"Step 1 of 3: daily candles for {len(stocks)} F&O stocks, {lookback} to {end}")
    s1 = dl.run([daily_series(s) for s in stocks.values()], lookback, end)
    if s1["stopped"]:
        return {**summary, "stopped": s1["stopped"]}
    daily = daily_frame(cache, stocks, lookback.isoformat(), end.isoformat())
    if daily.empty:
        raise StockDataError("No daily candles came back, so nothing can be ranked. Run `python -m straddle_lab.dhan "
                             "momentum-data --check` to see Dhan's exact answer.")
    picks = picks_for(daily, cfg, start.isoformat(), end.isoformat())
    needed = {(s, d) for d, ss in picks.items() for s in ss}
    printer(f"Ranked {len(picks)} trading days; {len(needed)} stock-days to download "
            f"({len({s for s, _ in needed})} different stocks).")
    only: dict[Series, set[str]] = {}
    minute = {}
    for s, d in needed:
        minute.setdefault(minute_series(stocks[s]), set()).add(d)
    only.update(minute)
    printer("Step 2 of 3: 1-minute stock candles for the picked stock-days")
    s2 = dl.run(list(minute), start, end, only_days=only)
    if s2["stopped"]:
        return {**summary, "stopped": s2["stopped"]}
    if with_options:
        oser: dict[Series, set[str]] = {}
        for s, d in needed:
            u = resolve_underlying(s, stocks[s].security_id)
            for ser in option_series(u, "MONTH", 1, ["ATM"], 1):
                oser.setdefault(ser, set()).add(d)
        printer("Step 3 of 3: ATM call and put candles (nearest monthly expiry) for the picked stock-days")
        s3 = dl.run(list(oser), start, end, only_days=oser)
        if s3["stopped"]:
            return {**summary, "stopped": s3["stopped"]}
    cal_days = set(daily["date"])
    stock = stock_bars_frame(cache, stocks, picks)
    if with_options:
        option, info = option_bars_frame(cache, stocks, picks, cal_days, lots, expiries)
    else:
        option, info = pd.DataFrame(columns=["date", "symbol", "expiry", "strike", "option_type", "time", "open", "high", "low", "close", "volume", "lot_size"]), {"lot_source": {}, "expiry_source": "n/a (stock mode)"}
    daily_out = daily[daily["date"] >= (start - timedelta(days=LOOKBACK_DAYS)).isoformat()]
    os.makedirs(out_dir, exist_ok=True)
    files = write_frames(out_dir, daily_out, stock, option)
    ds, report = build_dataset(daily_out, stock, option, cfg)
    notes = ["turnover = close x volume of the daily candle (approximation)", "no price bands: circuit exclusion has no data",
             "lot sizes: " + (", ".join(sorted(set(info["lot_source"].values()))) or "n/a"),
             "expiry dates: " + info["expiry_source"]]
    summary.update({"files": files, "report": report, "picked_days": len(picks), "stock_days": len(needed), "notes": notes})
    if ds is not None:
        name = label or f"dhan_stocks_{start}_{end}.json"
        path = os.path.join(out_dir, "dataset.json")
        Path(path).write_text(dataset_to_json(ds, report, name + " (" + "; ".join(notes) + ")"), encoding="utf-8")
        summary["dataset"] = path
    return summary
