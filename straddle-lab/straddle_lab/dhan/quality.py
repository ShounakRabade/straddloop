"""Data-quality checks on cached Dhan data: coverage and gaps, holidays, missing bars, bad prices,
strike reconstruction, spot vs index, put-call parity, expiry mapping (calendar vs roll points
detected in the data), lot sizes, and whether a strike sold at entry stays inside the downloaded window."""
from __future__ import annotations

import json
from collections import Counter
from datetime import date

import pandas as pd

from .cache import Cache
from .convert import SESSION_END, SESSION_START, Conversion, cached_option_series, merge_labels, raw_frames
from .download import index_series, weekdays


def _status(level, name, detail):
    return {"level": level, "check": name, "detail": detail}


def coverage(cache: Cache, conv: Conversion, start: str, end: str) -> dict:
    days = weekdays(date.fromisoformat(start), date.fromisoformat(end))
    series = cached_option_series(cache, conv.u, conv.flag, conv.code, conv.interval)
    isid = cache.series_id(index_series(conv.u, conv.interval))
    logs = {sid: cache.fetch_status(sid) for sid, _ in series}
    ilog = cache.fetch_status(isid)
    with_data = {d for d in days if any(logs[sid].get(d, ("", 0))[0] == "ok" for sid in logs) or ilog.get(d, ("", 0))[0] == "ok"}
    out = {"weekdays": len(days), "days_with_data": len(with_data), "series": {}, "inferred_holidays": [], "gaps": []}
    fetched_any = {d for d in days if any(d in logs[sid] for sid in logs) or d in ilog}
    out["inferred_holidays"] = sorted(d for d in fetched_any if d not in with_data)
    out["never_fetched"] = sorted(d for d in days if d not in fetched_any)
    for sid, s in series + [(isid, index_series(conv.u, conv.interval))]:
        lg = logs.get(sid, ilog if sid == isid else {})
        c = Counter(lg.get(d, ("missing", 0))[0] for d in days)
        partial = [d for d in sorted(with_data) if lg.get(d, ("missing", 0))[0] in ("empty", "missing", "error")]
        out["series"][s.describe()] = {"ok": c["ok"], "empty": c["empty"], "error": c["error"], "not_fetched": c["missing"],
                                       "no_data_on_trading_days": partial[:30], "n_no_data_on_trading_days": len(partial)}
        if partial:
            out["gaps"].append({"series": s.describe(), "days": len(partial), "first": partial[:5]})
    return out


def detect_rolls(o: pd.DataFrame, spot_by_ts: dict) -> dict:
    """Day-by-day ATM straddle (CE+PE at the same strike) at the first and last bar. A sharp overnight
    rise in the straddle as % of spot marks the day after an expiry (the series rolled to a later contract)."""
    atm = o[o["label"] == "ATM"]
    if not len(atm):
        return {"days": {}, "detected_expiries": []}
    piv = atm.pivot_table(index=["ts", "date", "m", "strike"], columns="option_type", values="close").reset_index()
    if "CE" not in piv or "PE" not in piv:
        return {"days": {}, "detected_expiries": []}
    piv = piv.dropna(subset=["CE", "PE"])
    piv["spot"] = piv["ts"].map(spot_by_ts)
    piv = piv.dropna(subset=["spot"])
    piv["pct"] = 100 * (piv["CE"] + piv["PE"]) / piv["spot"]
    days = {}
    for d, g in piv.groupby("date"):
        g = g.sort_values("ts")
        first = g[g["m"] >= SESSION_START + 5].head(1)
        last = g[g["m"] <= SESSION_END - 10].tail(1)
        if len(first) and len(last):
            days[d] = {"open_pct": round(float(first["pct"].iloc[0]), 3), "close_pct": round(float(last["pct"].iloc[0]), 3)}
    ds = sorted(days)
    detected = []
    for a, b in zip(ds, ds[1:]):
        ratio = days[b]["open_pct"] / days[a]["close_pct"] if days[a]["close_pct"] > 0 else None
        days[a]["next_open_ratio"] = round(ratio, 2) if ratio else None
        if ratio and ratio >= 1.6:
            detected.append(a)
    return {"days": days, "detected_expiries": detected}


