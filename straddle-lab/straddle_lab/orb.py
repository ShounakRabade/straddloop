"""Strategy 2: 30-minute opening range breakout with long calls / puts (rules: docs/ORB_RULES.md).

Shares the session format, resampler, cost model, fill rounding, synthetic generator and the
daily metrics core with the straddle module. Its parameters are separate (ORB_DEFAULTS), so
nothing here can change the straddle's rules. Mirrored line-for-line in web/engine.js (ORB).
"""
from __future__ import annotations

import copy
import math
from collections import Counter
from datetime import date as _date

from .config import hm
from .costs import fill_cost, round_down, round_up
from .metrics import daily_core
from .simulator import resample
from .synthetic import bs, ncdf

ORB_DEFAULTS = {
    "symbol": "NIFTY", "session_open": "09:15", "exit_time": "15:15", "lots": 1, "tick": 0.05,
    "expiry_choice": "nearest",
    "or_minutes": 30, "candle_minutes": 5,
    # breakout
    "breakout_def": "wick", "breakout_buffer": 5.0, "min_body_ratio": 0.5, "both_sides_rule": "ignore_candle",
    # confirmation
    "confirm_window": 1, "confirm_buffer": 0.0, "setup_refresh": "rolling", "cancel_inside_range": False,
    "cancel_on_opposite": False, "min_break_dist": 0.0, "max_chase": 0.0, "latest_entry": "14:30",
    "entry_exec": "candle_close",
    # option selection
    "strike_mode": "offset", "strike_offset": 0, "target_delta": 0.5,
    # target
    "target_basis": "premium", "target_points": 30.0, "target_exec": "limit",
    # structural exit
    "reversal_def": "opposite_color", "rev_min_body_ratio": 0.5, "stop_buffer": 0.0, "rev_update": "latest",
    "stop_trigger": "wick", "emergency_stop_pct": 0.0, "max_hold_minutes": 0, "same_bar_rule": "stop_first",
    # session
    "max_trades": 1, "allow_same_dir": False, "allow_opposite_dir": False, "max_consecutive_losses": 0,
    "max_loss_per_lot": 0.0,
    # execution + costs (same keys and meaning as the straddle module)
    "use_quotes": True, "slip_pct": 0.5, "slip_ticks": 1, "stop_slip_mult": 2.0,
    "brokerage_per_order": 20.0, "stt_sell_pct": 0.1, "exch_pct": 0.03503, "sebi_pct": 0.0001,
    "stamp_buy_pct": 0.003, "gst_pct": 18.0,
    # ex-ante filters
    "skip_expiry_day": False, "min_or_width_pct": 0.0, "max_or_width_pct": 100.0,
    "min_gap_pct": -100.0, "max_gap_pct": 100.0, "max_or_width_rel": 0.0, "or_avg_lookback": 10,
    "weekdays": [0, 1, 2, 3, 4],
}

ORB_ENUMS = {
    "expiry_choice": {"nearest", "next"},
    "breakout_def": {"wick", "close", "close_buffer", "body_strength"},
    "both_sides_rule": {"ignore_candle", "skip_day", "close_direction"},
    "setup_refresh": {"rolling", "first_only"},
    "entry_exec": {"candle_close", "fine_break"},
    "strike_mode": {"offset", "delta"},
    "target_basis": {"premium", "index", "none"},
    "target_exec": {"limit", "trigger_next_open", "close_next_open"},
    "reversal_def": {"opposite_color", "close_below_prev", "close_inside_range", "body_threshold"},
    "rev_update": {"latest", "first"},
    "stop_trigger": {"wick", "close"},
    "same_bar_rule": {"stop_first", "target_first"},
}


def make_orb_config(overrides: dict | None = None) -> dict:
    cfg = copy.deepcopy(ORB_DEFAULTS)
    for k, v in (overrides or {}).items():
        if k not in ORB_DEFAULTS:
            raise KeyError(f"unknown ORB parameter: {k}")
        cfg[k] = v
    for k, allowed in ORB_ENUMS.items():
        if cfg[k] not in allowed:
            raise ValueError(f"{k}={cfg[k]!r} not in {sorted(allowed)}")
    if cfg["or_minutes"] % cfg["candle_minutes"]:
        raise ValueError("or_minutes must be a multiple of candle_minutes")
    if cfg["confirm_window"] < 1 or cfg["max_trades"] < 1 or cfg["lots"] < 1:
        raise ValueError("confirm_window, max_trades and lots must be >= 1")
    return cfg


# ---------------------------------------------------------------- helpers
def implied_vol(cp, price, s, k, t):
    intrinsic = max(0.0, s - k) if cp == "CE" else max(0.0, k - s)
    if t <= 0 or price <= intrinsic + 1e-9:
        return float("nan")
    lo, hi = 0.005, 3.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if bs(cp, s, k, t, mid) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def bs_delta(cp, s, k, t, vol):
    if not (vol > 0) or t <= 0:
        return float("nan")
    sd = vol * math.sqrt(t)
    d1 = (math.log(s / k) + 0.5 * sd * sd) / sd
    return ncdf(d1) if cp == "CE" else ncdf(d1) - 1


