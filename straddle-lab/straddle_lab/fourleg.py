"""Strategy 3: monthly four-leg stock-options structure with ₹50 protective wings (rules: docs/FOURLEG_RULES.md).

Per stock and monthly expiry: sell an OTM call about short_call_pct above the entry price and an OTM
put about short_put_pct below it, then buy protective options exactly wing_width rupees of STRIKE
beyond each actual short strike. Each of the four legs has its own lot count (baseline 3 short /
5 long), so the payoff is not an iron condor's. The position is closed at a net-P&L target of
target_pct_margin % of the initial margin recorded at entry, or by one of two exit policies:
    A: scheduled pre-expiry exit (a_exit_dte), optional max loss
    B: hold closer to expiry (b_exit_dte), optional max loss; or, experimentally, through expiry with
       physical settlement modelled.
Both policies trade identical entries. Daily data; decisions and fills at the day's close.

Shares the cost schedule (costs.fill_cost), tick rounding and Black-Scholes (synthetic.bs) with the
other modules; none of its parameters touch them. Mirrored in web/fourleg_engine.js.
"""
from __future__ import annotations

import copy
import math
from collections import Counter, OrderedDict

from .costs import fill_cost, round_down, round_up
from .fourleg_data import ckey, days_between, kstr
from .metrics import _pct
from .synthetic import bs

FL_DEFAULTS = {
    "symbols": ["RELIANCE", "HDFCBANK", "ICICIBANK", "SBIN"],
    # entry calendar
    "entry_rule": "after_expiry",      # after_expiry | dte
    "entry_delay": 0,                  # trading days after the previous monthly expiry (0 = the next trading day)
    "entry_dte": 30,                   # dte rule: first day with this many calendar days or fewer to expiry
    "min_dte": 15,                     # skip the month if the entry day has fewer days to expiry
    # strikes
    "short_call_pct": 5.0, "short_put_pct": 5.0,
    "strike_round": "nearest",         # nearest | outward | inward
    "wing_width": 50.0,                # rupees between the short strike and its protective strike
    "missing_wing": "skip",            # skip | nearest  (nearest = authorize the nearest listed strike for every month)
    "wing_authorized": [],             # ["RELIANCE:2099-03", ...] months where the nearest strike is authorized
    # quantities (lots)
    "short_call_lots": 3, "long_call_lots": 5, "short_put_lots": 3, "long_put_lots": 5,
    # target and exits
    "target_pct_margin": 10.0,         # 0 = no target
    "target_exec": "same_close",       # same_close | next_close
    "a_exit_dte": 7, "a_max_loss_pct": 25.0,
    "b_exit_dte": 1, "b_max_loss_pct": 25.0,
    "b_mode": "exit_before",           # exit_before | physical (EXPERIMENTAL: hold through expiry, settle by delivery)
    # margin and capital
    "margin_mode": "model",            # model | fixed | csv
    "fixed_margin": {},                # {symbol: rupees for the complete structure}
    "scan_pct": 10.0, "vol_scan_pct": 25.0, "exposure_pct": 3.5,
    "delivery_margin": True, "delivery_margin_sched": [10.0, 25.0, 45.0, 70.0],
    "iv_fallback": 30.0,
    "capital_buffer_pct": 25.0, "capital_cost_pct": 7.0,
    # liquidity and prices
    "min_volume": 1, "min_oi": 0, "max_spread_pct": 100.0,
    "price_field": "close",            # close | settle
    # execution
    "use_quotes": True, "slip_pct": 1.5, "slip_ticks": 1, "tick": 0.05,
    # option costs (same keys and meaning as the other modules)
    "brokerage_per_order": 20.0, "stt_sell_pct": 0.1, "exch_pct": 0.03503, "sebi_pct": 0.0001,
    "stamp_buy_pct": 0.003, "gst_pct": 18.0,
    # physical settlement (experimental mode only)
    "delivery_stt_pct": 0.1, "delivery_other_pct": 0.05, "delivery_slip_pct": 0.25,
    "funding_rate_pct": 9.0, "funding_days": 2,
}

FL_ENUMS = {
    "entry_rule": {"after_expiry", "dte"},
    "strike_round": {"nearest", "outward", "inward"},
    "missing_wing": {"skip", "nearest"},
    "target_exec": {"same_close", "next_close"},
    "b_mode": {"exit_before", "physical"},
    "margin_mode": {"model", "fixed", "csv"},
    "price_field": {"close", "settle"},
}

LEGS = (("SC", "CE", -1, "short_call_lots"), ("LC", "CE", 1, "long_call_lots"),
        ("SP", "PE", -1, "short_put_lots"), ("LP", "PE", 1, "long_put_lots"))
RATIOS = (1.0, 1.25, 1.5, 1.75, 2.0)
EPS = 1e-9


