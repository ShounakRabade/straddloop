"""Command line entry point.

    python -m straddle_lab.cli backtest --underlying u.csv --options o.csv [--config cfg.json] [--out results/]
    python -m straddle_lab.cli compare  --underlying u.csv --options o.csv
    python -m straddle_lab.cli walkforward --underlying u.csv --options o.csv
    python -m straddle_lab.cli synthetic --days 120 --out results/      # ILLUSTRATIVE ONLY
    Add --strategy orb to any command for Strategy 2 (opening range breakout, long options).
    Strategy 3 (four-leg stock options, daily data):
    python -m straddle_lab.cli backtest --strategy fourleg --options o.csv [--underlying u.csv] [--margin-csv m.csv]
    python -m straddle_lab.cli compare  --strategy fourleg --options o.csv      # parameter sweeps
    python -m straddle_lab.cli synthetic --strategy fourleg --months 24          # ILLUSTRATIVE ONLY
    Strategy 4 (previous-day gainers/losers momentum; three CSVs, see docs/MOMENTUM_RULES.md):
    python -m straddle_lab.cli validate --strategy momentum --daily d.csv --stock-bars s.csv --option-bars o.csv
    python -m straddle_lab.cli backtest --strategy momentum --daily d.csv --stock-bars s.csv --option-bars o.csv [--bhavcopy b.csv] [--allow-flagged]
    python -m straddle_lab.cli synthetic --strategy momentum --days 40           # ILLUSTRATIVE ONLY
"""
from __future__ import annotations

import argparse
import json
import os

from . import backtest as bt
from .config import make_config
from .data import load
from .synthetic import synthetic_calendar