def breakout_dir(c, orh, orl, cfg):
    """+1 bullish, -1 bearish, 0 none, 2 = both sides breached by wick (outside candle)."""
    if c["h"] > orh and c["l"] < orl:
        rule = cfg["both_sides_rule"]
        if rule == "close_direction":
            return 1 if c["c"] > c["o"] else -1 if c["c"] < c["o"] else 0
        return 2
    d = cfg["breakout_def"]
    rng = c["h"] - c["l"]
    body = abs(c["c"] - c["o"])
    if d == "wick":
        return 1 if c["h"] > orh else -1 if c["l"] < orl else 0
    if d == "close":
        return 1 if c["c"] > orh else -1 if c["c"] < orl else 0
    if d == "close_buffer":
        b = cfg["breakout_buffer"]
        return 1 if c["c"] > orh + b else -1 if c["c"] < orl - b else 0
    strong = rng > 0 and body / rng >= cfg["min_body_ratio"]
    if strong and c["c"] > orh and c["c"] > c["o"]:
        return 1
    if strong and c["c"] < orl and c["c"] < c["o"]:
        return -1
    return 0


def is_reversal(c, prev, d, orh, orl, cfg):
    rd = cfg["reversal_def"]
    if rd == "opposite_color":
        return c["c"] < c["o"] if d == 1 else c["c"] > c["o"]
    if rd == "close_below_prev":
        if prev is None:
            return False
        return c["c"] < prev["l"] if d == 1 else c["c"] > prev["h"]
    if rd == "close_inside_range":
        return c["c"] < orh if d == 1 else c["c"] > orl
    rng = c["h"] - c["l"]
    strong = rng > 0 and abs(c["c"] - c["o"]) / rng >= cfg["rev_min_body_ratio"]
    return strong and (c["c"] < c["o"] if d == 1 else c["c"] > c["o"])


def _sell_px(con, i, cfg, mult=1.0):
    o = con["o"][i]
    if o is None:
        return None
    bid = con["bid"][i] if con.get("bid") else None
    ask = con["ask"][i] if con.get("ask") else None
    if cfg["use_quotes"] and bid is not None and ask is not None:
        px = o - (ask - bid) / 2 * mult if mult != 1.0 else bid
    else:
        px = o * (1 - cfg["slip_pct"] / 100 * mult) - cfg["slip_ticks"] * cfg["tick"] * mult
    return max(cfg["tick"], round_down(px, cfg["tick"]))


def _buy_px(con, i, cfg):
    o = con["o"][i]
    if o is None:
        return None
    ask = con["ask"][i] if con.get("ask") else None
    if cfg["use_quotes"] and ask is not None and con.get("bid") and con["bid"][i] is not None:
        px = ask
    else:
        px = o * (1 + cfg["slip_pct"] / 100) + cfg["slip_ticks"] * cfg["tick"]
    return round_up(px, cfg["tick"])


