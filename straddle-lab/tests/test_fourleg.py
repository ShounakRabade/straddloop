"""Strategy 3 (four-leg stock options) rule tests on hand-built daily datasets with exactly known prices."""
import math
import os
import tempfile
from datetime import date, timedelta

import pytest

from straddle_lab import make_config
from straddle_lab.costs import fill_cost
from straddle_lab.fourleg import (breakevens, build_entry, cycles, make_fl_config, payoff, ratio_lots, run_fourleg,
                                  simulate_cycle, structure_summary)
from straddle_lab.fourleg_data import ckey, generate_fl, load_fourleg, write_fourleg_csv

FREE = {"use_quotes": False, "slip_pct": 0.0, "slip_ticks": 0, "brokerage_per_order": 0.0, "stt_sell_pct": 0.0,
        "exch_pct": 0.0, "sebi_pct": 0.0, "stamp_buy_pct": 0.0, "gst_pct": 0.0, "symbols": ["TEST"],
        "margin_mode": "fixed", "fixed_margin": {"TEST": 200000.0}, "min_volume": 0,
        "a_max_loss_pct": 0.0, "b_max_loss_pct": 0.0}


def cfg(**ov):
    return make_fl_config({**FREE, **ov})


def weekdays(n, start="2099-01-01"):
    d, out = date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def make_ds(price, n=25, spot=1000.0, step=10.0, lo=800.0, hi=1200.0, lot=500, spots=None, vol=100.0, skip=()):
    """Previous expiry on day 1, traded expiry on the last day. price(cp, k, j) gives each close."""
    dates = weekdays(n)
    prev, ex = dates[1], dates[-1]
    strikes = []
    k = lo
    while k <= hi + 1e-9:
        if k not in skip:
            strikes.append(k)
        k += step
    und_c = spots or [spot] * n
    con = {}
    for cp in ("CE", "PE"):
        for k in strikes:
            c = [price(cp, k, j) for j in range(n)]
            con[ckey(cp, k)] = {"o": list(c), "h": list(c), "l": list(c), "c": c, "s": list(c),
                                "bid": [None] * n, "ask": [None] * n, "vol": [vol] * n, "oi": [1000.0] * n}
    return {"symbol": "TEST", "source": "test", "dates": dates,
            "und": {"o": list(und_c), "h": list(und_c), "l": list(und_c), "c": list(und_c)},
            "expiries": [prev, ex],
            "chains": {prev: {"lot": [lot, lot] + [None] * (n - 2), "strikes": {"CE": [], "PE": []}, "con": {}},
                       ex: {"lot": [lot] * n, "strikes": {"CE": list(strikes), "PE": list(strikes)}, "con": con}},
            "margin": None}


def flat(cp, k, j, s=1000.0):
    """OTM premium falls 1 rupee per 10 strike points from 30 at the money (floor 0.5)."""
    d = (k - s) if cp == "CE" else (s - k)
    return max(0.5, 30 - d / 10) if d >= 0 else 30 - d / 10 + abs(d)


def steep(cp, k, j, s=1000.0):
    """OTM premium 30·exp(-d/25): short strikes ≈ 4.05, wings ≈ 0.55, so the 3:5 structure opens for a credit."""
    d = (k - s) if cp == "CE" else (s - k)
    return round(30 * math.exp(-d / 25), 2) if d >= 0 else round(30 - d, 2)


def decay(rate):
    """Premiums shrink by `rate` per day after entry (day 2)."""
    return lambda cp, k, j: max(0.05, round(steep(cp, k, j) * max(0.0, 1 - rate * max(0, j - 2)), 2))


def entry(ds, c):
    cyc = [x for x in cycles(ds, c) if x["expiry"] == ds["expiries"][-1]][0]
    return build_entry(ds, cyc, c)


# ------------------------------------------------------------------------- strikes and quantities

def test_baseline_strikes_and_quantities_match_the_spec_example():
    ds = make_ds(flat)
    e = entry(ds, cfg())
    legs = {lg["id"]: lg for lg in e["legs"]}
    assert e["entry_date"] == ds["dates"][2]           # first trading day after the previous expiry
    assert (legs["SC"]["strike"], legs["LC"]["strike"], legs["SP"]["strike"], legs["LP"]["strike"]) == (1050, 1100, 950, 900)
    assert (legs["SC"]["qty"], legs["LC"]["qty"], legs["SP"]["qty"], legs["LP"]["qty"]) == (1500, 2500, 1500, 2500)
    assert legs["SC"]["theo"] == pytest.approx(1050) and legs["SP"]["theo"] == pytest.approx(950)
    assert legs["LC"]["wing_dist"] == 50 and legs["LP"]["wing_dist"] == 50


