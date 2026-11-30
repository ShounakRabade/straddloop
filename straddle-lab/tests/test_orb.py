import copy

import pytest

from straddle_lab.config import make_config
from straddle_lab.orb import make_orb_config, orb_metrics, run_orb, simulate_orb
from straddle_lab.synthetic import generate
from tests.helpers import bi, chain, flat_contract, flat_underlying, session, set_bar, set_from

CLEAN = {"use_quotes": False, "slip_pct": 0.0, "slip_ticks": 0, "brokerage_per_order": 0.0, "stt_sell_pct": 0.0,
         "exch_pct": 0.0, "sebi_pct": 0.0, "stamp_buy_pct": 0.0, "gst_pct": 0.0}


def cfg(**ov):
    return make_orb_config({**CLEAN, **ov})


def und_bar(u, hhmm, o, h, l, c):
    i = bi(hhmm)
    u["o"][i], u["h"][i], u["l"][i], u["c"][i] = o, h, l, c


def bull_setup(u=None):
    """OR 90–110; 09:45 inside; 10:00 breaks above (wick); 10:05 confirms; quiet uptrend after."""
    u = u or flat_underlying()
    for i in range(bi("09:45"), len(u["o"])):
        u["o"][i], u["h"][i], u["l"][i], u["c"][i] = 112.0, 114.0, 111.0, 113.0  # green, no reversal
    und_bar(u, "09:45", 100, 104, 96, 101)
    und_bar(u, "09:50", 101, 105, 97, 102)
    und_bar(u, "09:55", 102, 106, 98, 105)
    und_bar(u, "10:00", 105, 112, 104, 109)      # wick above 110, closes inside
    und_bar(u, "10:05", 109, 113, 108, 112)      # high 113 > 112 confirms; spot ref 112
    return u


def orb_chain():
    """Every strike 90..110 priced flat at 100 so P&L arithmetic is exact."""
    return {f"{cp}:{k}": flat_contract(100.0) for cp in ("CE", "PE") for k in range(90, 115, 5)}


def S(u, cons=None):
    return session(cons or orb_chain(), u)


def buys(r):
    return [f for f in r["fills"] if f["action"] == "BUY"]


def sells(r):
    return [f for f in r["fills"] if f["action"] == "SELL"]


def test_opening_range_values():
    r = simulate_orb(S(flat_underlying()), cfg())
    assert (r["or_high"], r["or_low"], r["or_mid"], r["or_width"]) == (110.0, 90.0, 100.0, 20.0)
    assert r["status"] == "no_entry" and r["reason"] == "no breakout before latest entry"


def test_bull_breakout_confirmed_next_candle_buys_call_next_open():
    r = simulate_orb(S(bull_setup()), cfg())
    assert r["status"] == "traded"
    b = buys(r)[0]
    assert (b["side"], b["strike"], b["t"]) == ("CE", 110, 10 * 60 + 10)  # spot 112 → ATM 110; after 10:05 candle closes
    su = r["setups"][0]
    assert su["status"] == "confirmed" and su["kind"] == "wick only" and su["t"] == 10 * 60


def test_bear_breakout_buys_put():
    u = flat_underlying()
    for i in range(bi("09:45"), len(u["o"])):
        u["o"][i], u["h"][i], u["l"][i], u["c"][i] = 88.0, 89.0, 86.0, 87.0
    und_bar(u, "09:45", 100, 104, 96, 99)
    und_bar(u, "10:00", 95, 96, 88, 89)
    und_bar(u, "10:05", 89, 90, 87, 88)
    r = simulate_orb(S(u), cfg())
    b = buys(r)[0]
    assert (b["side"], b["strike"], b["t"]) == ("PE", 90, 10 * 60 + 10)


def test_failed_confirmation_strict_window():
    u = bull_setup()
    und_bar(u, "10:05", 109, 109.5, 104, 106)   # inside range, no break of 112
    und_bar(u, "10:10", 106, 113, 105, 112)      # would confirm one candle too late
    for i in range(bi("10:15"), len(u["o"])):
        u["o"][i], u["h"][i], u["l"][i], u["c"][i] = 106.0, 108.0, 104.0, 107.0
    r = simulate_orb(S(u), cfg())
    assert r["status"] == "no_entry"
    assert r["setups"][0]["status"] == "failed"
    r2 = simulate_orb(S(u), cfg(confirm_window=2))
    assert r2["status"] == "traded" and buys(r2)[0]["t"] == 10 * 60 + 15


