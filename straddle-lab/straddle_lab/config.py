"""Strategy parameters. Keys match web/engine.js DEFAULTS so configs are portable as JSON."""
from __future__ import annotations

import copy
import json

DEFAULTS = {
    # universe / session
    "symbol": "NIFTY",
    "session_open": "09:15",
    "exit_time": "15:15",
    "lots": 1,
    "tick": 0.05,
    "expiry_choice": "nearest",       # nearest | next
    "entry_strike_offset": 0,         # 0 = ATM straddle; n = CE n strikes above, PE n below (strangle)
    # opening range + entry
    "or_minutes": 30,
    "candle_minutes": 5,
    "entry_mode": "confirm",          # confirm | at_or_end
    "entry_condition": "full",        # full | body | close | overlap
    # stop
    "sl_pct": 36.0,
    "stop_type": "leg",               # leg | combined
    "stop_fill": "gap_aware",         # gap_aware | trigger | bar_high
    # target / risk
    "target_mode": "strategy",        # strategy | initial | none
    "target_basis": "absolute",       # absolute | pct_premium
    "target_per_lot": 1000.0,
    "target_pct": 30.0,
    "max_loss_per_lot": 0.0,          # 0 = disabled
    # re-entry
    "reentry_enabled": True,
    "max_reentries_per_side": 1,
    "reentry_trigger": "on_stop",     # on_stop | opposite_decay
    "opposite_decay_pct": 66.0,
    "reentry_mult": 1.0,
    "reentry_tol_pct": 0.0,
    "reentry_strike": "nearest",      # nearest | nearest_otm | atm_only | closest_premium
    "reentry_require_opposite_open": True,
    "reentry_after_second_stop": False,
    "reentry_eval": "every_bar",      # every_bar | candle_close
    "reentry_cutoff": "14:30",
    "min_reentry_premium": 0.0,
    # execution
    "use_quotes": True,
    "slip_pct": 0.5,
    "slip_ticks": 1,
    "stop_slip_mult": 2.0,
    # costs
    "brokerage_per_order": 20.0,
    "stt_sell_pct": 0.1,
    "exch_pct": 0.03503,
    "sebi_pct": 0.0001,
    "stamp_buy_pct": 0.003,
    "gst_pct": 18.0,
    # ex-ante filters (Experiment E)
    "skip_expiry_day": False,
    "min_or_width_pct": 0.0,
    "max_or_width_pct": 100.0,
    "max_entry_spread_pct": 100.0,
    "min_iv_proxy": 0.0,
    "max_iv_proxy": 1000.0,
    "weekdays": [0, 1, 2, 3, 4],
}

ENUMS = {
    "expiry_choice": {"nearest", "next"},
    "entry_mode": {"confirm", "at_or_end"},
    "entry_condition": {"full", "body", "close", "overlap"},
    "stop_type": {"leg", "combined"},
    "stop_fill": {"gap_aware", "trigger", "bar_high"},
    "target_mode": {"strategy", "initial", "none"},
    "target_basis": {"absolute", "pct_premium"},
    "reentry_trigger": {"on_stop", "opposite_decay"},
    "reentry_strike": {"nearest", "nearest_otm", "atm_only", "closest_premium"},
    "reentry_eval": {"every_bar", "candle_close"},
}


def make_config(overrides: dict | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    for k, v in (overrides or {}).items():
        if k not in DEFAULTS:
            raise KeyError(f"unknown parameter: {k}")
        cfg[k] = v
    validate_config(cfg)
    return cfg


def validate_config(cfg: dict) -> None:
    for k, allowed in ENUMS.items():
        if cfg[k] not in allowed:
            raise ValueError(f"{k}={cfg[k]!r} not in {sorted(allowed)}")
    if cfg["or_minutes"] % cfg["candle_minutes"]:
        raise ValueError("or_minutes must be a multiple of candle_minutes")
    if cfg["sl_pct"] <= 0:
        raise ValueError("sl_pct must be positive")
    if int(cfg["entry_strike_offset"]) != cfg["entry_strike_offset"] or abs(cfg["entry_strike_offset"]) > 10:
        raise ValueError("entry_strike_offset must be an integer between -10 and 10")
    if cfg["lots"] < 1:
        raise ValueError("lots must be >= 1")


def config_hash(cfg: dict) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:12]


def hm(s: str) -> int:
    """'09:15' -> minutes since midnight."""
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def fmt_hm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"
