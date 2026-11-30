"""Strategy 4: previous-day gainers/losers momentum (rules: docs/MOMENTUM_RULES.md).

Each trading day D:
  1. Universe: the top `universe_n` F&O stocks by turnover on the previous trading day P.
  2. Ranking: each stock's % change on P (close P / close P-1 - 1). Stocks whose move was at their
     circuit band on P are dropped from the ranking (flagged, not estimated).
  3. Legs: the top `k` gainers and bottom `k` losers.
  4. Mode of D's weekday: momentum (gainers bullish, losers bearish), reversal (the opposite) or skip.
  5. Bullish = buy the ATM call (or buy the stock). Bearish = buy the ATM put (or short the stock).
     In stock mode every leg is the stock itself.
  6. Entry at the open of the entry-time bar, exit at the open of the exit-time bar. Nothing is filled
     from an estimate: a missing bar either stops the leg from opening (no trade that day) or, at exit,
     excludes the session and says why.

Shares the fill rounding (costs.round_up / round_down), the fill-cost schedule (costs.fill_cost) and the
session metrics (metrics.daily_core) with the other modules. Equity has its own rate keys (eq_*) so the
option schedule is never changed by it. Parameters are separate (MOM_DEFAULTS): nothing here touches
the straddle, ORB or four-leg modules.
"""
from __future__ import annotations

import copy
import math
from collections import Counter
from datetime import date as _date

from .costs import fill_cost, round_down, round_up
from .metrics import daily_core

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]

MOM_DEFAULTS = {
    # universe and ranking
    "universe_n": 50,                      # top N F&O stocks by previous-day turnover
    "k": 5,                                # top K gainers and bottom K losers
    "exclude_circuit": True,               # drop stocks at their circuit band on the ranking day
    "circuit_tol_pct": 0.25,               # "at band" = move within this many points of the band
    # direction by weekday of the trading day (entry day)
    "weekday_modes": {"Mon": "momentum", "Tue": "reversal", "Wed": "momentum",
                      "Thu": "reversal", "Fri": "momentum"},
    # instruments
    "instrument": "options",               # options | stock
    "bullish_instrument": "call",          # options mode: call | long_stock
    "bearish_instrument": "put",           # options mode: put | short_stock
    # timing
    "entry_time": "09:30",
    "exit_time": "14:30",
    # option expiry and size
    "expiry_choice": "nearest",            # nearest | next
    "skip_expiry_day": True,               # on expiry day itself, use the following expiry
    "lots_per_leg": 1,                     # options legs, and stock legs in options mode
    "capital_per_leg": 200000.0,           # stock mode: notional = capital x leverage
    "leverage": 1.0,                       # 1 = fully funded; >1 borrows the rest
    "margin_interest_pct_pa": 15.0,        # annual rate on borrowed money (assumption; edit)
    "interest_days": 1,                    # days charged for an intraday position
    "short_borrow_pct_pa": 0.0,            # annual stock-borrow fee on short notional (assumption)
    # prices and execution
    "tick": 0.05,
    "opt_slip_pct": 0.5, "opt_slip_ticks": 1,
    "eq_slip_pct": 0.05, "eq_slip_ticks": 0,
    # option costs (same keys and meaning as the other modules)
    "brokerage_per_order": 20.0, "stt_sell_pct": 0.1, "exch_pct": 0.03503, "sebi_pct": 0.0001,
    "stamp_buy_pct": 0.003, "gst_pct": 18.0,
    # equity intraday costs (rates from the NSE/Zerodha-style intraday schedule; check before use)
    "eq_stt_sell_pct": 0.025, "eq_exch_pct": 0.00297, "eq_stamp_buy_pct": 0.003,
}

MOM_ENUMS = {
    "instrument": {"options", "stock"},
    "bullish_instrument": {"call", "long_stock"},
    "bearish_instrument": {"put", "short_stock"},
    "expiry_choice": {"nearest", "next"},
}
MODES = {"momentum", "reversal", "skip"}
SESSION_MIN, SESSION_MAX = 9 * 60 + 15, 15 * 60 + 30