def run_quality(cache: Cache, conv: Conversion, start: str, end: str, strike_step: float | None = None,
                entry_time: str = "09:50", exit_time: str = "15:15") -> dict:
    checks = []
    rep: dict = {"range": [start, end], "series": f"{conv.u.symbol} {conv.flag} code {conv.code} {conv.interval}m"}
    cov = coverage(cache, conv, start, end)
    rep["coverage"] = cov
    if cov["never_fetched"]:
        checks.append(_status("FAIL", "coverage", f"{len(cov['never_fetched'])} weekdays never fetched (first {cov['never_fetched'][:3]}): run download again"))
    if cov["gaps"]:
        checks.append(_status("WARN", "gaps", f"{len(cov['gaps'])} series have no data on days other series traded; see coverage.gaps"))
    if not cov["never_fetched"] and not cov["gaps"]:
        checks.append(_status("PASS", "coverage", f"{cov['days_with_data']} trading days, every series present on each"))
    checks.append(_status("INFO", "holidays", f"{len(cov['inferred_holidays'])} weekdays with no data in any series "
                                              f"(holidays or outages): {cov['inferred_holidays'][:12]}"))

    o_raw, idx = raw_frames(cache, conv.u, conv.flag, conv.code, conv.interval, start, end)
    if not len(o_raw):
        checks.append(_status("FAIL", "options", "no option candles in the cache for this range"))
        rep["checks"] = checks
        return rep
    o_sess = o_raw[(o_raw["m"] >= SESSION_START) & (o_raw["m"] < SESSION_END)]
    rep["rows_outside_session"] = int(len(o_raw) - len(o_sess))
    expected = (SESSION_END - SESSION_START) // conv.interval

    # missing bars
    bars = o_sess.groupby(["date", "label", "option_type"]).size()
    short = bars[bars < 0.95 * expected]
    rep["option_bars_per_series_day"] = {"expected": expected, "median": float(bars.median()), "min": int(bars.min()),
                                         "series_days_below_95pct": int(len(short)), "worst": [
                                             f"{d} {l} {t}: {n}" for (d, l, t), n in short.sort_values().head(10).items()]}
    lvl = "PASS" if len(short) == 0 else ("WARN" if len(short) < 0.05 * len(bars) else "FAIL")
    checks.append(_status(lvl, "missing option bars", f"{len(short)} of {len(bars)} series-days have < 95% of {expected} bars"))
    if idx is not None and len(idx):
        ib = idx[(idx["m"] >= SESSION_START) & (idx["m"] < SESSION_END)].groupby("date").size()
        ishort = ib[ib < 0.95 * expected]
        rep["index_bars"] = {"days": int(len(ib)), "days_below_95pct": {d: int(n) for d, n in ishort.items()}}
        checks.append(_status("PASS" if not len(ishort) else "WARN", "missing index bars", f"{len(ishort)} of {len(ib)} days below 95%"))
    else:
        checks.append(_status("WARN", "index candles", "no index candles cached; the converter falls back to the spot field (close only)"))

    # bad prices
    p = o_sess
    nonpos = (p[["open", "high", "low", "close"]] <= 0).any(axis=1) | p[["open", "high", "low", "close"]].isna().any(axis=1)
    incons = (p["high"] < p[["open", "close"]].max(axis=1) - 1e-9) | (p["low"] > p[["open", "close"]].min(axis=1) + 1e-9)
    zero_vol = (p["volume"].fillna(0) <= 0)
    rep["prices"] = {"rows": int(len(p)), "non_positive_or_nan": int(nonpos.sum()), "inconsistent_ohlc": int(incons.sum()),
                     "zero_volume_pct": round(100 * float(zero_vol.mean()), 2)}
    lvl = "PASS" if not (nonpos.any() or incons.any()) else "WARN"
    checks.append(_status(lvl, "bad prices", f"{int(nonpos.sum())} non-positive/missing, {int(incons.sum())} inconsistent OHLC "
                                             f"(the importer drops these); {rep['prices']['zero_volume_pct']}% zero-volume bars (prices may be stale)"))

    # strikes
    merged, mstats = merge_labels(o_sess)
    rep["merge"] = mstats
    lvl = "PASS" if mstats["missing_strike"] == 0 and mstats["label_conflicts"] == 0 else "WARN"
    checks.append(_status(lvl, "strike field", f"{mstats['missing_strike']} candles without a strike (dropped); {mstats['label_overlaps']} "
                                               f"minute/strike pairs returned under two labels, {mstats['label_conflicts']} with different prices"))
    step = strike_step or conv.u.strike_step
    atm = o_sess[o_sess["label"] == "ATM"]
    spot_by_ts = {}
    if idx is not None and len(idx):
        spot_by_ts = dict(zip(idx["ts"], idx["close"]))
    if not spot_by_ts:
        spot_by_ts = dict(o_sess.dropna(subset=["spot"]).drop_duplicates("ts")[["ts", "spot"]].values)
    if step:
        off_grid = int(((o_sess["strike"].dropna() / step) % 1 > 1e-6).sum())
        dist = (atm["strike"] - atm["spot"]).abs().dropna()
        far = int((dist > step).sum())
        rep["strikes"] = {"step": step, "off_grid": off_grid, "atm_more_than_one_step_from_spot": far,
                          "atm_dist_median": float(dist.median()) if len(dist) else None}
        mp = {}
        a = atm[["ts", "option_type", "strike"]].rename(columns={"strike": "k0"})
        lab = o_sess[o_sess["label"] != "ATM"].merge(a, on=["ts", "option_type"])
        if len(lab):
            lab["off"] = lab["label"].str[3:].astype(int)
            lab["steps"] = ((lab["strike"] - lab["k0"]) / step).round()
            for t, g in lab.groupby("option_type"):
                mp[t] = {"strike_up_for_plus": round(100 * float((g["steps"] == g["off"]).mean()), 1),
                         "strike_down_for_plus": round(100 * float((g["steps"] == -g["off"]).mean()), 1)}
        rep["strikes"]["label_direction_pct"] = mp
        lvl = "PASS" if off_grid == 0 and far < 0.01 * max(1, len(atm)) else "WARN"
        checks.append(_status(lvl, "strike reconstruction", f"{off_grid} strikes off the {step} grid; {far} ATM candles more than one step from spot; "
                                                           f"label direction (% of rows): {mp}"))
    # spot vs index
    if idx is not None and len(idx) and atm["spot"].notna().any():
        j = atm.dropna(subset=["spot"]).merge(idx[["ts", "close"]].rename(columns={"close": "ix"}), on="ts")
        if len(j):
            d = (100 * (j["spot"] - j["ix"]).abs() / j["ix"])
            rep["spot_vs_index_pct"] = {"median": round(float(d.median()), 4), "p99": round(float(d.quantile(0.99)), 4), "max": round(float(d.max()), 4)}
            checks.append(_status("PASS" if d.quantile(0.99) < 0.1 else "WARN", "spot vs index", f"spot field vs index close: {rep['spot_vs_index_pct']} %"))
    # put-call parity at ATM
    piv = atm.pivot_table(index=["ts", "strike"], columns="option_type", values="close").reset_index()
    if "CE" in piv and "PE" in piv:
        piv["S"] = piv["ts"].map(spot_by_ts)
        piv = piv.dropna()
        dev = 100 * ((piv["CE"] - piv["PE"]) - (piv["S"] - piv["strike"])).abs() / piv["S"]
        rep["parity_dev_pct"] = {"median": round(float(dev.median()), 3), "p99": round(float(dev.quantile(0.99)), 3), "n_over_1pct": int((dev > 1).sum())}
        checks.append(_status("PASS" if dev.quantile(0.99) < 1 else "WARN", "put-call parity (ATM)",
                              f"|C - P - (S - K)| as % of spot: {rep['parity_dev_pct']}"))
    # expiry mapping
    rolls = detect_rolls(o_sess, spot_by_ts)
    und, o_conv, info = conv.frames(start, end)
    exp_by_day = info["expiry_by_day"]
    cal = sorted({e for e in exp_by_day.values() if e and start <= e <= end and e < max(exp_by_day)})
    det = set(rolls["detected_expiries"])
    rep["expiry"] = {"calendar": cal, "detected_from_data": sorted(det), "calendar_not_detected": sorted(set(cal) - det),
                     "detected_not_in_calendar": sorted(det - set(cal)), "unverified_future_dates": info["expiries_unverified"],
                     "straddle_pct_by_day": rolls["days"],
                     "non_trading_expiries": sorted(e for e in cal if e not in set(exp_by_day))}
    if not cal and not det:
        checks.append(_status("INFO", "expiry mapping", "no expiry inside the range to check"))
    else:
        bad = rep["expiry"]["calendar_not_detected"] + rep["expiry"]["detected_not_in_calendar"]
        checks.append(_status("PASS" if not bad else "FAIL", "expiry mapping",
                              f"calendar {cal}; rolls seen in data {sorted(det)}" + (f"; MISMATCH {bad}: fix with --expiries-csv or check --expiry-code" if bad else "")))
    lots = info["lot_sizes"]
    rep["lot_sizes"] = {"by_expiry": lots, "source_by_expiry": info["lot_sources"], "source": info["lot_source"]}
    missing_lot = [e for e, n in lots.items() if not n]
    weak = "UNVERIFIED" in info["lot_source"] or "ESTIMATED" in info["lot_source"]
    checks.append(_status("FAIL" if missing_lot else ("WARN" if weak else "PASS"), "lot sizes",
                          f"{sorted(set(lots.values()) - {None})} from {info['lot_source']}" + (f"; none for {missing_lot}" if missing_lot else "")))
    rep["expiry"]["source"] = info["expiry_source"]
    ex_all = sorted({e for e in exp_by_day.values() if e})
    gap_limit = 8 if conv.flag == "WEEK" else 36
    from datetime import date as _d
    gaps = [(a, b) for a, b in zip(ex_all, ex_all[1:]) if (_d.fromisoformat(b) - _d.fromisoformat(a)).days > gap_limit]
    lvl = "WARN" if gaps or "weekday rules" in info["expiry_source"] else "PASS"
    checks.append(_status(lvl, "expiry source", f"{info['expiry_source']}" + (
        f"; expiries more than {gap_limit} days apart {gaps[:5]}: a bhavcopy week may be missing" if gaps else "")))
    # does a strike sold at entry stay inside the downloaded window?
    eh, em = map(int, entry_time.split(":"))
    xh, xm = map(int, exit_time.split(":"))
    e_m, x_m = eh * 60 + em, xh * 60 + xm
    held = []
    for d, g in merged.groupby("date"):
        a0 = g[(g["label"] == "ATM") & (g["m"] >= e_m)].sort_values("ts").head(2)
        if not len(a0):
            continue
        k = a0["strike"].iloc[0]
        need = len(range(e_m, x_m, conv.interval))
        have = {t: int(((g["strike"] == k) & (g["option_type"] == t) & (g["m"] >= e_m) & (g["m"] < x_m)).sum()) for t in ("CE", "PE")}
        held.append((d, min(have.values()) / need))
    if held:
        full = sum(1 for _, f in held if f >= 0.99)
        rep["entry_strike_coverage"] = {"days": len(held), "full_until_exit": full,
                                        "worst": sorted(held, key=lambda x: x[1])[:5]}
        checks.append(_status("PASS" if full == len(held) else "WARN", "entry strike stays in window",
                              f"on {full} of {len(held)} days the {entry_time} ATM strike has CE and PE bars until {exit_time}; "
                              "download a wider ATM window if this is low (strikes leave the window when spot moves)"))
    rep["underlying_source"] = info["underlying_source"]
    rep["checks"] = checks
    return rep


