"""Pick, for each illustrative scenario, the first seed whose path actually shows the named behaviour
under the original rules. Seeds are a presentation choice for the walkthrough, not evidence."""
import sys
sys.path.insert(0, ".")
from straddle_lab import make_config, simulate
from straddle_lab.synthetic import SCENARIOS, generate

cfg = make_config()
def stop_times(r): return [f for f in r["fills"] if f["reason"] == "stop"]
PRED = {
    "range_decay": lambda r: r["stops"] == 0 and r["net"] > 0,
    "strong_trend": lambda r: r["stops"] >= 1,
    "vol_expansion": lambda r: any(f["t"] >= 690 for f in stop_times(r)),
    "breakout_up": lambda r: r["stops_by_side"]["CE"] >= 1 and r["stops_by_side"]["PE"] == 0,
    "breakdown": lambda r: r["stops_by_side"]["PE"] >= 1 and r["stops_by_side"]["CE"] == 0,
    "one_leg_stop": lambda r: r["stops"] == 1 and r["reentries"] == 1,
    "both_adverse": lambda r: r["stops_by_side"]["CE"] >= 1 and r["stops_by_side"]["PE"] >= 1,
    "multi_stop": lambda r: r["stops"] >= 3 and r["reentries"] >= 2,
    "premium_gap": lambda r: "stop_gap" in r["flags"],
    "illiquid": lambda r: True,
}
out = {}
for name, sc in SCENARIOS.items():
    for seed in range(1, 400):
        r = simulate(generate({**sc, "seed": seed}), cfg)
        if r["status"] == "traded" and PRED[name](r):
            out[name] = seed
            print(f"{name:14s} seed {seed:3d} net {r['net']:9.1f} stops {r['stops']} re {r['reentries']} exit {r['exit_reason']}")
            break
    else:
        print(name, "NO SEED FOUND")
print(out)
