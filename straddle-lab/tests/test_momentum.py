"""Strategy 4 (previous-day gainers/losers momentum): rule tests on hand-built data with known prices,
validator tests on corrupted synthetic data, and CLI refusal."""
import copy
import json
import os

import pandas as pd
import pytest

from straddle_lab import cli
from straddle_lab.costs import fill_cost
from straddle_lab.momentum import (MOM_DEFAULTS, make_mom_config, rank_universe, run_momentum, run_session)
from straddle_lab.momentum_data import build_dataset, load_momentum, synthetic_frames, write_frames
from tests.mom_helpers import EM, XM, TRADE_DAYS, bar, clean_cfg, make_ds


def sess(ds, cfg):
    return run_session(ds, len(ds["calendar"]) - 1, cfg)


def legs_by(res, **kw):
    return [lg for lg in res["legs"] if all(lg[k] == v for k, v in kw.items())]


# ---------------------------------------------------------------- config
def test_defaults_match_the_stated_framework():
    c = make_mom_config({})
    assert (c["universe_n"], c["k"]) == (50, 5)
    assert c["weekday_modes"] == {"Mon": "momentum", "Tue": "reversal", "Wed": "momentum", "Thu": "reversal", "Fri": "momentum"}
    assert (c["entry_time"], c["exit_time"]) == ("09:30", "14:30")
    assert (c["instrument"], c["bullish_instrument"], c["bearish_instrument"]) == ("options", "call", "put")


def test_config_validation():
    with pytest.raises(KeyError):
        make_mom_config({"nope": 1})
    with pytest.raises(ValueError):
        make_mom_config({"k": 30})                                  # universe_n (50) < 2k
    with pytest.raises(ValueError):
        make_mom_config({"entry_time": "14:45", "exit_time": "14:30"})
    with pytest.raises(ValueError):
        make_mom_config({"exit_time": "15:45"})
    with pytest.raises(ValueError):
        make_mom_config({"weekday_modes": {"Mon": "sideways"}})
    with pytest.raises(ValueError):
        make_mom_config({"instrument": "futures"})
    with pytest.raises(ValueError):
        make_mom_config({"leverage": 0.5})
    c = make_mom_config({"weekday_modes": {"Mon": "skip"}})
    assert c["weekday_modes"]["Mon"] == "skip" and c["weekday_modes"]["Tue"] == "reversal"   # partial override merges
    assert copy.deepcopy(MOM_DEFAULTS)["weekday_modes"]["Mon"] == "momentum"                  # defaults not mutated


# ---------------------------------------------------------------- ranking
def test_ranking_picks_extremes_and_uses_only_previous_day():
    ds = make_ds("Mon")
    ranked, circ, n = rank_universe(ds, ds["calendar"][1], ds["calendar"][0], clean_cfg())
    assert [r["symbol"] for r in ranked[:2]] == ["S01", "S02"] and [r["symbol"] for r in ranked[-2:]] == ["S11", "S12"]
    ds["daily"]["S12"][ds["calendar"][2]]["close"] = 1000.0         # trading-day close must not matter
    a = sess(ds, clean_cfg())
    assert {s for s, _ in a["losers"]} == {"S11", "S12"} and {s for s, _ in a["gainers"]} == {"S01", "S02"}


def test_universe_is_top_n_by_turnover():
    res = sess(make_ds("Mon"), clean_cfg(universe_n=6))
    assert {s for s, _ in res["gainers"]} == {"S01", "S02"} and {s for s, _ in res["losers"]} == {"S05", "S06"}


def test_circuit_limited_stock_is_excluded_and_flagged():
    ds = make_ds("Mon")
    ds["daily"]["S01"][ds["calendar"][1]]["band_pct"] = 6.0         # S01 closed at +6%, its band
    res = sess(ds, clean_cfg())
    assert "S01" in res["circuit_excluded"] and {s for s, _ in res["gainers"]} == {"S02", "S03"}
    res2 = sess(ds, clean_cfg(exclude_circuit=False))
    assert {s for s, _ in res2["gainers"]} == {"S01", "S02"}


def test_too_few_ranked_stocks_excludes_the_day():
    ds = make_ds("Mon")
    ds["daily"]["S01"][ds["calendar"][1]]["band_pct"] = 6.0
    ds["daily"]["S02"][ds["calendar"][1]]["band_pct"] = 5.1
    res = sess(ds, clean_cfg(universe_n=4))
    assert res["status"] == "excluded" and res["reason"] == "universe_too_small"