def test_wing_is_fifty_rupees_from_the_actual_short_strike_not_the_theoretical_one():
    ds = make_ds(lambda cp, k, j: flat(cp, k, j, 1010.0), spot=1010.0, step=25.0, lo=750.0, hi=1250.0)
    e = entry(ds, cfg())
    legs = {lg["id"]: lg for lg in e["legs"]}
    assert legs["SC"]["theo"] == pytest.approx(1060.5) and legs["SC"]["strike"] == 1050   # nearest listed
    assert legs["LC"]["strike"] == 1100 and legs["LC"]["theo"] == 1100                  # 1050 + 50, not 1060.5 + 50
    assert legs["SP"]["theo"] == pytest.approx(959.5) and legs["SP"]["strike"] == 950
    assert legs["LP"]["strike"] == 900


def test_unlisted_wing_skips_the_month_unless_authorized():
    ds = make_ds(flat, step=20.0, lo=800.0, hi=1200.0)       # 1060 + 50 = 1110 is not on a 20-point grid
    e = entry(ds, cfg())
    assert e["status"] == "skipped" and e["reason"] == "wing_unavailable"
    assert e["wings"]["LC"]["want"] == 1110 and e["wings"]["LC"]["nearest"] == 1120     # tie 1100/1120 goes outward
    assert e["month_key"] == "TEST:" + ds["expiries"][-1][:7]
    # authorize this month only
    e2 = entry(ds, cfg(wing_authorized=[e["month_key"]]))
    legs = {lg["id"]: lg for lg in e2["legs"]}
    assert e2["status"] == "ready" and legs["LC"]["strike"] == 1120 and legs["LC"]["wing_dist"] == 60
    assert legs["LC"]["note"] == "authorized_nearest" and legs["LP"]["note"] == "authorized_nearest"
    # or globally
    assert entry(ds, cfg(missing_wing="nearest"))["status"] == "ready"


def test_strike_rounding_rules():
    ds = make_ds(lambda cp, k, j: flat(cp, k, j, 1004.0), spot=1004.0, step=10.0)   # theo 1054.2 / 953.8
    pick = lambda rule: {lg["id"]: lg["strike"] for lg in entry(ds, cfg(strike_round=rule))["legs"]}
    assert pick("nearest")["SC"] == 1050 and pick("nearest")["SP"] == 950
    assert pick("outward")["SC"] == 1060 and pick("outward")["SP"] == 950
    assert pick("inward")["SC"] == 1050 and pick("inward")["SP"] == 960
    assert pick("outward")["LC"] == 1110 and pick("inward")["LP"] == 910


def test_ratio_lots_rounding_and_independent_quantities():
    assert [ratio_lots(4, r) for r in (1.0, 1.25, 1.5, 1.75, 2.0)] == [4, 5, 6, 7, 8]
    assert ratio_lots(3, 1.25) == 4 and ratio_lots(3, 1.75) == 5
    e = entry(make_ds(flat), cfg(short_call_lots=2, long_call_lots=7, short_put_lots=4, long_put_lots=4))
    assert [lg["lots"] for lg in e["legs"]] == [2, 7, 4, 4]
    with pytest.raises(ValueError):
        cfg(long_call_lots=0)


# ------------------------------------------------------------------------- payoff

def test_expiry_payoff_uses_actual_quantities_and_is_not_an_iron_condor():
    legs = [{"cp": "CE", "side": -1, "qty": 3, "strike": 1050}, {"cp": "CE", "side": 1, "qty": 5, "strike": 1100},
            {"cp": "PE", "side": -1, "qty": 3, "strike": 950}, {"cp": "PE", "side": 1, "qty": 5, "strike": 900}]
    credit, costs = 20.0, 2.0
    v = payoff(legs, credit, costs, [1000, 1050, 1100, 1200, 900, 800])
    assert v == [18, 18, 18 - 150, 18 - 150 + 200, 18 - 150, 18 - 150 + 200]
    s = structure_summary(legs, credit, costs)
    assert s["upside_slope"] == 2 and s["downside_slope"] == 2 and s["max_loss_at_strikes"] == -132
    be = breakevens(legs, credit, costs)
    assert len(be) == 4
    assert be[1] == pytest.approx(950 - 18 / 3) and be[2] == pytest.approx(1050 + 18 / 3)
    assert be[3] == pytest.approx(1100 + 132 / 2)


