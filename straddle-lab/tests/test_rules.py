import copy

import pytest

from straddle_lab.config import make_config
from straddle_lab.costs import fill_cost
from straddle_lab.simulator import simulate
from tests.helpers import bi, chain, clean_cfg, flat_contract, flat_underlying, session, set_bar, set_from


def fills(r, action=None):
    return [f for f in r["fills"] if action is None or f["action"] == action]


# ---------- entry candle and condition ----------

def test_default_entry_uses_completed_0945_candle_and_enters_at_0950():
    r = simulate(session(chain()), clean_cfg())
    assert r["status"] == "traded"
    assert r["check_candle"]["t"] == 9 * 60 + 45
    assert r["decision_t"] == 9 * 60 + 50
    assert all(f["t"] == 9 * 60 + 50 for f in fills(r, "SELL"))
    assert (r["or_high"], r["or_low"]) == (110.0, 90.0)


@pytest.mark.parametrize("cond,expect", [("full", "no_entry"), ("body", "traded"),
                                         ("close", "traded"), ("overlap", "traded")])
def test_entry_conditions_when_wick_breaks_range(cond, expect):
    und = flat_underlying()
    und["h"][bi("09:45")] = 111.0  # wick above OR high, body inside
    assert simulate(session(chain(), und), clean_cfg(entry_condition=cond))["status"] == expect


def test_close_outside_fails_close_and_body_but_overlap_passes():
    und = flat_underlying()
    i = bi("09:45")
    und["o"][i], und["h"][i], und["l"][i], und["c"][i] = 108.0, 115.0, 107.0, 113.0
    st = {c: simulate(session(chain(), und), clean_cfg(entry_condition=c))["status"]
          for c in ("full", "body", "close", "overlap")}
    assert st == {"full": "no_entry", "body": "no_entry", "close": "no_entry", "overlap": "traded"}


def test_at_or_end_mode_checks_0940_candle_against_first_five():
    und = flat_underlying()
    i = bi("09:40")
    und["h"][i] = 112.0  # 09:40 candle exceeds the 09:15-09:40 range (110)
    r = simulate(session(chain(), und), clean_cfg(entry_mode="at_or_end"))
    assert r["status"] == "no_entry" and r["check_candle"]["t"] == 9 * 60 + 40
    und["h"][i] = 109.0
    r = simulate(session(chain(), und), clean_cfg(entry_mode="at_or_end"))
    assert r["status"] == "traded" and r["decision_t"] == 9 * 60 + 45


def test_no_lookahead_future_data_does_not_change_entry():
    s1 = session(chain())
    s2 = copy.deepcopy(s1)
    for k in ("h", "l", "o", "c"):  # wild data after 09:50
        for i in range(bi("09:50"), len(s2["times"])):
            s2["und"][k][i] = 500.0
    r1, r2 = simulate(s1, clean_cfg()), simulate(s2, clean_cfg())
    assert r1["atm"] == r2["atm"] and r1["status"] == r2["status"] == "traded"
    assert [f["px"] for f in fills(r1, "SELL")][:2] == [f["px"] for f in fills(r2, "SELL")][:2]


def test_incomplete_opening_range_is_excluded():
    und = flat_underlying()
    for k in "ohlc":
        und[k][bi("09:25")] = None
    r = simulate(session(chain(), und), clean_cfg())
    assert r["status"] == "excluded" and r["reason"] == "incomplete opening range"


def test_atm_uses_nearest_listed_strike_with_both_legs():
    cons = chain()
    del cons["PE:100"]  # 100 call listed but no put
    r = simulate(session(cons), clean_cfg())
    assert r["atm"] == 95  # tie 95/105 goes to the lower strike


def test_missing_option_price_at_entry_excludes_session():
    cons = {"CE:100": flat_contract(100.0), "PE:100": flat_contract(100.0)}
    cons["CE:100"]["o"][bi("09:50")] = None
    r = simulate(session(cons), clean_cfg())
    assert r["status"] == "excluded" and r["reason"] == "missing option data at entry"


# ---------- stops ----------

def test_leg_stop_at_36_percent_fills_at_trigger_when_no_gap():
    cons = chain()
    set_bar(cons["CE:100"], "10:30", o=120.0, h=140.0, l=120.0, c=125.0)
    r = simulate(session(cons), clean_cfg(reentry_enabled=False))
    stop = [f for f in fills(r, "BUY") if f["reason"] == "stop"]
    assert len(stop) == 1 and stop[0]["px"] == 136.0 and stop[0]["side"] == "CE"
    put_exit = [f for f in fills(r, "BUY") if f["side"] == "PE"][0]
    assert put_exit["reason"] == "eod" and put_exit["t"] == 15 * 60 + 15


