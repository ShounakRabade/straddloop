"""Multi-session backtests, variant comparison (Experiments A–F), sensitivity and walk-forward."""
from __future__ import annotations

import csv
import json
import math
import time

from .config import config_hash, make_config
from .metrics import compute, regime_tags
from .simulator import simulate
from . import orb as _orb

# Experiment variants: (experiment, name, overrides relative to the original rules)
VARIANTS = [
    ("—", "Original rules", {}),
    ("A", "Close inside range", {"entry_condition": "close"}),
    ("A", "Body inside range", {"entry_condition": "body"}),
    ("A", "Overlap (no real filter)", {"entry_condition": "overlap"}),
    ("A", "Entry at 09:45 (at_or_end)", {"entry_mode": "at_or_end"}),
    ("A", "15-min opening range", {"or_minutes": 15}),
    ("A", "60-min opening range", {"or_minutes": 60}),
    ("A", "OR width ≤ 0.6% filter", {"max_or_width_pct": 0.6}),
    ("B", "Stop 20% per leg", {"sl_pct": 20.0}),
    ("B", "Stop 50% per leg", {"sl_pct": 50.0}),
    ("B", "Stop 75% per leg", {"sl_pct": 75.0}),
    ("B", "Combined-premium stop 36%", {"stop_type": "combined"}),
    ("B", "Time exit 13:30", {"exit_time": "13:30"}),
    ("B", "36% stop + ₹2,000 daily loss cap", {"max_loss_per_lot": 2000.0}),
    ("C", "No re-entry", {"reentry_enabled": False}),
    ("C", "Up to 3 re-entries per side", {"max_reentries_per_side": 3, "reentry_after_second_stop": True}),
    ("C", "Re-entry only after opposite decays to 66%", {"reentry_trigger": "opposite_decay"}),
    ("C", "Re-entry on 5-min closes only", {"reentry_eval": "candle_close"}),
    ("D", "Target ₹500", {"target_per_lot": 500.0}),
    ("D", "Target ₹2,500", {"target_per_lot": 2500.0}),
    ("D", "Target 30% of premium", {"target_basis": "pct_premium", "target_pct": 30.0}),
    ("D", "No target (EOD exit only)", {"target_mode": "none"}),
    ("D", "Initial-position target", {"target_mode": "initial"}),
    ("D", "Target ₹1,000 + ₹1,500 loss cap", {"max_loss_per_lot": 1500.0}),
    ("E", "Skip expiry day", {"skip_expiry_day": True}),
    ("E", "IV proxy ≥ 12%", {"min_iv_proxy": 12.0}),
    ("E", "Entry spread ≤ 2%", {"max_entry_spread_pct": 2.0}),
    ("F", "No new positions after 12:00", {"reentry_cutoff": "12:00"}),
    ("F", "Exit 14:45", {"exit_time": "14:45"}),
]


def select_sessions(sessions, date_from=None, date_to=None, day_type="all", direction=None):
    out = []
    for s in sessions:
        if date_from and s["date"] < date_from:
            continue
        if date_to and s["date"] > date_to:
            continue
        is_exp = any(e["expiry"] == s["date"] for e in s["expiries"])
        if day_type == "expiry" and not is_exp:
            continue
        if day_type == "non_expiry" and is_exp:
            continue
        if direction and regime_tags(s).get("direction") != direction:
            continue
        out.append(s)
    return out


def run(sessions, cfg, margin_per_lot=None, strategy="straddle"):
    t = time.time()
    if strategy == "orb":
        out = _orb.run_orb(sessions, cfg, margin_per_lot)
        out.update(config_hash=config_hash(cfg), data_sources=sorted({s.get("source", "?") for s in sessions}),
                   runtime_s=time.time() - t)
        return out
    results = [simulate(s, cfg) for s in sessions]
    return {"config": cfg, "config_hash": config_hash(cfg), "results": results,
            "metrics": compute(results, cfg["lots"], margin_per_lot),
            "data_sources": sorted({s.get("source", "?") for s in sessions}),
            "runtime_s": time.time() - t}


def _make(strategy, overrides):
    return _orb.make_orb_config(overrides) if strategy == "orb" else make_config(overrides)


COMPARE_KEYS = {
    "straddle": ("sessions_traded", "net_pnl", "avg_daily_pnl", "win_rate", "profit_factor", "max_drawdown",
                 "es5", "largest_loss", "stop_freq_pct", "reentry_net", "costs", "t_stat_mean"),
    "orb": ("sessions_traded", "trades", "net_pnl", "avg_daily_pnl", "trade_win_rate", "expectancy",
            "trade_profit_factor", "max_drawdown", "es5", "target_rate", "structural_rate", "costs", "trade_t_stat"),
}


def compare(sessions, base_overrides=None, variants=None, strategy="straddle"):
    if variants is None:
        variants = _orb.ORB_VARIANTS if strategy == "orb" else VARIANTS
    rows = []
    for exp, name, ov in variants:
        cfg = _make(strategy, {**(base_overrides or {}), **ov})
        m = run(sessions, cfg, strategy=strategy)["metrics"]
        rows.append({"experiment": exp, "variant": name, "overrides": ov,
                     **{k: m.get(k) for k in COMPARE_KEYS[strategy]}})
    return {"rows": rows, "configs_tested": len(variants)}