# ---------------------------------------------------------------- weekday modes
def test_momentum_day_buys_calls_on_gainers_and_puts_on_losers():
    res = sess(make_ds("Mon"), clean_cfg())
    assert res["status"] == "traded" and res["mode"] == "momentum" and len(res["legs"]) == 4
    assert {lg["symbol"] for lg in legs_by(res, instrument="call")} == {"S01", "S02"}
    assert {lg["symbol"] for lg in legs_by(res, instrument="put")} == {"S11", "S12"}
    assert all(lg["side"] == "gainer" for lg in legs_by(res, instrument="call"))


def test_reversal_day_flips_every_leg():
    res = sess(make_ds("Tue"), clean_cfg())
    assert res["mode"] == "reversal"
    assert {lg["symbol"] for lg in legs_by(res, instrument="put")} == {"S01", "S02"}
    assert {lg["symbol"] for lg in legs_by(res, instrument="call")} == {"S11", "S12"}


def test_every_option_leg_is_long_and_records_its_view():
    res = sess(make_ds("Mon"), clean_cfg())
    assert all(lg["direction"] == 1 for lg in res["legs"])             # we only ever BUY options
    assert {(lg["instrument"], lg["bias"]) for lg in res["legs"]} == {("call", "bullish"), ("put", "bearish")}
    st = sess(make_ds("Mon"), clean_cfg(instrument="stock"))
    assert {(lg["instrument"], lg["bias"], lg["direction"]) for lg in st["legs"]} == {("long_stock", "bullish", 1), ("short_stock", "bearish", -1)}


@pytest.mark.parametrize("wd,mode", [("Mon", "momentum"), ("Tue", "reversal"), ("Wed", "momentum"), ("Thu", "reversal"), ("Fri", "momentum")])
def test_default_weekday_modes(wd, mode):
    assert sess(make_ds(wd), clean_cfg())["mode"] == mode


def test_weekday_mode_is_editable_including_skip():
    assert sess(make_ds("Mon"), clean_cfg(weekday_modes={"Mon": "reversal"}))["mode"] == "reversal"
    res = sess(make_ds("Wed"), clean_cfg(weekday_modes={"Wed": "skip"}))
    assert res["status"] == "excluded" and res["reason"] == "weekday_skip"


def test_k_is_editable():
    res = sess(make_ds("Mon"), clean_cfg(k=3))
    assert len(res["legs"]) == 6 and {s for s, _ in res["gainers"]} == {"S01", "S02", "S03"}


# ---------------------------------------------------------------- options pnl, strikes, expiry
def test_option_pnl_exact_without_costs():
    ds = make_ds("Mon", exit_prem={("S01", "CE"): 15.0, ("S11", "PE"): 4.0})
    res = sess(ds, clean_cfg())
    c = legs_by(res, symbol="S01")[0]
    p = legs_by(res, symbol="S11")[0]
    assert (c["entry_px"], c["exit_px"], c["gross"]) == (10.0, 15.0, 500.0)
    assert p["gross"] == -600.0 and res["net"] == pytest.approx(-100.0) and res["costs"] == 0
    assert res["net"] == pytest.approx(res["gross"] - res["costs"])


def test_atm_strike_nearest_ties_to_lower():
    for spot, want in ((102.0, 100.0), (102.5, 100.0), (103.0, 105.0), (96.0, 95.0)):
        res = sess(make_ds("Mon", spot=spot), clean_cfg())
        assert {lg["strike"] for lg in res["legs"]} == {want}, spot


def test_expiry_nearest_next_and_expiry_day_skip():
    assert {lg["expiry"] for lg in sess(make_ds("Mon"), clean_cfg())["legs"]} == {"2099-01-29"}
    assert {lg["expiry"] for lg in sess(make_ds("Mon"), clean_cfg(expiry_choice="next"))["legs"]} == {"2099-02-26"}
    ds = make_ds("Mon", expiries=("2099-01-05", "2099-02-26"))      # Monday is the expiry day
    assert {lg["expiry"] for lg in sess(ds, clean_cfg())["legs"]} == {"2099-02-26"}
    assert {lg["expiry"] for lg in sess(ds, clean_cfg(skip_expiry_day=False))["legs"]} == {"2099-01-05"}