def test_rolling_replacement_by_new_breakout_candle():
    u = bull_setup()
    und_bar(u, "10:05", 109, 111.5, 108, 110.5)  # does not beat 112 but is itself a wick breakout
    und_bar(u, "10:10", 110.5, 112, 109, 111.8)  # beats 111.5 → confirms the replacement setup
    r = simulate_orb(S(u), cfg())
    assert [su["status"] for su in r["setups"][:2]] == ["replaced", "confirmed"]
    assert buys(r)[0]["t"] == 10 * 60 + 15
    r2 = simulate_orb(S(u), cfg(setup_refresh="first_only"))
    assert r2["status"] == "no_entry"


def test_close_definition_ignores_wick_only_breakout():
    r = simulate_orb(S(bull_setup()), cfg(breakout_def="close"))
    # 10:00 closed inside (109) so no setup; 10:05 closes 112 > 110 → setup; 10:10 high 114 > 113 confirms
    assert r["setups"][0]["t"] == 10 * 60 + 5 and buys(r)[0]["t"] == 10 * 60 + 15


def test_outside_candle_rules():
    u = bull_setup()
    und_bar(u, "10:00", 105, 112, 88, 109)  # breaks both sides
    r = simulate_orb(S(u), cfg(both_sides_rule="skip_day"))
    assert r["status"] == "no_entry" and "both sides" in r["reason"]
    r = simulate_orb(S(u), cfg())  # ignore_candle: 10:05 (H113) becomes the breakout, 10:10 (H114) confirms
    assert r["setups"][0]["t"] == 10 * 60 + 5 and buys(r)[0]["t"] == 10 * 60 + 15


def test_cancel_on_opposite():
    u = bull_setup()
    und_bar(u, "10:05", 109, 109.5, 89, 92)  # breaks ORL before confirming
    r = simulate_orb(S(u), cfg(cancel_on_opposite=True))
    assert r["status"] == "no_entry" and "opposite" in r["reason"]


def test_cancel_inside_range():
    u = bull_setup()
    und_bar(u, "10:05", 109, 111, 104, 106)  # wick above but closes back inside
    r = simulate_orb(S(u), cfg(cancel_inside_range=True, confirm_window=3))
    assert r["setups"][0]["status"] == "cancelled"


def test_max_chase_filter():
    u = bull_setup()
    und_bar(u, "10:05", 109, 125, 108, 124)  # confirmation closes 12 pts past breakout high
    r = simulate_orb(S(u), cfg(max_chase=10.0))
    assert r["setups"][0]["status"] == "rejected"


def test_latest_entry():
    r = simulate_orb(S(bull_setup()), cfg(latest_entry="10:05"))
    assert r["status"] == "no_entry"


def test_premium_target_needs_trade_through_and_gap_fills_at_open():
    cons = orb_chain()
    set_bar(cons["CE:110"], "11:00", h=130.0)
    r = simulate_orb(S(bull_setup(), cons), cfg())
    assert sells(r)[0]["reason"] == "eod"              # touch at target is not a fill
    set_bar(cons["CE:110"], "11:00", h=131.0)
    r = simulate_orb(S(bull_setup(), cons), cfg())
    s = sells(r)[0]
    assert (s["reason"], s["px"], s["t"]) == ("target", 130.0, 11 * 60)
    cons = orb_chain()
    set_from(cons["CE:110"], "11:00", 140.0)
    r = simulate_orb(S(bull_setup(), cons), cfg())
    assert sells(r)[0]["px"] == 140.0


def test_index_target_exits_next_open():
    u = bull_setup()
    und_bar(u, "11:00", 113, 142.5, 112, 141)  # entry spot 112 → index target 142
    cons = orb_chain()
    set_from(cons["CE:110"], "11:05", 125.0)
    r = simulate_orb(S(u, cons), cfg(target_basis="index"))
    s = sells(r)[0]
    assert (s["reason"], s["t"], s["px"]) == ("target", 11 * 60 + 5, 125.0)