def make_fl_config(overrides: dict | None = None) -> dict:
    cfg = copy.deepcopy(FL_DEFAULTS)
    for k, v in (overrides or {}).items():
        if k not in FL_DEFAULTS:
            raise KeyError(f"unknown four-leg parameter: {k}")
        cfg[k] = copy.deepcopy(v)
    for k, allowed in FL_ENUMS.items():
        if cfg[k] not in allowed:
            raise ValueError(f"{k}={cfg[k]!r} not in {sorted(allowed)}")
    for k in ("short_call_lots", "long_call_lots", "short_put_lots", "long_put_lots"):
        if not (isinstance(cfg[k], int) or float(cfg[k]).is_integer()) or cfg[k] < 1:
            raise ValueError(f"{k} must be a whole number of lots >= 1")
    if cfg["wing_width"] <= 0 or cfg["short_call_pct"] <= 0 or cfg["short_put_pct"] <= 0:
        raise ValueError("wing_width and short strike distances must be positive")
    if cfg["a_exit_dte"] < 1:
        raise ValueError("a_exit_dte must be >= 1 (Policy A exits before expiry)")
    if cfg["b_mode"] == "exit_before" and cfg["b_exit_dte"] < 1:
        raise ValueError("b_exit_dte must be >= 1 unless b_mode is physical")
    if cfg["min_dte"] <= cfg["a_exit_dte"] or (cfg["b_mode"] == "exit_before" and cfg["min_dte"] <= cfg["b_exit_dte"]):
        raise ValueError("min_dte must exceed the scheduled exit days of both policies")
    if cfg["target_pct_margin"] < 0:
        raise ValueError("target_pct_margin must be >= 0")
    return cfg


def ratio_lots(short_lots: int, ratio: float) -> int:
    """Long lots for a long-to-short ratio, rounded half up to a whole lot."""
    return max(1, int(math.floor(short_lots * ratio + 0.5)))


# ---------------------------------------------------------------------------------- prices and fills

def leg_price(con, i, cfg):
    if con is None:
        return None
    return con["s"][i] if cfg["price_field"] == "settle" else con["c"][i]


def _quotes(con, i, cfg):
    if not cfg["use_quotes"]:
        return None
    b, a = con["bid"][i], con["ask"][i]
    return (b, a) if b is not None and a is not None else None


def sell_px(con, i, cfg):
    p = leg_price(con, i, cfg)
    if p is None:
        return None
    q = _quotes(con, i, cfg)
    px = q[0] if q else p * (1 - cfg["slip_pct"] / 100) - cfg["slip_ticks"] * cfg["tick"]
    return max(cfg["tick"], round_down(px, cfg["tick"]))


def buy_px(con, i, cfg):
    p = leg_price(con, i, cfg)
    if p is None:
        return None
    q = _quotes(con, i, cfg)
    px = q[1] if q else p * (1 + cfg["slip_pct"] / 100) + cfg["slip_ticks"] * cfg["tick"]
    return round_up(px, cfg["tick"])


def implied_vol(cp, s, k, t, price):
    """Black-Scholes vol (r = 0) by 60-step bisection; None when the price is at or below intrinsic."""
    intrinsic = max(0.0, s - k) if cp == "CE" else max(0.0, k - s)
    if t <= 0 or price is None or price <= intrinsic + 1e-9:
        return None
    lo, hi = 0.005, 5.0
    if bs(cp, s, k, t, hi) < price:
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        if bs(cp, s, k, t, mid) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


# ---------------------------------------------------------------------------------- calendar

def cycles(ds, cfg):
    """Monthly cycles: (expiry, entry index) or a skip reason. One entry per stock per expiry."""
    dates, out = ds["dates"], []
    for k, ex in enumerate(ds["expiries"]):
        prev = ds["expiries"][k - 1] if k > 0 else None
        win = [i for i, d in enumerate(dates) if (prev is None or d > prev) and d <= ex]
        if not win:
            continue
        cyc = {"symbol": ds["symbol"], "expiry": ex, "entry_i": None, "reason": None}
        if cfg["entry_rule"] == "after_expiry":
            if prev is None:
                cyc["reason"] = "no_prior_expiry_in_data"
            elif cfg["entry_delay"] >= len(win):
                cyc["reason"] = "entry_day_not_in_data"
            else:
                cyc["entry_i"] = win[int(cfg["entry_delay"])]
        else:
            cand = [i for i in win if days_between(dates[i], ex) <= cfg["entry_dte"]]
            if not cand:
                cyc["reason"] = "entry_day_not_in_data"
            elif prev is None and cand[0] == win[0] and days_between(dates[win[0]], ex) < cfg["entry_dte"]:
                cyc["reason"] = "cycle_starts_before_data"
            else:
                cyc["entry_i"] = cand[0]
        if cyc["entry_i"] is not None and days_between(dates[cyc["entry_i"]], ex) < cfg["min_dte"]:
            cyc["reason"], cyc["entry_i"] = "entry_too_close_to_expiry", None
        out.append(cyc)
    return out


# ---------------------------------------------------------------------------------- strike selection

def listed(ch, cp, i, cfg):
    return [k for k in ch["strikes"][cp] if leg_price(ch["con"].get(ckey(cp, k)), i, cfg) is not None]


def _outward(cp, a, b):
    """True when strike a is further out of the money than b."""
    return a > b if cp == "CE" else a < b


def pick_short(strikes, theo, cp, spot, rule):
    best = None
    if rule == "outward":
        c = [k for k in strikes if (k >= theo - EPS if cp == "CE" else k <= theo + EPS)]
        best = (min(c) if cp == "CE" else max(c)) if c else None
    elif rule == "inward":
        c = [k for k in strikes if (spot < k <= theo + EPS if cp == "CE" else theo - EPS <= k < spot)]
        best = (max(c) if cp == "CE" else min(c)) if c else None
    else:
        bd = None
        for k in strikes:
            d = abs(k - theo)
            if best is None or d < bd - EPS or (abs(d - bd) <= EPS and _outward(cp, k, best)):
                best, bd = k, d
    if best is None or (cp == "CE" and best <= spot) or (cp == "PE" and best >= spot):
        return None
    return best


