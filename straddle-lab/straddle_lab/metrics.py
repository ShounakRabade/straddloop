"""Performance and risk analytics over a list of simulate() results. Mirrored in web/engine.js."""
from __future__ import annotations

import math
from collections import Counter, OrderedDict


def _pct(xs, q):
    """Linear-interpolated percentile (q in 0..100) of a sorted list."""
    if not xs:
        return None
    if len(xs) == 1:
        return xs[0]
    pos = (len(xs) - 1) * q / 100
    lo = math.floor(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def daily_core(results: list[dict], lots: int = 1, margin_per_lot: float | None = None) -> dict:
    """Session-level metrics shared by every strategy. A result needs status, reason, date and,
    when traded, net, gross, costs, mae, mfe and flags."""
    eligible = [r for r in results if r["status"] in ("traded", "no_entry", "filtered")]
    traded = [r for r in results if r["status"] == "traded"]
    excluded = Counter(r["reason"] for r in results if r["status"] == "excluded")
    not_entered = Counter(r["reason"] for r in results if r["status"] in ("no_entry", "filtered"))
    m: dict = OrderedDict()
    m["sessions_total"] = len(results)
    m["sessions_excluded"] = sum(excluded.values())
    m["exclusion_reasons"] = dict(excluded)
    m["sessions_eligible"] = len(eligible)
    m["sessions_traded"] = len(traded)
    m["no_entry_reasons"] = dict(not_entered)
    m["pct_no_entry"] = 100 * (len(eligible) - len(traded)) / len(eligible) if eligible else None
    if not traded:
        m["warning"] = "no traded sessions"
        return m

    pnl = [r["net"] for r in traded]
    n = len(pnl)
    wins = [x for x in pnl if x > 0]
    losses = [x for x in pnl if x <= 0]
    s = sorted(pnl)
    mean = sum(pnl) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in pnl) / (n - 1)) if n > 1 else 0.0
    gross = sum(r["gross"] for r in traded)
    costs = sum(r["costs"] for r in traded)
    m.update({
        "net_pnl": sum(pnl), "gross_pnl": gross, "costs": costs,
        "avg_daily_pnl": mean, "median_daily_pnl": _pct(s, 50), "sd_daily_pnl": sd,
        "return_per_lot": sum(pnl) / lots,
        "t_stat_mean": mean / (sd / math.sqrt(n)) if sd > 0 else None,
        "ci95_mean": [mean - 1.96 * sd / math.sqrt(n), mean + 1.96 * sd / math.sqrt(n)] if n > 1 else None,
        "profit_factor": (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else None,
        "win_rate": 100 * len(wins) / n,
        "avg_win": sum(wins) / len(wins) if wins else None,
        "avg_loss": sum(losses) / len(losses) if losses else None,
        "largest_win": max(pnl), "largest_loss": min(pnl),
    })
    if margin_per_lot:
        m["return_on_margin_pct"] = 100 * sum(pnl) / (margin_per_lot * lots)

    # equity over eligible sessions in date order (no-entry days contribute 0)
    cum, peak, dd, curve = 0.0, 0.0, 0.0, []
    streak = max_streak = 0
    for r in sorted(eligible, key=lambda r: r["date"]):
        x = r.get("net", 0.0) if r["status"] == "traded" else 0.0
        cum += x
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
        curve.append({"date": r["date"], "pnl": x, "cum": cum, "dd": cum - peak})
        if r["status"] == "traded":
            streak = streak + 1 if x <= 0 else 0
            max_streak = max(max_streak, streak)
    m["max_drawdown"] = dd
    m["max_consecutive_losing_days"] = max_streak
    m["equity_curve"] = curve
    monthly: dict = OrderedDict()
    for r in sorted(traded, key=lambda r: r["date"]):
        monthly[r["date"][:7]] = monthly.get(r["date"][:7], 0.0) + r["net"]
    m["monthly"] = monthly

    k = max(1, math.ceil(0.05 * n))
    m["var5"] = _pct(s, 5)
    m["es5"] = sum(s[:k]) / k
    m["tail_sample_note"] = ("adequate" if n >= 100 else
                             f"only {n} traded sessions; 5% tail rests on {k} observation(s), treat as indicative")
    m["worst_5pct_days"] = [{"date": r["date"], "net": r["net"]} for r in sorted(traded, key=lambda r: r["net"])[:k]]
    m["max_intraday_adverse"] = min(r["mae"] for r in traded)
    m["max_intraday_favourable"] = max(r["mfe"] for r in traded)
    m["pct_loss_sessions"] = 100 * len(losses) / n
    gross_profit = sum(r["gross"] for r in traded if r["gross"] > 0)
    m["costs_pct_of_gross_profit"] = 100 * costs / gross_profit if gross_profit > 0 else None
    m["data_flags"] = dict(Counter(f for r in traded for f in r["flags"]))
    return m


def compute(results: list[dict], lots: int = 1, margin_per_lot: float | None = None) -> dict:
    """Straddle metrics: the shared daily core plus stop/re-entry statistics."""
    m = daily_core(results, lots, margin_per_lot)
    traded = [r for r in results if r["status"] == "traded"]
    if not traded:
        return m
    n = len(traded)
    m["stop_freq_pct"] = 100 * sum(1 for r in traded if r["stops"] > 0) / n
    m["reentry_freq_pct"] = 100 * sum(1 for r in traded if r["reentries"] > 0) / n
    m["multi_stop_freq_pct"] = 100 * sum(1 for r in traded if r["stops"] >= 2) / n
    m["avg_trades_per_session"] = sum(r["n_trades"] for r in traded) / n
    m["pct_target_hit"] = 100 * sum(1 for r in traded if r["target_hit"]) / n
    holds = [lg["exit_t"] - lg["entry_t"] for r in traded for lg in r["legs"]]
    m["avg_holding_min"] = sum(holds) / len(holds) if holds else None
    m["initial_net"] = sum(r["by_kind"]["initial"]["net"] for r in traded)
    m["reentry_net"] = sum(r["by_kind"]["reentry"]["net"] for r in traded)
    m["exit_reasons"] = dict(Counter(r["exit_reason"] for r in traded))
    return m


def regime_tags(session: dict) -> dict:
    """EX-POST labels for segmenting results only (they use the whole day's data, so never filter on them)."""
    u = session["und"]
    o = next((x for x in u["o"] if x is not None), None)
    c = next((x for x in reversed(u["c"]) if x is not None), None)
    if o is None or c is None:
        return {}
    ret = 100 * (c / o - 1)
    closes = [x for x in u["c"] if x is not None]
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    rv = math.sqrt(sum(r * r for r in rets) * 252) * 100  # annualised from intraday squared returns
    direction = "bullish" if ret > 0.5 else "bearish" if ret < -0.5 else "range-bound"
    return {"day_return_pct": ret, "realised_vol_pct": rv, "direction": direction}