def _hm(s: str) -> int:
    h, m = str(s).split(":")
    return int(h) * 60 + int(m)


def make_mom_config(overrides: dict | None = None) -> dict:
    cfg = copy.deepcopy(MOM_DEFAULTS)
    for k, v in (overrides or {}).items():
        if k not in MOM_DEFAULTS:
            raise KeyError(f"unknown momentum parameter: {k}")
        if k == "weekday_modes":
            v = {**MOM_DEFAULTS["weekday_modes"], **dict(v)}
        cfg[k] = v
    validate_mom_config(cfg)
    return cfg


def validate_mom_config(cfg: dict) -> None:
    for k, allowed in MOM_ENUMS.items():
        if cfg[k] not in allowed:
            raise ValueError(f"{k}={cfg[k]!r} not in {sorted(allowed)}")
    modes = cfg["weekday_modes"]
    if set(modes) != set(WEEKDAYS):
        raise ValueError(f"weekday_modes must have exactly the keys {WEEKDAYS}")
    bad = {d: m for d, m in modes.items() if m not in MODES}
    if bad:
        raise ValueError(f"weekday_modes values must be one of {sorted(MODES)}: {bad}")
    if int(cfg["k"]) != cfg["k"] or cfg["k"] < 1:
        raise ValueError("k must be a whole number >= 1")
    if int(cfg["universe_n"]) != cfg["universe_n"] or cfg["universe_n"] < 2 * cfg["k"]:
        raise ValueError("universe_n must be a whole number of at least 2k")
    if int(cfg["lots_per_leg"]) != cfg["lots_per_leg"] or cfg["lots_per_leg"] < 1:
        raise ValueError("lots_per_leg must be a whole number >= 1")
    if cfg["capital_per_leg"] <= 0:
        raise ValueError("capital_per_leg must be positive")
    if cfg["leverage"] < 1:
        raise ValueError("leverage must be >= 1 (1 = no borrowing)")
    for k in ("margin_interest_pct_pa", "short_borrow_pct_pa", "circuit_tol_pct", "opt_slip_pct", "eq_slip_pct"):
        if cfg[k] < 0:
            raise ValueError(f"{k} must not be negative")
    if cfg["tick"] <= 0:
        raise ValueError("tick must be positive")
    if int(cfg["interest_days"]) != cfg["interest_days"] or cfg["interest_days"] < 0:
        raise ValueError("interest_days must be a whole number >= 0")
    en, ex = _hm(cfg["entry_time"]), _hm(cfg["exit_time"])
    if not (SESSION_MIN <= en < ex <= SESSION_MAX):
        raise ValueError("entry_time and exit_time must be inside 09:15-15:30 with entry before exit")


def mom_config_hash(cfg: dict) -> str:
    import hashlib
    import json
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:12]


# ------------------------------------------------------------------ dataset helpers
# Dataset (built by momentum_data.py, plain Python containers so it is easy to serialise):
#   ds["calendar"]            sorted trading dates (ISO strings) from the daily file
#   ds["bar_minutes"]         bar interval of the intraday files
#   ds["daily"][sym][date]    {"close", "turnover", "band_pct" (None if unknown), "in_fo" (bool)}
#   ds["bars"][sym][date][m]  [open, high, low, close, volume] for minute-of-day m (bar start)
#   ds["opts"][sym][date][expiry] {"lot": int, "strikes": {strike: {"CE": {m: bar}, "PE": {m: bar}}}}


def pick_expiry(ds: dict, sym: str, d: str, cfg: dict):
    """Returns (expiry, None) or (None, reason)."""
    listed = sorted(e for e in ds["opts"].get(sym, {}).get(d, {}) if e >= d)
    if not listed:
        return None, "no_options_listed"
    idx = 1 if cfg["expiry_choice"] == "next" else 0
    if idx == 0 and cfg["skip_expiry_day"] and listed[0] == d:
        idx = 1
    if idx >= len(listed):
        return None, "no_expiry_listed"
    return listed[idx], None