def test_stop_gap_fills_at_open_not_trigger():
    cons = chain()
    set_from(cons["CE:100"], "10:30", 150.0)
    r = simulate(session(cons), clean_cfg(reentry_enabled=False))
    stop = [f for f in fills(r, "BUY") if f["reason"] == "stop"][0]
    assert stop["px"] == 150.0 and "stop_gap" in r["flags"]
    r2 = simulate(session(cons), clean_cfg(reentry_enabled=False, stop_fill="trigger"))
    assert [f for f in fills(r2, "BUY") if f["reason"] == "stop"][0]["px"] == 136.0


def test_stop_slippage_is_adverse_and_multiplied():
    cons = chain()
    set_bar(cons["CE:100"], "10:30", o=120.0, h=140.0, l=120.0, c=125.0)
    r = simulate(session(cons), clean_cfg(reentry_enabled=False, slip_pct=1.0, stop_slip_mult=2.0))
    stop = [f for f in fills(r, "BUY") if f["reason"] == "stop"][0]
    entry = [f for f in fills(r, "SELL") if f["side"] == "CE"][0]
    assert entry["px"] == 99.0
    assert stop["px"] == pytest.approx(round(134.65 * 1.02 + 0.0, 2), abs=0.05)  # stop = ceil(99*1.36)=134.65


def test_same_bar_double_stop_closes_both_and_flags():
    cons = chain()
    set_bar(cons["CE:100"], "11:00", h=140.0)
    set_bar(cons["PE:100"], "11:00", h=140.0)
    r = simulate(session(cons), clean_cfg())
    stops = [f for f in fills(r, "BUY") if f["reason"] == "stop"]
    assert len(stops) == 2 and all(f["t"] == 11 * 60 for f in stops)
    assert "same_bar_double_stop" in r["flags"]
    assert r["reentries"] == 0  # opposite leg no longer open, default requires it


def test_missing_bar_unmonitored_then_gap_fill():
    cons = chain()
    for k in "ohlc":
        cons["CE:100"][k][bi("10:30")] = None  # data gap while price spikes
    set_from(cons["CE:100"], "10:35", 145.0)
    r = simulate(session(cons), clean_cfg(reentry_enabled=False))
    stop = [f for f in fills(r, "BUY") if f["reason"] == "stop"][0]
    assert "stop_unmonitored" in r["flags"] and stop["t"] == 10 * 60 + 35 and stop["px"] == 145.0


# ---------- re-entry ----------

def spec_example_chain():
    cons = chain()
    set_bar(cons["CE:100"], "10:30", o=120.0, h=140.0, l=120.0, c=138.0)
    set_from(cons["CE:100"], "10:35", 138.0)
    set_from(cons["PE:100"], "10:30", 66.0)
    set_from(cons["CE:105"], "10:30", 70.0)
    set_from(cons["CE:110"], "10:30", 64.0)
    return cons


def test_reentry_matches_spec_example():
    r = simulate(session(spec_example_chain()), clean_cfg())
    re = [lg for lg in r["legs"] if lg["kind"] == "reentry"]
    assert len(re) == 1
    lg = re[0]
    assert (lg["side"], lg["strike"], lg["entry_px"]) == ("CE", 110, 64.0)
    assert lg["entry_t"] == 10 * 60 + 35        # decided at 10:35 close-of-bar, filled next open
    assert lg["stop"] == 87.05                  # 64 x 1.36 = 87.04, rounded up to the 0.05 tick
    assert lg["threshold"] == pytest.approx(66.0)


def test_reentry_disabled_and_cap():
    assert simulate(session(spec_example_chain()), clean_cfg(reentry_enabled=False))["reentries"] == 0
    cons = spec_example_chain()
    set_from(cons["CE:110"], "11:00", 100.0)  # replacement stops (87.05) ...
    set_from(cons["CE:115" if "CE:115" in cons else "CE:110"], "11:00", 100.0)
    r = simulate(session(cons), clean_cfg(max_reentries_per_side=1))
    assert r["reentries"] == 1 and r["stops_by_side"]["CE"] == 2


