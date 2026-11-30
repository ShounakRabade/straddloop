"""Cross-check web/momentum_engine.js against the Python momentum module (Strategy 4).

1. Generator parity: the JS generator and Python synthetic_frames + build_dataset must produce the same calendar,
   daily records, stock bars and option bars (every value within one cent).
2. Simulator parity: JS runs the *Python-built* dataset under 14 configs; every session's status, reason, ranked
   names, legs (instrument, strike, quantity, fills, net) and the session metrics must match.
Run: python3 tools/parity_momentum.py   (needs node on PATH)
"""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from straddle_lab.momentum import make_mom_config, run_momentum
from straddle_lab.momentum_data import build_dataset, synthetic_frames

PARAMS = {"n_symbols": 8, "n_days": 20, "seed": 7, "n_strikes": 2}
BASE = {"universe_n": 8, "k": 2}
CONFIGS = [{}, {"instrument": "stock"}, {"instrument": "stock", "leverage": 5.0, "short_borrow_pct_pa": 8.0, "interest_days": 2},
           {"bearish_instrument": "short_stock"}, {"bullish_instrument": "long_stock", "bearish_instrument": "short_stock", "lots_per_leg": 3},
           {"universe_n": 6, "k": 1}, {"expiry_choice": "next"},
           {"weekday_modes": {"Mon": "reversal", "Tue": "momentum", "Wed": "skip"}},
           {"entry_time": "10:00", "exit_time": "15:00"},
           {"opt_slip_pct": 2.0, "opt_slip_ticks": 2, "brokerage_per_order": 40.0, "tick": 0.1},
           {"exclude_circuit": False, "circuit_tol_pct": 5.0}, {"skip_expiry_day": False, "expiry_choice": "nearest"},
           {"instrument": "stock", "capital_per_leg": 90000.0, "eq_slip_pct": 0.2, "eq_slip_ticks": 1},
           {"k": 3, "universe_n": 8, "weekday_modes": {"Fri": "reversal"}}]
METRICS = ("sessions_traded", "net_pnl", "gross_pnl", "costs", "win_rate", "max_drawdown", "legs_traded", "leg_win_rate",
           "max_intraday_adverse", "max_intraday_favourable", "avg_legs_per_day")


def summ(r):
    legs = r.get("legs", [])
    return {"date": r["date"], "status": r["status"], "reason": r["reason"], "mode": r.get("mode"),
            "gainers": [g[0] for g in r.get("gainers", [])], "losers": [g[0] for g in r.get("losers", [])],
            "legs": [[lg["symbol"], lg["instrument"], lg["bias"], lg["strike"], lg["qty"], lg["entry_px"], lg["exit_px"], lg["net"], lg["expiry"]] for lg in legs],
            "net": r.get("net"), "mae": r.get("mae"), "flags": r.get("flags")}


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ds, rep = build_dataset(*synthetic_frames(**PARAMS), cfg=make_mom_config(BASE))
    assert rep["verdict"] == "PASS", rep["verdict"]
    runs = []
    for ci, ov in enumerate(CONFIGS):
        cfg = make_mom_config({**BASE, **ov})
        out = run_momentum(ds, cfg)
        runs.append({"ci": ci, "cfg": {k: v for k, v in cfg.items() if k != "bar_minutes"}, "results": [summ(r) for r in out["results"]],
                     "metrics": {k: out["metrics"].get(k) for k in METRICS}})
    with tempfile.TemporaryDirectory() as td:
        json.dump({"params": PARAMS, "ds": ds, "runs": runs}, open(os.path.join(td, "in.json"), "w"))
        out = subprocess.run(["node", os.path.join(here, "parity_momentum.js"), os.path.join(td, "in.json")], capture_output=True, text=True)
    print(out.stdout)
    if out.returncode:
        print(out.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