def atm_strike(strikes: dict, spot: float, cp: str, em: int):
    """Nearest listed strike to spot that has a bar for cp at minute em; ties go to the lower strike.
    Returns (strike, None) or (None, reason). Strikes with no bar are NOT skipped: a missing ATM bar stops the
    leg rather than moving to another strike."""
    listed = sorted(strikes)
    if not listed:
        return None, "no_strikes_listed"
    k = min(listed, key=lambda x: (abs(x - spot), x))
    if strikes[k][cp].get(em) is None:
        return None, "no_atm_bar_at_entry"
    return k, None


# ------------------------------------------------------------------ fills and costs
def _slip(kind: str, cfg: dict):
    return (cfg["opt_slip_pct"], cfg["opt_slip_ticks"]) if kind == "opt" else (cfg["eq_slip_pct"], cfg["eq_slip_ticks"])


def fill_px(open_px: float, action: str, kind: str, cfg: dict) -> float:
    """Market fill at the bar open, moved against us by the slippage, rounded to the tick."""
    pct, ticks = _slip(kind, cfg)
    t = cfg["tick"]
    if action == "BUY":
        return round_up(open_px * (1 + pct / 100) + ticks * t, t)
    return max(t, round_down(open_px * (1 - pct / 100) - ticks * t, t))


def charges(action: str, px: float, qty: int, kind: str, cfg: dict) -> float:
    if kind == "opt":
        c = cfg
    else:
        c = {**cfg, "stt_sell_pct": cfg["eq_stt_sell_pct"], "exch_pct": cfg["eq_exch_pct"],
             "stamp_buy_pct": cfg["eq_stamp_buy_pct"]}
    return fill_cost(action, px, qty, c)["total"]


# ------------------------------------------------------------------ ranking
def rank_universe(ds: dict, prev: str, prev2: str, cfg: dict):
    """Returns (ranked, circuit_excluded, universe_size). ranked is sorted by % change, largest first."""
    rows = []
    for sym, days in ds["daily"].items():
        p1, p0 = days.get(prev), days.get(prev2)
        if p1 is None or p0 is None or not p1.get("in_fo", True):
            continue
        rows.append((sym, p1.get("turnover") or 0.0, p1, p0))
    rows.sort(key=lambda r: (-r[1], r[0]))
    top = rows[: cfg["universe_n"]]
    ranked, circuit = [], []
    for sym, turnover, p1, p0 in top:
        pct = 100 * (p1["close"] / p0["close"] - 1)
        band = p1.get("band_pct")
        if cfg["exclude_circuit"] and band is not None and abs(pct) >= band - cfg["circuit_tol_pct"]:
            circuit.append(sym)
            continue
        ranked.append({"symbol": sym, "pct": pct, "turnover": turnover, "band_pct": band})
    ranked.sort(key=lambda r: (-r["pct"], r["symbol"]))
    return ranked, circuit, len(top)


def _leg_plan(ranked: list, mode: str, k: int):
    gainers, losers = ranked[:k], ranked[-k:]
    bias_g = 1 if mode == "momentum" else -1
    plan = [(r, "gainer", bias_g) for r in gainers]
    plan += [(r, "loser", -bias_g) for r in losers]
    return plan, gainers, losers


def _instrument(bias: int, cfg: dict) -> str:
    if cfg["instrument"] == "stock":
        return "long_stock" if bias > 0 else "short_stock"
    return cfg["bullish_instrument"] if bias > 0 else cfg["bearish_instrument"]