def test_no_reentry_after_second_stop_unless_allowed():
    cons = spec_example_chain()
    set_from(cons["CE:110"], "11:00", 100.0)
    set_from(cons["CE:105"], "11:00", 50.0)  # would qualify (≤ 66) after the second stop
    r = simulate(session(cons), clean_cfg(max_reentries_per_side=3))
    assert r["reentries"] == 1
    r = simulate(session(cons), clean_cfg(max_reentries_per_side=3, reentry_after_second_stop=True))
    assert r["reentries"] == 2
    assert [lg["strike"] for lg in r["legs"] if lg["kind"] == "reentry"] == [110, 105]


def test_opposite_decay_trigger_waits_for_put_to_fall():
    cons = spec_example_chain()
    set_from(cons["PE:100"], "10:30", 80.0)   # put only fell to 80 (> 66% of 100)
    set_from(cons["CE:110"], "10:30", 64.0)
    set_from(cons["PE:100"], "12:00", 60.0)   # later decays below 66
    set_from(cons["CE:110"], "12:00", 55.0)
    r = simulate(session(cons), clean_cfg(reentry_trigger="opposite_decay"))
    re = [lg for lg in r["legs"] if lg["kind"] == "reentry"]
    assert len(re) == 1 and re[0]["entry_t"] == 12 * 60 + 5
    r2 = simulate(session(cons), clean_cfg())  # on_stop: re-enters early, threshold 80
    assert [lg for lg in r2["legs"] if lg["kind"] == "reentry"][0]["entry_t"] == 10 * 60 + 35


def test_reentry_respects_cutoff():
    cons = spec_example_chain()
    r = simulate(session(cons), clean_cfg(reentry_cutoff="10:30"))
    assert r["reentries"] == 0


def test_reentry_strike_modes():
    cons = spec_example_chain()
    r = simulate(session(cons), clean_cfg(reentry_strike="atm_only"))
    assert r["reentries"] == 0  # ATM call is 138, never ≤ 66
    r = simulate(session(cons), clean_cfg(reentry_strike="closest_premium"))
    assert [lg["strike"] for lg in r["legs"] if lg["kind"] == "reentry"] == [110]


def test_reentry_never_uses_stale_price():
    cons = spec_example_chain()
    for k in "ohlc":
        cons["CE:110"][k][bi("10:30")] = None
    r = simulate(session(cons), clean_cfg())
    lg = [x for x in r["legs"] if x["kind"] == "reentry"][0]
    assert lg["entry_t"] == 10 * 60 + 40  # waited one bar for a fresh close


# ---------- targets, loss limit, combined stop, EOD ----------

def test_strategy_target_exits_next_open_after_close_reaches_target():
    cons = chain()
    set_from(cons["CE:100"], "11:00", 85.0)
    set_from(cons["PE:100"], "11:00", 85.0)  # +30 x 50 = 1500 >= 1000
    r = simulate(session(cons), clean_cfg(target_mode="strategy"))
    assert r["exit_reason"] == "target" and r["target_hit"]
    assert all(f["t"] == 11 * 60 + 5 for f in fills(r, "BUY"))


def test_target_not_credited_on_intrabar_touch():
    cons = chain()
    set_bar(cons["CE:100"], "11:00", l=60.0)  # intrabar low only
    set_bar(cons["PE:100"], "11:00", l=60.0)
    r = simulate(session(cons), clean_cfg(target_mode="strategy"))
    assert r["exit_reason"] == "eod"


def test_initial_mode_ignores_replacement_pnl():
    cons = spec_example_chain()
    set_from(cons["CE:110"], "11:00", 10.0)   # replacement makes 54 x 50 = 2700
    strat = simulate(session(cons), clean_cfg(target_mode="strategy"))
    init = simulate(session(cons), clean_cfg(target_mode="initial"))
    assert strat["exit_reason"] == "target"
    assert init["exit_reason"] == "eod"  # initial legs: -36*50 + 34*50 = -100 < 1000


def test_pct_premium_target():
    cons = chain()
    set_from(cons["CE:100"], "11:00", 85.0)
    set_from(cons["PE:100"], "11:00", 85.0)  # 30/200 = 15% of premium
    r = simulate(session(cons), clean_cfg(target_mode="strategy", target_basis="pct_premium", target_pct=20.0))
    assert r["exit_reason"] == "eod"
    r = simulate(session(cons), clean_cfg(target_mode="strategy", target_basis="pct_premium", target_pct=15.0))
    assert r["exit_reason"] == "target"