def test_expired_contracts_are_never_used():
    ds = make_ds("Mon", expiries=("2099-01-02", "2099-01-29"))      # first listed expiry is already past
    assert {lg["expiry"] for lg in sess(ds, clean_cfg())["legs"]} == {"2099-01-29"}


def test_lots_per_leg_scales_quantity():
    res = sess(make_ds("Mon", lot=250), clean_cfg(lots_per_leg=3))
    assert {lg["qty"] for lg in res["legs"]} == {750}


# ---------------------------------------------------------------- stock mode and leverage
def test_stock_mode_long_gainers_short_losers_pnl():
    ds = make_ds("Mon", spot_exit={"S01": 102.0, "S11": 95.0})
    res = sess(ds, clean_cfg(instrument="stock", capital_per_leg=100000))
    assert {lg["symbol"] for lg in legs_by(res, instrument="long_stock")} == {"S01", "S02"}
    assert {lg["symbol"] for lg in legs_by(res, instrument="short_stock")} == {"S11", "S12"}
    assert legs_by(res, symbol="S01")[0]["gross"] == pytest.approx(2000.0)       # 1000 shares x +2
    assert legs_by(res, symbol="S11")[0]["gross"] == pytest.approx(5000.0)       # short 1000 x (100 - 95)
    assert all(lg["expiry"] is None for lg in res["legs"])


def test_stock_mode_reversal_shorts_gainers():
    res = sess(make_ds("Thu"), clean_cfg(instrument="stock"))
    assert {lg["symbol"] for lg in legs_by(res, instrument="short_stock")} == {"S01", "S02"}


def test_stock_mode_works_without_any_option_data():
    res = sess(make_ds("Mon", with_options=False), clean_cfg(instrument="stock"))
    assert res["status"] == "traded"


def test_short_stock_alternative_in_options_mode_is_lot_sized():
    ds = make_ds("Mon", spot_exit={"S11": 90.0}, lot=100)
    res = sess(ds, clean_cfg(bearish_instrument="short_stock"))
    sh = legs_by(res, symbol="S11")[0]
    assert sh["instrument"] == "short_stock" and sh["qty"] == 100 and sh["gross"] == pytest.approx(1000.0)
    assert {lg["instrument"] for lg in legs_by(res, side="gainer")} == {"call"}


def test_leverage_interest_and_borrow_fee():
    cfg = clean_cfg(instrument="stock", capital_per_leg=100000, leverage=5.0, margin_interest_pct_pa=15.0,
                    short_borrow_pct_pa=10.0)
    res = sess(make_ds("Mon"), cfg)
    long_leg, short_leg = legs_by(res, symbol="S01")[0], legs_by(res, symbol="S11")[0]
    assert long_leg["qty"] == 5000
    assert long_leg["financing"] == pytest.approx(400000 * 0.15 / 365)
    assert short_leg["financing"] == pytest.approx(400000 * 0.15 / 365 + 500000 * 0.10 / 365)
    cfg1 = clean_cfg(instrument="stock", capital_per_leg=100000, leverage=1.0, margin_interest_pct_pa=15.0)
    assert legs_by(sess(make_ds("Mon"), cfg1), symbol="S01")[0]["financing"] == 0.0     # fully funded: no interest


def test_unaffordable_leg_stops_the_day():
    res = sess(make_ds("Mon", spot=100.0), clean_cfg(instrument="stock", capital_per_leg=50.0))
    assert res["status"] == "no_entry" and res["reason"] == "unaffordable"


# ---------------------------------------------------------------- fills and costs
def test_slippage_moves_fills_against_us_and_rounds_to_tick():
    res = sess(make_ds("Mon"), clean_cfg(opt_slip_pct=1.0))
    lg = res["legs"][0]
    assert lg["entry_px"] == 10.1 and lg["exit_px"] == 9.9 and lg["gross"] == pytest.approx(-20.0)
    res2 = sess(make_ds("Mon"), clean_cfg(opt_slip_pct=0.0, opt_slip_ticks=2))
    assert res2["legs"][0]["entry_px"] == 10.1 and res2["legs"][0]["exit_px"] == 9.9


def test_option_costs_reuse_the_shared_schedule():
    cfg = make_mom_config({"universe_n": 12, "k": 2, "opt_slip_pct": 0.0, "opt_slip_ticks": 0})
    res = sess(make_ds("Mon"), cfg)
    lg = res["legs"][0]
    want = fill_cost("BUY", 10.0, 100, cfg)["total"] + fill_cost("SELL", 10.0, 100, cfg)["total"]
    assert lg["costs"] == pytest.approx(want) and want > 40.0       # 2 x ₹20 brokerage plus taxes