def _open_leg(ds: dict, d: str, r: dict, side: str, bias: int, cfg: dict, em: int):
    """Returns (leg, None) or (None, reason). Nothing is opened unless every price it needs exists."""
    sym = r["symbol"]
    sbar = ds["bars"].get(sym, {}).get(d, {}).get(em)
    if sbar is None:
        return None, "no_stock_bar_at_entry"
    instr = _instrument(bias, cfg)
    # Position side follows the instrument, not the view: a bought call or put is LONG the option either way;
    # only the stock legs can be short.
    direction = -1 if instr == "short_stock" else 1
    buy = direction > 0
    # Options are needed for an option leg, and for a stock leg in options mode (it is lot-sized, so it
    # needs the lot size listed with the expiry). Stock mode never looks at options.
    expiry, ex = None, None
    if instr in ("call", "put") or cfg["instrument"] == "options":
        expiry, why = pick_expiry(ds, sym, d, cfg)
        if expiry is None:
            return None, why
        ex = ds["opts"][sym][d][expiry]
    strike = cp = None
    if instr in ("call", "put"):
        cp = "CE" if instr == "call" else "PE"
        strike, why = atm_strike(ex["strikes"], sbar[0], cp, em)
        if strike is None:
            return None, why
        bar = ex["strikes"][strike][cp][em]
        path = ex["strikes"][strike][cp]
        kind, lot = "opt", ex["lot"]
        qty = cfg["lots_per_leg"] * lot
        px = fill_px(bar[0], "BUY" if buy else "SELL", kind, cfg)
    else:
        kind = "eq"
        path = ds["bars"][sym][d]
        px = fill_px(sbar[0], "BUY" if buy else "SELL", kind, cfg)
        if cfg["instrument"] == "stock":
            lot = None
            qty = math.floor(cfg["capital_per_leg"] * cfg["leverage"] / px)
        else:
            lot = ex["lot"]
            qty = cfg["lots_per_leg"] * lot
        if qty < 1:
            return None, "unaffordable"
        expiry = expiry if cfg["instrument"] == "options" else None
    leg = {"symbol": sym, "side": side, "bias": "bullish" if bias > 0 else "bearish",
           "instrument": instr, "direction": direction, "kind": kind, "expiry": expiry,
           "strike": strike, "cp": cp, "lot": lot, "qty": qty, "pct": r["pct"],
           "entry_m": em, "entry_px": px, "path": path}
    return leg, None


def _close_leg(leg: dict, xm: int, cfg: dict):
    bar = leg["path"].get(xm)
    if bar is None:
        return None
    action = "SELL" if leg["direction"] > 0 else "BUY"
    px = fill_px(bar[0], action, leg["kind"], cfg)
    entry_action = "BUY" if leg["direction"] > 0 else "SELL"
    qty = leg["qty"]
    c_in = charges(entry_action, leg["entry_px"], qty, leg["kind"], cfg)
    c_out = charges(action, px, qty, leg["kind"], cfg)
    gross = (px - leg["entry_px"]) * qty * leg["direction"]
    fin = 0.0
    if leg["kind"] == "eq":
        notional = qty * leg["entry_px"]
        days = cfg["interest_days"]
        borrowed = notional * (1 - 1 / cfg["leverage"])
        fin += borrowed * cfg["margin_interest_pct_pa"] / 100 * days / 365
        if leg["direction"] < 0:
            fin += notional * cfg["short_borrow_pct_pa"] / 100 * days / 365
    costs = c_in + c_out + fin
    # path extremes over the hold (gross, per leg, bars from entry to exit inclusive)
    ms = [m for m in leg["path"] if leg["entry_m"] <= m <= xm]
    highs = [leg["path"][m][1] for m in ms]
    lows = [leg["path"][m][2] for m in ms]
    e, s = leg["entry_px"], leg["direction"]
    best = (max(highs) - e if s > 0 else e - min(lows)) * qty
    worst = (min(lows) - e if s > 0 else e - max(highs)) * qty
    step = cfg["bar_minutes"] if "bar_minutes" in cfg else 5
    expected = len(range(leg["entry_m"], xm + 1, step))
    missing = expected - len(ms)
    return {"exit_px": px, "exit_m": xm, "gross": gross, "costs": costs, "financing": fin,
            "net": gross - costs, "mae": min(0.0, worst), "mfe": max(0.0, best),
            "hold_bars_missing": max(0, missing)}


def _strip(leg: dict) -> dict:
    return {k: v for k, v in leg.items() if k != "path"}


def _excluded(d: str, mode, reason: str, **extra) -> dict:
    return {"date": d, "mode": mode, "status": "excluded", "reason": reason, "flags": [], **extra}