def _fmt(v):
    if isinstance(v, float):
        return f"{v:,.2f}"
    return str(v)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="straddle_lab")
    ap.add_argument("command", choices=["backtest", "compare", "walkforward", "sensitivity", "synthetic", "validate"])
    ap.add_argument("--strategy", default="straddle", choices=["straddle", "orb", "fourleg", "momentum"])
    ap.add_argument("--margin-csv", help="fourleg: date, symbol, margin")
    ap.add_argument("--daily", help="momentum: daily CSV (date, symbol, close, turnover[, band_pct, in_fo])")
    ap.add_argument("--stock-bars", help="momentum: intraday stock bars CSV")
    ap.add_argument("--option-bars", help="momentum: intraday option bars CSV")
    ap.add_argument("--bhavcopy", help="momentum: optional bhavcopy CSV to cross-check daily closes")
    ap.add_argument("--export-dataset", help="momentum: write the dataset and its data report as JSON for the dashboard (use --from/--to to keep it browser-sized)")
    ap.add_argument("--allow-flagged", action="store_true", help="momentum: run even when the data report verdict is FAIL (results are labelled)")
    ap.add_argument("--months", type=int, default=24, help="fourleg synthetic history length")
    ap.add_argument("--underlying")
    ap.add_argument("--options")
    ap.add_argument("--symbol", default="NIFTY")
    ap.add_argument("--config", help="JSON file of parameter overrides")
    ap.add_argument("--from", dest="date_from")
    ap.add_argument("--to", dest="date_to")
    ap.add_argument("--day-type", default="all", choices=["all", "expiry", "non_expiry"])
    ap.add_argument("--margin-per-lot", type=float)
    ap.add_argument("--days", type=int, default=120)
    ap.add_argument("--out", default="results")
    a = ap.parse_args(argv)
    overrides = json.load(open(a.config)) if a.config else {}
    os.makedirs(a.out, exist_ok=True)
    if a.strategy == "fourleg":
        return _fourleg(a, overrides)
    if a.strategy == "momentum":
        return _momentum(a, overrides)

    if a.command == "synthetic":
        print("ILLUSTRATIVE SYNTHETIC SESSIONS: model output, not NSE market data.")
        sessions = synthetic_calendar(a.days)
    else:
        if not (a.underlying and a.options):
            ap.error("--underlying and --options are required")
        sessions, rep = load(a.underlying, a.options, a.symbol)
        json.dump(rep, open(os.path.join(a.out, "data_report.json"), "w"), indent=1, default=str)
        for e in rep["errors"]:
            print("ERROR:", e)
        for w in rep["warnings"]:
            print("WARNING:", w)
        print(f"{len(sessions)} sessions loaded, bar interval {rep.get('bar_minutes')} min")
        if a.command == "validate" or not sessions:
            return
    sessions = bt.select_sessions(sessions, a.date_from, a.date_to, a.day_type)

    if a.command in ("backtest", "synthetic"):
        cfg = bt._make(a.strategy, overrides)
        out = bt.run(sessions, cfg, a.margin_per_lot, strategy=a.strategy)
        if a.strategy == "orb":
            bt.export_orb_trades(out["results"], os.path.join(a.out, "orb_trades.csv"))
        else:
            bt.export_trades(out["results"], os.path.join(a.out, "trades.csv"))
            bt.export_daily(out["results"], os.path.join(a.out, "daily.csv"))
        bt.save_run_record(out, os.path.join(a.out, "run.json"))
        for k, v in out["metrics"].items():
            if k not in ("equity_curve", "monthly", "worst_5pct_days", "worst_days"):
                print(f"{k:32s} {_fmt(v)}")
    elif a.command == "compare":
        res = bt.compare(sessions, overrides, strategy=a.strategy)
        json.dump(res, open(os.path.join(a.out, f"compare_{a.strategy}.json"), "w"), indent=1, default=str)
        print(f"{'exp':4s}{'variant':44s}{'traded':>7s}{'net':>12s}{'avg/day':>10s}{'maxDD':>11s}{'ES5':>10s}")
        for r in res["rows"]:
            print(f"{r['experiment']:4s}{r['variant']:44s}{r['sessions_traded'] or 0:7d}{(r['net_pnl'] or 0):12,.0f}"
                  f"{(r['avg_daily_pnl'] or 0):10,.0f}{(r['max_drawdown'] or 0):11,.0f}{(r['es5'] or 0):10,.0f}")
        print(f"{res['configs_tested']} configurations tested on the same data: the best row is in-sample.")
    elif a.command == "sensitivity":
        if a.strategy == "orb":
            res = bt.sensitivity(sessions, "target_points", [10, 15, 20, 25, 30, 35, 40, 50], overrides, strategy="orb")
        else:
            res = bt.sensitivity(sessions, "sl_pct", [10, 20, 30, 36, 45, 60, 80, 100], overrides)
        print(json.dumps(res, indent=1, default=str))
    elif a.command == "walkforward":
        if a.strategy == "orb":
            grid = [{"target_points": t, "confirm_window": w} for t in (20, 30, 40, 1e9) for w in (1, 2)]
        else:
            grid = [{"sl_pct": s, "max_reentries_per_side": r} for s in (25, 36, 50, 75) for r in (0, 1)]
        res = bt.walk_forward(sessions, grid, base_overrides=overrides, strategy=a.strategy)
        json.dump(res, open(os.path.join(a.out, "walkforward.json"), "w"), indent=1, default=str)
        for f in res["folds"]:
            print(f)
        print("OOS net:", _fmt(res["oos_metrics"].get("net_pnl")), "configs per fold:", res["configs_tested_per_fold"])


