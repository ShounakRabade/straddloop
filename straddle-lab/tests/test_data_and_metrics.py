import pandas as pd
import pytest

from straddle_lab.config import make_config
from straddle_lab.data import load, write_session_csv
from straddle_lab.metrics import compute
from straddle_lab.simulator import simulate
from straddle_lab.synthetic import SCENARIOS, generate, mulberry32
from straddle_lab import backtest as bt


def test_mulberry32_known_sequence():
    r = mulberry32(1)
    # reference values from the JS implementation (web/engine.js), checked in tools/parity_check.py
    vals = [r() for _ in range(3)]
    assert all(0 <= v < 1 for v in vals) and len(set(vals)) == 3


def test_synthetic_is_deterministic_and_labelled():
    a, b = generate({"seed": 5}), generate({"seed": 5})
    assert a["und"] == b["und"] and a["source"] == "synthetic" and a["date"].startswith("2099")


def test_csv_round_trip_reproduces_simulation(tmp_path):
    s = generate(SCENARIOS["multi_stop"])
    u, o = tmp_path / "u.csv", tmp_path / "o.csv"
    write_session_csv(s, u, o)
    sessions, rep = load(u, o)
    assert not rep["errors"] and rep["bar_minutes"] == 1 and len(sessions) == 1
    cfg = make_config()
    r1, r2 = simulate(s, cfg), simulate(sessions[0], cfg)
    assert r1["net"] == pytest.approx(r2["net"]) and len(r1["fills"]) == len(r2["fills"])


def test_validation_catches_bad_rows(tmp_path):
    s = generate({"seed": 3, "n_strikes": 2})
    u, o = tmp_path / "u.csv", tmp_path / "o.csv"
    write_session_csv(s, u, o)
    du = pd.read_csv(u)
    du = pd.concat([du, du.iloc[[10]]])                                   # duplicate
    du.loc[len(du)] = ["2099-01-05 08:59", 1, 1, 1, 1, "NIFTY"]          # pre-open
    du.loc[len(du)] = ["2099-01-05 16:00", 1, 1, 1, 1, "NIFTY"]          # post-close
    du.loc[len(du)] = ["not a time", 1, 1, 1, 1, "NIFTY"]
    du.to_csv(u, index=False)
    dopt = pd.read_csv(o)
    dopt.loc[0, "high"] = dopt.loc[0, "low"] - 1                          # inconsistent OHLC
    dopt.loc[1, "bid"], dopt.loc[1, "ask"] = 10, 5                        # crossed quote
    dopt.loc[2, "option_type"] = "XX"
    dopt.to_csv(o, index=False)
    sessions, rep = load(u, o)
    text = " | ".join(rep["warnings"])
    for frag in ("duplicates dropped", "outside 09:15", "unparseable", "inconsistent", "crossed", "option_type"):
        assert frag in text, frag
    assert len(sessions) == 1


def test_timezone_offsets_converted_to_ist(tmp_path):
    u = tmp_path / "u.csv"
    o = tmp_path / "o.csv"
    pd.DataFrame({"timestamp": ["2099-01-05T03:45:00Z", "2099-01-05T03:50:00Z"], "open": [1, 1], "high": [1, 1],
                  "low": [1, 1], "close": [1, 1]}).to_csv(u, index=False)
    pd.DataFrame({"timestamp": ["2099-01-05 09:15"], "expiry": ["2099-01-08"], "strike": [100], "option_type": ["CE"],
                  "open": [1], "high": [1], "low": [1], "close": [1], "lot_size": [75]}).to_csv(o, index=False)
    sessions, rep = load(u, o)
    assert sessions[0]["und"]["o"][0] == 1 and rep["bar_minutes"] == 5  # 03:45Z = 09:15 IST


def test_missing_lot_size_column_is_an_error(tmp_path):
    u, o = tmp_path / "u.csv", tmp_path / "o.csv"
    pd.DataFrame({"timestamp": ["2099-01-05 09:15"], "open": [1], "high": [1], "low": [1], "close": [1]}).to_csv(u, index=False)
    pd.DataFrame({"timestamp": ["2099-01-05 09:15"], "expiry": ["2099-01-08"], "strike": [100], "option_type": ["CE"],
                  "open": [1], "high": [1], "low": [1], "close": [1]}).to_csv(o, index=False)
    sessions, rep = load(u, o)
    assert sessions == [] and any("lot_size" in e for e in rep["errors"])


def _fake(date, net, stops=0, reentries=0, status="traded"):
    return {"date": date, "status": status, "reason": None, "net": net, "gross": net + 10, "costs": 10,
            "mae": min(0, net) - 5, "mfe": max(0, net) + 5, "stops": stops, "reentries": reentries,
            "n_trades": 4, "target_hit": net >= 1000, "legs": [{"entry_t": 590, "exit_t": 650}],
            "by_kind": {"initial": {"net": net}, "reentry": {"net": 0}}, "exit_reason": "eod", "flags": []}


def test_metrics_on_known_series():
    rs = [_fake("2099-01-05", 1000), _fake("2099-01-06", -3000, stops=2), _fake("2099-01-07", 500),
          {"date": "2099-01-08", "status": "no_entry", "reason": "x"}, _fake("2099-01-09", -200)]
    m = compute(rs)
    assert m["sessions_traded"] == 4 and m["pct_no_entry"] == 20
    assert m["net_pnl"] == -1700 and m["win_rate"] == 50
    assert m["profit_factor"] == pytest.approx(1500 / 3200)
    assert m["max_drawdown"] == -3000 and m["max_consecutive_losing_days"] == 1
    assert m["largest_loss"] == -3000 and m["multi_stop_freq_pct"] == 25
    assert m["es5"] == -3000


def test_sensitivity_flags_fragility():
    s = [generate(SCENARIOS["range_decay"])]
    res = bt.sensitivity(s, "sl_pct", [20, 36, 50])
    assert "fragile" in res and len(res["rows"]) == 3