def run_session(ds: dict, i: int, cfg: dict) -> dict:
    cal = ds["calendar"]
    d = cal[i]
    wd = _date.fromisoformat(d).weekday()
    if wd > 4:
        return _excluded(d, None, "weekend")
    mode = cfg["weekday_modes"][WEEKDAYS[wd]]
    if mode == "skip":
        return _excluded(d, mode, "weekday_skip")
    if i < 2:
        return _excluded(d, mode, "insufficient_history")
    prev, prev2 = cal[i - 1], cal[i - 2]
    ranked, circuit, n_top = rank_universe(ds, prev, prev2, cfg)
    k = cfg["k"]
    if len(ranked) < 2 * k:
        return _excluded(d, mode, "universe_too_small", ranked=len(ranked), circuit_excluded=circuit)
    plan, gainers, losers = _leg_plan(ranked, mode, k)
    em, xm = _hm(cfg["entry_time"]), _hm(cfg["exit_time"])
    base = {"date": d, "mode": mode, "ranked": len(ranked), "circuit_excluded": circuit,
            "gainers": [(r["symbol"], round(r["pct"], 3)) for r in gainers],
            "losers": [(r["symbol"], round(r["pct"], 3)) for r in losers]}

    legs, why = [], []
    for r, side, bias in plan:
        leg, reason = _open_leg(ds, d, r, side, bias, cfg, em)
        if leg is None:
            why.append(f"{r['symbol']}:{reason}")
        else:
            legs.append(leg)
    if why:
        return {**base, "status": "no_entry", "reason": why[0].split(":", 1)[1], "detail": why, "flags": []}

    closes = [_close_leg(leg, xm, cfg) for leg in legs]
    if any(c is None for c in closes):
        missing = [leg["symbol"] for leg, c in zip(legs, closes) if c is None]
        return {**base, "status": "excluded", "reason": "missing_exit_bar", "detail": missing, "flags": []}

    out_legs, flags = [], []
    for leg, c in zip(legs, closes):
        rec = _strip(leg)
        rec.update({k_: v for k_, v in c.items()})
        rec["entry_t"] = _fmt_m(leg["entry_m"])
        rec["exit_t"] = _fmt_m(xm)
        out_legs.append(rec)
        if c["hold_bars_missing"]:
            flags.append("hold_bars_missing")
    gross = sum(c["gross"] for c in closes)
    costs = sum(c["costs"] for c in closes)
    net = sum(c["net"] for c in closes)
    mae = sum(c["mae"] for c in closes)
    mfe = sum(c["mfe"] for c in closes)
    return {**base, "status": "traded", "reason": "", "legs": out_legs, "gross": gross, "costs": costs,
            "net": net, "mae": mae, "mfe": mfe, "flags": sorted(set(flags)), "exit_reason": "scheduled"}


def _fmt_m(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def run_momentum(ds: dict, cfg: dict) -> dict:
    cfg = {**cfg, "bar_minutes": ds.get("bar_minutes", 5)}
    results = [run_session(ds, i, cfg) for i in range(len(ds["calendar"]))]
    return {"results": results, "metrics": mom_metrics(results, cfg), "config": cfg}


def mom_metrics(results: list, cfg: dict) -> dict:
    m = daily_core(results, lots=cfg["lots_per_leg"])
    traded = [r for r in results if r["status"] == "traded"]
    if not traded:
        return m
    legs = [lg for r in traded for lg in r["legs"]]
    m["legs_traded"] = len(legs)
    m["avg_legs_per_day"] = len(legs) / len(traded)
    m["net_by_mode"] = {mode: sum(r["net"] for r in traded if r["mode"] == mode) for mode in ("momentum", "reversal")}
    m["days_by_mode"] = dict(Counter(r["mode"] for r in traded))
    m["net_by_side"] = {side: sum(lg["net"] for lg in legs if lg["side"] == side) for side in ("gainer", "loser")}
    m["net_by_instrument"] = {ins: sum(lg["net"] for lg in legs if lg["instrument"] == ins)
                              for ins in sorted({lg["instrument"] for lg in legs})}
    m["costs_by_kind"] = {kind: sum(lg["costs"] for lg in legs if lg["kind"] == kind) for kind in ("opt", "eq")}
    m["leg_win_rate"] = 100 * sum(1 for lg in legs if lg["net"] > 0) / len(legs)
    return m