# ------------------------------------------------------------------------- target and exits

def test_target_is_ten_percent_of_initial_margin_net_of_costs():
    c = cfg(fixed_margin={"TEST": 50000.0})
    ds = make_ds(decay(0.08))
    e = entry(ds, c)
    assert e["margin0"] == 50000 and e["target"] == pytest.approx(5000)
    r = simulate_cycle(ds, e, c, "A")
    assert r["exit_reason"] == "target"
    assert r["net"] >= 5000
    prev = [p for p in r["path"] if p["date"] < r["exit_date"] and p["date"] > r["entry_date"]]
    assert prev and all(p["net"] < 5000 for p in prev)
    assert r["days_to_target"] == (date.fromisoformat(r["exit_date"]) - date.fromisoformat(r["entry_date"])).days


def test_costs_can_keep_a_gross_target_from_counting():
    ds = make_ds(decay(0.08))
    c0 = cfg(fixed_margin={"TEST": 50000.0})
    free = simulate_cycle(ds, entry(ds, c0), c0, "A")
    j = free["exit_i"]
    assert free["exit_reason"] == "target"
    costly = cfg(fixed_margin={"TEST": 50000.0}, brokerage_per_order=250.0)
    r = simulate_cycle(ds, entry(ds, costly), costly, "A")
    assert r["exit_i"] > j or r["exit_reason"] != "target"
    assert r["net"] == pytest.approx(r["gross"] - r["costs"])


def test_target_fixed_at_entry_margin_even_when_margin_changes():
    ds = make_ds(decay(0.08))
    ds["margin"] = {d: 40000.0 + 20000.0 * k for k, d in enumerate(ds["dates"])}
    c = cfg(margin_mode="csv")
    e = entry(ds, c)
    assert e["margin0"] == 80000.0 and e["target"] == pytest.approx(8000)
    r = simulate_cycle(ds, e, c, "A")
    assert r["margin_change_pct"] > 0
    assert r["exit_reason"] == "target" and r["net"] >= 8000
    assert r["net"] < 0.1 * r["margin_max"]          # a target that floated with margin would not have been met


def test_policy_a_scheduled_exit_and_policy_b_holds_closer_with_identical_entries():
    c = cfg(target_pct_margin=0.0)
    ds = make_ds(flat)
    e = entry(ds, c)
    a, b = simulate_cycle(ds, e, c, "A"), simulate_cycle(ds, e, c, "B")
    ex = ds["expiries"][-1]
    dte = lambda d: (date.fromisoformat(ex) - date.fromisoformat(d)).days
    assert a["exit_reason"] == b["exit_reason"] == "scheduled"
    assert dte(a["exit_date"]) >= 7 and dte(ds["dates"][a["exit_i"] + 1]) < 7
    assert dte(b["exit_date"]) >= 1 and ds["dates"][b["exit_i"] + 1] == ex
    assert [lg["entry_px"] for lg in a["legs"]] == [lg["entry_px"] for lg in b["legs"]]


def test_max_loss_threshold_is_independent_per_policy():
    rally = lambda cp, k, j: flat(cp, k, j, 1000.0 + (30.0 * (j - 2) if j > 2 else 0.0))
    spots = [1000.0 + (30.0 * (j - 2) if j > 2 else 0.0) for j in range(25)]
    ds = make_ds(rally, spots=spots, lo=600.0, hi=1800.0)
    c = cfg(target_pct_margin=0.0, a_max_loss_pct=10.0, b_max_loss_pct=0.0)
    e = entry(ds, c)
    a, b = simulate_cycle(ds, e, c, "A"), simulate_cycle(ds, e, c, "B")
    assert a["exit_reason"] == "max_loss" and a["net"] <= -20000
    assert b["exit_reason"] == "scheduled"