def pick_wing(strikes, short_k, cp, width, authorized):
    """Exact strike `width` beyond the short strike; otherwise the nearest strike beyond it when authorized."""
    want = short_k + width if cp == "CE" else short_k - width
    for k in strikes:
        if abs(k - want) < 1e-6:
            return {"strike": k, "want": want, "note": "exact", "nearest": k}
    beyond = [k for k in strikes if _outward(cp, k, short_k)]
    near, nd = None, None
    for k in beyond:
        d = abs(k - want)
        if near is None or d < nd - EPS or (abs(d - nd) <= EPS and _outward(cp, k, near)):
            near, nd = k, d
    return {"strike": near if authorized and near is not None else None, "want": want,
            "note": "authorized_nearest" if authorized and near is not None else "unavailable", "nearest": near}


def month_key(ds, ex):
    return f"{ds['symbol']}:{ex[:7]}"


def build_entry(ds, cyc, cfg):
    """Strikes, quantities, fills, costs and initial margin at the entry close. Identical for both policies."""
    ent = {"symbol": ds["symbol"], "expiry": cyc["expiry"], "cycle": cyc["expiry"][:7], "status": "skipped",
           "reason": cyc["reason"], "flags": []}
    if cyc["entry_i"] is None:
        return ent
    i, ex = cyc["entry_i"], cyc["expiry"]
    ch = ds["chains"].get(ex)
    spot = ds["und"]["c"][i]
    ent.update(entry_i=i, entry_date=ds["dates"][i], dte_entry=days_between(ds["dates"][i], ex), entry_spot=spot)
    if spot is None:
        ent["reason"] = "no_underlying_price"
        return ent
    if ch is None or ch["lot"][i] is None:
        ent["reason"] = "expiry_not_listed"
        return ent
    lot = ch["lot"][i]
    ent["lot_size"] = lot
    theo = {"SC": spot * (1 + cfg["short_call_pct"] / 100), "SP": spot * (1 - cfg["short_put_pct"] / 100)}
    strikes = {cp: listed(ch, cp, i, cfg) for cp in ("CE", "PE")}
    sc = pick_short(strikes["CE"], theo["SC"], "CE", spot, cfg["strike_round"])
    sp = pick_short(strikes["PE"], theo["SP"], "PE", spot, cfg["strike_round"])
    ent["theo"] = theo
    if sc is None or sp is None:
        ent["reason"] = "no_otm_short_strike"
        ent["detail"] = {"SC": sc, "SP": sp}
        return ent
    auth = cfg["missing_wing"] == "nearest" or month_key(ds, ex) in cfg["wing_authorized"]
    wc = pick_wing(strikes["CE"], sc, "CE", cfg["wing_width"], auth)
    wp = pick_wing(strikes["PE"], sp, "PE", cfg["wing_width"], auth)
    ent["wings"] = {"LC": wc, "LP": wp}
    if wc["strike"] is None or wp["strike"] is None:
        ent["reason"] = "wing_unavailable"
        ent["month_key"] = month_key(ds, ex)
        return ent
    chosen = {"SC": sc, "LC": wc["strike"], "SP": sp, "LP": wp["strike"]}
    theo_k = {"SC": theo["SC"], "LC": wc["want"], "SP": theo["SP"], "LP": wp["want"]}
    legs = []
    for lid, cp, side, lk in LEGS:
        k = chosen[lid]
        con = ch["con"][ckey(cp, k)]
        legs.append({"id": lid, "cp": cp, "side": side, "lots": int(cfg[lk]), "qty": int(cfg[lk]) * lot,
                     "theo": theo_k[lid], "strike": k, "key": ckey(cp, k),
                     "wing_dist": abs(k - (sc if cp == "CE" else sp)) if side > 0 else None,
                     "note": (wc if lid == "LC" else wp)["note"] if side > 0 else "short"})
    ent["legs"] = legs
    # liquidity at entry
    for lg in legs:
        con = ch["con"][lg["key"]]
        v, oi, q = con["vol"][i], con["oi"][i], _quotes(con, i, cfg)
        if cfg["min_volume"] > 0 and v is not None and v < cfg["min_volume"]:
            ent["reason"], ent["detail"] = "illiquid", {"leg": lg["id"], "volume": v}
            return ent
        if cfg["min_oi"] > 0 and oi is not None and oi < cfg["min_oi"]:
            ent["reason"], ent["detail"] = "illiquid", {"leg": lg["id"], "oi": oi}
            return ent
        if q and cfg["max_spread_pct"] < 100:
            mid = (q[0] + q[1]) / 2
            if mid > 0 and 100 * (q[1] - q[0]) / mid > cfg["max_spread_pct"]:
                ent["reason"], ent["detail"] = "illiquid", {"leg": lg["id"], "spread_pct": 100 * (q[1] - q[0]) / mid}
                return ent
        if (cfg["min_volume"] > 0 and v is None) and "no_volume_data" not in ent["flags"]:
            ent["flags"].append("no_volume_data")
        if v is not None and v == 0 and "stale_entry_price" not in ent["flags"]:
            ent["flags"].append("stale_entry_price")
    # fills
    cash, costs = 0.0, 0.0
    for lg in legs:
        con = ch["con"][lg["key"]]
        if lg["side"] < 0:
            px = sell_px(con, i, cfg)
            cash += px * lg["qty"]
            c = fill_cost("SELL", px, lg["qty"], cfg)["total"]
        else:
            px = buy_px(con, i, cfg)
            cash -= px * lg["qty"]
            c = fill_cost("BUY", px, lg["qty"], cfg)["total"]
        lg["entry_px"] = px
        lg["entry_cost"] = c
        costs += c
    ent["entry_cash"], ent["entry_costs"] = cash, costs
    m = margin_at(ds, ch, legs, i, ex, cfg, ds["dates"][i])
    if m is None or m["total"] <= 0:
        ent["reason"] = "no_margin_input" if cfg["margin_mode"] == "fixed" else "no_margin_data"
        return ent
    ent["margin0"], ent["margin_detail"] = m["total"], m
    for lg, v in zip(legs, m.get("ivs") or [None] * 4):
        lg["entry_iv"] = v
    ent["target"] = cfg["target_pct_margin"] / 100 * m["total"]
    ent["allocated"] = m["total"] * (1 + cfg["capital_buffer_pct"] / 100) + max(0.0, costs - cash)
    ent["status"], ent["reason"] = "ready", None
    return ent