# ---------------------------------------------------------------- simulator
def simulate_orb(s: dict, cfg: dict, ctx: dict | None = None) -> dict:
    ctx = ctx or {}
    bm, cm, orm = s["bar_minutes"], cfg["candle_minutes"], cfg["or_minutes"]
    open_m, exit_m, last_entry = hm(cfg["session_open"]), hm(cfg["exit_time"]), hm(cfg["latest_entry"])
    tick = cfg["tick"]
    res = {"date": s["date"], "symbol": s["symbol"], "source": s.get("source", "?"), "strategy": "orb",
           "status": "excluded", "reason": None, "flags": [], "events": [], "fills": [], "trades": [],
           "mtm": [], "setups": [], "reversals": [], "or_high": None, "or_low": None}
    if cm % bm:
        res["reason"] = f"candle_minutes {cm} not a multiple of data interval {bm}"
        return res
    if _date.fromisoformat(s["date"]).weekday() not in cfg["weekdays"]:
        res.update(status="filtered", reason="weekday filter")
        return res
    candles = resample(s, cm, open_m)
    cmap = {c["t"]: c for c in candles}
    or_c = [cmap.get(open_m + k * cm) for k in range(orm // cm)]
    if any(c is None or not c["complete"] for c in or_c):
        res["reason"] = "incomplete opening range"
        return res
    orh, orl = max(c["h"] for c in or_c), min(c["l"] for c in or_c)
    or_end = open_m + orm
    first_open = next((x for x in s["und"]["o"] if x is not None), None)
    res.update(or_high=orh, or_low=orl, or_mid=(orh + orl) / 2, or_width=orh - orl, or_end=or_end)
    spot0 = or_c[-1]["c"]
    or_width_pct = 100 * (orh - orl) / spot0
    gap_pct = 100 * (first_open / ctx["prev_close"] - 1) if ctx.get("prev_close") and first_open else None
    exps = sorted(e["expiry"] for e in s["expiries"] if e["expiry"] >= s["date"])
    is_expiry_day = bool(exps) and exps[0] == s["date"]
    res.update(or_width_pct=or_width_pct, gap_pct=gap_pct, is_expiry_day=is_expiry_day)
    why = None
    if cfg["skip_expiry_day"] and is_expiry_day:
        why = "expiry-day filter"
    elif not (cfg["min_or_width_pct"] <= or_width_pct <= cfg["max_or_width_pct"]):
        why = "opening-range width filter"
    elif gap_pct is not None and not (cfg["min_gap_pct"] <= gap_pct <= cfg["max_gap_pct"]):
        why = "gap filter"
    elif cfg["max_or_width_rel"] > 0 and ctx.get("avg_or_width"):
        if (orh - orl) / ctx["avg_or_width"] > cfg["max_or_width_rel"]:
            why = "opening-range width vs recent sessions filter"
    if why:
        res.update(status="filtered", reason=why)
        return res

    times, und = s["times"], s["und"]
    n = len(times)
    flags: set = set()
    events, fills, trades = [], [], []
    setups = []          # every breakout candle and its fate (for charts and the timeline)
    reversals = []
    st = {"setup": None, "pos": None, "pending": None, "done": False, "done_reason": None,
          "dirs_done": set(), "last_exit_t": -1, "consec_losses": 0, "last_dir": None}
    mtm = []
    realized_net = 0.0

    def ev(t, kind, text, **kw):
        events.append({"t": t, "kind": kind, "text": text, **kw})

    def choose_contract(i, d):
        spot = und["c"][i - 1]
        cp = "CE" if d == 1 else "PE"
        choices = []
        for ex in sorted(s["expiries"], key=lambda e: e["expiry"]):
            if ex["expiry"] < s["date"]:
                continue
            ks = sorted({float(k.split(":")[1]) for k in ex["contracts"] if k.startswith(cp)
                         and ex["contracts"][k]["o"][i] is not None})
            if ks:
                choices.append((ex, ks))
        pick = 0 if cfg["expiry_choice"] == "nearest" else 1
        if len(choices) <= pick:
            return None
        ex, ks = choices[pick]
        if cfg["strike_mode"] == "offset":
            ai = min(range(len(ks)), key=lambda j: (abs(ks[j] - spot), ks[j]))
            j = ai - cfg["strike_offset"] if cp == "CE" else ai + cfg["strike_offset"]
            if j < 0 or j >= len(ks):
                return None
            k = ks[j]
        else:
            dte = (_date.fromisoformat(ex["expiry"]) - _date.fromisoformat(s["date"])).days
            tau = (dte + max(0, 930 - times[i]) / 375) / 365
            best, bd = None, None
            for k in ks:
                px = ex["contracts"][_key(cp, k)]["o"][i]
                dl = abs(bs_delta(cp, spot, k, tau, implied_vol(cp, px, spot, k, tau)))
                if dl == dl and (bd is None or abs(dl - cfg["target_delta"]) < bd - 1e-12):
                    best, bd = k, abs(dl - cfg["target_delta"])
            if best is None:
                return None
            k = best
        return ex, cp, k, spot

    def close_pos(i_bar, t, px, reason, intrabar=False):
        nonlocal realized_net
        p = st["pos"]
        c = fill_cost("SELL", px, p["qty"], cfg)
        fills.append({"t": t, "trade": p["id"], "side": p["cp"], "strike": p["strike"], "expiry": p["expiry"],
                      "action": "SELL", "px": px, "qty": p["qty"], "reason": reason, "intrabar": intrabar,
                      "cost": c["total"], "costs": c})
        p.update(exit_t=t, exit_px=px, exit_reason=reason, cost=p["cost"] + c["total"])
        p["gross"] = (px - p["entry_px"]) * p["qty"]
        p["net"] = p["gross"] - p["cost"]
        p["hold_min"] = t - p["entry_t"]
        trades.append(p)
        realized_net += p["net"]
        ev(t, "exit", f"SELL {p['cp']} {_fmtk(p['strike'])} @ {px:.2f} ({reason}); trade net ₹{p['net']:,.0f}", trade=p["id"])
        st["pos"] = None
        st["last_exit_t"] = t
        st["last_dir"] = p["dir"]
        st["consec_losses"] = st["consec_losses"] + 1 if p["net"] <= 0 else 0
        if len(trades) >= cfg["max_trades"]:
            st["done"], st["done_reason"] = True, st["done_reason"] or "max trades reached"
        if cfg["max_consecutive_losses"] and st["consec_losses"] >= cfg["max_consecutive_losses"]:
            st["done"], st["done_reason"] = True, "max consecutive losses"

    def dir_allowed(d):
        if d in st["dirs_done"]:
            return False
        if trades:
            if d == st["last_dir"] and not cfg["allow_same_dir"]:
                return False
            if d != st["last_dir"] and not cfg["allow_opposite_dir"]:
                return False
        return True

    def new_setup(c, d, t_end):
        kind = "closed outside" if (d == 1 and c["c"] > orh) or (d == -1 and c["c"] < orl) else "wick only"
        su = {"t": c["t"], "dir": d, "h": c["h"], "l": c["l"], "age": 0, "kind": kind, "status": "pending"}
        setups.append(su)
        st["setup"] = su
        ev(t_end, "breakout", f"{'Bullish' if d == 1 else 'Bearish'} breakout candle {_t(c['t'])} ({kind}): "
           f"H {c['h']:.2f} L {c['l']:.2f} vs OR {orl:.2f}–{orh:.2f}")

    def end_setup(status, t_end, text):
        su = st["setup"]
        su["status"] = status
        if status == "failed" and cfg["setup_refresh"] == "first_only":
            st["dirs_done"].add(su["dir"])
        ev(t_end, "setup_" + status, text)
        st["setup"] = None

    def try_confirm(level_h, level_l, close_px, t_sig, src):
        """Confirmation crossed; apply distance filters and queue the entry. Returns True if queued."""
        su = st["setup"]
        d = su["dir"]
        dist = (close_px - orh) if d == 1 else (orl - close_px)
        chase = (close_px - su["h"]) if d == 1 else (su["l"] - close_px)
        if cfg["min_break_dist"] > 0 and dist < cfg["min_break_dist"]:
            end_setup("rejected", t_sig, f"confirmation {src} but close is only {dist:.2f} pts beyond the range (< {cfg['min_break_dist']})")
            return False
        if cfg["max_chase"] > 0 and chase > cfg["max_chase"]:
            end_setup("rejected", t_sig, f"confirmation {src} but close is {chase:.2f} pts past the breakout extreme (> {cfg['max_chase']})")
            return False
        su["status"] = "confirmed"
        su["confirm_t"] = t_sig
        ev(t_sig, "confirm", f"Confirmed {src}: {'high' if d == 1 else 'low'} beyond breakout {'high' if d == 1 else 'low'} "
           f"{(su['h'] if d == 1 else su['l']):.2f}; buy {'call' if d == 1 else 'put'} at next open")
        st["pending"] = {"type": "buy", "dir": d, "setup": su}
        st["setup"] = None
        return True

    start_i = next((i for i, t in enumerate(times) if t >= or_end), n)
    last_i = start_i
    cand_idx = {c["t"]: j for j, c in enumerate(candles)}
    for i in range(start_i, n):
        t = times[i]
        last_i = i
        if t >= exit_m:
            if st["pos"]:
                _exit_market(st, s, i, cfg, flags, close_pos, "eod")
            st["pending"] = None
            break
        # ---- 1. orders at the open
        pend = st["pending"]
        st["pending"] = None
        if pend and pend["type"] == "buy":
            pick = choose_contract(i, pend["dir"]) if i > 0 and und["c"][i - 1] is not None else None
            if pick is None:
                flags.add("entry_contract_unavailable")
                ev(t, "cancel", "entry cancelled: no option price for the selected strike")
            else:
                ex, cp, k, spot = pick
                con = ex["contracts"][_key(cp, k)]
                px = _buy_px(con, i, cfg)
                qty = cfg["lots"] * ex["lot_size"]
                c = fill_cost("BUY", px, qty, cfg)
                p = {"id": len(trades) + 1, "dir": pend["dir"], "cp": cp, "strike": k, "expiry": ex["expiry"], "con": con,
                     "qty": qty, "lot_size": ex["lot_size"], "entry_t": t, "entry_px": px, "spot_ref": spot, "cost": c["total"],
                     "level": None, "level_from": None, "setup_t": pend["setup"]["t"], "mae": 0.0, "mfe": 0.0,
                     "target": None, "index_target": None, "estop": None, "last_px": px}
                if cfg["target_basis"] == "premium":
                    p["target"] = round_up(px + cfg["target_points"], tick)
                elif cfg["target_basis"] == "index":
                    p["index_target"] = spot + pend["dir"] * cfg["target_points"]
                if cfg["emergency_stop_pct"] > 0:
                    p["estop"] = round_down(px * (1 - cfg["emergency_stop_pct"] / 100), tick)
                st["pos"] = p
                fills.append({"t": t, "trade": p["id"], "side": cp, "strike": k, "expiry": ex["expiry"], "action": "BUY",
                              "px": px, "qty": qty, "reason": "entry", "intrabar": False, "cost": c["total"], "costs": c})
                tgt_txt = (f"target premium {p['target']:.2f} (+{cfg['target_points']} premium pts)" if p["target"] is not None
                           else f"target index {p['index_target']:.2f} ({'+' if pend['dir'] == 1 else '−'}{cfg['target_points']} index pts)"
                           if p["index_target"] is not None else "no target")
                ev(t, "entry", f"BUY {cp} {_fmtk(k)} ({ex['expiry']}) @ {px:.2f}, qty {qty}, spot {spot:.2f}; {tgt_txt}", trade=p["id"])
        elif pend and pend["type"] == "sell" and st["pos"]:
            mult = cfg["stop_slip_mult"] if pend["reason"] in ("structural", "max_loss", "time") else 1.0
            _exit_market(st, s, i, cfg, flags, close_pos, pend["reason"], mult)

        # ---- 2. intrabar: target limit, emergency stop, triggers
        p = st["pos"]
        if p and p["entry_t"] <= t:
            con = p["con"]
            ob = con["o"][i] is not None
            if not ob:
                flags.add("option_bar_missing")
            limit_fill = estop_fill = None
            trig = None
            if ob:
                if p["estop"] is not None and con["l"][i] <= p["estop"]:
                    base = min(p["estop"], con["o"][i])
                    estop_fill = _stop_sell(con, i, cfg, base)
                if p["target"] is not None:
                    if cfg["target_exec"] == "limit" and con["h"][i] >= p["target"] + tick:
                        limit_fill = max(p["target"], con["o"][i])
                    elif cfg["target_exec"] == "trigger_next_open" and con["h"][i] >= p["target"]:
                        trig = "target"
                    elif cfg["target_exec"] == "close_next_open" and con["c"][i] >= p["target"]:
                        trig = "target"
            if p["index_target"] is not None and und["h"][i] is not None:
                lvl = p["index_target"]
                if cfg["target_exec"] == "close_next_open":
                    hit = und["c"][i] >= lvl if p["dir"] == 1 else und["c"][i] <= lvl
                else:
                    hit = und["h"][i] >= lvl if p["dir"] == 1 else und["l"][i] <= lvl
                if hit:
                    trig = "target"
            struct = False
            if p["level"] is not None and t >= p["level_from"] and und["l"][i] is not None:
                if cfg["stop_trigger"] == "wick":
                    struct = und["l"][i] < p["level"] if p["dir"] == 1 else und["h"][i] > p["level"]
                else:
                    struct = und["c"][i] < p["level"] if p["dir"] == 1 else und["c"][i] > p["level"]
            if cfg["max_hold_minutes"] and t + bm - p["entry_t"] >= cfg["max_hold_minutes"] and not trig and not struct:
                trig = "time"
            stop_like = estop_fill is not None or struct
            target_like = limit_fill is not None or trig == "target"
            if stop_like and target_like:
                flags.add("same_bar_target_stop")
            if estop_fill is not None and (limit_fill is None or cfg["same_bar_rule"] == "stop_first"):
                ev(t, "emergency_stop", f"option low {con['l'][i]:.2f} ≤ emergency stop {p['estop']:.2f}")
                close_pos(i, t, estop_fill, "emergency_stop", intrabar=True)
            elif limit_fill is not None and (not struct or cfg["same_bar_rule"] == "target_first"):
                ev(t, "target", f"option high {con['h'][i]:.2f} traded through target {p['target']:.2f}")
                close_pos(i, t, limit_fill, "target", intrabar=True)
            elif struct:
                reason = "target" if (trig == "target" and cfg["same_bar_rule"] == "target_first") else "structural"
                ev(t, "structural" if reason == "structural" else "target",
                   f"index {'low' if p['dir'] == 1 else 'high'} {(und['l'][i] if p['dir'] == 1 else und['h'][i]):.2f} "
                   f"broke structural level {p['level']:.2f}; sell at next open" if reason == "structural"
                   else "target and structural level in the same bar; target_first assumed")
                st["pending"] = {"type": "sell", "reason": reason}
            elif trig:
                ev(t, trig, ("target reached" if trig == "target" else f"max holding {cfg['max_hold_minutes']} min") + "; sell at next open")
                st["pending"] = {"type": "sell", "reason": trig}

        # ---- 3. bar close: mark-to-market, excursions, loss limit
        p = st["pos"]
        unreal = 0.0
        if p:
            con = p["con"]
            if con["c"][i] is not None:
                p["last_px"] = con["c"][i]
                p["mae"] = min(p["mae"], (con["l"][i] - p["entry_px"]) * p["qty"])
                p["mfe"] = max(p["mfe"], (con["h"][i] - p["entry_px"]) * p["qty"])
            unreal = (p["last_px"] - p["entry_px"]) * p["qty"] - p["cost"] - fill_cost("SELL", p["last_px"], p["qty"], cfg)["total"]
        net_now = realized_net + unreal
        mtm.append({"t": t + bm, "net": net_now, "pos": bool(p), "px": p["last_px"] if p else None})
        if p and cfg["max_loss_per_lot"] > 0 and net_now <= -cfg["max_loss_per_lot"] * cfg["lots"] and not st["pending"]:
            st["pending"] = {"type": "sell", "reason": "max_loss"}
            st["done"], st["done_reason"] = True, "daily loss limit"
            ev(t + bm, "max_loss", f"daily loss limit hit (₹{net_now:,.0f}); sell at next open")
        if not p and not st["pending"] and cfg["max_loss_per_lot"] > 0 and realized_net <= -cfg["max_loss_per_lot"] * cfg["lots"]:
            st["done"], st["done_reason"] = True, "daily loss limit"

        # ---- 4. fine-resolution confirmation inside candles
        t_end = t + bm
        su = st["setup"]
        if (cfg["entry_exec"] == "fine_break" and su and not st["pos"] and not st["pending"] and not st["done"]
                and t >= su["t"] + cm and t_end <= last_entry and und["h"][i] is not None):
            cidx = (t - open_m) // cm * cm + open_m
            if (cidx - su["t"]) // cm <= cfg["confirm_window"]:
                hit = (und["h"][i] > su["h"] + cfg["confirm_buffer"]) if su["dir"] == 1 else (und["l"][i] < su["l"] - cfg["confirm_buffer"])
                if hit:
                    try_confirm(su["h"], su["l"], und["c"][i], t_end, f"by {bm}-min bar {_t(t)}")

        # ---- 5. candle close: reversal levels and setups
        if (t_end - open_m) % cm != 0:
            continue
        cst = t_end - cm
        c = cmap.get(cst)
        if c is None or not c["complete"]:
            continue
        p = st["pos"]
        if p and cst >= p["entry_t"]:
            prev = candles[cand_idx[cst] - 1] if cand_idx[cst] > 0 else None
            if is_reversal(c, prev, p["dir"], orh, orl, cfg):
                lvl = c["l"] - cfg["stop_buffer"] if p["dir"] == 1 else c["h"] + cfg["stop_buffer"]
                if p["level"] is None or cfg["rev_update"] == "latest":
                    p["level"], p["level_from"] = lvl, t_end
                    reversals.append({"t": cst, "level": lvl, "trade": p["id"]})
                    ev(t_end, "reversal", f"Reversal candle {_t(cst)} ({cfg['reversal_def'].replace('_', ' ')}); structural exit level "
                       f"{lvl:.2f} (= {'low' if p['dir'] == 1 else 'high'} {(c['l'] if p['dir'] == 1 else c['h']):.2f} "
                       f"{'−' if p['dir'] == 1 else '+'} {cfg['stop_buffer']} buffer)")
        if st["pos"] or st["pending"] or st["done"] or cst < or_end:
            continue
        if cst < st["last_exit_t"]:
            continue
        if t_end > last_entry:
            if st["setup"]:
                end_setup("expired", t_end, "latest entry time passed before confirmation")
            continue
        d = breakout_dir(c, orh, orl, cfg)
        if d == 2:
            if cfg["both_sides_rule"] == "skip_day":
                if st["setup"]:
                    end_setup("cancelled", t_end, "outside candle")
                st["done"], st["done_reason"] = True, "candle broke both sides of the range"
                ev(t_end, "outside", f"Candle {_t(cst)} broke both ORH and ORL: no trade today (skip_day)")
                continue
            ev(t_end, "outside", f"Candle {_t(cst)} broke both ORH and ORL: ignored (ignore_candle)")
            d = 0
            outside = True
        else:
            outside = False
        su = st["setup"]
        if su:
            su["age"] += 1
            if cfg["entry_exec"] == "candle_close" and not outside:
                hit = (c["h"] > su["h"] + cfg["confirm_buffer"]) if su["dir"] == 1 else (c["l"] < su["l"] - cfg["confirm_buffer"])
                if hit:
                    try_confirm(su["h"], su["l"], c["c"], t_end, f"by candle {_t(cst)}")
                    continue
            if cfg["cancel_inside_range"] and ((su["dir"] == 1 and c["c"] <= orh) or (su["dir"] == -1 and c["c"] >= orl)):
                end_setup("cancelled", t_end, f"candle {_t(cst)} closed back inside the range")
                continue
            elif d == -su["dir"] and cfg["cancel_on_opposite"]:
                end_setup("cancelled", t_end, f"opposite side broke at {_t(cst)} before confirmation")
                st["done"], st["done_reason"] = True, "opposite side broke before confirmation"
                continue
            elif d != 0 and cfg["setup_refresh"] == "rolling":
                end_setup("replaced", t_end, f"candle {_t(cst)} is a new breakout candle")
                su = None
            elif su["age"] >= cfg["confirm_window"]:
                end_setup("failed", t_end, f"not confirmed within {cfg['confirm_window']} candle(s): failed breakout")
                su = None
            else:
                continue
        if st["setup"] is None and d != 0 and dir_allowed(d) and not st["done"]:
            new_setup(c, d, t_end)

    if st["pos"]:
        flags.add("session_data_ended")
        p = st["pos"]
        j = last_i
        while j > 0 and p["con"]["c"][j] is None:
            j -= 1
        px = round_down(p["con"]["c"][j] * (1 - cfg["slip_pct"] / 100) - cfg["slip_ticks"] * tick, tick)
        close_pos(j, times[j] + bm, max(tick, px), "data_end")
    if st["setup"]:
        st["setup"]["status"] = "expired"

    for tr in trades:
        tr.pop("con", None)
    gross = sum(tr["gross"] for tr in trades)
    costs = sum(f["cost"] for f in fills)
    res.update(events=sorted(events, key=lambda e: e["t"]), fills=fills, trades=trades, setups=setups,
               reversals=reversals, mtm=mtm, flags=sorted(flags))
    if trades:
        res.update(status="traded", gross=gross, costs=costs, net=gross - costs, n_trades=len(trades),
                   mae=min([m["net"] for m in mtm] + [0.0]), mfe=max([m["net"] for m in mtm] + [0.0]),
                   exit_reason=trades[-1]["exit_reason"])
    else:
        res["status"] = "no_entry"
        if st["done_reason"]:
            res["reason"] = st["done_reason"]
        elif not setups:
            res["reason"] = "no breakout before latest entry"
        elif any(su["status"] == "confirmed" for su in setups):
            res["reason"] = "entry cancelled (no option price)"
        else:
            res["reason"] = "breakout not confirmed"
    return res


def _stop_sell(con, i, cfg, base):
    bid = con["bid"][i] if con.get("bid") else None
    ask = con["ask"][i] if con.get("ask") else None
    m = cfg["stop_slip_mult"]
    if cfg["use_quotes"] and bid is not None and ask is not None:
        px = base - (ask - bid) / 2 * m
    else:
        px = base * (1 - cfg["slip_pct"] / 100 * m) - cfg["slip_ticks"] * cfg["tick"] * m
    return max(cfg["tick"], round_down(px, cfg["tick"]))


def _exit_market(st, s, i, cfg, flags, close_pos, reason, mult=1.0):
    """Market sell at the first bar from i that has an option price (later bars are flagged)."""
    p = st["pos"]
    j = i
    while j < len(s["times"]) and p["con"]["o"][j] is None:
        j += 1
    if j < len(s["times"]):
        if j != i:
            flags.add("exit_delayed_missing_data")
        close_pos(j, s["times"][j], _sell_px(p["con"], j, cfg, mult), reason)
    else:
        flags.add("exit_price_missing")
        j = i
        while j > 0 and p["con"]["c"][j] is None:
            j -= 1
        px = round_down(p["con"]["c"][j] * (1 - cfg["slip_pct"] / 100) - cfg["slip_ticks"] * cfg["tick"], cfg["tick"])
        close_pos(j, s["times"][j] + s["bar_minutes"], max(cfg["tick"], px), reason)


def _key(cp, k):
    return f"{cp}:{int(k) if float(k).is_integer() else k}"


def _fmtk(k):
    return str(int(k)) if float(k).is_integer() else str(k)


def _t(m):
    return f"{m // 60:02d}:{m % 60:02d}"


# ---------------------------------------------------------------- backtest helpers
def contexts(sessions, lookback=10, or_minutes=30, candle_minutes=5):
    """Ex-ante context per session: previous close and mean OR width of earlier sessions only."""
    out, widths, prev_close = {}, [], None
    for s in sorted(sessions, key=lambda x: x["date"]):
        out[s["date"]] = {"prev_close": prev_close,
                          "avg_or_width": (sum(widths[-lookback:]) / len(widths[-lookback:])) if widths else None}
        cs = resample(s, candle_minutes, 555)
        orc = [c for c in cs if c["t"] < 555 + or_minutes]
        if orc:
            widths.append(max(c["h"] for c in orc) - min(c["l"] for c in orc))
        closes = [x for x in s["und"]["c"] if x is not None]
        prev_close = closes[-1] if closes else prev_close
    return out


def run_orb(sessions, cfg, margin_per_lot=None):
    ctxs = contexts(sessions, cfg["or_avg_lookback"], cfg["or_minutes"], cfg["candle_minutes"])
    results = [simulate_orb(s, cfg, ctxs[s["date"]]) for s in sessions]
    return {"config": cfg, "results": results, "metrics": orb_metrics(results, cfg["lots"], margin_per_lot)}


def orb_metrics(results, lots=1, margin_per_lot=None):
    m = daily_core(results, lots, margin_per_lot)
    trades = [tr for r in results if r["status"] == "traded" for tr in r["trades"]]
    m["trades"] = len(trades)
    if not trades:
        return m
    pn = [tr["net"] for tr in trades]
    n = len(pn)
    wins = [x for x in pn if x > 0]
    losses = [x for x in pn if x <= 0]
    mean = sum(pn) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in pn) / (n - 1)) if n > 1 else 0.0
    reasons = Counter(tr["exit_reason"] for tr in trades)
    m.update({
        "trade_win_rate": 100 * len(wins) / n,
        "trade_avg_win": sum(wins) / len(wins) if wins else None,
        "trade_avg_loss": sum(losses) / len(losses) if losses else None,
        "expectancy": mean,
        "trade_t_stat": mean / (sd / math.sqrt(n)) if sd > 0 else None,
        "trade_profit_factor": (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else None,
        "avg_hold_min": sum(tr["hold_min"] for tr in trades) / n,
        "target_rate": 100 * reasons.get("target", 0) / n,
        "structural_rate": 100 * reasons.get("structural", 0) / n,
        "eod_rate": 100 * reasons.get("eod", 0) / n,
        "other_exit_rate": 100 * (n - reasons.get("target", 0) - reasons.get("structural", 0) - reasons.get("eod", 0)) / n,
        "avg_mae": sum(tr["mae"] for tr in trades) / n,
        "avg_mfe": sum(tr["mfe"] for tr in trades) / n,
        "avg_premium_paid": sum(tr["entry_px"] for tr in trades) / n,
        "long_call_trades": sum(1 for tr in trades if tr["dir"] == 1),
        "long_put_trades": sum(1 for tr in trades if tr["dir"] == -1),
        "trade_exit_reasons": dict(reasons),
    })
    st = [su for r in results for su in r.get("setups", [])]
    m["breakouts"] = len(st)
    m["breakout_outcomes"] = dict(Counter(su["status"] for su in st))
    return m


# ---------------------------------------------------------------- illustrative scenarios and experiment variants
# Mirrored in web/engine.js (ORB.SCENARIOS, ORB.VARIANTS). Scenario seeds were chosen so each session shows its label
# under the baseline rules; they are ILLUSTRATIVE synthetic sessions, not market data.
ORB_SCENARIOS = {
    "clean_bull": {"label": "Clean bullish breakout, target hit", "rv": 9, "trend_pct": 0.9, "trend_start": "09:50", "trend_end": "12:30", "seed": 4},
    "clean_bear": {"label": "Clean bearish breakdown, target hit", "rv": 9, "trend_pct": -0.9, "trend_start": "09:50", "trend_end": "12:30", "seed": 7},
    "fakeout": {"label": "Breakout reverses after entry", "rv": 8, "trend_pct": 0.4, "trend_start": "09:45", "trend_end": "10:15", "trend2_pct": -0.8, "trend2_start": "10:15", "trend2_end": "11:30", "seed": 2},
    "choppy": {"label": "Choppy range, structural loss", "rv": 6, "mean_revert": 0.03, "seed": 5},
    "not_confirmed": {"label": "Breakout not confirmed (no trade)", "rv": 3, "mean_revert": 0.2, "jump_time": "09:25", "jump_pct": 0.4, "seed": 3},
    "no_breakout": {"label": "Wide opening range, no breakout", "rv": 3, "mean_revert": 0.2, "jump_time": "09:25", "jump_pct": 0.4, "seed": 2},
    "iv_crush": {"label": "Index edges up, premium falls (IV)", "rv": 7, "iv": 18, "iv_drift": -8, "trend_pct": 0.35, "trend_start": "09:50", "trend_end": "14:00", "seed": 6},
    "gap_through": {"label": "Index jumps through the structural level", "rv": 6, "trend_pct": 0.6, "trend_start": "09:50", "trend_end": "11:00", "jump_time": "10:25", "jump_pct": -0.8, "seed": 5},
    "slow_grind": {"label": "Slow grind, reversal candle exits early", "rv": 5, "trend_pct": 0.5, "trend_start": "09:50", "trend_end": "15:30", "seed": 11},
    "expiry_day": {"label": "Expiry day (0 DTE premium)", "rv": 10, "dte": 0, "trend_pct": 0.7, "trend_start": "09:50", "trend_end": "12:00", "seed": 4},
    "illiquid": {"label": "Illiquid option, wide spread, gaps", "rv": 9, "trend_pct": 0.8, "trend_start": "09:50", "trend_end": "12:00", "spread_pct": 5, "missing_prob": 0.1, "seed": 1},
}

ORB_VARIANTS = [
    ("—", "Baseline rules", {}),
    ("A", "Close breakout", {"breakout_def": "close"}),
    ("A", "Close + 5 pt buffer", {"breakout_def": "close_buffer", "breakout_buffer": 5}),
    ("A", "Strong-body breakout (≥50%)", {"breakout_def": "body_strength"}),
    ("A", "OR width ≤ 0.6% of spot", {"max_or_width_pct": 0.6}),
    ("A", "OR width ≤ 1.2× recent average", {"max_or_width_rel": 1.2}),
    ("A", "Cancel if back inside range", {"cancel_inside_range": True, "confirm_window": 3}),
    ("B", "Confirm within 2 candles", {"confirm_window": 2}),
    ("B", "Confirm within 3 candles", {"confirm_window": 3}),
    ("B", "Confirm with 5 pt buffer", {"confirm_buffer": 5}),
    ("B", "Cancel if opposite side breaks", {"cancel_on_opposite": True, "confirm_window": 3}),
    ("B", "Confirm on 1-min bars (fine_break)", {"entry_exec": "fine_break"}),
    ("C", "One strike ITM", {"strike_offset": 1}),
    ("C", "One strike OTM", {"strike_offset": -1}),
    ("C", "Delta 0.40 (computed)", {"strike_mode": "delta", "target_delta": 0.4}),
    ("D", "Target 20 premium pts", {"target_points": 20}),
    ("D", "Target 40 premium pts", {"target_points": 40}),
    ("D", "Target 30 index pts", {"target_basis": "index"}),
    ("D", "No target (structural / EOD only)", {"target_basis": "none"}),
    ("E", "Reversal = close below previous low", {"reversal_def": "close_below_prev"}),
    ("E", "Reversal = close back inside range", {"reversal_def": "close_inside_range"}),
    ("E", "Reversal + 5 pt buffer", {"stop_buffer": 5}),
    ("E", "Stop on candle close only", {"stop_trigger": "close"}),
    ("E", "Emergency stop 30% of premium", {"emergency_stop_pct": 30}),
    ("E", "Max holding 60 min", {"max_hold_minutes": 60}),
    ("F", "Skip expiry day", {"skip_expiry_day": True}),
    ("F", "Latest entry 12:00", {"latest_entry": "12:00"}),
    ("F", "Second trade, opposite direction allowed", {"max_trades": 2, "allow_opposite_dir": True}),
    ("F", "Daily loss limit ₹2,000", {"max_loss_per_lot": 2000}),
]