def test_reversal_level_and_structural_exit():
    u = bull_setup()
    und_bar(u, "10:20", 114, 115, 112.5, 113)   # red candle → level 112.5
    und_bar(u, "10:25", 113, 114, 112.6, 113.5)  # holds
    und_bar(u, "10:30", 113.5, 114, 112.0, 113)  # breaks 112.5 → sell 10:35 open
    r = simulate_orb(S(u), cfg())
    assert r["reversals"][0]["level"] == 112.5
    s = sells(r)[0]
    assert (s["reason"], s["t"]) == ("structural", 10 * 60 + 35)
    r = simulate_orb(S(u), cfg(stop_buffer=5.0))
    assert sells(r)[0]["reason"] == "eod"


def test_reversal_candle_cannot_trigger_itself_and_close_trigger():
    u = bull_setup()
    und_bar(u, "10:20", 114, 115, 100, 113)      # red, deep wick: level is its own low 100
    und_bar(u, "10:25", 113, 114, 99.5, 101)     # wick below 100, close above
    r = simulate_orb(S(u), cfg())
    assert sells(r)[0]["t"] == 10 * 60 + 30 and sells(r)[0]["reason"] == "structural"
    r = simulate_orb(S(u), cfg(stop_trigger="close"))
    assert sells(r)[0]["reason"] == "eod"


def test_no_exit_without_reversal_candle_even_if_premium_collapses():
    cons = orb_chain()
    set_from(cons["CE:110"], "10:30", 20.0)       # IV crush / decay; index stays green
    r = simulate_orb(S(bull_setup(), cons), cfg())
    s = sells(r)[0]
    assert s["reason"] == "eod" and s["px"] == 20.0
    r = simulate_orb(S(bull_setup(), cons), cfg(emergency_stop_pct=40.0))
    s = sells(r)[0]
    assert s["reason"] == "emergency_stop" and s["px"] == 20.0  # gapped through 60 → filled at the open


def test_same_bar_target_and_structural():
    u = bull_setup()
    und_bar(u, "10:20", 114, 115, 112.5, 113)
    und_bar(u, "10:25", 113, 114, 112.6, 113.5)
    und_bar(u, "10:30", 113.5, 114, 111.0, 113)  # structural trigger
    cons = orb_chain()
    set_bar(cons["CE:110"], "10:30", h=135.0)    # and target trade-through in the same bar
    set_from(cons["CE:110"], "10:35", 90.0)
    r = simulate_orb(S(u, cons), cfg())
    s = sells(r)[0]
    assert (s["reason"], s["px"]) == ("structural", 90.0) and "same_bar_target_stop" in r["flags"]
    r = simulate_orb(S(u, cons), cfg(same_bar_rule="target_first"))
    assert sells(r)[0]["reason"] == "target" and sells(r)[0]["px"] == 130.0


def test_eod_exit_and_missing_bar():
    cons = orb_chain()
    for k in "ohlc":
        cons["CE:110"][k][bi("15:15")] = None
    r = simulate_orb(S(bull_setup(), cons), cfg())
    s = sells(r)[0]
    assert s["reason"] == "eod" and s["t"] == 15 * 60 + 20 and "exit_delayed_missing_data" in r["flags"]


def test_missing_option_price_at_entry_cancels():
    cons = orb_chain()
    for k in ("CE:105", "CE:110", "CE:115", "CE:100", "CE:90", "CE:95"):
        if k in cons:
            cons[k]["o"][bi("10:10")] = None
    r = simulate_orb(S(bull_setup(), cons), cfg())
    assert r["status"] == "no_entry" and "entry_contract_unavailable" in r["flags"]