# ---------------------------------------------------------------------------------- margin

SCAN = ((0.0, 1), (0.0, -1), (1 / 3, 1), (1 / 3, -1), (-1 / 3, 1), (-1 / 3, -1), (2 / 3, 1), (2 / 3, -1),
        (-2 / 3, 1), (-2 / 3, -1), (1.0, 1), (1.0, -1), (-1.0, 1), (-1.0, -1))


def trading_days_left(ds, j, ex):
    return sum(1 for d in ds["dates"][j + 1:] if d <= ex)


def net_itm_shares(legs, s):
    """Shares delivered if exercised at spot s: + bought, - sold."""
    n = 0
    for lg in legs:
        itm = s > lg["strike"] if lg["cp"] == "CE" else s < lg["strike"]
        if itm:
            buy = (lg["cp"] == "CE") == (lg["side"] > 0)
            n += lg["qty"] if buy else -lg["qty"]
    return n


def model_margin(legs, s, t, ivs, cfg):
    """Approximate SPAN-style margin. NOT NSE SPAN: 16 price/vol scenarios revalued with Black-Scholes."""
    def value(sx, vm):
        return sum(lg["side"] * lg["qty"] * bs(lg["cp"], sx, lg["strike"], t, iv * vm) for lg, iv in zip(legs, ivs))
    base = value(s, 1.0)
    worst = 0.0
    for frac, vd in SCAN:
        loss = base - value(s * (1 + frac * cfg["scan_pct"] / 100), 1 + vd * cfg["vol_scan_pct"] / 100)
        worst = max(worst, loss)
    for frac in (2.0, -2.0):
        worst = max(worst, 0.35 * (base - value(s * (1 + frac * cfg["scan_pct"] / 100), 1.0)))
    short_qty = sum(lg["qty"] for lg in legs if lg["side"] < 0)
    exposure = cfg["exposure_pct"] / 100 * s * short_qty
    return worst, exposure


def margin_at(ds, ch, legs, j, ex, cfg, d):
    mode = cfg["margin_mode"]
    if mode == "fixed":
        v = (cfg["fixed_margin"] or {}).get(ds["symbol"])
        return {"total": float(v), "mode": "fixed"} if v else None
    if mode == "csv":
        v = (ds.get("margin") or {}).get(d)
        return {"total": float(v), "mode": "csv"} if v else None
    s = ds["und"]["c"][j]
    t = days_between(d, ex) / 365
    ivs = []
    for lg in legs:
        ivs.append(implied_vol(lg["cp"], s, lg["strike"], t, leg_price(ch["con"][lg["key"]], j, cfg)))
    have = [v for v in ivs if v is not None]
    fb = sum(have) / len(have) if have else cfg["iv_fallback"] / 100
    ivs = [v if v is not None else fb for v in ivs]
    scan, exposure = model_margin(legs, s, t, ivs, cfg)
    delivery = 0.0
    left = trading_days_left(ds, j, ex)
    if cfg["delivery_margin"] and left <= len(cfg["delivery_margin_sched"]):
        sched = cfg["delivery_margin_sched"]
        pct = sched[len(sched) - left] if left >= 1 else sched[-1]
        delivery = pct / 100 * (cfg["scan_pct"] + cfg["exposure_pct"]) / 100 * abs(net_itm_shares(legs, s)) * s
    return {"total": scan + exposure + delivery, "scan": scan, "exposure": exposure, "delivery": delivery,
            "ivs": ivs, "mode": "model"}


# ---------------------------------------------------------------------------------- simulation

def _mark(ch, legs, j, cfg):
    """(exit cash, exit costs, mid value) of closing every leg at day j, or None if a price is missing."""
    cash = cost = mid = 0.0
    for lg in legs:
        con = ch["con"][lg["key"]]
        p = leg_price(con, j, cfg)
        if p is None:
            return None
        if lg["side"] < 0:
            px = buy_px(con, j, cfg)
            cash -= px * lg["qty"]
            cost += fill_cost("BUY", px, lg["qty"], cfg)["total"]
            mid -= p * lg["qty"]
        else:
            px = sell_px(con, j, cfg)
            cash += px * lg["qty"]
            cost += fill_cost("SELL", px, lg["qty"], cfg)["total"]
            mid += p * lg["qty"]
    return cash, cost, mid