def to_markdown(rep: dict) -> str:
    L = [f"# Dhan data quality: {rep['series']}, {rep['range'][0]} to {rep['range'][1]}", "",
         "| Result | Check | Detail |", "|---|---|---|"]
    for c in rep["checks"]:
        L.append(f"| {c['level']} | {c['check']} | {str(c['detail']).replace('|', '/')} |")
    e = rep.get("expiry")
    if e and e.get("straddle_pct_by_day"):
        L += ["", "## ATM straddle as % of spot (roll detection)", "", "| Day | Open % | Close % | Next open / close | Calendar expiry |", "|---|---|---|---|---|"]
        cal = set(e["calendar"])
        for d, x in e["straddle_pct_by_day"].items():
            L.append(f"| {d} | {x['open_pct']} | {x['close_pct']} | {x.get('next_open_ratio', '')} | {'yes' if d in cal else ''} |")
    L += ["", f"Underlying source: {rep.get('underlying_source')}", "",
          "No bid/ask exists in this source: every fill uses bar open +- the configured slippage (slip_pct, slip_ticks)."]
    return "\n".join(L) + "\n"


def write(rep: dict, out_dir) -> tuple[str, str]:
    import os
    os.makedirs(out_dir, exist_ok=True)
    j, m = os.path.join(out_dir, "quality.json"), os.path.join(out_dir, "quality.md")
    json.dump(rep, open(j, "w"), indent=1, default=str)
    open(m, "w").write(to_markdown(rep))
    return j, m
