"""Hand-built momentum datasets with exactly known prices, for rule-level tests.

Layout: 12 symbols S01..S12, three trading days. Day 0 and day 1 are history; the last day is the trading
day (a chosen weekday). S01 has the highest turnover and S12 the lowest, so the top-N universe is the first N.
Previous-day % change of Sxx is pcts[i]. Bars run 09:30..14:30 every 5 minutes at one flat price, except the
entry/exit bars, which carry the prices the test sets.
"""
from straddle_lab.momentum import make_mom_config

TRADE_DAYS = {"Mon": "2099-01-05", "Tue": "2099-01-06", "Wed": "2099-01-07", "Thu": "2099-01-08", "Fri": "2099-01-09"}
D0, D1 = "2098-12-30", "2098-12-31"
SYMS = [f"S{i:02d}" for i in range(1, 13)]
EM, XM = 9 * 60 + 30, 14 * 60 + 30
GRID = list(range(EM, XM + 1, 5))
# previous-day % changes: S01 +6 ... S12 -6 (S02/S11 are the next gainer/loser)
PCTS = [6.0, 5.0, 4.0, 3.0, 2.0, 1.0, -1.0, -2.0, -3.0, -4.0, -5.0, -6.0]


def bar(px):
    return [px, px, px, px, 1000.0]


def make_ds(weekday="Mon", pcts=PCTS, spot=100.0, spot_exit=None, entry_prem=10.0, exit_prem=None,
            expiries=("2099-01-29", "2099-02-26"), lot=100, strikes=(90.0, 95.0, 100.0, 105.0, 110.0),
            bands=20.0, with_options=True, missing_entry=(), missing_exit=(), listed_expiries=None):
    """spot_exit / exit_prem: {symbol: price} or {(symbol, 'CE'|'PE'): price}; default = entry price."""
    td = TRADE_DAYS[weekday]
    spot_exit = spot_exit or {}
    exit_prem = exit_prem or {}
    ds = {"calendar": [D0, D1, td], "bar_minutes": 5, "daily": {}, "bars": {}, "opts": {}}
    for i, s in enumerate(SYMS):
        c0 = 100.0
        c1 = c0 * (1 + pcts[i] / 100)
        to = 1e9 - i * 1e6
        for d, c in ((D0, c0), (D1, c1), (td, c1)):
            ds["daily"].setdefault(s, {})[d] = {"close": c, "turnover": to, "band_pct": bands, "in_fo": True}
        bars = {}
        sp = spot[s] if isinstance(spot, dict) else spot
        for m in GRID:
            bars[m] = bar(sp)
        bars[XM] = bar(spot_exit.get(s, sp))
        for m in missing_entry:
            if m[0] == s:
                bars.pop(EM, None)
        for m in missing_exit:
            if m[0] == s:
                bars.pop(XM, None)
        ds["bars"].setdefault(s, {})[td] = bars
        if with_options:
            ch = {}
            for e in (listed_expiries if listed_expiries is not None else expiries):
                strikes_d = {}
                for k in strikes:
                    rec = {}
                    for cp in ("CE", "PE"):
                        pb = {m: bar(entry_prem) for m in GRID}
                        pb[XM] = bar(exit_prem.get((s, cp), exit_prem.get(s, entry_prem)))
                        rec[cp] = pb
                    strikes_d[k] = rec
                ch[e] = {"lot": lot, "strikes": strikes_d}
            ds["opts"].setdefault(s, {})[td] = ch
    return ds


def clean_cfg(**ov):
    base = {"universe_n": 12, "k": 2, "brokerage_per_order": 0.0, "stt_sell_pct": 0.0, "exch_pct": 0.0,
            "sebi_pct": 0.0, "stamp_buy_pct": 0.0, "gst_pct": 0.0, "eq_stt_sell_pct": 0.0, "eq_exch_pct": 0.0,
            "eq_stamp_buy_pct": 0.0, "opt_slip_pct": 0.0, "opt_slip_ticks": 0, "eq_slip_pct": 0.0,
            "eq_slip_ticks": 0, "margin_interest_pct_pa": 0.0, "short_borrow_pct_pa": 0.0}
    base.update(ov)
    return make_mom_config(base)