def _settle(ds, ent, legs, x, cfg, res):
    """Physical settlement at the expiry close x (EXPERIMENTAL). Net shares are sold or bought back at the next
    trading day's open; delivery charges and funding are configurable assumptions."""
    s = ds["und"]["c"][x]
    cash = charges = gross_deliv = 0.0
    n = 0
    for lg in legs:
        itm = s > lg["strike"] if lg["cp"] == "CE" else s < lg["strike"]
        lg["exit_px"] = max(0.0, s - lg["strike"]) if lg["cp"] == "CE" else max(0.0, lg["strike"] - s)
        if not itm:
            continue
        buy = (lg["cp"] == "CE") == (lg["side"] > 0)
        sh = lg["qty"] if buy else -lg["qty"]
        n += sh
        cash -= sh * lg["strike"]
        gross_deliv += abs(sh) * lg["strike"]
    rate = (cfg["delivery_stt_pct"] + cfg["delivery_other_pct"]) / 100
    charges = gross_deliv * rate
    nxt = x + 1 if x + 1 < len(ds["dates"]) and ds["und"]["o"][x + 1] is not None else None
    liq_cash = liq_px = 0.0
    if n != 0:
        o = ds["und"]["o"][nxt] if nxt is not None else s
        if nxt is None:
            res["flags"].append("no_next_day_price")
        liq_px = o * (1 - cfg["delivery_slip_pct"] / 100) if n > 0 else o * (1 + cfg["delivery_slip_pct"] / 100)
        liq_cash = n * liq_px
        charges += abs(n) * liq_px * rate
        if n < 0:
            res["flags"].append("short_delivery_risk")
    funding = cfg["funding_rate_pct"] / 100 * max(0.0, -cash) * cfg["funding_days"] / 365
    res["settlement"] = {"price": s, "net_shares": n, "gross_delivery_value": gross_deliv, "settle_cash": cash,
                         "liquidation_px": liq_px, "liquidation_cash": liq_cash, "delivery_charges": charges,
                         "funding": funding, "liquidation_date": ds["dates"][nxt] if nxt is not None else ds["dates"][x]}
    res["exit_cash"] = cash + liq_cash
    res["exit_costs"] = charges + funding
    return res


def simulate_cycle(ds, ent, cfg, policy):
    """Run one monthly position under policy 'A' or 'B'. ent comes from build_entry (shared by both)."""
    res = {k: v for k, v in ent.items() if k not in ("legs", "flags", "_mc")}
    res["policy"] = policy
    res["flags"] = list(ent["flags"])
    if ent["status"] != "ready":
        return res
    legs = [dict(lg) for lg in ent["legs"]]
    res["legs"] = legs
    ch = ds["chains"][ent["expiry"]]
    dates, ex, i = ds["dates"], ent["expiry"], ent["entry_i"]
    physical = policy == "B" and cfg["b_mode"] == "physical"
    exit_dte = cfg["a_exit_dte"] if policy == "A" else cfg["b_exit_dte"]
    max_loss = cfg["a_max_loss_pct"] if policy == "A" else cfg["b_max_loss_pct"]
    last = max(j for j, d in enumerate(dates) if d <= ex)
    sched = None
    if not physical:
        c = [j for j in range(i + 1, last + 1) if days_between(dates[j], ex) >= exit_dte]
        sched = c[-1] if c else min(i + 1, last)
    m0, target = ent["margin0"], ent["target"]
    path = []
    m_prev = m0
    first = _mark(ch, legs, i, cfg)
    path.append({"date": dates[i], "dte": ent["dte_entry"], "spot": ent["entry_spot"],
                 "net": ent["entry_cash"] + first[0] - ent["entry_costs"] - first[1],
                 "mid": ent["entry_cash"] + first[2] - ent["entry_costs"], "margin": m0})
    exit_j = reason = None
    pending_target = False
    for j in range(i + 1, last + 1):
        mk = _mark(ch, legs, j, cfg) if ds["und"]["c"][j] is not None else None
        d = dates[j]
        if mk is None:
            path.append({"date": d, "dte": days_between(d, ex), "spot": ds["und"]["c"][j], "net": None, "mid": None,
                         "margin": None})
            if "missing_price" not in res["flags"]:
                res["flags"].append("missing_price")
            if sched is not None and j >= sched and "exit_postponed" not in res["flags"]:
                res["flags"].append("exit_postponed")
            continue
        net = ent["entry_cash"] + mk[0] - ent["entry_costs"] - mk[1]
        mc = ent.setdefault("_mc", {})
        if j not in mc:
            mc[j] = margin_at(ds, ch, legs, j, ex, cfg, d)
        mg = mc[j]
        m_now = mg["total"] if mg else m_prev
        m_prev = m_now
        path.append({"date": d, "dte": days_between(d, ex), "spot": ds["und"]["c"][j], "net": net,
                     "mid": ent["entry_cash"] + mk[2] - ent["entry_costs"], "margin": m_now})
        if pending_target:
            exit_j, reason = j, "target"
            break
        if target > 0 and net >= target - EPS:
            if cfg["target_exec"] == "same_close" or j == last:
                exit_j, reason = j, "target"
                if cfg["target_exec"] == "next_close":
                    res["flags"].append("target_next_close_unavailable")
                break
            pending_target = True
            continue
        if max_loss > 0 and net <= -max_loss / 100 * m0 + EPS:
            exit_j, reason = j, "max_loss"
            break
        if sched is not None and j >= sched:
            exit_j, reason = j, "scheduled"
            break
        if physical and d == ex:
            break
    if exit_j is not None:
        mk = _mark(ch, legs, exit_j, cfg)
        for lg in legs:
            con = ch["con"][lg["key"]]
            lg["exit_px"] = buy_px(con, exit_j, cfg) if lg["side"] < 0 else sell_px(con, exit_j, cfg)
        res["exit_cash"], res["exit_costs"] = mk[0], mk[1]
        res["exit_i"], res["exit_date"], res["exit_reason"] = exit_j, dates[exit_j], reason
    elif dates[last] == ex and ds["und"]["c"][last] is not None:
        _settle(ds, ent, legs, last, cfg, res)
        res["exit_i"], res["exit_date"], res["exit_reason"] = last, ex, "expiry_settlement"
        if not physical:
            res["flags"].append("forced_expiry_settlement")
    else:
        res["status"], res["reason"] = "excluded", "data_ends_before_exit"
        res["path"] = path
        return res
    res["status"] = "traded"
    res["path"] = path
    res["gross"] = ent["entry_cash"] + res["exit_cash"]
    res["costs"] = ent["entry_costs"] + res["exit_costs"]
    res["net"] = res["gross"] - res["costs"]
    res["days_held"] = days_between(ent["entry_date"], res["exit_date"])
    res["tdays_held"] = res["exit_i"] - i
    res["days_to_target"] = res["days_held"] if res["exit_reason"] == "target" else None
    nets = [p["net"] for p in path if p["net"] is not None]
    res["mae"] = min(0.0, min(nets))
    res["mfe"] = max(0.0, max(nets))
    ms = [p["margin"] for p in path if p["margin"] is not None]
    res["margin_max"] = max(ms)
    res["margin_change_pct"] = 100 * (max(ms) / m0 - 1)
    res["roim"] = 100 * res["net"] / m0
    res["roac"] = 100 * res["net"] / ent["allocated"]
    se = ds["und"]["c"][res["exit_i"]]
    n_sh = net_itm_shares(legs, se)
    res["phys"] = {"itm_legs": sum(1 for lg in legs if (se > lg["strike"] if lg["cp"] == "CE" else se < lg["strike"])),
                   "net_shares": n_sh, "notional": abs(n_sh) * se, "spot": se}
    return res


