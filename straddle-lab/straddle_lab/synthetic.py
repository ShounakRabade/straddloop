"""ILLUSTRATIVE synthetic sessions. NOT market data.

Underlying: 1-minute bars built from 4 sub-steps of a log-price process with optional trend,
mean reversion, jumps and realised-volatility shocks. Options: Black-Scholes (r = q = 0) on that
path with an ATM implied vol path and a simple smile. Every number produced here follows from the
parameters, so a backtest on these sessions measures the model's assumptions, not the market.
Dates are in the year 2099 so they can never be mistaken for real NSE sessions.
Mirrored in web/engine.js (same RNG, same formulas).
"""
from __future__ import annotations

import math
from datetime import date, timedelta

SUB = 4  # sub-steps per 1-minute bar
OPEN, CLOSE = 9 * 60 + 15, 15 * 60 + 30

BASE = {
    "symbol": "NIFTY", "spot": 24000.0, "strike_step": 50, "n_strikes": 15, "lot_size": 75,
    "dte": 2, "rv": 12.0, "iv": 13.0, "iv_drift": -1.0, "smile": 0.6,
    "trend_pct": 0.0, "trend_start": "09:50", "trend_end": "15:30", "mean_revert": 0.0,
    "trend2_pct": 0.0, "trend2_start": None, "trend2_end": None,
    "jump_time": None, "jump_pct": 0.0,
    "shock_time": None, "shock_rv_mult": 1.0, "shock_iv_pts": 0.0,
    "opt_gap_time": None, "opt_gap_pct": 0.0,
    "spread_pct": 0.4, "missing_prob": 0.0, "seed": 7,
}

SCENARIOS = {
    "range_decay": {"label": "Range-bound, premiums decay", "rv": 7.0, "iv": 13.0, "iv_drift": -1.5,
                    "mean_revert": 0.02, "seed": 2},
    "strong_trend": {"label": "Strong directional trend", "rv": 11.0, "trend_pct": 1.6, "seed": 2},
    "vol_expansion": {"label": "Sudden volatility expansion", "rv": 9.0, "shock_time": "11:30",
                      "shock_rv_mult": 3.0, "shock_iv_pts": 6.0, "seed": 2},
    "breakout_up": {"label": "Breakout above OR high", "rv": 10.0, "trend_pct": 0.9, "trend_start": "10:00",
                    "trend_end": "12:00", "seed": 2},
    "breakdown": {"label": "Breakdown below OR low", "rv": 10.0, "trend_pct": -0.9, "trend_start": "10:00",
                  "trend_end": "12:00", "seed": 3},
    "one_leg_stop": {"label": "One leg stops, other decays", "rv": 8.0, "trend_pct": 0.55,
                     "trend_start": "10:15", "trend_end": "11:15", "mean_revert": 0.0, "iv_drift": -2.0, "seed": 4},
    "both_adverse": {"label": "Both legs adverse (whipsaw + IV up)", "rv": 16.0, "iv_drift": 3.0,
                     "trend_pct": 0.7, "trend_start": "10:00", "trend_end": "11:30", "jump_time": "13:00",
                     "jump_pct": -1.1, "seed": 4},
    "multi_stop": {"label": "Multiple stop-outs and re-entries", "rv": 14.0, "trend_pct": 0.8,
                   "trend_start": "10:00", "trend_end": "11:00", "jump_time": "12:30", "jump_pct": -1.2, "seed": 7},
    "premium_gap": {"label": "Premium gaps through stop", "rv": 9.0, "jump_time": "11:00", "jump_pct": 0.8,
                    "opt_gap_time": "11:00", "opt_gap_pct": 15.0, "seed": 2},
    "illiquid": {"label": "Low liquidity, wide bid/ask", "rv": 10.0, "spread_pct": 4.0, "missing_prob": 0.08,
                 "seed": 2},
}


