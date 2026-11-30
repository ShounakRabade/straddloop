"""Cross-check web/engine.js against the Python engine.

1. Generator parity: both generate every scenario plus a 30-session calendar; underlying and option
   prices must match.
2. Simulator parity: JS simulates the *Python-generated* sessions under 12 configs; every fill
   (time, side, strike, action, price) and the net P&L must match.
3. Metrics parity on the calendar backtest.
4. Strategy 2 (ORB): JS ORB.run on the same sessions plus the ORB scenarios under 12 ORB configs;
   fills, trade exits, net P&L and the ORB metrics must match.
Run: python3 tools/parity_check.py   (needs node on PATH)
"""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from straddle_lab import make_config, simulate
from straddle_lab.metrics import compute
from straddle_lab.synthetic import SCENARIOS, generate, synthetic_calendar
from straddle_lab.orb import ORB_SCENARIOS, make_orb_config, run_orb

ORB_CONFIGS = [{}, {"breakout_def": "close"}, {"confirm_window": 2, "setup_refresh": "first_only"},
               {"entry_exec": "fine_break"}, {"target_basis": "index", "target_points": 25.0},
               {"strike_mode": "delta", "target_delta": 0.4}, {"emergency_stop_pct": 40.0, "target_exec": "close_next_open"},
               {"max_trades": 2, "allow_same_dir": True, "allow_opposite_dir": True}, {"stop_buffer": 5.0, "stop_trigger": "close"},
               {"same_bar_rule": "target_first", "strike_offset": -1, "reversal_def": "close_below_prev"},
               {"cancel_inside_range": True, "confirm_window": 3, "max_chase": 15.0, "both_sides_rule": "skip_day"},
               {"max_or_width_rel": 1.1, "min_gap_pct": -0.3, "max_loss_per_lot": 1500.0, "use_quotes": False, "target_basis": "none"}]
ORB_METRICS = ("net_pnl", "win_rate", "max_drawdown", "es5", "trades", "trade_win_rate", "expectancy", "trade_profit_factor",
               "avg_mae", "avg_mfe", "target_rate", "structural_rate", "breakouts")

CONFIGS = [{}, {"entry_condition": "close"}, {"entry_mode": "at_or_end"}, {"sl_pct": 20.0},
           {"stop_type": "combined"}, {"target_mode": "initial"}, {"target_mode": "none"},
           {"max_reentries_per_side": 3, "reentry_after_second_stop": True},
           {"reentry_trigger": "opposite_decay", "reentry_strike": "closest_premium"},
           {"reentry_eval": "candle_close", "use_quotes": False, "stop_fill": "bar_high"},
           {"reentry_require_opposite_open": False, "max_loss_per_lot": 2000.0},
           {"candle_minutes": 15, "or_minutes": 30, "reentry_strike": "nearest_otm"},
           {"entry_strike_offset": 2}, {"entry_strike_offset": -1, "stop_type": "combined"}]

def main():
    here = os.path.dirname(os.path.abspath(__file__))
    sessions = [generate(sc) for sc in SCENARIOS.values()] + synthetic_calendar(30, seed=3)
    py = []
    for ci, ov in enumerate(CONFIGS):
        cfg = make_config(ov)
        for si, s in enumerate(sessions):
            r = simulate(s, cfg)
            py.append({"ci": ci, "si": si, "status": r["status"], "net": r.get("net"),
                       "fills": [[f["t"], f["side"], f["strike"], f["action"], f["px"]] for f in r["fills"]]})
    m = compute([simulate(s, make_config()) for s in sessions[len(SCENARIOS):]])
    pm = {k: m[k] for k in ("net_pnl", "win_rate", "max_drawdown", "es5", "profit_factor", "stop_freq_pct")}
    orb_sessions = [generate(sc) for sc in ORB_SCENARIOS.values()]
    orb = []
    for ci, ov in enumerate(ORB_CONFIGS):
        for gi, group in enumerate((orb_sessions, sessions[len(SCENARIOS):])):
            run = run_orb(group, make_orb_config(ov))
            orb.append({"ci": ci, "gi": gi, "metrics": {k: run["metrics"].get(k) for k in ORB_METRICS},
                        "results": [{"status": r["status"], "net": r.get("net"),
                                     "fills": [[f["t"], f["side"], f["strike"], f["action"], f["px"], f["reason"]] for f in r["fills"]]}
                                    for r in run["results"]]})
    with tempfile.TemporaryDirectory() as td:
        json.dump({"orb_sessions": [{k: v for k, v in s.items() if k != "params"} for s in orb_sessions],
                   "orb_configs": ORB_CONFIGS, "orb": orb,
                   "sessions": [{k: v for k, v in s.items() if k != "params"} for s in sessions],
                   "params": [s["params"] for s in sessions], "configs": CONFIGS, "py": py, "pm": pm},
                  open(os.path.join(td, "in.json"), "w"))
        out = subprocess.run(["node", os.path.join(here, "parity_check.js"), os.path.join(td, "in.json")],
                             capture_output=True, text=True)
    print(out.stdout)
    if out.returncode:
        print(out.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