def run_fourleg(datasets, cfg):
    """Both policies on identical entries. Returns results, per-policy metrics and the A-vs-B comparison."""
    A, B = [], []
    for ds in datasets:
        if ds["symbol"] not in cfg["symbols"]:
            continue
        for cyc in cycles(ds, cfg):
            ent = build_entry(ds, cyc, cfg)
            A.append(simulate_cycle(ds, ent, cfg, "A"))
            B.append(simulate_cycle(ds, ent, cfg, "B"))
    return {"config": cfg, "A": A, "B": B, "metrics": {"A": fl_metrics(A), "B": fl_metrics(B)},
            "comparison": fl_compare(A, B, cfg)}


# ---------------------------------------------------------------------------------- payoff

def payoff(legs, entry_cash, costs, spots):
    """Expiry payoff (rupees, net of the given costs) of the complete position at each underlying price."""
    out = []
    for s in spots:
        v = entry_cash - costs
        for lg in legs:
            intr = max(0.0, s - lg["strike"]) if lg["cp"] == "CE" else max(0.0, lg["strike"] - s)
            v += lg["side"] * lg["qty"] * intr
        out.append(v)
    return out


def payoff_mtm(legs, entry_cash, costs, spots, t, ivs):
    """Black-Scholes value before expiry (t years left, per-leg implied vols) at each underlying price."""
    out = []
    for s in spots:
        v = entry_cash - costs
        for lg, iv in zip(legs, ivs):
            v += lg["side"] * lg["qty"] * bs(lg["cp"], s, lg["strike"], t, iv)
        out.append(v)
    return out


def breakevens(legs, entry_cash, costs):
    """Underlying prices where the expiry payoff crosses zero (piecewise linear between strikes)."""
    ks = sorted({lg["strike"] for lg in legs})
    lo, hi = ks[0] * 0.5, ks[-1] * 1.5
    pts = [lo] + ks + [hi]
    vals = payoff(legs, entry_cash, costs, pts)
    out = []
    for a, b, va, vb in zip(pts, pts[1:], vals, vals[1:]):
        if va == 0:
            out.append(a)
        elif va * vb < 0:
            out.append(a + (b - a) * va / (va - vb))
    return out


def structure_summary(legs, entry_cash, costs):
    """Expiry payoff at the strikes and in the tails: the shape the 3:5 quantities create."""
    ks = sorted({lg["strike"] for lg in legs})
    at = dict(zip(ks, payoff(legs, entry_cash, costs, ks)))
    up = sum(lg["side"] * lg["qty"] for lg in legs if lg["cp"] == "CE")
    dn = sum(lg["side"] * lg["qty"] for lg in legs if lg["cp"] == "PE")
    return {"at_strikes": at, "max_loss_at_strikes": min(at.values()), "upside_slope": up, "downside_slope": dn,
            "breakevens": breakevens(legs, entry_cash, costs)}


# ---------------------------------------------------------------------------------- metrics