def mulberry32(seed: int):
    a = seed & 0xFFFFFFFF

    def rnd() -> float:
        nonlocal a
        a = (a + 0x6D2B79F5) & 0xFFFFFFFF
        t = ((a ^ (a >> 15)) * (1 | a)) & 0xFFFFFFFF
        t = ((t + (((t ^ (t >> 7)) * (61 | t)) & 0xFFFFFFFF)) & 0xFFFFFFFF) ^ t
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296

    return rnd


def ncdf(x: float) -> float:
    # Abramowitz & Stegun 7.1.26 (|error| < 1.5e-7); same formula in engine.js
    s = 1 if x >= 0 else -1
    z = abs(x) / math.sqrt(2)
    t = 1 / (1 + 0.3275911 * z)
    y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * math.exp(-z * z)
    return 0.5 * (1 + s * y)


def bs(cp: str, s: float, k: float, t: float, vol: float) -> float:
    if t <= 1e-9 or vol <= 0:
        return max(0.0, s - k) if cp == "CE" else max(0.0, k - s)
    sd = vol * math.sqrt(t)
    d1 = (math.log(s / k) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    if cp == "CE":
        return s * ncdf(d1) - k * ncdf(d2)
    return k * ncdf(-d2) - s * ncdf(-d1)


def _hm(s):
    if s is None:
        return None
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def _r2(x):
    return round(x * 20) / 20 if x is not None else None  # 0.05 tick


def generate(params: dict | None = None, date_str: str = "2099-01-05") -> dict:
    p = {**BASE, **(params or {})}
    rnd = mulberry32(int(p["seed"]))

    def gauss():
        u1 = max(rnd(), 1e-12)
        u2 = rnd()
        return math.sqrt(-2 * math.log(u1)) * math.cos(2 * math.pi * u2)

    n = CLOSE - OPEN
    times = [OPEN + i for i in range(n)]
    dt_sub = 1 / (252 * 375 * SUB)
    t0, t1 = _hm(p["trend_start"]), _hm(p["trend_end"])
    trend_per_min = math.log(1 + p["trend_pct"] / 100) / max(1, t1 - t0)
    t2a, t2b = _hm(p["trend2_start"]), _hm(p["trend2_end"])  # optional second leg, e.g. a reversal
    trend2_per_min = math.log(1 + p["trend2_pct"] / 100) / max(1, t2b - t2a) if t2a is not None else 0.0
    jump_t, shock_t, gap_t = _hm(p["jump_time"]), _hm(p["shock_time"]), _hm(p["opt_gap_time"])
    x = math.log(p["spot"])
    x0 = x
    S = []  # sub-step spot paths per bar
    for t in times:
        if jump_t is not None and t == jump_t:
            x += math.log(1 + p["jump_pct"] / 100)
        rv = p["rv"] / 100 * (p["shock_rv_mult"] if shock_t is not None and t >= shock_t else 1.0)
        path = []
        for _ in range(SUB):
            drift = trend_per_min / SUB if t0 <= t < t1 else 0.0
            if t2a is not None and t2a <= t < t2b:
                drift += trend2_per_min / SUB
            x += drift - p["mean_revert"] * (x - x0) / SUB + rv * math.sqrt(dt_sub) * gauss()
            path.append(math.exp(x))
        S.append(path)
    und = {"o": [], "h": [], "l": [], "c": []}
    prev_c = p["spot"]
    for i, path in enumerate(S):
        o = path[0] if (jump_t is not None and times[i] == jump_t) else prev_c
        seg = [o] + path
        und["o"].append(round(o, 2))
        und["h"].append(round(max(seg), 2))
        und["l"].append(round(min(seg), 2))
        und["c"].append(round(path[-1], 2))
        prev_c = path[-1]

    step = p["strike_step"]
    atm0 = round(p["spot"] / step) * step
    strikes = [atm0 + j * step for j in range(-p["n_strikes"], p["n_strikes"] + 1)]
    day_len = n

    def iv_at(t, s, k):
        frac = (t - OPEN) / day_len
        iv = p["iv"] + p["iv_drift"] * frac
        if shock_t is not None and t >= shock_t:
            iv += p["shock_iv_pts"] * min(1.0, (t - shock_t + 1) / 10)
        iv += p["smile"] * abs(math.log(k / s)) * 100
        return max(1.0, iv) / 100

    def tau(t_min):
        return (p["dte"] + max(0.0, CLOSE - t_min) / 375) / 365

    contracts = {}
    for cp in ("CE", "PE"):
        for k in strikes:
            con = {"o": [], "h": [], "l": [], "c": [], "bid": [], "ask": []}
            prev = None
            gap_mult = 1.0
            for i, t in enumerate(times):
                if gap_t is not None and t == gap_t:
                    gap_mult = 1 + p["opt_gap_pct"] / 100
                elif gap_t is not None and t > gap_t:
                    gap_mult = 1 + (gap_mult - 1) * 0.8  # dislocation fades
                seg_px = []
                for j, s in enumerate(S[i]):
                    tm = t + (j + 1) / SUB
                    seg_px.append(bs(cp, s, k, tau(tm), iv_at(t, s, k)) * gap_mult)
                o = prev if prev is not None and not (jump_t is not None and t == jump_t) else seg_px[0]
                if gap_t is not None and t == gap_t:
                    o = seg_px[0]
                o, h, l, c = o, max([o] + seg_px), min([o] + seg_px), seg_px[-1]
                prev = c
                missing = p["missing_prob"] > 0 and rnd() < p["missing_prob"]
                if missing:
                    for a in con.values():
                        a.append(None)
                    continue
                half = max(0.05, o * p["spread_pct"] / 200)
                con["o"].append(max(0.05, _r2(o)))
                con["h"].append(max(0.05, _r2(h)))
                con["l"].append(max(0.05, _r2(l)))
                con["c"].append(max(0.05, _r2(c)))
                con["bid"].append(max(0.05, _r2(o - half)))
                con["ask"].append(max(con["bid"][-1] + 0.05, _r2(o + half)))
            contracts[f"{cp}:{k}"] = con
    d = date.fromisoformat(date_str)
    expiry = (d + timedelta(days=p["dte"])).isoformat()
    return {"date": date_str, "symbol": p["symbol"], "source": "synthetic", "label": p.get("label", ""),
            "bar_minutes": 1, "times": times, "und": und,
            "expiries": [{"expiry": expiry, "lot_size": p["lot_size"], "contracts": contracts}],
            "params": p}


def synthetic_calendar(n_days: int, base: dict | None = None, seed: int = 1, start: str = "2099-01-05"):
    """A sequence of ILLUSTRATIVE sessions with randomly mixed regimes (weekdays of 2099)."""
    rnd = mulberry32(seed)
    d = date.fromisoformat(start)
    out = []
    while len(out) < n_days:
        if d.weekday() < 5:
            u = rnd()
            regime = {}
            if u < 0.45:
                regime = {"mean_revert": 0.01 + 0.02 * rnd()}
            elif u < 0.75:
                regime = {"trend_pct": (rnd() - 0.5) * 2.4, "trend_start": "10:00", "trend_end": "14:00"}
            elif u < 0.9:
                regime = {"shock_time": "11:30", "shock_rv_mult": 2 + 2 * rnd(), "shock_iv_pts": 3 + 5 * rnd()}
            else:
                regime = {"jump_time": "12:00", "jump_pct": (rnd() - 0.5) * 3}
            dte = int(rnd() * 5)  # 0..4 calendar days to a weekly expiry
            p = {**(base or {}), **regime, "dte": dte, "seed": int(rnd() * 2**31),
                 "rv": (base or {}).get("rv", BASE["rv"]) * (0.6 + 0.8 * rnd())}
            out.append(generate(p, d.isoformat()))
        d += timedelta(days=1)
    return out