def test_equity_costs_use_equity_rates_not_option_rates():
    cfg = make_mom_config({"universe_n": 12, "k": 2, "instrument": "stock", "eq_slip_pct": 0.0, "margin_interest_pct_pa": 0.0})
    lg = legs_by(sess(make_ds("Mon"), cfg), symbol="S01")[0]
    ecfg = {**cfg, "stt_sell_pct": cfg["eq_stt_sell_pct"], "exch_pct": cfg["eq_exch_pct"], "stamp_buy_pct": cfg["eq_stamp_buy_pct"]}
    want = fill_cost("BUY", 100.0, 2000, ecfg)["total"] + fill_cost("SELL", 100.0, 2000, ecfg)["total"]
    assert lg["costs"] == pytest.approx(want)
    assert lg["costs"] < fill_cost("BUY", 100.0, 2000, cfg)["total"] + fill_cost("SELL", 100.0, 2000, cfg)["total"]


# ---------------------------------------------------------------- times
def test_entry_and_exit_times_are_editable():
    ds = make_ds("Mon")
    td = TRADE_DAYS["Mon"]
    c = ds["opts"]["S01"][td]["2099-01-29"]["strikes"][100.0]["CE"]
    c[10 * 60] = bar(12.0)
    c[14 * 60] = bar(14.0)
    res = sess(ds, clean_cfg(entry_time="10:00", exit_time="14:00"))
    lg = legs_by(res, symbol="S01")[0]
    assert (lg["entry_px"], lg["exit_px"], lg["entry_t"], lg["exit_t"]) == (12.0, 14.0, "10:00", "14:00")
    assert res["net"] == pytest.approx(200.0)
    default = legs_by(sess(make_ds("Mon"), clean_cfg()), symbol="S01")[0]
    assert (default["entry_t"], default["exit_t"]) == ("09:30", "14:30")


# ---------------------------------------------------------------- missing data is never estimated
def test_missing_stock_entry_bar_means_no_trade_that_day():
    res = sess(make_ds("Mon", missing_entry=[("S01",)]), clean_cfg())
    assert res["status"] == "no_entry" and res["reason"] == "no_stock_bar_at_entry"


def test_missing_atm_option_bar_does_not_move_to_another_strike():
    ds = make_ds("Mon")
    del ds["opts"]["S01"][TRADE_DAYS["Mon"]]["2099-01-29"]["strikes"][100.0]["CE"][EM]
    res = sess(ds, clean_cfg())
    assert res["status"] == "no_entry" and res["reason"] == "no_atm_bar_at_entry"


def test_missing_exit_bar_excludes_the_session():
    ds = make_ds("Mon")
    del ds["opts"]["S02"][TRADE_DAYS["Mon"]]["2099-01-29"]["strikes"][100.0]["CE"][XM]       # option exit bar gone
    res = sess(ds, clean_cfg())
    assert res["status"] == "excluded" and res["reason"] == "missing_exit_bar" and res["detail"] == ["S02"]
    stock = sess(make_ds("Mon", missing_exit=[("S02",)]), clean_cfg(instrument="stock"))     # stock bar gone, stock mode
    assert stock["status"] == "excluded" and stock["reason"] == "missing_exit_bar"


def test_no_options_listed_blocks_option_legs():
    res = sess(make_ds("Mon", listed_expiries=()), clean_cfg())
    assert res["status"] == "no_entry" and res["reason"] == "no_options_listed"


def test_bars_missing_during_the_hold_are_flagged():
    ds = make_ds("Mon")
    del ds["opts"]["S01"][TRADE_DAYS["Mon"]]["2099-01-29"]["strikes"][100.0]["CE"][12 * 60]
    res = sess(ds, clean_cfg())
    assert res["status"] == "traded" and "hold_bars_missing" in res["flags"]