def _momentum(a, overrides):
    from . import momentum as mo
    from .momentum_data import build_dataset, load_momentum, synthetic_frames, write_frames
    cfg = mo.make_mom_config(overrides)
    if a.command == "synthetic":
        print("ILLUSTRATIVE SYNTHETIC DATA: model output, not NSE market data. Dates are in 2099.")
        frames = synthetic_frames(n_symbols=max(6, 2 * cfg['k'] + 2), n_days=a.days, n_strikes=1)
        write_frames(a.out, *frames)
        ds, rep = build_dataset(*frames, cfg=cfg)
        label = "synthetic (illustrative)"
    else:
        if not (a.daily and a.stock_bars) or (cfg["instrument"] == "options" and not a.option_bars):
            raise SystemExit("--daily and --stock-bars are required for --strategy momentum, and --option-bars unless instrument is stock")
        ds, rep = load_momentum(a.daily, a.stock_bars, a.option_bars, cfg, a.bhavcopy)
        label = "user CSV"
    json.dump(rep, open(os.path.join(a.out, "momentum_data_report.json"), "w"), indent=1, default=str)
    print(f"DATA QUALITY VERDICT: {rep['verdict']}")
    for c in rep["checks"]:
        if c["level"] in ("WARN", "FAIL"):
            print(f"  {c['level']:4s} {c['check']}: {c['detail']}")
    if ds is None:
        raise SystemExit("data could not be read: fix the FAIL checks above")
    if a.export_dataset:
        from .momentum_data import dataset_to_json, slice_dataset
        part = slice_dataset(ds, a.date_from, a.date_to) if (a.date_from or a.date_to) else ds
        with open(a.export_dataset, "w") as f:
            f.write(dataset_to_json(part, rep, label))
        print(f"dataset for the dashboard written to {a.export_dataset} ({len(part['calendar'])} days, {os.path.getsize(a.export_dataset) / 1e6:.1f} MB)")
    if a.command == "validate":
        return
    if rep["verdict"] == "FAIL" and not a.allow_flagged:
        raise SystemExit("REFUSED: the data report has FAIL checks, so a backtest would not mean anything. "
                         "Fix the data, or pass --allow-flagged to run anyway (results will be labelled DATA FLAGGED).")
    if a.command in ("backtest", "synthetic"):
        out = mo.run_momentum(ds, cfg)
        flagged = rep["verdict"] == "FAIL"
        if flagged:
            print("*** DATA FLAGGED: run despite FAIL checks. Do not rely on these numbers. ***")
        with open(os.path.join(a.out, "momentum_trades.csv"), "w") as f:
            f.write("date,mode,symbol,side,bias,instrument,expiry,strike,qty,entry_t,entry_px,exit_t,exit_px,gross,costs,net\n")
            for r in out["results"]:
                for lg in r.get("legs", []):
                    f.write(",".join(str(x) for x in [r["date"], r["mode"], lg["symbol"], lg["side"], lg["bias"], lg["instrument"],
                            lg["expiry"] or "", lg["strike"] if lg["strike"] is not None else "", lg["qty"], lg["entry_t"], lg["entry_px"],
                            lg["exit_t"], lg["exit_px"], round(lg["gross"], 2), round(lg["costs"], 2), round(lg["net"], 2)]) + "\n")
        with open(os.path.join(a.out, "momentum_daily.csv"), "w") as f:
            f.write("date,mode,status,reason,gross,costs,net\n")
            for r in out["results"]:
                f.write(",".join(str(x) for x in [r["date"], r.get("mode") or "", r["status"], r["reason"],
                        round(r.get("gross", 0), 2), round(r.get("costs", 0), 2), round(r.get("net", 0), 2)]) + "\n")
        rec = {"data": label, "data_verdict": rep["verdict"], "data_flagged": flagged, "config": out["config"],
               "config_hash": mo.mom_config_hash(cfg), "data_counts": rep["counts"],
               "metrics": {k: v for k, v in out["metrics"].items() if k not in ("equity_curve", "worst_5pct_days")}}
        json.dump(rec, open(os.path.join(a.out, "momentum_run.json"), "w"), indent=1, default=str)
        for k, v in out["metrics"].items():
            if k not in ("equity_curve", "monthly", "worst_5pct_days"):
                print(f"{k:32s} {_fmt(v)}")
    else:
        print("command not available for momentum; use validate, backtest or synthetic")