def test_next_close_target_execution():
    ds = make_ds(decay(0.08))
    c0 = cfg(fixed_margin={"TEST": 50000.0})
    same = simulate_cycle(ds, entry(ds, c0), c0, "A")
    c = cfg(fixed_margin={"TEST": 50000.0}, target_exec="next_close")
    nxt = simulate_cycle(ds, entry(ds, c), c, "A")
    assert nxt["exit_reason"] == "target" and nxt["exit_i"] == same["exit_i"] + 1


def test_missing_price_postpones_the_scheduled_exit():
    c = cfg(target_pct_margin=0.0)
    ds = make_ds(flat)
    a0 = simulate_cycle(ds, entry(ds, c), c, "A")
    ds["chains"][ds["expiries"][-1]]["con"]["CE:1100"]["c"][a0["exit_i"]] = None
    a = simulate_cycle(ds, entry(ds, c), c, "A")
    assert a["exit_i"] == a0["exit_i"] + 1 and "exit_postponed" in a["flags"]


def test_physical_settlement_mode_delivers_net_shares():
    spots = [1000.0] * 24 + [1070.0, 1080.0]               # expiry close 1070: short call 1050 ITM, long 1100 OTM
    n = 26
    ds = make_ds(flat, n=n, spots=spots)
    ex = ds["expiries"][-1]
    # add a trading day after expiry for the liquidation open
    c = cfg(target_pct_margin=0.0, b_mode="physical", delivery_stt_pct=0.1, delivery_other_pct=0.0,
            delivery_slip_pct=0.0, funding_rate_pct=0.0)
    ds["expiries"][-1] = ds["dates"][-2]
    ds["chains"] = {ds["expiries"][0]: ds["chains"][ds["expiries"][0]], ds["dates"][-2]: ds["chains"][ex]}
    ds["chains"][ds["dates"][-2]]["lot"][-1] = None
    e = entry(ds, c)
    b = simulate_cycle(ds, e, c, "B")
    st = b["settlement"]
    assert b["exit_reason"] == "expiry_settlement" and st["price"] == 1070.0
    assert st["net_shares"] == -1500 and "short_delivery_risk" in b["flags"]
    assert st["settle_cash"] == pytest.approx(1500 * 1050)
    assert st["liquidation_cash"] == pytest.approx(-1500 * 1080.0)
    assert st["delivery_charges"] == pytest.approx(0.001 * (1500 * 1050 + 1500 * 1080))
    assert b["net"] == pytest.approx(e["entry_cash"] + 1500 * 1050 - 1500 * 1080 - st["delivery_charges"])


# ------------------------------------------------------------------------- calendar, liquidity, costs

def test_entry_calendar_rules():
    ds = make_ds(flat, n=30)
    ex = ds["expiries"][-1]
    assert entry(ds, cfg(entry_delay=2))["entry_date"] == ds["dates"][4]
    e = entry(ds, cfg(entry_rule="dte", entry_dte=30))
    assert (date.fromisoformat(ex) - date.fromisoformat(e["entry_date"])).days <= 30
    sk = entry(ds, cfg(entry_delay=20))
    assert sk["status"] == "skipped" and sk["reason"] == "entry_too_close_to_expiry"
    first = cycles(ds, cfg())[0]
    assert first["reason"] == "no_prior_expiry_in_data"


def test_liquidity_filter_skips_illiquid_legs():
    ds = make_ds(flat, vol=0.0)
    e = entry(ds, cfg(min_volume=1))
    assert e["status"] == "skipped" and e["reason"] == "illiquid"
    assert entry(ds, cfg(min_volume=0))["status"] == "ready"


def test_costs_reconcile_and_exit_net_equals_path_mark():
    c = make_fl_config({**FREE, "use_quotes": False, "slip_pct": 1.5, "slip_ticks": 1, "brokerage_per_order": 20.0,
                        "stt_sell_pct": 0.1, "exch_pct": 0.03503, "sebi_pct": 0.0001, "stamp_buy_pct": 0.003, "gst_pct": 18.0,
                        "target_pct_margin": 0.0})
    ds = make_ds(flat)
    e = entry(ds, c)
    exp_costs = sum(fill_cost("SELL" if lg["side"] < 0 else "BUY", lg["entry_px"], lg["qty"], c)["total"] for lg in e["legs"])
    assert e["entry_costs"] == pytest.approx(exp_costs)
    sc = [lg for lg in e["legs"] if lg["id"] == "SC"][0]
    assert sc["entry_px"] == math.floor((25.0 * 0.985 - 0.05) * 20 + 1e-9) / 20     # sell below close, tick down
    r = simulate_cycle(ds, e, c, "A")
    assert r["net"] == pytest.approx(r["gross"] - r["costs"])
    assert [p for p in r["path"] if p["date"] == r["exit_date"]][0]["net"] == pytest.approx(r["net"])