def _equity(traded):
    """Daily portfolio equity: realised net of closed positions plus executable MTM of open ones."""
    dates = sorted({p["date"] for r in traded for p in r["path"]} | {r["exit_date"] for r in traded})
    series = []
    for r in traded:
        mp = {p["date"]: p["net"] for p in r["path"] if p["net"] is not None}
        series.append((r["entry_date"], r["exit_date"], mp, r["net"]))
    curve, last = [], [0.0] * len(series)
    peak, dd = 0.0, 0.0
    for d in dates:
        tot = 0.0
        for n, (a, b, mp, final) in enumerate(series):
            if d < a:
                v = 0.0
            elif d >= b:
                v = final
            else:
                v = mp.get(d, last[n])
            last[n] = v
            tot += v
        peak = max(peak, tot)
        dd = min(dd, tot - peak)
        curve.append({"date": d, "equity": tot, "dd": tot - peak})
    return curve, dd


def fl_metrics(results):
    traded = [r for r in results if r["status"] == "traded"]
    m = OrderedDict()
    m["cycles"] = len(results)
    m["traded"] = len(traded)
    m["skipped"] = dict(Counter(r["reason"] for r in results if r["status"] == "skipped"))
    m["excluded"] = dict(Counter(r["reason"] for r in results if r["status"] == "excluded"))
    if not traded:
        m["warning"] = "no traded months"
        return m
    n = len(traded)
    nets = [r["net"] for r in traded]
    mean = sum(nets) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in nets) / (n - 1)) if n > 1 else 0.0
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    hits = [r for r in traded if r["exit_reason"] == "target"]
    gross_profit = sum(r["gross"] for r in traded if r["gross"] > 0)
    costs = sum(r["costs"] for r in traded)
    m.update({
        "net_pnl": sum(nets), "gross_pnl": sum(r["gross"] for r in traded), "costs": costs,
        "avg_net": mean, "median_net": _pct(sorted(nets), 50), "sd_net": sd,
        "t_stat": mean / (sd / math.sqrt(n)) if sd > 0 else None,
        "ci95": [mean - 1.96 * sd / math.sqrt(n), mean + 1.96 * sd / math.sqrt(n)] if n > 1 else None,
        "win_rate": 100 * len(wins) / n,
        "profit_factor": sum(wins) / -sum(losses) if losses and sum(losses) < 0 else None,
        "largest_win": max(nets), "largest_loss": min(nets),
        "pct_target": 100 * len(hits) / n,
        "avg_days_to_target": sum(r["days_to_target"] for r in hits) / len(hits) if hits else None,
        "avg_days_held": sum(r["days_held"] for r in traded) / n,
        "avg_roim_pct": sum(r["roim"] for r in traded) / n,
        "total_roim_pct": 100 * sum(nets) / sum(r["margin0"] for r in traded),
        "avg_roac_pct": sum(r["roac"] for r in traded) / n,
        "total_roac_pct": 100 * sum(nets) / sum(r["allocated"] for r in traded),
        "avg_margin0": sum(r["margin0"] for r in traded) / n,
        "max_adverse_mtm": min(r["mae"] for r in traded),
        "avg_adverse_mtm": sum(r["mae"] for r in traded) / n,
        "avg_margin_change_pct": sum(r["margin_change_pct"] for r in traded) / n,
        "max_margin_change_pct": max(r["margin_change_pct"] for r in traded),
        "costs_pct_of_gross_profit": 100 * costs / gross_profit if gross_profit > 0 else None,
        "exit_reasons": dict(Counter(r["exit_reason"] for r in traded)),
        "pct_itm_at_exit": 100 * sum(1 for r in traded if r["phys"]["itm_legs"] > 0) / n,
        "max_deliverable_notional": max(r["phys"]["notional"] for r in traded),
        "settled_physically": sum(1 for r in traded if r["exit_reason"] == "expiry_settlement"),
        "short_delivery_months": sum(1 for r in traded if "short_delivery_risk" in r["flags"]),
        "flags": dict(Counter(f for r in traded for f in r["flags"])),
    })
    curve, dd = _equity(traded)
    m["max_drawdown"] = dd
    m["equity_curve"] = curve
    monthly = OrderedDict()
    for r in sorted(traded, key=lambda r: r["cycle"]):
        monthly[r["cycle"]] = monthly.get(r["cycle"], 0.0) + r["net"]
    mv = list(monthly.values())
    m["monthly"] = monthly
    m["months"] = len(mv)
    m["avg_month_net"] = sum(mv) / len(mv)
    m["pct_positive_months"] = 100 * sum(1 for x in mv if x > 0) / len(mv)
    if len(mv) > 1:
        mm = m["avg_month_net"]
        msd = math.sqrt(sum((x - mm) ** 2 for x in mv) / (len(mv) - 1))
        m["month_t_stat"] = mm / (msd / math.sqrt(len(mv))) if msd > 0 else None
    else:
        m["month_t_stat"] = None
    by = OrderedDict()
    for r in traded:
        b = by.setdefault(r["symbol"], {"traded": 0, "net": 0.0, "hits": 0, "margin": 0.0, "worst": 0.0})
        b["traded"] += 1
        b["net"] += r["net"]
        b["hits"] += r["exit_reason"] == "target"
        b["margin"] += r["margin0"]
        b["worst"] = min(b["worst"], r["net"])
    for b in by.values():
        b["pct_target"] = 100 * b["hits"] / b["traded"]
        b["roim_pct"] = 100 * b["net"] / b["margin"]
    m["by_symbol"] = by
    m["tail_note"] = ("adequate" if n >= 60 else f"only {n} traded months; averages and tails are indicative")
    return m


