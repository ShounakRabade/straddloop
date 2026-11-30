"""Transaction costs and fill prices. All rates come from the config (see docs/RULES.md §8–9)."""
from __future__ import annotations

import math


def round_down(px: float, tick: float) -> float:
    return round(math.floor(px / tick + 1e-9) * tick, 2)


def round_up(px: float, tick: float) -> float:
    return round(math.ceil(px / tick - 1e-9) * tick, 2)


def fill_cost(action: str, px: float, qty: int, cfg: dict) -> dict:
    """Charges for one order fill. action is 'SELL' or 'BUY'."""
    turnover = px * qty
    brokerage = cfg["brokerage_per_order"]
    exch = turnover * cfg["exch_pct"] / 100
    sebi = turnover * cfg["sebi_pct"] / 100
    stt = turnover * cfg["stt_sell_pct"] / 100 if action == "SELL" else 0.0
    stamp = turnover * cfg["stamp_buy_pct"] / 100 if action == "BUY" else 0.0
    gst = (brokerage + exch + sebi) * cfg["gst_pct"] / 100
    total = brokerage + exch + sebi + stt + stamp + gst
    return {"brokerage": brokerage, "exchange": exch, "sebi": sebi, "stt": stt,
            "stamp": stamp, "gst": gst, "total": total}


def _bar_val(arr, i):
    return None if arr is None else arr[i]


def sell_price(con: dict, i: int, cfg: dict) -> float | None:
    """Market sell at the open of bar i."""
    o = con["o"][i]
    if o is None:
        return None
    bid = _bar_val(con.get("bid"), i)
    if cfg["use_quotes"] and bid is not None:
        px = bid
    else:
        px = o * (1 - cfg["slip_pct"] / 100) - cfg["slip_ticks"] * cfg["tick"]
    return max(cfg["tick"], round_down(px, cfg["tick"]))


def buy_price(con: dict, i: int, cfg: dict, stop_base: float | None = None) -> float | None:
    """Market buy at the open of bar i, or a stop fill from stop_base with stop_slip_mult."""
    o = con["o"][i]
    if o is None:
        return None
    bid, ask = _bar_val(con.get("bid"), i), _bar_val(con.get("ask"), i)
    quotes = cfg["use_quotes"] and bid is not None and ask is not None
    if stop_base is None:
        px = ask if quotes else o * (1 + cfg["slip_pct"] / 100) + cfg["slip_ticks"] * cfg["tick"]
    else:
        m = cfg["stop_slip_mult"]
        if quotes:
            px = stop_base + (ask - bid) / 2 * m
        else:
            px = stop_base * (1 + cfg["slip_pct"] / 100 * m) + cfg["slip_ticks"] * cfg["tick"] * m
    return round_up(px, cfg["tick"])
