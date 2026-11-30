"""Hand-built 5-minute sessions with exactly known prices, for rule-level tests."""
from straddle_lab.config import make_config

T0 = 9 * 60 + 15
TIMES = list(range(T0, 15 * 60 + 30, 5))  # 75 bars, 09:15 .. 15:25


def bi(hhmm: str) -> int:
    """Bar index of the 5-minute bar starting at hhmm."""
    h, m = hhmm.split(":")
    return (int(h) * 60 + int(m) - T0) // 5


def flat_underlying():
    n = len(TIMES)
    und = {"o": [100.0] * n, "h": [104.0] * n, "l": [96.0] * n, "c": [100.0] * n}
    for i in range(6):  # opening range 09:15-09:45: 90..110
        und["h"][i], und["l"][i] = 110.0, 90.0
    return und


def flat_contract(px):
    n = len(TIMES)
    return {"o": [px] * n, "h": [px] * n, "l": [px] * n, "c": [px] * n}


def set_bar(con, hhmm, o=None, h=None, l=None, c=None):
    i = bi(hhmm)
    for k, v in (("o", o), ("h", h), ("l", l), ("c", c)):
        if v is not None:
            con[k][i] = v


def set_from(con, hhmm, px):
    """Price is px from this bar onwards (opens at px)."""
    for i in range(bi(hhmm), len(TIMES)):
        for k in "ohlc":
            con[k][i] = px


def session(contracts, und=None, date="2099-01-06", expiry="2099-01-08", lot=50, extra_expiries=()):
    return {"date": date, "symbol": "TEST", "source": "test", "bar_minutes": 5, "times": list(TIMES),
            "und": und or flat_underlying(),
            "expiries": [{"expiry": expiry, "lot_size": lot, "contracts": contracts}, *extra_expiries]}


def chain(atm_ce=100.0, atm_pe=100.0):
    """Strikes 90..110 (step 5) around spot 100; OTM prices decline by 12 per strike."""
    cons = {}
    for j, k in enumerate(range(90, 115, 5)):
        d = (k - 100) // 5
        cons[f"CE:{k}"] = flat_contract(max(1.0, atm_ce - 12 * d))
        cons[f"PE:{k}"] = flat_contract(max(1.0, atm_pe + 12 * d))
    return cons


def clean_cfg(**ov):
    base = {"use_quotes": False, "slip_pct": 0.0, "slip_ticks": 0, "brokerage_per_order": 0.0,
            "stt_sell_pct": 0.0, "exch_pct": 0.0, "sebi_pct": 0.0, "stamp_buy_pct": 0.0, "gst_pct": 0.0,
            "target_mode": "none", "max_iv_proxy": 1e9}
    base.update(ov)
    return make_config(base)
