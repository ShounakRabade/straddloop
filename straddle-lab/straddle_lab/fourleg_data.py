"""Strategy 3 data: daily stock-option datasets from CSV, and an ILLUSTRATIVE synthetic generator.

Dataset format (one per stock):
    {"symbol", "source": "csv" | "synthetic", "label",
     "dates": [trading dates, ISO, sorted],
     "und": {"o", "h", "l", "c"}            arrays aligned to dates (None = missing)
     "expiries": [ISO, sorted],
     "chains": {expiry: {"lot": [lot size per date or None],
                         "strikes": {"CE": [sorted], "PE": [sorted]},
                         "con": {"CE:1050": {"o","h","l","c","s","bid","ask","vol","oi"}}}},
     "margin": {date: rupees} or None}       only from a margin CSV
Arrays inside a contract are aligned to dates; a missing field is a list of None.
Mirrored in web/fourleg_engine.js.

The synthetic generator is a model, not market data. Spots, strike steps and lot sizes in
FL_SYMBOLS are placeholders, and dates are in 2099.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from .synthetic import bs, mulberry32

FIELDS = ("o", "h", "l", "c", "s", "bid", "ask", "vol", "oi")


def kstr(k: float) -> str:
    k = float(k)
    return str(int(k)) if k.is_integer() else str(k)


def ckey(cp: str, k: float) -> str:
    return f"{cp}:{kstr(k)}"


def r05(x: float) -> float:
    """Round to the 0.05 tick, half up (same in engine.js)."""
    return math.floor(x * 20 + 0.5) / 20


def r2(x: float) -> float:
    return math.floor(x * 100 + 0.5) / 100


def days_between(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


# ---------------------------------------------------------------------------------- synthetic

# Placeholders for the illustration only. Real lot sizes, strike intervals and price levels change
# over time and must come from the contract data (CSV mode does that).
FL_SYMBOLS = {
    "RELIANCE": {"spot": 1400.0, "strike_step": 10.0, "lot_size": 500, "rv": 22.0, "iv": 24.0, "seed": 11},
    "HDFCBANK": {"spot": 950.0, "strike_step": 5.0, "lot_size": 550, "rv": 18.0, "iv": 20.0, "seed": 12},
    "ICICIBANK": {"spot": 1400.0, "strike_step": 10.0, "lot_size": 700, "rv": 21.0, "iv": 23.0, "seed": 13},
    "SBIN": {"spot": 800.0, "strike_step": 5.0, "lot_size": 750, "rv": 25.0, "iv": 27.0, "seed": 14},
}

FL_SYN_BASE = {
    "symbol": "STOCK", "spot": 1000.0, "strike_step": 10.0, "lot_size": 500,
    "rv": 22.0, "iv": 24.0, "iv_revert": 0.1, "iv_vol": 0.8, "rv_regime": 0.08,
    "skew": 0.4, "smile": 2.0, "drift_pct": 0.0,
    "jump_every": 63, "jump_sd": 4.0, "earn_iv_pts": 4.0,
    "spread_pct": 2.0, "far_spread_mult": 8.0, "vol_base": 2000.0,
    "strike_band_pct": 20.0, "strike_missing_prob": 0.0,
    "n_months": 24, "start": "2099-01-01", "expiry_weekday": 1, "seed": 7, "events": [],
}

# Single-month illustrations for the Month view. Events are applied on trading days counted from the
# first trading day after the first expiry, i.e. the default entry day.
FL_SCENARIOS = {
    "quiet_decay": {"label": "Quiet month, premiums decay", "rv": 12.0, "iv": 26.0, "jump_every": 0, "seed": 5},
    "drift_up": {"label": "Steady rally through the short call", "rv": 16.0, "jump_every": 0, "seed": 5,
                 "events": [{"day": d, "ret_pct": 1.1, "iv_pts": 0.0} for d in range(2, 14)]},
    "gap_down": {"label": "Gap down beyond the long put", "rv": 18.0, "jump_every": 0, "seed": 5,
                 "events": [{"day": 6, "ret_pct": -13.0, "iv_pts": 12.0}]},
    "vol_spike": {"label": "Implied vol jumps, price flat", "rv": 14.0, "jump_every": 0, "seed": 5,
                  "events": [{"day": 4, "ret_pct": 0.0, "iv_pts": 14.0}]},
    "pin_short": {"label": "Drifts to the short call into expiry", "rv": 10.0, "jump_every": 0, "seed": 5,
                  "events": [{"day": d, "ret_pct": 0.32, "iv_pts": 0.0} for d in range(1, 19)]},
    "sparse_strikes": {"label": "₹50 wing not listed (₹20 strike step)", "rv": 15.0, "jump_every": 0,
                       "strike_step": 20.0, "spot": 1430.0, "seed": 5},
}


def monthly_expiries(start: str, n: int, weekday: int) -> list[str]:
    """Last `weekday` (0 = Monday) of each month, n months from the start month."""
    d0 = date.fromisoformat(start)
    out = []
    y, m = d0.year, d0.month
    for _ in range(n):
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        last = date(ny, nm, 1) - timedelta(days=1)
        while last.weekday() != weekday:
            last -= timedelta(days=1)
        out.append(last.isoformat())
        y, m = ny, nm
    return out


def generate_fl(params: dict | None = None) -> dict:
    """ILLUSTRATIVE daily stock and option-chain history (Black-Scholes, r = 0). Not market data."""
    p = {**FL_SYN_BASE, **(params or {})}
    rnd = mulberry32(int(p["seed"]))

    def gauss():
        u1 = max(rnd(), 1e-12)
        u2 = rnd()
        return math.sqrt(-2 * math.log(u1)) * math.cos(2 * math.pi * u2)

    expiries = monthly_expiries(p["start"], int(p["n_months"]) + 1, int(p["expiry_weekday"]))
    dates = []
    d = date.fromisoformat(p["start"])
    end = date.fromisoformat(expiries[-1])
    while d <= end:
        if d.weekday() < 5:
            dates.append(d.isoformat())
        d += timedelta(days=1)
    n = len(dates)
    first_after = next(i for i, x in enumerate(dates) if x > expiries[0])
    ev = {}
    for e in p["events"]:
        ev[first_after + int(e["day"])] = e

    # underlying + ATM IV path
    und = {"o": [], "h": [], "l": [], "c": []}
    atm = []
    S = p["spot"]
    v = 0.0
    iv = p["iv"]
    je = int(p["jump_every"])
    for t in range(n):
        z, zv, ziv = gauss(), gauss(), gauss()
        uo = rnd() * 0.6
        hz, lz = abs(gauss()), abs(gauss())
        v = 0.95 * v + p["rv_regime"] * zv
        rv = p["rv"] / 100 * math.exp(v)
        iv += p["iv_revert"] * (p["iv"] + (rv * 100 - p["rv"]) - iv) + p["iv_vol"] * ziv
        jump = 0.0
        if je > 0 and t % je == je // 2:
            jump = p["jump_sd"] / 100 * gauss()
        e = ev.get(t)
        if e is not None:
            jump += math.log(1 + e["ret_pct"] / 100)
            iv += e["iv_pts"]
        iv = max(5.0, iv)
        bump = 0.0
        if je > 0:
            to_next = (je // 2 - t % je) % je
            if 0 < to_next <= 5:
                bump = p["earn_iv_pts"]
        atm.append(iv + bump)
        dr = (p["drift_pct"] / 100 - 0.5 * rv * rv) / 252
        r = dr + rv / math.sqrt(252) * z
        o = S * math.exp(r * uo + jump)
        c = S * math.exp(r + jump)
        h = max(o, c) * math.exp(hz * rv / math.sqrt(252) * 0.5)
        lo = min(o, c) * math.exp(-lz * rv / math.sqrt(252) * 0.5)
        und["o"].append(r2(o))
        und["h"].append(r2(h))
        und["l"].append(r2(lo))
        und["c"].append(r2(c))
        S = c

    step = p["strike_step"]
    band = p["strike_band_pct"] / 100
    chains = {}
    for k_ex, ex in enumerate(expiries):
        # listed from the day after the expiry two cycles earlier (near and next month trade together)
        start_i = 0 if k_ex < 2 else next(i for i, x in enumerate(dates) if x > expiries[k_ex - 2])
        stop_i = max(i for i, x in enumerate(dates) if x <= ex)
        lot = [None] * n
        strikes = []      # all strikes ever listed, ascending
        skip = set()      # strikes never listed (strike_missing_prob)
        con = {}
        for t in range(start_i, stop_i + 1):
            lot[t] = int(p["lot_size"])
            s = und["c"][t]
            lo_k = math.floor(s * (1 - band) / step) * step
            hi_k = math.ceil(s * (1 + band) / step) * step
            k = lo_k
            while k <= hi_k + 1e-9:
                kk = round(k, 6)
                if kk not in strikes and kk not in skip:
                    if p["strike_missing_prob"] > 0 and rnd() < p["strike_missing_prob"]:
                        skip.add(kk)
                    else:
                        strikes.append(kk)
                        for cp in ("CE", "PE"):
                            con[ckey(cp, kk)] = {f: [None] * n for f in FIELDS}
                k += step
            strikes.sort()
            tau = days_between(dates[t], ex) / 365
            so, sh, sl = und["o"][t], und["h"][t], und["l"][t]
            for cp in ("CE", "PE"):
                for kk in strikes:
                    m = math.log(kk / s)
                    vol = max(3.0, atm[t] - p["skew"] * m * 100 + p["smile"] * m * m * 100) / 100
                    cc = bs(cp, s, kk, tau, vol)
                    oo = bs(cp, so, kk, tau, vol)
                    hh = bs(cp, sh if cp == "CE" else sl, kk, tau, vol)
                    ll = bs(cp, sl if cp == "CE" else sh, kk, tau, vol)
                    x = con[ckey(cp, kk)]
                    c5 = max(0.05, r05(cc))
                    o5 = max(0.05, r05(oo))
                    x["c"][t] = c5
                    x["o"][t] = o5
                    x["h"][t] = max(c5, o5, r05(hh))
                    x["l"][t] = max(0.05, min(c5, o5, r05(ll)))
                    x["s"][t] = c5
                    half = max(0.05, cc * p["spread_pct"] / 200 * (1 + p["far_spread_mult"] * abs(m)))
                    bid = max(0.05, r05(cc - half))
                    x["bid"][t] = bid
                    x["ask"][t] = max(r2(bid + 0.05), r05(cc + half))
                    x["vol"][t] = math.floor(p["vol_base"] * math.exp(-abs(m) * 12) * (0.2 + 1.6 * rnd()))
                    x["oi"][t] = math.floor(p["vol_base"] * 4 * math.exp(-abs(m) * 8))
        chains[ex] = {"lot": lot, "strikes": {"CE": list(strikes), "PE": list(strikes)}, "con": con}
    return {"symbol": p["symbol"], "source": "synthetic", "label": p.get("label", ""), "dates": dates, "und": und,
            "expiries": expiries, "chains": chains, "margin": None, "params": p}


def synthetic_universe(symbols=None, n_months: int = 24, overrides: dict | None = None) -> list[dict]:
    """One ILLUSTRATIVE dataset per stock, with placeholder spot/step/lot from FL_SYMBOLS."""
    out = []
    for sym in symbols or list(FL_SYMBOLS):
        base = FL_SYMBOLS.get(sym, {})
        out.append(generate_fl({**base, "symbol": sym, "n_months": n_months, **(overrides or {})}))
    return out


def scenario_dataset(name: str, symbol: str = "RELIANCE") -> dict:
    sc = FL_SCENARIOS[name]
    base = FL_SYMBOLS.get(symbol, {})
    return generate_fl({**base, "symbol": symbol, "n_months": 1, **sc})


# ---------------------------------------------------------------------------------- CSV import

ALIASES = {
    # NSE F&O bhavcopy, UDiFF layout (best effort; check your file's header)
    "traddt": "date", "tckrsymb": "symbol", "xprydt": "expiry", "strkpric": "strike", "optntp": "option_type",
    "opnpric": "open", "hghpric": "high", "lwpric": "low", "clspric": "close", "sttlmpric": "settle",
    "opnintrst": "oi", "ttltradgvol": "volume", "newbrdlotqty": "lot_size", "undrlygpric": "underlying",
    "fininstrmtp": "instrument",
    # older bhavcopy layout
    "timestamp": "date", "expiry_dt": "expiry", "strike_pr": "strike", "option_typ": "option_type",
    "settle_pr": "settle", "open_int": "oi", "contracts": "volume",
    # common variants
    "trade_date": "date", "lot": "lot_size", "lotsize": "lot_size", "type": "option_type", "settle_price": "settle",
}
OPTION_INSTRUMENTS = {"OPTSTK", "STO"}


def _norm_cols(df):
    cols = [c.strip().lower() for c in df.columns]
    df.columns = [ALIASES.get(c, c) if ALIASES.get(c, c) not in cols else c for c in cols]
    return df


def _dates(col):
    import pandas as pd
    raw = col.astype(str).str.strip()
    iso = pd.to_datetime(raw, format="%Y-%m-%d", errors="coerce")
    dmy = pd.to_datetime(raw, format="%d-%b-%Y", errors="coerce")
    return iso.fillna(dmy).dt.strftime("%Y-%m-%d")


def load_fourleg(options_csv, underlying_csv=None, margin_csv=None, symbol: str | None = None):
    """Daily option rows (bhavcopy-like) -> (datasets, report).

    options CSV: date, symbol, expiry, strike, option_type, close, lot_size
                 [, open, high, low, settle, bid, ask, volume, oi, underlying, instrument]
    underlying CSV (optional when the options file has an `underlying` column): date, symbol, close [, open, high, low]
    margin CSV (optional): date, symbol, margin   (initial margin of the complete four-leg structure)
    """
    import pandas as pd
    rep: dict = {"errors": [], "warnings": [], "symbols": {}}
    o = _norm_cols(pd.read_csv(options_csv))
    if "symbol" not in o.columns:
        if symbol:
            o["symbol"] = symbol
        else:
            rep["errors"].append("options: no symbol column; pass a symbol")
    need = ["date", "expiry", "strike", "option_type", "close", "lot_size"]
    miss = [c for c in need if c not in o.columns]
    if miss:
        rep["errors"].append(f"options: missing columns {miss}")
    if rep["errors"]:
        return [], rep
    n0 = len(o)
    if "instrument" in o.columns:
        keep = o["instrument"].astype(str).str.strip().str.upper().isin(OPTION_INSTRUMENTS)
        if (~keep).any():
            rep["warnings"].append(f"{int((~keep).sum())} rows that are not stock options (instrument column) dropped")
        o = o[keep].copy()
    o["symbol"] = o["symbol"].astype(str).str.strip().str.upper()
    o["date"] = _dates(o["date"])
    o["expiry"] = _dates(o["expiry"])
    o["option_type"] = o["option_type"].astype(str).str.upper().str.strip().replace({"CALL": "CE", "PUT": "PE", "C": "CE", "P": "PE"})
    for c in ("strike", "close", "lot_size", "open", "high", "low", "settle", "bid", "ask", "volume", "oi", "underlying"):
        if c in o.columns:
            o[c] = pd.to_numeric(o[c], errors="coerce")
    for c in ("open", "high", "low"):
        if c not in o.columns:
            o[c] = o["close"]
        else:
            o[c] = o[c].fillna(o["close"])
    bad = (o["date"].isna() | o["expiry"].isna() | o["strike"].isna() | ~o["option_type"].isin(["CE", "PE"])
           | o["lot_size"].isna() | (o["lot_size"] <= 0) | o["close"].isna() | (o["close"] <= 0))
    if bad.any():
        rep["warnings"].append(f"{int(bad.sum())} option rows with bad date/expiry/strike/type/lot/close dropped")
    o = o[~bad].copy()
    incons = (o["high"] < o[["open", "close"]].max(axis=1)) | (o["low"] > o[["open", "close"]].min(axis=1)) | (o["low"] <= 0)
    if incons.any():
        rep["warnings"].append(f"{int(incons.sum())} option rows with inconsistent OHLC dropped")
    o = o[~incons]
    late = o["date"] > o["expiry"]
    if late.any():
        rep["warnings"].append(f"{int(late.sum())} option rows dated after their expiry dropped")
    o = o[~late]
    dup = o.duplicated(subset=["date", "symbol", "expiry", "strike", "option_type"], keep="first")
    if dup.any():
        rep["warnings"].append(f"{int(dup.sum())} duplicate option rows dropped (first kept)")
    o = o[~dup].copy()
    if "bid" in o.columns and "ask" in o.columns:
        crossed = o["bid"].notna() & o["ask"].notna() & (o["bid"] > o["ask"])
        if crossed.any():
            rep["warnings"].append(f"{int(crossed.sum())} crossed quotes (bid > ask) blanked")
            o.loc[crossed, ["bid", "ask"]] = float("nan")
    rep["option_rows_read"] = n0
    rep["option_rows_kept"] = int(len(o))

    # underlying
    if underlying_csv is not None:
        u = _norm_cols(pd.read_csv(underlying_csv))
        if "symbol" not in u.columns:
            syms = o["symbol"].unique()
            if len(syms) == 1:
                u["symbol"] = syms[0]
            else:
                rep["errors"].append("underlying: no symbol column but the options file has several symbols")
                return [], rep
        if "date" not in u.columns or "close" not in u.columns:
            rep["errors"].append("underlying: needs date and close columns")
            return [], rep
        u["symbol"] = u["symbol"].astype(str).str.strip().str.upper()
        u["date"] = _dates(u["date"])
        for c in ("open", "high", "low", "close"):
            if c in u.columns:
                u[c] = pd.to_numeric(u[c], errors="coerce")
        for c in ("open", "high", "low"):
            if c not in u.columns:
                u[c] = u["close"]
            else:
                u[c] = u[c].fillna(u["close"])
        ubad = u["date"].isna() | u["close"].isna() | (u["close"] <= 0)
        if ubad.any():
            rep["warnings"].append(f"underlying: {int(ubad.sum())} rows with bad date/close dropped")
        u = u[~ubad]
        udup = u.duplicated(subset=["date", "symbol"], keep="first")
        if udup.any():
            rep["warnings"].append(f"underlying: {int(udup.sum())} duplicate rows dropped")
        u = u[~udup]
    elif "underlying" in o.columns:
        u = (o[o["underlying"].notna()].groupby(["symbol", "date"], as_index=False)["underlying"].first()
             .rename(columns={"underlying": "close"}))
        u["open"] = u["high"] = u["low"] = u["close"]
        rep["warnings"].append("underlying taken from the options file's underlying column (close only)")
    else:
        rep["errors"].append("no underlying prices: give an underlying CSV or an `underlying` column in the options file")
        return [], rep

    marg = {}
    if margin_csv is not None:
        mg = _norm_cols(pd.read_csv(margin_csv))
        if not {"date", "symbol", "margin"} <= set(mg.columns):
            rep["errors"].append("margin CSV needs date, symbol, margin columns")
            return [], rep
        mg["date"] = _dates(mg["date"])
        mg["symbol"] = mg["symbol"].astype(str).str.strip().str.upper()
        mg["margin"] = pd.to_numeric(mg["margin"], errors="coerce")
        mbad = mg["date"].isna() | mg["margin"].isna() | (mg["margin"] <= 0)
        if mbad.any():
            rep["warnings"].append(f"margin: {int(mbad.sum())} rows with bad date/margin dropped")
        for r in mg[~mbad].itertuples():
            marg.setdefault(r.symbol, {})[r.date] = float(r.margin)

    datasets = []
    has_q = "bid" in o.columns and "ask" in o.columns
    for sym, ug in u.groupby("symbol"):
        og = o[o["symbol"] == sym]
        if og.empty:
            rep["warnings"].append(f"{sym}: underlying rows but no option rows; skipped")
            continue
        ug = ug.sort_values("date")
        dates = list(ug["date"])
        pos = {d: i for i, d in enumerate(dates)}
        n = len(dates)
        und = {"o": [float(x) for x in ug["open"]], "h": [float(x) for x in ug["high"]],
               "l": [float(x) for x in ug["low"]], "c": [float(x) for x in ug["close"]]}
        orphan = ~og["date"].isin(pos.keys())
        if orphan.any():
            rep["warnings"].append(f"{sym}: {int(orphan.sum())} option rows on dates without an underlying price dropped")
            og = og[~orphan]
        chains = {}
        lot_notes = []
        for ex, eg in og.groupby("expiry"):
            lot = [None] * n
            for d, lg in eg.groupby("date"):
                vals = lg["lot_size"].unique()
                if len(vals) > 1:
                    rep["warnings"].append(f"{sym} {d} expiry {ex}: several lot sizes {sorted(vals)}; using the most common")
                lot[pos[d]] = int(lg["lot_size"].mode().iloc[0])
            seen = sorted({x for x in lot if x is not None})
            if len(seen) > 1:
                lot_notes.append(f"expiry {ex}: lot size changed {seen} (corporate action?)")
            con = {}
            strikes = {"CE": set(), "PE": set()}
            for r in eg.itertuples():
                key = ckey(r.option_type, r.strike)
                x = con.get(key)
                if x is None:
                    x = con[key] = {f: [None] * n for f in FIELDS}
                    strikes[r.option_type].add(float(r.strike))
                i = pos[r.date]
                x["o"][i], x["h"][i], x["l"][i], x["c"][i] = float(r.open), float(r.high), float(r.low), float(r.close)
                if "settle" in og.columns and pd.notna(r.settle):
                    x["s"][i] = float(r.settle)
                if has_q and pd.notna(r.bid) and pd.notna(r.ask):
                    x["bid"][i], x["ask"][i] = float(r.bid), float(r.ask)
                if "volume" in og.columns and pd.notna(r.volume):
                    x["vol"][i] = float(r.volume)
                if "oi" in og.columns and pd.notna(r.oi):
                    x["oi"][i] = float(r.oi)
            chains[ex] = {"lot": lot, "strikes": {cp: sorted(v) for cp, v in strikes.items()}, "con": con}
        exps = sorted(chains)
        no_opt = [d for d in dates if not og["date"].eq(d).any()] if len(dates) < 5000 else []
        rep["symbols"][sym] = {"dates": n, "first": dates[0], "last": dates[-1], "expiries": len(exps),
                               "contracts": sum(len(c["con"]) for c in chains.values()),
                               "lot_sizes": sorted({x for c in chains.values() for x in c["lot"] if x is not None}),
                               "lot_notes": lot_notes, "dates_without_options": len(no_opt),
                               "margin_rows": len(marg.get(sym, {})),
                               "has_quotes": bool(has_q), "has_volume": "volume" in og.columns}
        datasets.append({"symbol": sym, "source": "csv", "label": "", "dates": dates, "und": und, "expiries": exps,
                         "chains": chains, "margin": marg.get(sym) if margin_csv is not None else None})
    rep["n_symbols"] = len(datasets)
    return datasets, rep


def write_fourleg_csv(datasets: list[dict], options_path: str, underlying_path: str) -> None:
    """Write datasets (e.g. synthetic ones) in the import format. Used for samples and tests."""
    import pandas as pd
    urows, orows = [], []
    for ds in datasets:
        for i, d in enumerate(ds["dates"]):
            if ds["und"]["c"][i] is None:
                continue
            urows.append({"date": d, "symbol": ds["symbol"], "open": ds["und"]["o"][i], "high": ds["und"]["h"][i],
                          "low": ds["und"]["l"][i], "close": ds["und"]["c"][i]})
        for ex in ds["expiries"]:
            ch = ds["chains"][ex]
            for key, x in ch["con"].items():
                cp, k = key.split(":")
                for i, d in enumerate(ds["dates"]):
                    if x["c"][i] is None:
                        continue
                    orows.append({"date": d, "symbol": ds["symbol"], "expiry": ex, "strike": k, "option_type": cp,
                                  "open": x["o"][i], "high": x["h"][i], "low": x["l"][i], "close": x["c"][i],
                                  "settle": x["s"][i], "lot_size": ch["lot"][i], "bid": x["bid"][i], "ask": x["ask"][i],
                                  "volume": x["vol"][i], "oi": x["oi"][i]})
    pd.DataFrame(urows).to_csv(underlying_path, index=False)
    pd.DataFrame(orows).to_csv(options_path, index=False)