# ---------------------------------------------------------------- run and metrics
def test_run_metrics_and_identity():
    ds = make_ds("Mon", exit_prem={("S01", "CE"): 15.0})
    out = run_momentum(ds, clean_cfg())
    m = out["metrics"]
    assert m["sessions_total"] == 3 and m["sessions_traded"] == 1 and m["exclusion_reasons"] == {"insufficient_history": 2}
    assert m["net_by_mode"]["momentum"] == pytest.approx(500.0) and m["net_by_side"]["gainer"] == pytest.approx(500.0)
    assert m["legs_traded"] == 4 and m["net_by_instrument"] == {"call": pytest.approx(500.0), "put": pytest.approx(0.0)}
    r = [x for x in out["results"] if x["status"] == "traded"][0]
    assert r["net"] == pytest.approx(r["gross"] - r["costs"]) and r["mae"] <= 0 <= r["mfe"]


# ---------------------------------------------------------------- data validation
@pytest.fixture(scope="module")
def frames():
    return synthetic_frames(n_symbols=4, n_days=8, n_strikes=1, seed=5)


CFG = dict(universe_n=4, k=1)


def run_checks(d, s, o, bhav=None, **cfg):
    cfg = make_mom_config({**CFG, **cfg})
    ds, rep = build_dataset(d, s, o, cfg, bhav)
    return ds, rep, {c["check"]: c for c in rep["checks"]}


def test_clean_synthetic_data_passes(frames):
    d, s, o = frames
    ds, rep, chk = run_checks(d, s, o)
    assert rep["verdict"] == "PASS"
    assert chk["daily vs bhavcopy"]["level"] == "INFO"                 # honest: nothing to compare against
    out = run_momentum(ds, make_mom_config(CFG))
    assert out["metrics"]["sessions_traded"] == 6


def test_duplicate_daily_rows_fail(frames):
    d, s, o = frames
    _, rep, chk = run_checks(pd.concat([d, d.iloc[[3]]]), s, o)
    assert chk["daily: duplicates"]["level"] == "FAIL" and rep["verdict"] == "FAIL"


def test_unadjusted_split_fails(frames):
    d, s, o = frames
    d = d.copy()
    i = d.index[(d.symbol == "SYN01")][4]
    d.loc[i:, "close"] = d.loc[i:, "close"] / 2          # the series halves from day 5 on, as an unadjusted 1:1 bonus would
    _, rep, chk = run_checks(d, s, o)
    assert chk["daily: unadjusted split or bonus"]["level"] == "FAIL" and rep["verdict"] == "FAIL"


def test_bad_prices_are_dropped_and_counted_not_filled(frames):
    d, s, o = frames
    s = s.copy()
    s.loc[s.index[(s.symbol == "SYN02") & (s.time == "09:30")][3], "open"] = 0.0
    ds, rep, chk = run_checks(d, s, o)
    assert chk["stock: OHLC (missing, non-positive or inconsistent)"]["level"] == "WARN"
    bad_day = sorted(ds["calendar"])[3]
    assert EM not in ds["bars"]["SYN02"][bad_day]                       # the bar is gone, not repaired


def test_expiry_before_trade_date_fails(frames):
    d, s, o = frames
    o = o.copy()
    o.loc[o.index[5], "expiry"] = "2098-01-01"
    _, rep, chk = run_checks(d, s, o)
    assert chk["options: expiry on or after the trade date"]["level"] == "FAIL"


def test_missing_lot_size_fails(frames):
    d, s, o = frames
    o = o.copy()
    o.loc[o.index[10], "lot_size"] = None
    _, rep, chk = run_checks(d, s, o)
    assert chk["options: lot size"]["level"] == "FAIL"


def test_entry_time_off_the_bar_grid_fails(frames):
    d, s, o = frames
    _, rep, chk = run_checks(d, s, o, entry_time="09:32")
    assert chk["bars: entry and exit on the bar grid"]["level"] == "FAIL"


def test_missing_atm_options_for_a_symbol_day_is_reported(frames):
    d, s, o = frames
    o = o[~((o.symbol == "SYN01") & (o.date == sorted(set(o.date))[4]))]
    _, rep, chk = run_checks(d, s, o)
    c = chk["options: ATM strike available at entry and exit"]
    assert c["level"] == "WARN" and "31 of 32" in c["detail"]


def test_missing_band_column_warns_and_stale_closes_warn(frames):
    d, s, o = frames
    nb = d.drop(columns=["band_pct"])
    _, rep, chk = run_checks(nb, s, o)
    assert chk["daily: circuit band"]["level"] == "WARN"
    d2 = d.copy()
    idx = d2.index[d2.symbol == "SYN03"][1:7]
    d2.loc[idx, "close"] = d2.loc[idx[0], "close"]
    _, rep, chk = run_checks(d2, s, o)
    assert chk["daily: stale closes"]["level"] == "WARN"


