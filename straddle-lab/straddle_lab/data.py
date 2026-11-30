"""CSV import and validation for user-supplied market data.

underlying CSV columns (header required, order free):
    timestamp  bar START time, exchange-local IST: 'YYYY-MM-DD HH:MM[:SS]' (an explicit offset such as
               +05:30 or Z is converted to IST)
    open, high, low, close
    symbol     optional
options CSV columns:
    timestamp, expiry (YYYY-MM-DD), strike, option_type (CE/PE or CALL/PUT), open, high, low, close,
    lot_size   contract lot size valid on that date (required; never assumed)
    bid, ask   optional quote snapshot at the bar start
    volume, oi optional
"""
from __future__ import annotations

import pandas as pd

SESSION_START, SESSION_END = 9 * 60 + 15, 15 * 60 + 30


def _ts(col: pd.Series) -> pd.Series:
    raw = col.astype(str).str.strip()
    has_tz = raw.str.contains(r"(?:Z|[+-]\d\d:?\d\d)$", regex=True)
    out = pd.Series(pd.NaT, index=col.index, dtype="datetime64[ns]")
    if has_tz.any():
        aware = pd.to_datetime(raw[has_tz], utc=True, errors="coerce").dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
        out[has_tz] = aware
    if (~has_tz).any():
        out[~has_tz] = pd.to_datetime(raw[~has_tz], errors="coerce")
    return out


def _ohlc_issues(df: pd.DataFrame) -> pd.Series:
    bad = df[["open", "high", "low", "close"]].isna().any(axis=1)
    bad |= (df["high"] < df[["open", "close"]].max(axis=1)) | (df["low"] > df[["open", "close"]].min(axis=1))
    bad |= (df[["open", "high", "low", "close"]] <= 0).any(axis=1)
    return bad


