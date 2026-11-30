"""Cross-check web/fourleg_engine.js against the Python four-leg module (Strategy 3).

1. Generator parity: both generate four stocks and every scenario; underlying and option values must match.
2. Simulator parity: JS runs the *Python-generated* datasets under 12 configs; every month's status,
   reason, strikes, entry and exit fills, exit date/reason, net P&L and initial margin must match,
   and so must the policy metrics and the A-vs-B comparison.
Run: python3 tools/parity_fourleg.py   (needs node on PATH)
"""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from straddle_lab.fourleg import make_fl_config, run_fourleg
from straddle_lab.fourleg_data import FL_SCENARIOS, generate_fl, scenario_dataset, synthetic_universe

CONFIGS = [{}, {"b_mode": "physical"}, {"strike_round": "outward", "target_exec": "next_close"},
           {"strike_round": "inward", "short_call_pct": 3.0, "short_put_pct": 7.0},
           {"short_call_lots": 4, "long_call_lots": 8, "short_put_lots": 4, "long_put_lots": 4},
           {"target_pct_margin": 0.0, "a_max_loss_pct": 10.0, "b_max_loss_pct": 0.0},
           {"use_quotes": False, "slip_pct": 3.0, "slip_ticks": 2, "min_volume": 500},
           {"entry_rule": "dte", "entry_dte": 25, "a_exit_dte": 10, "b_exit_dte": 3},
           {"margin_mode": "fixed", "fixed_margin": {"RELIANCE": 150000, "HDFCBANK": 120000, "ICICIBANK": 160000, "SBIN": 140000}},
           {"missing_wing": "nearest", "wing_width": 55.0, "max_spread_pct": 8.0},
           {"price_field": "settle", "delivery_margin": False, "scan_pct": 15.0, "exposure_pct": 5.0},
           {"b_mode": "physical", "target_pct_margin": 25.0, "b_max_loss_pct": 60.0, "entry_delay": 3}]
METRICS = ("traded", "net_pnl", "pct_target", "avg_days_to_target", "total_roim_pct", "total_roac_pct", "max_drawdown",
           "max_adverse_mtm", "avg_margin_change_pct", "pct_itm_at_exit", "max_deliverable_notional", "avg_month_net")
COMPARE = ("pairs", "incremental_total", "pct_b_better", "held_beyond_schedule", "held_incremental_mean", "held_capital_cost")


def strip(ds):
    return {k: v for k, v in ds.items() if k != "params"}


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    uni = synthetic_universe(n_months=6, overrides={"strike_missing_prob": 0.03})
    scen = [scenario_dataset(k) for k in FL_SCENARIOS]
    datasets = uni + scen
    runs = []
    for ci, ov in enumerate(CONFIGS):
        for gi, group in enumerate((uni, scen)):
            syms = sorted({d["symbol"] for d in group})
            cfg = make_fl_config({"symbols": syms, **ov})
            if gi == 1:   # scenarios all use RELIANCE: run one at a time
                outs = [run_fourleg([d], cfg) for d in group]
            else:
                outs = [run_fourleg(group, cfg)]
            for oi, out in enumerate(outs):
                runs.append({"ci": ci, "gi": gi, "oi": oi, "cfg": cfg,
                             "results": [summ(r) for r in out["A"] + out["B"]],
                             "metrics": {p: {k: out["metrics"][p].get(k) for k in METRICS} for p in "AB"},
                             "compare": {k: out["comparison"].get(k) for k in COMPARE}})
    with tempfile.TemporaryDirectory() as td:
        json.dump({"datasets": [strip(d) for d in datasets], "params": [d["params"] for d in datasets],
                   "n_uni": len(uni), "runs": runs}, open(os.path.join(td, "in.json"), "w"))
        out = subprocess.run(["node", os.path.join(here, "parity_fourleg.js"), os.path.join(td, "in.json")],
                             capture_output=True, text=True)
    print(out.stdout)
    if out.returncode:
        print(out.stderr)
        sys.exit(1)


def summ(r):
    return {"symbol": r["symbol"], "expiry": r["expiry"], "status": r["status"], "reason": r["reason"],
            "strikes": [lg["strike"] for lg in r.get("legs", [])], "entry": [lg["entry_px"] for lg in r.get("legs", [])],
            "exit": [lg.get("exit_px") for lg in r.get("legs", [])], "exit_date": r.get("exit_date"),
            "exit_reason": r.get("exit_reason"), "net": r.get("net"), "margin0": r.get("margin0")}


if __name__ == "__main__":
    main()