def test_max_daily_loss():
    cons = chain()
    set_from(cons["CE:100"], "11:00", 130.0)   # below the 136 stop
    r = simulate(session(cons), clean_cfg(max_loss_per_lot=1000.0, reentry_enabled=False))
    assert r["exit_reason"] == "max_loss"


def test_combined_stop_is_separate_mode():
    cons = chain()
    set_from(cons["CE:100"], "11:00", 150.0)
    set_from(cons["PE:100"], "11:00", 80.0)   # 230 < 272 combined stop
    leg = simulate(session(cons), clean_cfg(reentry_enabled=False))
    comb = simulate(session(cons), clean_cfg(stop_type="combined"))
    assert leg["stops"] == 1
    assert comb["stops"] == 0 and comb["exit_reason"] == "eod"
    set_from(cons["PE:100"], "12:00", 130.0)  # 280 >= 272
    comb = simulate(session(cons), clean_cfg(stop_type="combined"))
    assert comb["exit_reason"] == "combined_stop"


def test_eod_exit_with_missing_bar_uses_next_available_and_flags():
    cons = chain()
    for k in "ohlc":
        cons["PE:100"][k][bi("15:15")] = None
    r = simulate(session(cons), clean_cfg())
    pe = [f for f in fills(r, "BUY") if f["side"] == "PE"][0]
    assert pe["t"] == 15 * 60 + 20 and "exit_delayed_missing_data" in r["flags"]


def test_expiry_choice_next_and_lot_size_from_data():
    near = chain()
    far = chain(atm_ce=150.0, atm_pe=150.0)
    s = session(near, extra_expiries=({"expiry": "2099-01-15", "lot_size": 25, "contracts": far},))
    r = simulate(s, clean_cfg(expiry_choice="next"))
    assert r["expiry"] == "2099-01-15" and r["qty"] == 25 and r["initial_premium"] == 300.0
    r = simulate(s, clean_cfg())
    assert r["expiry"] == "2099-01-08" and r["qty"] == 50


def test_lots_scale_quantity():
    r = simulate(session(chain()), clean_cfg(lots=3))
    assert all(f["qty"] == 150 for f in r["fills"])


# ---------- costs ----------

def test_fill_costs_schedule():
    cfg = make_config()
    c = fill_cost("SELL", 100.0, 75, cfg)  # turnover 7500
    assert c["stt"] == pytest.approx(7.5)
    assert c["exchange"] == pytest.approx(7500 * 0.0003503)
    assert c["stamp"] == 0
    assert c["gst"] == pytest.approx((20 + 7500 * 0.0003503 + 7500 * 0.000001) * 0.18)
    b = fill_cost("BUY", 100.0, 75, cfg)
    assert b["stt"] == 0 and b["stamp"] == pytest.approx(0.225)


def test_net_equals_gross_minus_costs():
    r = simulate(session(spec_example_chain()), make_config({"use_quotes": False, "target_mode": "none", "max_iv_proxy": 1e9}))
    assert r["net"] == pytest.approx(r["gross"] - r["costs"])
    assert r["by_kind"]["initial"]["net"] + r["by_kind"]["reentry"]["net"] == pytest.approx(r["net"])


def test_entry_strike_offset_sells_a_strangle():
    from straddle_lab.synthetic import synthetic_calendar
    s = synthetic_calendar(5, seed=4)
    base = [simulate(x, make_config()) for x in s]
    wide = [simulate(x, make_config({"entry_strike_offset": 2})) for x in s]
    for b, w in zip(base, wide):
        if b["status"] != "traded":
            continue
        assert w["atm"] == b["atm"]
        ks = sorted({int(k.split(":")[1]) for e in x_exp(s, b) for k in e["contracts"]})
        i = ks.index(b["atm"])
        assert (w["ce_strike"], w["pe_strike"]) == (ks[i + 2], ks[i - 2])
        sells = [f for f in w["fills"] if f["action"] == "SELL"][:2]
        assert {f["side"]: f["strike"] for f in sells} == {"CE": ks[i + 2], "PE": ks[i - 2]}


def x_exp(sessions, r):
    s = next(x for x in sessions if x["date"] == r["date"])
    return [e for e in s["expiries"] if e["expiry"] == r["expiry"]]


def test_entry_strike_offset_outside_chain_is_reported():
    from straddle_lab.synthetic import synthetic_calendar
    r = simulate(synthetic_calendar(1, seed=4)[0], make_config({"entry_strike_offset": 10}))
    assert r["status"] != "traded" or r.get("ce_strike") is not None
    with pytest.raises(ValueError):
        make_config({"entry_strike_offset": 11})