def load(underlying_csv, options_csv, symbol: str = "NIFTY") -> tuple[list[dict], dict]:
    """Returns (sessions, report). Sessions follow the simulator's session format."""
    rep: dict = {"errors": [], "warnings": [], "days": {}}
    u = pd.read_csv(underlying_csv)
    o = pd.read_csv(options_csv)
    u.columns = [c.strip().lower() for c in u.columns]
    o.columns = [c.strip().lower() for c in o.columns]
    for need, df, name in ((["timestamp", "open", "high", "low", "close"], u, "underlying"),
                           (["timestamp", "expiry", "strike", "option_type", "open", "high", "low", "close", "lot_size"], o, "options")):
        miss = [c for c in need if c not in df.columns]
        if miss:
            rep["errors"].append(f"{name}: missing columns {miss}")
    if rep["errors"]:
        return [], rep

    for df in (u, o):
        df["ts"] = _ts(df["timestamp"])
        for c in ("open", "high", "low", "close"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    n_bad_ts = int(u["ts"].isna().sum() + o["ts"].isna().sum())
    if n_bad_ts:
        rep["warnings"].append(f"{n_bad_ts} rows with unparseable timestamps dropped")
    u, o = u[u["ts"].notna()].copy(), o[o["ts"].notna()].copy()

    o["option_type"] = o["option_type"].astype(str).str.upper().str.strip().replace({"CALL": "CE", "PUT": "PE", "C": "CE", "P": "PE"})
    bad_type = ~o["option_type"].isin(["CE", "PE"])
    if bad_type.any():
        rep["warnings"].append(f"{int(bad_type.sum())} option rows with unknown option_type dropped")
        o = o[~bad_type]
    o["strike"] = pd.to_numeric(o["strike"], errors="coerce")
    o["lot_size"] = pd.to_numeric(o["lot_size"], errors="coerce")
    o["expiry"] = pd.to_datetime(o["expiry"], errors="coerce").dt.strftime("%Y-%m-%d")
    bad_meta = o["strike"].isna() | o["lot_size"].isna() | o["expiry"].isna() | (o["lot_size"] <= 0)
    if bad_meta.any():
        rep["warnings"].append(f"{int(bad_meta.sum())} option rows with bad strike/lot_size/expiry dropped")
        o = o[~bad_meta]
    for c in ("bid", "ask"):
        if c in o.columns:
            o[c] = pd.to_numeric(o[c], errors="coerce")

    for name, df in (("underlying", u), ("options", o)):
        bad = _ohlc_issues(df)
        if bad.any():
            rep["warnings"].append(f"{name}: {int(bad.sum())} rows with inconsistent/non-positive OHLC dropped")
    u, o = u[~_ohlc_issues(u)], o[~_ohlc_issues(o)]
    if "bid" in o.columns and "ask" in o.columns:
        crossed = o["bid"].notna() & o["ask"].notna() & (o["bid"] > o["ask"])
        if crossed.any():
            rep["warnings"].append(f"{int(crossed.sum())} crossed quotes (bid > ask) blanked")
            o.loc[crossed, ["bid", "ask"]] = float("nan")

    dup_u = u.duplicated(subset=["ts"], keep="first")
    dup_o = o.duplicated(subset=["ts", "expiry", "strike", "option_type"], keep="first")
    if dup_u.any() or dup_o.any():
        rep["warnings"].append(f"duplicates dropped: underlying {int(dup_u.sum())}, options {int(dup_o.sum())}")
    u, o = u[~dup_u], o[~dup_o]

    for df in (u, o):
        df["date"] = df["ts"].dt.strftime("%Y-%m-%d")
        df["m"] = df["ts"].dt.hour * 60 + df["ts"].dt.minute
    out_u = (u["m"] < SESSION_START) | (u["m"] >= SESSION_END)
    out_o = (o["m"] < SESSION_START) | (o["m"] >= SESSION_END)
    if out_u.any() or out_o.any():
        rep["warnings"].append(f"rows outside 09:15–15:30 dropped: underlying {int(out_u.sum())}, options {int(out_o.sum())}")
    u, o = u[~out_u], o[~out_o]
    stale_exp = o["expiry"] < o["date"]
    if stale_exp.any():
        rep["warnings"].append(f"{int(stale_exp.sum())} option rows quoted after their expiry dropped")
        o = o[~stale_exp]

    diffs = u.sort_values("ts").groupby("date")["m"].diff().dropna()
    if diffs.empty:
        rep["errors"].append("cannot infer bar interval (need ≥2 underlying bars per day)")
        return [], rep
    bar = int(diffs.mode().iloc[0])
    rep["bar_minutes"] = bar
    off_grid = ((u["m"] - SESSION_START) % bar != 0).sum()
    if off_grid:
        rep["warnings"].append(f"{int(off_grid)} underlying bars not aligned to a {bar}-minute grid from 09:15 (ignored)")

    sessions = []
    grid = list(range(SESSION_START, SESSION_END, bar))
    pos = {t: i for i, t in enumerate(grid)}
    ogroups = {d: g for d, g in o.groupby("date")}
    for d, g in u.groupby("date"):
        day = {"underlying_bars": int(len(g)), "expected_bars": len(grid)}
        und = {k: [None] * len(grid) for k in ("o", "h", "l", "c")}
        for r in g.itertuples():
            i = pos.get(r.m)
            if i is not None:
                und["o"][i], und["h"][i], und["l"][i], und["c"][i] = r.open, r.high, r.low, r.close
        day["missing_underlying_bars"] = sum(1 for x in und["o"] if x is None)
        og = ogroups.get(d)
        expiries = []
        if og is None or og.empty:
            day["note"] = "no option data"
        else:
            has_q = "bid" in og.columns and "ask" in og.columns
            for ex, eg in og.groupby("expiry"):
                lots = eg["lot_size"].unique()
                if len(lots) > 1:
                    rep["warnings"].append(f"{d} expiry {ex}: multiple lot sizes {sorted(lots)}; using the most common")
                lot = int(eg["lot_size"].mode().iloc[0])
                cons = {}
                for (cp, k), cg in eg.groupby(["option_type", "strike"]):
                    con = {c: [None] * len(grid) for c in ("o", "h", "l", "c")}
                    if has_q:
                        con["bid"], con["ask"] = [None] * len(grid), [None] * len(grid)
                    for r in cg.itertuples():
                        i = pos.get(r.m)
                        if i is None:
                            continue
                        con["o"][i], con["h"][i], con["l"][i], con["c"][i] = r.open, r.high, r.low, r.close
                        if has_q and pd.notna(r.bid) and pd.notna(r.ask):
                            con["bid"][i], con["ask"][i] = r.bid, r.ask
                    kk = int(k) if float(k).is_integer() else k
                    cons[f"{cp}:{kk}"] = con
                expiries.append({"expiry": ex, "lot_size": lot, "contracts": cons})
            day["expiries"] = len(expiries)
            day["contracts"] = sum(len(e["contracts"]) for e in expiries)
        rep["days"][d] = day
        sessions.append({"date": d, "symbol": symbol, "source": "csv", "bar_minutes": bar, "times": grid,
                         "und": und, "expiries": expiries})
    rep["n_sessions"] = len(sessions)
    return sessions, rep


def write_session_csv(session: dict, underlying_path: str, options_path: str, append: bool = False) -> None:
    """Export a session (e.g. a synthetic one) in the import format. Used for sample files and tests."""
    rows = []
    for i, t in enumerate(session["times"]):
        if session["und"]["o"][i] is None:
            continue
        rows.append({"timestamp": f"{session['date']} {t // 60:02d}:{t % 60:02d}",
                     "open": session["und"]["o"][i], "high": session["und"]["h"][i],
                     "low": session["und"]["l"][i], "close": session["und"]["c"][i], "symbol": session["symbol"]})
    pd.DataFrame(rows).to_csv(underlying_path, index=False, mode="a" if append else "w", header=not append)
    orows = []
    for ex in session["expiries"]:
        for key, con in ex["contracts"].items():
            cp, k = key.split(":")
            for i, t in enumerate(session["times"]):
                if con["o"][i] is None:
                    continue
                r = {"timestamp": f"{session['date']} {t // 60:02d}:{t % 60:02d}", "expiry": ex["expiry"],
                     "strike": k, "option_type": cp, "open": con["o"][i], "high": con["h"][i],
                     "low": con["l"][i], "close": con["c"][i], "lot_size": ex["lot_size"]}
                if con.get("bid"):
                    r["bid"], r["ask"] = con["bid"][i], con["ask"][i]
                orows.append(r)
    pd.DataFrame(orows).to_csv(options_path, index=False, mode="a" if append else "w", header=not append)