def test_one_trade_by_default_and_second_trade_when_allowed():
    u = bull_setup()
    und_bar(u, "10:20", 114, 115, 112.5, 113)
    und_bar(u, "10:30", 113.5, 114, 112.0, 113)
    und_bar(u, "10:40", 113, 116, 112.8, 115.5)   # new breakout candle (wick > 110)
    und_bar(u, "10:45", 115.5, 117, 114, 116.5)   # confirms (117 > 116)
    r = simulate_orb(S(u), cfg())
    assert len(r["trades"]) == 1
    r = simulate_orb(S(u), cfg(max_trades=2, allow_same_dir=True))
    # the stop fires in the 10:25 bar (low 111 < 112.5) → sold 10:30; later wick breakouts roll until
    # 10:40 (high 116) beats the 10:35 breakout high (114) → buy 10:45
    assert len(r["trades"]) == 2 and r["trades"][1]["entry_t"] == 10 * 60 + 45
    r = simulate_orb(S(u), cfg(max_trades=2))     # same direction not allowed by default
    assert len(r["trades"]) == 1


def test_strike_offsets():
    r = simulate_orb(S(bull_setup()), cfg(strike_offset=1))
    assert buys(r)[0]["strike"] == 105            # call ITM = lower strike
    r = simulate_orb(S(bull_setup()), cfg(strike_offset=-1))
    assert r["status"] == "no_entry" and "entry_contract_unavailable" in r["flags"]  # OTM 115 is not listed
    u = flat_underlying()
    for i in range(bi("09:45"), len(u["o"])):
        u["o"][i], u["h"][i], u["l"][i], u["c"][i] = 88.0, 89.0, 86.0, 87.0
    und_bar(u, "09:45", 100, 104, 96, 99)
    und_bar(u, "10:00", 95, 96, 88, 89)
    und_bar(u, "10:05", 89, 90, 87, 91)
    r = simulate_orb(S(u), cfg(strike_offset=1))
    assert buys(r)[0]["strike"] == 95             # put ITM = higher strike (ATM 90)


def test_delta_selection_on_synthetic_session():
    s = generate({"trend_pct": 0.8, "trend_start": "10:00", "trend_end": "12:00", "seed": 3})
    r = simulate_orb(s, make_orb_config({"strike_mode": "delta", "target_delta": 0.3}))
    r_atm = simulate_orb(s, make_orb_config())
    assert r["trades"] and r_atm["trades"]
    t, a = r["trades"][0], r_atm["trades"][0]
    assert abs(t["strike"] - a["strike"]) >= 50   # 0.3 delta is OTM vs ATM
    assert t["entry_px"] < a["entry_px"]


def test_no_lookahead():
    u = bull_setup()
    s1 = S(u)
    s2 = copy.deepcopy(s1)
    for k in "ohlc":
        for i in range(bi("10:10"), len(s2["times"])):
            s2["und"][k][i] = 300.0
    b1, b2 = buys(simulate_orb(s1, cfg()))[0], buys(simulate_orb(s2, cfg()))[0]
    assert (b1["t"], b1["strike"], b1["px"]) == (b2["t"], b2["strike"], b2["px"])


def test_costs_reconcile_and_metrics():
    r = simulate_orb(S(bull_setup()), make_orb_config({"use_quotes": False}))
    tr = r["trades"][0]
    assert tr["net"] == pytest.approx(tr["gross"] - tr["cost"])
    assert r["net"] == pytest.approx(sum(t["net"] for t in r["trades"]))
    assert r["costs"] == pytest.approx(sum(f["cost"] for f in r["fills"]))
    m = orb_metrics([r])
    assert m["trades"] == 1 and m["expectancy"] == pytest.approx(tr["net"])


def test_modules_are_isolated():
    with pytest.raises(KeyError):
        make_orb_config({"sl_pct": 36})
    with pytest.raises(KeyError):
        make_config({"target_points": 30})
    assert make_config()["sl_pct"] == 36.0  # straddle defaults untouched


def test_run_orb_contexts_gap_filter():
    s1 = S(bull_setup())
    s2 = copy.deepcopy(s1)
    s2["date"] = "2099-01-07"
    for k in "ohlc":
        s2["und"][k] = [x * 1.02 if x is not None else None for x in s2["und"][k]]  # +2% gap
    out = run_orb([s1, s2], make_orb_config({**CLEAN, "min_gap_pct": -5.0}))  # 102 open vs 113 close: −9.7%
    assert out["results"][1]["gap_pct"] == pytest.approx(100 * (102 / 113 - 1))
    assert out["results"][1]["status"] == "filtered" and out["results"][1]["reason"] == "gap filter"