def test_no_look_ahead_in_entry():
    ds = make_ds(flat)
    e1 = entry(ds, cfg())
    for con in ds["chains"][ds["expiries"][-1]]["con"].values():
        for j in range(3, 25):
            con["c"][j] = 999.0
    ds["und"]["c"][3:] = [1500.0] * 22
    e2 = entry(ds, cfg())
    assert [(lg["strike"], lg["entry_px"]) for lg in e1["legs"]] == [(lg["strike"], lg["entry_px"]) for lg in e2["legs"]]


def test_model_margin_and_delivery_margin_in_expiry_week():
    spots = [1000.0] * 20 + [1075.0] * 5
    ds = make_ds(lambda cp, k, j: flat(cp, k, j, spots[j]), spots=spots)
    c = cfg(margin_mode="model", target_pct_margin=0.0, b_exit_dte=1)
    e = entry(ds, c)
    md = e["margin_detail"]
    assert md["total"] == pytest.approx(md["scan"] + md["exposure"]) and md["delivery"] == 0
    assert md["exposure"] == pytest.approx(0.035 * 1000 * 3000)
    b = simulate_cycle(ds, e, c, "B")
    late = [p for p in b["path"] if p["date"] >= ds["dates"][21]]
    assert b["margin_max"] > e["margin0"] and late


# ------------------------------------------------------------------------- isolation and data

def test_configs_are_isolated_from_the_other_strategies():
    with pytest.raises(KeyError):
        make_fl_config({"sl_pct": 30})
    with pytest.raises(KeyError):
        make_config({"wing_width": 50})
    with pytest.raises(ValueError):
        make_fl_config({"min_dte": 5})


def test_csv_round_trip_reproduces_the_run():
    ds = generate_fl({"symbol": "RELIANCE", "n_months": 3, "spot": 1400.0, "lot_size": 500, "seed": 3})
    c = make_fl_config({"symbols": ["RELIANCE"]})
    a = run_fourleg([ds], c)
    with tempfile.TemporaryDirectory() as td:
        op, up = os.path.join(td, "o.csv"), os.path.join(td, "u.csv")
        write_fourleg_csv([ds], op, up)
        dss, rep = load_fourleg(op, up)
    assert not rep["errors"] and rep["n_symbols"] == 1
    b = run_fourleg(dss, c)
    na = [r.get("net") for r in a["A"] + a["B"]]
    nb = [r.get("net") for r in b["A"] + b["B"]]
    assert na == pytest.approx(nb)


def test_csv_importer_accepts_udiff_columns_and_reports_problems():
    rows = ["TradDt,TckrSymb,FinInstrmTp,XpryDt,StrkPric,OptnTp,OpnPric,HghPric,LwPric,ClsPric,SttlmPric,NewBrdLotQty,TtlTradgVol,OpnIntrst,UndrlygPric",
            "2099-01-05,SBIN,STO,2099-01-27,840,CE,10,11,9,10.5,10.4,750,120,5000,800",
            "2099-01-05,SBIN,STO,2099-01-27,840,CE,10,11,9,10.5,10.4,750,120,5000,800",
            "2099-01-05,SBIN,STF,2099-01-27,,,,,,801,801,750,10,10,800",
            "2099-01-06,SBIN,STO,2099-01-27,760,PE,8,7,9,8.2,8.2,750,50,4000,801",
            "2099-01-28,SBIN,STO,2099-01-27,760,PE,8,9,7,8.2,8.2,750,50,4000,801"]
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "bhav.csv")
        open(p, "w").write("\n".join(rows) + "\n")
        dss, rep = load_fourleg(p)
    assert dss and dss[0]["symbol"] == "SBIN"
    w = " ".join(rep["warnings"])
    assert "not stock options" in w and "duplicate" in w and "inconsistent OHLC" in w and "after their expiry" in w
    assert dss[0]["chains"]["2099-01-27"]["con"]["CE:840"]["vol"][0] == 120