def _fourleg(a, overrides):
    from . import fourleg as fl
    from .fourleg_data import load_fourleg, synthetic_universe
    if a.command == "synthetic":
        print("ILLUSTRATIVE SYNTHETIC DATA: model output with placeholder spots and lot sizes, not NSE market data.")
        datasets = synthetic_universe(n_months=a.months)
    else:
        if not a.options:
            raise SystemExit("--options is required for --strategy fourleg")
        datasets, rep = load_fourleg(a.options, a.underlying, a.margin_csv, a.symbol if a.symbol != "NIFTY" else None)
        json.dump(rep, open(os.path.join(a.out, "data_report.json"), "w"), indent=1, default=str)
        for e in rep["errors"]:
            print("ERROR:", e)
        for w in rep["warnings"]:
            print("WARNING:", w)
        print(f"{len(datasets)} stocks loaded")
        if a.command == "validate" or not datasets:
            return
        if "symbols" not in overrides:
            overrides = {**overrides, "symbols": [d["symbol"] for d in datasets]}
    cfg = fl.make_fl_config(overrides)
    if a.command in ("backtest", "synthetic"):
        out = fl.run_fourleg(datasets, cfg)
        with open(os.path.join(a.out, "fourleg_months.csv"), "w") as f:
            f.write("policy,symbol,expiry,status,reason,entry_date,spot,sc,lc,sp,lp,lc_wing,lp_wing,margin0,target,exit_date,exit_reason,gross,costs,net,roim_pct,roac_pct,mae\n")
            for r in out["A"] + out["B"]:
                lg = r.get("legs") or []
                ks = [x["strike"] for x in lg] if lg else ["", "", "", ""]
                w = [lg[1]["wing_dist"], lg[3]["wing_dist"]] if lg else ["", ""]
                vals = [r["policy"], r["symbol"], r["expiry"], r["status"], r.get("reason") or "", r.get("entry_date", ""),
                        r.get("entry_spot", ""), *ks, *w] + [("" if r.get(k) is None else (round(r[k], 2) if isinstance(r[k], float) else r[k]))
                                                         for k in ("margin0", "target", "exit_date", "exit_reason", "gross", "costs", "net", "roim", "roac", "mae")]
                f.write(",".join(str(v) for v in vals) + "\n")
        rec = {"config": cfg, "data_sources": sorted({d["source"] for d in datasets}),
               "metrics": {p: {k: v for k, v in out["metrics"][p].items() if k != "equity_curve"} for p in "AB"},
               "comparison": {k: v for k, v in out["comparison"].items() if k != "held_rows"},
               "split": {p: fl.split_metrics(out[p]) for p in "AB"}}
        json.dump(rec, open(os.path.join(a.out, "fourleg_run.json"), "w"), indent=1, default=str)
        keys = ("traded", "pct_target", "avg_days_to_target", "net_pnl", "avg_net", "avg_month_net", "total_roim_pct",
                "total_roac_pct", "max_adverse_mtm", "max_drawdown", "avg_margin_change_pct", "pct_itm_at_exit")
        print(f"{'':28s}{'Policy A':>16s}{'Policy B':>16s}")
        for k in keys:
            print(f"{k:28s}{_fmt(out['metrics']['A'].get(k)):>16s}{_fmt(out['metrics']['B'].get(k)):>16s}")
        c = out["comparison"]
        print("B minus A, total:", _fmt(c.get("incremental_total")), " months held beyond A's schedule:", c.get("held_beyond_schedule"),
              " incremental after capital cost:", _fmt(c.get("held_incremental_after_capital")))
    elif a.command == "compare":
        res = {name: fl.fl_sweep(datasets, name, overrides) for name in fl.FL_SWEEPS}
        json.dump(res, open(os.path.join(a.out, "fourleg_sweeps.json"), "w"), indent=1, default=str)
        for name, sw in res.items():
            print(sw["title"])
            for r in sw["rows"]:
                print(f"  {r['label']:44s} A {_fmt(r['A']['net_pnl']):>14s}  B {_fmt(r['B']['net_pnl']):>14s}")
        print("Every row uses the same data: the best row is in-sample.")
    else:
        print("command not available for fourleg; use backtest, compare, validate or synthetic")


if __name__ == "__main__":
    main()