def test_circuit_days_are_counted(frames):
    d, s, o = frames
    d = d.copy()
    i = d.index[d.symbol == "SYN01"][3]
    d.loc[i, "close"] = d.loc[d.index[d.symbol == "SYN01"][2], "close"] * 1.199
    _, rep, chk = run_checks(d, s, o)
    assert rep["counts"]["circuit_days"] >= 1


def test_stock_bars_must_agree_with_daily_close(frames):
    d, s, o = frames
    d = d.copy()
    d["close"] = d["close"] * 1.05
    _, rep, chk = run_checks(d, s, o)
    assert chk["stock vs daily close"]["level"] == "FAIL"


def test_bhavcopy_cross_check(frames):
    d, s, o = frames
    good = d[["date", "symbol", "close"]].rename(columns={"date": "DATE1", "symbol": "SYMBOL", "close": "CLOSE_PRICE"})
    _, _, chk = run_checks(d, s, o, bhav=good)
    assert chk["daily vs bhavcopy"]["level"] == "PASS"
    bad = good.copy()
    bad["CLOSE_PRICE"] = bad["CLOSE_PRICE"] * 1.02
    _, _, chk = run_checks(d, s, o, bhav=bad)
    assert chk["daily vs bhavcopy"]["level"] == "FAIL"


def test_missing_columns_fail_cleanly(frames):
    d, s, o = frames
    ds, rep = build_dataset(d.drop(columns=["turnover"]), s, o, make_mom_config(CFG))
    assert ds is None and rep["verdict"] == "FAIL"


# ---------------------------------------------------------------- CLI: refusal and round trip
def test_csv_round_trip_matches_in_memory_run(frames, tmp_path):
    d, s, o = frames
    p = write_frames(str(tmp_path), d, s, o)
    cfg = make_mom_config(CFG)
    ds, rep = load_momentum(p["daily"], p["stock"], p["option"], cfg)
    mem, _ = build_dataset(d, s, o, cfg)
    a, b = run_momentum(ds, cfg), run_momentum(mem, cfg)
    assert rep["verdict"] == "PASS" and a["metrics"]["net_pnl"] == pytest.approx(b["metrics"]["net_pnl"])


def test_cli_refuses_failed_data_unless_allowed(frames, tmp_path):
    d, s, o = frames
    d = d.copy()
    i = d.index[(d.symbol == "SYN01")][4]
    d.loc[i:, "close"] = d.loc[i:, "close"] / 2
    p = write_frames(str(tmp_path), d, s, o)
    cfgf = tmp_path / "c.json"
    cfgf.write_text(json.dumps(CFG))
    args = ["backtest", "--strategy", "momentum", "--daily", p["daily"], "--stock-bars", p["stock"],
            "--option-bars", p["option"], "--config", str(cfgf)]
    with pytest.raises(SystemExit) as e:
        cli.main(args + ["--out", str(tmp_path / "a")])
    assert "REFUSED" in str(e.value)
    assert not os.path.exists(tmp_path / "a" / "momentum_run.json")
    cli.main(args + ["--allow-flagged", "--out", str(tmp_path / "b")])
    rec = json.load(open(tmp_path / "b" / "momentum_run.json"))
    assert rec["data_flagged"] is True and rec["data_verdict"] == "FAIL"


def test_cli_validate_writes_report(frames, tmp_path):
    d, s, o = frames
    p = write_frames(str(tmp_path), d, s, o)
    cfgf = tmp_path / "c.json"
    cfgf.write_text(json.dumps(CFG))
    cli.main(["validate", "--strategy", "momentum", "--daily", p["daily"], "--stock-bars", p["stock"],
              "--option-bars", p["option"], "--config", str(cfgf), "--out", str(tmp_path / "v")])
    assert json.load(open(tmp_path / "v" / "momentum_data_report.json"))["verdict"] == "PASS"


def test_stock_mode_needs_no_option_file(frames, tmp_path):
    d, s, o = frames
    p = write_frames(str(tmp_path), d, s, o)
    cfg = make_mom_config({**CFG, "instrument": "stock"})
    ds, rep = load_momentum(p["daily"], p["stock"], None, cfg)
    assert rep["verdict"] == "PASS" and run_momentum(ds, cfg)["metrics"]["sessions_traded"] == 6