def sensitivity(sessions, param, values, base_overrides=None, strategy="straddle"):
    rows = []
    for v in values:
        m = run(sessions, _make(strategy, {**(base_overrides or {}), param: v}), strategy=strategy)["metrics"]
        rows.append({param: v, "net_pnl": m.get("net_pnl"), "avg_daily_pnl": m.get("avg_daily_pnl"),
                     "max_drawdown": m.get("max_drawdown"), "stop_freq_pct": m.get("stop_freq_pct"),
                     "trades": m.get("trades"), "expectancy": m.get("expectancy")})
    nets = [r["net_pnl"] or 0 for r in rows]
    best = max(range(len(nets)), key=lambda i: nets[i])
    pos = [x > 0 for x in nets]
    run_len = 0
    j = best
    while j >= 0 and pos[j]:
        run_len += 1
        j -= 1
    j = best + 1
    while j < len(pos) and pos[j]:
        run_len += 1
        j += 1
    fragile = nets[best] > 0 and run_len < 3
    return {"param": param, "rows": rows, "best_value": values[best], "positive_neighbourhood": run_len,
            "fragile": fragile,
            "note": ("FRAGILE: profitable only in a narrow band" if fragile else
                     "no profitable setting" if nets[best] <= 0 else "profitable across ≥3 adjacent settings")}


def walk_forward(sessions, grid: list[dict], n_folds=4, score="avg_daily_pnl", base_overrides=None, strategy="straddle"):
    """Anchored walk-forward: choose the best grid config on all earlier folds, report the next fold.
    Reported performance is the concatenation of out-of-sample folds only."""
    ss = sorted(sessions, key=lambda s: s["date"])
    size = math.ceil(len(ss) / n_folds)
    folds = [ss[i:i + size] for i in range(0, len(ss), size)]
    out, oos_results = [], []
    for j in range(1, len(folds)):
        train = [s for f in folds[:j] for s in f]
        best, best_score = None, -math.inf
        for g in grid:
            m = run(train, _make(strategy, {**(base_overrides or {}), **g}), strategy=strategy)["metrics"]
            sc = m.get(score)
            if sc is not None and sc > best_score:
                best, best_score = g, sc
        if best is None:
            continue
        test = run(folds[j], _make(strategy, {**(base_overrides or {}), **best}), strategy=strategy)
        oos_results += test["results"]
        out.append({"fold": j, "train": [train[0]["date"], train[-1]["date"]],
                    "test": [folds[j][0]["date"], folds[j][-1]["date"]], "chosen": best,
                    "in_sample_score": best_score, "oos_score": test["metrics"].get(score)})
    oos = _orb.orb_metrics(oos_results) if strategy == "orb" else compute(oos_results)
    return {"folds": out, "configs_tested_per_fold": len(grid), "oos_metrics": oos}


def export_trades(results, path):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "time", "leg", "kind", "side", "strike", "expiry", "action", "price", "qty",
                    "stop", "reason", "intrabar", "costs"])
        for r in results:
            for x in r.get("fills", []):
                w.writerow([r["date"], f"{x['t'] // 60:02d}:{x['t'] % 60:02d}", x["leg"], x["kind"], x["side"],
                            x["strike"], x["expiry"], x["action"], x["px"], x["qty"], x["stop"], x["reason"],
                            x["intrabar"], round(x["cost"], 2)])


def export_orb_trades(results, path):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "trade", "direction", "option", "strike", "expiry", "entry_time", "entry_px", "spot_ref",
                    "exit_time", "exit_px", "exit_reason", "hold_min", "gross", "costs", "net", "mae", "mfe"])
        for r in results:
            for t in r.get("trades", []):
                w.writerow([r["date"], t["id"], "bull" if t["dir"] == 1 else "bear", t["cp"], t["strike"], t["expiry"],
                            f"{t['entry_t'] // 60:02d}:{t['entry_t'] % 60:02d}", t["entry_px"], round(t["spot_ref"], 2),
                            f"{t['exit_t'] // 60:02d}:{t['exit_t'] % 60:02d}", t["exit_px"], t["exit_reason"],
                            t["hold_min"], round(t["gross"], 2), round(t["cost"], 2), round(t["net"], 2),
                            round(t["mae"], 2), round(t["mfe"], 2)])


def export_daily(results, path):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "status", "reason", "atm", "expiry", "initial_premium", "gross", "costs", "net",
                    "initial_net", "reentry_net", "stops", "reentries", "exit_reason", "mae", "mfe", "flags"])
        for r in results:
            t = r["status"] == "traded"
            w.writerow([r["date"], r["status"], r["reason"] or "", r.get("atm", ""), r.get("expiry", ""),
                        r.get("initial_premium", ""), round(r["gross"], 2) if t else "",
                        round(r["costs"], 2) if t else "", round(r["net"], 2) if t else "",
                        round(r["by_kind"]["initial"]["net"], 2) if t else "",
                        round(r["by_kind"]["reentry"]["net"], 2) if t else "", r.get("stops", ""),
                        r.get("reentries", ""), r.get("exit_reason", ""), round(r.get("mae", 0), 2),
                        round(r.get("mfe", 0), 2), ";".join(r["flags"])])


def save_run_record(run_out, path, extra=None):
    """Reproducibility record: full config, hash, data sources, metrics (no per-bar data)."""
    m = {k: v for k, v in run_out["metrics"].items() if k != "equity_curve"}
    with open(path, "w") as f:
        json.dump({"config": run_out["config"], "config_hash": run_out["config_hash"],
                   "data_sources": run_out["data_sources"], "metrics": m, **(extra or {})}, f, indent=1, default=str)