def fl_compare(A, B, cfg):
    """Policy B minus Policy A on the same entries."""
    pairs = [(a, b) for a, b in zip(A, B) if a["status"] == "traded" and b["status"] == "traded"]
    out = OrderedDict()
    out["pairs"] = len(pairs)
    if not pairs:
        return out
    inc = [b["net"] - a["net"] for a, b in pairs]
    n = len(inc)
    mean = sum(inc) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in inc) / (n - 1)) if n > 1 else 0.0
    out.update({"incremental_total": sum(inc), "incremental_mean": mean,
                "incremental_ci95": [mean - 1.96 * sd / math.sqrt(n), mean + 1.96 * sd / math.sqrt(n)] if n > 1 else None,
                "pct_b_better": 100 * sum(1 for x in inc if x > 0) / n})
    held = [(a, b) for a, b in pairs if a["exit_reason"] == "scheduled"]
    out["held_beyond_schedule"] = len(held)
    if held:
        rows = []
        for a, b in held:
            extra = days_between(a["exit_date"], b["exit_date"])
            after = [p["net"] for p in b["path"] if p["date"] > a["exit_date"] and p["net"] is not None]
            cap = a["allocated"] * cfg["capital_cost_pct"] / 100 * max(0, extra) / 365
            rows.append({"symbol": a["symbol"], "cycle": a["cycle"], "a_net": a["net"], "b_net": b["net"],
                         "incremental": b["net"] - a["net"], "extra_days": extra, "capital_cost": cap,
                         "b_reason": b["exit_reason"], "worst_after": min(after) if after else None,
                         "extra_margin_pct": 100 * (max([p["margin"] for p in b["path"] if p["margin"] is not None]) / a["margin0"] - 1)})
        hi = [r["incremental"] for r in rows]
        out.update({
            "held_incremental_mean": sum(hi) / len(hi), "held_incremental_median": _pct(sorted(hi), 50),
            "held_pct_helped": 100 * sum(1 for x in hi if x > 0) / len(hi), "held_worst": min(hi),
            "held_best": max(hi), "held_extra_days_avg": sum(r["extra_days"] for r in rows) / len(rows),
            "held_capital_cost": sum(r["capital_cost"] for r in rows),
            "held_incremental_after_capital": sum(hi) - sum(r["capital_cost"] for r in rows),
            "held_worst_mtm_after_a_exit": min((r["worst_after"] for r in rows if r["worst_after"] is not None), default=None),
            "held_rows": rows,
        })
    return out


def split_metrics(results, frac=0.6):
    """Metrics for the earlier and later parts of the sample, split by entry date. No parameters are fitted, so this
    is a stability check; it is out-of-sample only for choices made on the earlier part alone."""
    traded = sorted([r for r in results if r["status"] == "traded"], key=lambda r: r["entry_date"])
    if len(traded) < 4:
        return None
    dates = sorted({r["entry_date"] for r in traded})
    cut = dates[min(len(dates) - 1, int(len(dates) * frac))]
    early = [r for r in traded if r["entry_date"] < cut]
    late = [r for r in traded if r["entry_date"] >= cut]
    return {"split_date": cut, "early": fl_metrics(early), "late": fl_metrics(late)}


# ---------------------------------------------------------------------------------- experiments

FL_SWEEPS = {
    "ratio": ("Long-to-short ratio (4 short lots per side)",
              [{"short_call_lots": 4, "short_put_lots": 4, "long_call_lots": ratio_lots(4, r), "long_put_lots": ratio_lots(4, r)}
               for r in RATIOS] + [{}]),
    "short_pct": ("Short strike distance %", [{"short_call_pct": v, "short_put_pct": v} for v in (3.0, 4.0, 5.0, 6.0, 7.0, 8.0)]),
    "target": ("Target % of initial margin", [{"target_pct_margin": v} for v in (0.0, 5.0, 10.0, 15.0, 20.0)]),
    "a_exit": ("Policy A exit, days before expiry", [{"a_exit_dte": v} for v in (3, 5, 7, 10, 14)]),
    "slippage": ("Slippage % of price (quotes off)", [{"use_quotes": False, "slip_pct": v} for v in (0.5, 1.0, 1.5, 2.0, 3.0, 5.0)]),
    "wing": ("Wing width ₹ (the spec fixes ₹50; for context only)", [{"wing_width": v} for v in (20.0, 50.0, 100.0)]),
}
SWEEP_KEYS = ("traded", "net_pnl", "avg_net", "pct_target", "total_roim_pct", "max_drawdown", "max_adverse_mtm", "win_rate")


def fl_sweep(datasets, name, base_overrides=None):
    title, variants = FL_SWEEPS[name]
    rows = []
    for ov in variants:
        cfg = make_fl_config({**(base_overrides or {}), **ov})
        out = run_fourleg(datasets, cfg)
        row = {"overrides": ov, "label": sweep_label(name, ov)}
        for pol in ("A", "B"):
            mt = out["metrics"][pol]
            row[pol] = {k: mt.get(k) for k in SWEEP_KEYS}
        rows.append(row)
    return {"name": name, "title": title, "rows": rows, "configs_tested": len(variants)}


def sweep_label(name, ov):
    if not ov:
        return "Baseline 3 short / 5 long (1.67×)"
    if name == "ratio":
        return f"{ov['short_call_lots']} short / {ov['long_call_lots']} long ({ov['long_call_lots'] / ov['short_call_lots']:.2f}×)"
    return ", ".join(f"{k}={kstr(v) if isinstance(v, float) else v}" for k, v in ov.items())
