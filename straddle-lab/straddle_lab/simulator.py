"""Single-session simulator for the intraday ATM short straddle (rules: docs/RULES.md).

A *session* is a dict:
    date            'YYYY-MM-DD'
    symbol          'NIFTY'
    source          'synthetic' | 'csv'
    bar_minutes     execution-bar interval (int)
    times           list[int] bar start, minutes since midnight IST
    und             {'o','h','l','c'} lists aligned with times (None = missing)
    expiries        list of {'expiry','lot_size','contracts': {'CE:23500': {'o','h','l','c','bid'?,'ask'?}}}
The algorithm is mirrored line-for-line in web/engine.js; tools/parity_check.py compares the two.
"""
from __future__ import annotations

import math
from datetime import date as _date

from .config import hm
from .costs import buy_price, fill_cost, round_up, sell_price

SIDES = ("CE", "PE")


def _parse_date(s: str) -> _date:
    return _date.fromisoformat(s)


def resample(session: dict, minutes: int, open_m: int) -> list[dict]:
    """Underlying execution bars -> signal candles aligned to the session open."""
    bm = session["bar_minutes"]
    per = minutes // bm
    und, times = session["und"], session["times"]
    buckets: dict[int, list[int]] = {}
    for i, t in enumerate(times):
        if t < open_m or und["o"][i] is None:
            continue
        start = open_m + ((t - open_m) // minutes) * minutes
        buckets.setdefault(start, []).append(i)
    out = []
    for start in sorted(buckets):
        idx = buckets[start]
        out.append({
            "t": start,
            "o": und["o"][idx[0]],
            "h": max(und["h"][j] for j in idx),
            "l": min(und["l"][j] for j in idx),
            "c": und["c"][idx[-1]],
            "complete": len(idx) == per,
        })
    return out


def entry_check(candle: dict, hi: float, lo: float, mode: str) -> bool:
    if mode == "full":
        return candle["h"] <= hi and candle["l"] >= lo
    if mode == "body":
        return max(candle["o"], candle["c"]) <= hi and min(candle["o"], candle["c"]) >= lo
    if mode == "close":
        return lo <= candle["c"] <= hi
    if mode == "overlap":
        return candle["h"] >= lo and candle["l"] <= hi
    raise ValueError(mode)


def iv_proxy(straddle: float, spot: float, dte_days: float, minutes_left: float) -> float:
    """Rough ATM IV (annualised %) from straddle ~= 0.8 * S * sigma * sqrt(T). Calendar-day T."""
    t = (dte_days + minutes_left / 375.0) / 365.0
    if t <= 0 or spot <= 0:
        return float("nan")
    return 100 * straddle / (0.8 * spot * math.sqrt(t))


class _Ctx:
    def __init__(self, session, cfg):
        self.s, self.cfg = session, cfg
        self.legs: list[dict] = []
        self.fills: list[dict] = []
        self.events: list[dict] = []
        self.flags: set[str] = set()
        self.pending: list[dict] = []
        self.stops = {"CE": 0, "PE": 0}
        self.reentries = {"CE": 0, "PE": 0}
        self.ended = False
        self.end_reason = None

    def event(self, t, kind, text, **kw):
        self.events.append({"t": t, "kind": kind, "text": text, **kw})

    def fill(self, leg, t, action, px, reason, intrabar=False):
        c = fill_cost(action, px, leg["qty"], self.cfg)
        self.fills.append({"t": t, "leg": leg["id"], "side": leg["side"], "strike": leg["strike"],
                           "expiry": leg["expiry"], "action": action, "px": px, "qty": leg["qty"],
                           "reason": reason, "intrabar": intrabar, "cost": c["total"],
                           "costs": c, "kind": leg["kind"], "stop": leg["stop"]})
        return c["total"]


def simulate(session: dict, cfg: dict) -> dict:
    s = session
    bm = s["bar_minutes"]
    cm, orm = cfg["candle_minutes"], cfg["or_minutes"]
    open_m, exit_m, cutoff_m = hm(cfg["session_open"]), hm(cfg["exit_time"]), hm(cfg["reentry_cutoff"])
    tick = cfg["tick"]
    res = {"date": s["date"], "symbol": s["symbol"], "source": s.get("source", "?"),
           "status": "excluded", "reason": None, "flags": [], "events": [], "fills": [], "legs": [],
           "mtm": [], "or_high": None, "or_low": None, "check_candle": None, "decision_t": None}
    if cm % bm:
        res["reason"] = f"candle_minutes {cm} not a multiple of data interval {bm}"
        return res
    if s["date"] and _parse_date(s["date"]).weekday() not in cfg["weekdays"]:
        res.update(status="filtered", reason="weekday filter")
        return res

    candles = resample(s, cm, open_m)
    cmap = {c["t"]: c for c in candles}
    n_or = orm // cm
    or_c = [cmap.get(open_m + k * cm) for k in range(n_or)]
    if any(c is None or not c["complete"] for c in or_c):
        res["reason"] = "incomplete opening range"
        return res
    if cfg["entry_mode"] == "confirm":
        check = cmap.get(open_m + orm)
        rng = or_c
        T = open_m + orm + cm
    else:
        check = or_c[-1]
        rng = or_c[:-1]
        T = open_m + orm
        if not rng:
            res["reason"] = "at_or_end needs at least two opening-range candles"
            return res
    if check is None or not check["complete"]:
        res["reason"] = "entry candle missing"
        return res
    hi, lo = max(c["h"] for c in rng), min(c["l"] for c in rng)
    res.update(or_high=hi, or_low=lo, check_candle=check, decision_t=T,
               or_full_high=max(c["h"] for c in or_c), or_full_low=min(c["l"] for c in or_c))

    tidx = {t: i for i, t in enumerate(s["times"])}
    ei = tidx.get(T)
    if ei is None or ei == 0 or s["times"][ei - 1] != T - bm or s["und"]["c"][ei - 1] is None:
        res["reason"] = "no execution bar at decision time"
        return res
    spot = s["und"]["c"][ei - 1]
    res["spot_at_entry"] = spot

    if not entry_check(check, hi, lo, cfg["entry_condition"]):
        res.update(status="no_entry", reason=f"entry condition '{cfg['entry_condition']}' failed")
        return res

    # expiry + ATM strike, using only contracts with prices at the entry bar
    choices = []
    for ex in sorted(s["expiries"], key=lambda e: e["expiry"]):
        if ex["expiry"] < s["date"]:
            continue
        strikes = _strikes_with_data(ex, ei, ("CE", "PE"))
        if strikes:
            choices.append((ex, strikes))
    pick = 0 if cfg["expiry_choice"] == "nearest" else 1
    if len(choices) <= pick:
        res["reason"] = "missing option data at entry"
        return res
    ex, strikes = choices[pick]
    atm = min(strikes, key=lambda k: (abs(k - spot), k))
    ce, pe = ex["contracts"][f"CE:{atm}"], ex["contracts"][f"PE:{atm}"]
    is_expiry_day = ex["expiry"] == s["date"]
    dte = (_parse_date(ex["expiry"]) - _parse_date(s["date"])).days
    res.update(expiry=ex["expiry"], lot_size=ex["lot_size"], atm=atm, is_expiry_day=is_expiry_day, dte=dte)
    # entry_strike_offset n > 0 sells the call n listed strikes above ATM and the put n below (a strangle);
    # n < 0 sells both legs in the money. 0 is the original ATM straddle.
    off = int(cfg.get("entry_strike_offset", 0))
    ks = sorted(strikes)
    ai = ks.index(atm)
    if not (0 <= ai + off < len(ks) and 0 <= ai - off < len(ks)):
        res["reason"] = f"strike ATM{off:+d} has no prices at entry"
        return res
    entry_strike = {"CE": ks[ai + off], "PE": ks[ai - off]}
    res.update(ce_strike=entry_strike["CE"], pe_strike=entry_strike["PE"])

    # ex-ante filters
    or_width_pct = 100 * (res["or_full_high"] - res["or_full_low"]) / spot
    straddle_ref = ce["o"][ei] + pe["o"][ei]
    ivp = iv_proxy(straddle_ref, spot, dte, max(0, hm("15:30") - T))
    spread = None
    if cfg["use_quotes"] and ce.get("bid") and ce["bid"][ei] is not None and pe.get("bid") and pe["bid"][ei] is not None:
        spread = 100 * ((ce["ask"][ei] - ce["bid"][ei]) + (pe["ask"][ei] - pe["bid"][ei])) / straddle_ref
    res.update(or_width_pct=or_width_pct, iv_proxy=ivp, entry_spread_pct=spread)
    why = None
    if cfg["skip_expiry_day"] and is_expiry_day:
        why = "expiry-day filter"
    elif not (cfg["min_or_width_pct"] <= or_width_pct <= cfg["max_or_width_pct"]):
        why = "opening-range width filter"
    elif not (cfg["min_iv_proxy"] <= ivp <= cfg["max_iv_proxy"]):
        why = "IV proxy filter"
    elif spread is not None and spread > cfg["max_entry_spread_pct"]:
        why = "bid/ask spread filter"
    if why:
        res.update(status="filtered", reason=why)
        return res

    ctx = _Ctx(s, cfg)
    qty = cfg["lots"] * ex["lot_size"]
    ctx.qty = qty
    ctx.ex = ex
    for side in SIDES:
        ctx.pending.append({"type": "sell", "side": side, "strike": entry_strike[side], "kind": "initial"})
    ctx.event(T, "entry_check", f"{cfg['entry_condition']} condition passed; ATM {atm} at spot {spot:.2f}"
              + (f"; selling CE {entry_strike['CE']} / PE {entry_strike['PE']}" if off else ""))

    res["status"] = "traded"
    initial_premium = None
    comb_stop = None
    times = s["times"]
    n = len(times)
    last_i = ei
    i = ei
    exited_eod = False
    while i < n:
        t = times[i]
        last_i = i
        # ---- end of day: buy back everything at this bar's open
        if t >= exit_m:
            _exit_all(ctx, i, "eod", search_forward=True)
            exited_eod = True
            break
        # ---- 1. pending orders at the open
        for p in ctx.pending:
            if p["type"] == "exit_all":
                _exit_all(ctx, i, p["reason"], search_forward=True)
            elif p["type"] == "sell":
                con = ex["contracts"].get(f"{p['side']}:{p['strike']}")
                px = sell_price(con, i, cfg) if con else None
                if px is None:
                    ctx.event(t, "cancel", f"{p['side']} {p['strike']} sell cancelled: no price")
                    ctx.flags.add("order_cancelled_missing_data")
                    continue
                leg = {"id": len(ctx.legs) + 1, "side": p["side"], "strike": p["strike"],
                       "expiry": ex["expiry"], "key": f"{p['side']}:{p['strike']}", "kind": p["kind"],
                       "n": ctx.reentries[p["side"]] if p["kind"] == "reentry" else 0,
                       "qty": qty, "entry_t": t, "entry_px": px,
                       "stop": round_up(px * (1 + cfg["sl_pct"] / 100), tick),
                       "open": True, "last_px": px, "exit_t": None, "exit_px": None, "exit_reason": None,
                       "cost": 0.0, "threshold": p.get("threshold")}
                leg["cost"] += ctx.fill(leg, t, "SELL", px, "entry" if p["kind"] == "initial" else "re-entry")
                ctx.legs.append(leg)
                ctx.event(t, "sell", f"SELL {p['side']} {p['strike']} @ {px:.2f}, stop {leg['stop']:.2f}",
                          leg=leg["id"])
        ctx.pending = []
        if initial_premium is None:
            init = [lg for lg in ctx.legs if lg["kind"] == "initial"]
            if len(init) < 2:
                # an initial leg failed to fill: unwind and stop (never hold a naked single leg at entry)
                ctx.flags.add("initial_leg_unfilled")
                _exit_all(ctx, i + 1 if i + 1 < n else i, "unwind", search_forward=True)
                break
            initial_premium = sum(lg["entry_px"] for lg in init)
            comb_stop = initial_premium * (1 + cfg["sl_pct"] / 100)

        # ---- 2. intrabar stops
        if cfg["stop_type"] == "leg":
            stopped = []
            for lg in [x for x in ctx.legs if x["open"]]:
                con = ex["contracts"][lg["key"]]
                if con["h"][i] is None:
                    ctx.flags.add("stop_unmonitored")
                    continue
                if con["h"][i] >= lg["stop"]:
                    if cfg["stop_fill"] == "trigger":
                        base = lg["stop"]
                    elif cfg["stop_fill"] == "bar_high":
                        base = con["h"][i]
                    else:
                        base = max(lg["stop"], con["o"][i])
                    gap = con["o"][i] > lg["stop"]
                    px = buy_price(con, i, cfg, stop_base=base)
                    _close_leg(ctx, lg, t, px, "stop", intrabar=True)
                    if gap:
                        ctx.flags.add("stop_gap")
                    ctx.stops[lg["side"]] += 1
                    stopped.append(lg)
                    ctx.event(t, "stop", f"STOP {lg['side']} {lg['strike']}: high {con['h'][i]:.2f} ≥ "
                              f"{lg['stop']:.2f}; bought @ {px:.2f}" + (" (gapped through stop)" if gap else ""),
                              leg=lg["id"])
            if len(stopped) == 2:
                ctx.flags.add("same_bar_double_stop")

        # ---- 3. bar close: mark-to-market and decisions
        for lg in ctx.legs:
            if lg["open"]:
                c = ex["contracts"][lg["key"]]["c"][i]
                if c is not None:
                    lg["last_px"] = c
        m = _mtm(ctx, i)
        close_t = t + bm
        res["mtm"].append({"t": close_t, **m})
        if any(lg["open"] for lg in ctx.legs) and not ctx.ended and close_t < exit_m:
            tgt = None
            if cfg["target_mode"] != "none":
                tgt = (cfg["target_per_lot"] * cfg["lots"] if cfg["target_basis"] == "absolute"
                       else cfg["target_pct"] / 100 * initial_premium * qty)
                val = m["net"] if cfg["target_mode"] == "strategy" else m["initial_net"]
                if val >= tgt:
                    _schedule_exit(ctx, close_t, "target", f"target ₹{tgt:,.0f} reached ({val:,.0f})")
            if not ctx.ended and cfg["max_loss_per_lot"] > 0 and m["net"] <= -cfg["max_loss_per_lot"] * cfg["lots"]:
                _schedule_exit(ctx, close_t, "max_loss", f"daily loss limit hit ({m['net']:,.0f})")
            if not ctx.ended and cfg["stop_type"] == "combined":
                comb = sum(lg["last_px"] for lg in ctx.legs if lg["open"] and lg["kind"] == "initial")
                if comb >= comb_stop:
                    _schedule_exit(ctx, close_t, "combined_stop",
                                   f"combined premium {comb:.2f} ≥ {comb_stop:.2f}")
            if not ctx.ended and cfg["stop_type"] == "leg":
                _reentry(ctx, i, close_t, cutoff_m, open_m, spot_now=s["und"]["c"][i])
        if ctx.ended and not ctx.pending and not any(lg["open"] for lg in ctx.legs):
            break
        if not any(lg["open"] for lg in ctx.legs) and not ctx.pending and not _reentry_possible(ctx, close_t, cutoff_m):
            ctx.ended = True
            ctx.end_reason = ctx.end_reason or "all legs stopped"
            break
        i += 1

    if any(lg["open"] for lg in ctx.legs):
        # ran out of data before exit time
        ctx.flags.add("session_data_ended")
        _exit_all(ctx, last_i, "data_end", use_close=True)
    if exited_eod and not ctx.end_reason:
        ctx.end_reason = "eod"

    _summarise(res, ctx, initial_premium, qty)
    return res


def _strikes_with_data(ex, i, sides):
    out = []
    ks = {int(k.split(":")[1]) for k in ex["contracts"]}
    for k in sorted(ks):
        ok = True
        for sd in sides:
            con = ex["contracts"].get(f"{sd}:{k}")
            if con is None or con["o"][i] is None:
                ok = False
                break
        if ok:
            out.append(k)
    return out


def _close_leg(ctx, lg, t, px, reason, intrabar=False):
    lg["cost"] += ctx.fill(lg, t, "BUY", px, reason, intrabar=intrabar)
    lg.update(open=False, exit_t=t, exit_px=px, exit_reason=reason, last_px=px)


def _exit_all(ctx, i, reason, search_forward=False, use_close=False):
    s, cfg, ex = ctx.s, ctx.cfg, ctx.ex
    for lg in [x for x in ctx.legs if x["open"]]:
        con = ex["contracts"][lg["key"]]
        j = i
        if use_close:
            px = con["c"][j]
            while px is None and j > 0:
                j -= 1
                px = con["c"][j]
            px = round_up(px * (1 + cfg["slip_pct"] / 100) + cfg["slip_ticks"] * cfg["tick"], cfg["tick"])
            t = s["times"][j] + s["bar_minutes"]
        else:
            while j < len(s["times"]) and con["o"][j] is None and search_forward:
                j += 1
            if j >= len(s["times"]) or con["o"][j] is None:
                ctx.flags.add("exit_price_missing")
                j = i
                while j > 0 and con["c"][j] is None:
                    j -= 1
                px = round_up(con["c"][j] * (1 + cfg["slip_pct"] / 100) + cfg["slip_ticks"] * cfg["tick"], cfg["tick"])
                t = s["times"][j] + s["bar_minutes"]
            else:
                if j != i:
                    ctx.flags.add("exit_delayed_missing_data")
                px = buy_price(con, j, cfg)
                t = s["times"][j]
        _close_leg(ctx, lg, t, px, reason)
        ctx.event(t, "exit", f"BUY {lg['side']} {lg['strike']} @ {px:.2f} ({reason})", leg=lg["id"])
    ctx.ended = True
    ctx.end_reason = ctx.end_reason or reason


def _schedule_exit(ctx, t, reason, text):
    ctx.pending = [{"type": "exit_all", "reason": reason}]
    ctx.ended = True
    ctx.end_reason = reason
    ctx.event(t, reason, text)


def _mtm(ctx, i):
    cfg, ex = ctx.cfg, ctx.ex
    out = {"net": 0.0, "gross": 0.0, "initial_net": 0.0, "realized": 0.0, "unrealized": 0.0,
           "worst": 0.0, "best": 0.0}
    for lg in ctx.legs:
        if lg["open"]:
            con = ex["contracts"][lg["key"]]
            g = (lg["entry_px"] - lg["last_px"]) * lg["qty"]
            exit_c = fill_cost("BUY", lg["last_px"], lg["qty"], cfg)["total"]
            hi = con["h"][i] if con["h"][i] is not None else lg["last_px"]
            lo = con["l"][i] if con["l"][i] is not None else lg["last_px"]
            # intrabar extremes bound the adverse/favourable excursion of this leg
            worst = (lg["entry_px"] - hi) * lg["qty"]
            best = (lg["entry_px"] - lo) * lg["qty"]
            out["unrealized"] += g
            net = g - lg["cost"] - exit_c
        else:
            g = (lg["entry_px"] - lg["exit_px"]) * lg["qty"]
            out["realized"] += g
            net = g - lg["cost"]
            worst = best = g
            exit_c = 0.0
        out["gross"] += g
        out["net"] += net
        out["worst"] += worst - lg["cost"] - exit_c
        out["best"] += best - lg["cost"] - exit_c
        if lg["kind"] == "initial":
            out["initial_net"] += net
    return out


def _reentry_possible(ctx, close_t, cutoff_m):
    cfg = ctx.cfg
    if not cfg["reentry_enabled"] or cfg["stop_type"] != "leg" or close_t >= cutoff_m:
        return False
    if cfg["reentry_require_opposite_open"]:
        return False  # nothing is open, so the opposite leg cannot be open
    return any(ctx.stops[sd] > 0 and ctx.reentries[sd] < cfg["max_reentries_per_side"] for sd in SIDES)


def _reentry(ctx, i, close_t, cutoff_m, open_m, spot_now):
    cfg, ex = ctx.cfg, ctx.ex
    if not cfg["reentry_enabled"] or close_t >= cutoff_m:
        return
    if cfg["reentry_eval"] == "candle_close" and (close_t - open_m) % cfg["candle_minutes"]:
        return
    for side in SIDES:
        if any(lg["open"] and lg["side"] == side for lg in ctx.legs):
            continue
        if any(p["type"] == "sell" and p["side"] == side for p in ctx.pending):
            continue
        if ctx.stops[side] == 0 or ctx.reentries[side] >= cfg["max_reentries_per_side"]:
            continue
        if ctx.stops[side] >= 2 and not cfg["reentry_after_second_stop"]:
            continue
        opp_side = "PE" if side == "CE" else "CE"
        opp_open = [lg for lg in ctx.legs if lg["open"] and lg["side"] == opp_side]
        if opp_open:
            opp = opp_open[-1]
        else:
            if cfg["reentry_require_opposite_open"]:
                continue
            prev = [lg for lg in ctx.legs if lg["side"] == opp_side]
            if not prev:
                continue
            opp = prev[-1]
        x = ex["contracts"][opp["key"]]["c"][i]
        if x is None:
            continue
        if cfg["reentry_trigger"] == "opposite_decay" and x > opp["entry_px"] * cfg["opposite_decay_pct"] / 100:
            continue
        threshold = x * cfg["reentry_mult"] * (1 + cfg["reentry_tol_pct"] / 100)
        cands = []
        for key, con in ex["contracts"].items():
            sd, k = key.split(":")
            if sd != side:
                continue
            c = con["c"][i]
            if c is None or c > threshold or c < cfg["min_reentry_premium"]:
                continue
            cands.append((int(k), c))
        if not cands:
            continue
        if cfg["reentry_strike"] == "atm_only":
            all_k = sorted({int(k.split(":")[1]) for k in ex["contracts"] if k.startswith(side)})
            atm = min(all_k, key=lambda k: (abs(k - spot_now), k))
            cands = [c for c in cands if c[0] == atm]
        elif cfg["reentry_strike"] == "nearest_otm":
            cands = [c for c in cands if (c[0] >= spot_now if side == "CE" else c[0] <= spot_now)]
        if not cands:
            continue
        if cfg["reentry_strike"] == "closest_premium":
            k, c = min(cands, key=lambda kc: (threshold - kc[1], abs(kc[0] - spot_now)))
        else:
            k, c = min(cands, key=lambda kc: (abs(kc[0] - spot_now), -kc[1]))
        ctx.reentries[side] += 1
        ctx.pending.append({"type": "sell", "side": side, "strike": k, "kind": "reentry", "threshold": threshold})
        ctx.event(close_t, "reentry_signal",
                  f"{opp_side} {opp['strike']} at {x:.2f} → threshold {threshold:.2f}; "
                  f"selected {side} {k} (close {c:.2f})")


def _summarise(res, ctx, initial_premium, qty):
    legs, fills = ctx.legs, ctx.fills
    gross = sum((lg["entry_px"] - lg["exit_px"]) * lg["qty"] for lg in legs if lg["exit_px"] is not None)
    costs = sum(f["cost"] for f in fills)
    by_kind = {}
    for kind in ("initial", "reentry"):
        ls = [lg for lg in legs if lg["kind"] == kind]
        g = sum((lg["entry_px"] - lg["exit_px"]) * lg["qty"] for lg in ls)
        cst = sum(lg["cost"] for lg in ls)
        by_kind[kind] = {"gross": g, "costs": cst, "net": g - cst, "legs": len(ls)}
    hold = [lg["exit_t"] - lg["entry_t"] for lg in legs if lg["exit_t"] is not None]
    mtm = res["mtm"]
    for lg in legs:
        lg["gross"] = (lg["entry_px"] - lg["exit_px"]) * lg["qty"]
        lg["net"] = lg["gross"] - lg["cost"]
    res.update(
        legs=legs, fills=fills, events=sorted(ctx.events, key=lambda e: e["t"]), flags=sorted(ctx.flags),
        qty=qty, initial_premium=initial_premium,
        premium_collected=sum(lg["entry_px"] * lg["qty"] for lg in legs),
        gross=gross, costs=costs, net=gross - costs, by_kind=by_kind,
        stops=ctx.stops["CE"] + ctx.stops["PE"], stops_by_side=dict(ctx.stops),
        reentries=sum(1 for lg in legs if lg["kind"] == "reentry"),
        exit_reason=ctx.end_reason or "eod",
        target_hit=ctx.end_reason == "target",
        mae=min([m["worst"] for m in mtm] + [0.0]), mfe=max([m["best"] for m in mtm] + [0.0]),
        n_trades=len(fills), avg_hold_min=(sum(hold) / len(hold)) if hold else 0.0,
    )
