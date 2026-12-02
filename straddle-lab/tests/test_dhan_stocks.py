"""Stock pull for the gainers/losers strategy: scrip master, ranking-driven downloads, conversion, validation,
resume, and token hygiene. Everything runs against tests/dhan_stock_fake.py; no network."""
import json
import os
import sys
from datetime import date

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(__file__))
import dhan_stock_fake as F  # noqa: E402

from straddle_lab.dhan import stocks as S  # noqa: E402
from straddle_lab.dhan.cache import Cache  # noqa: E402
from straddle_lab.dhan.client import DhanClient  # noqa: E402
from straddle_lab.momentum import make_mom_config, run_momentum  # noqa: E402
from straddle_lab.momentum_data import load_momentum  # noqa: E402

TOKEN = "eyFAKE.token.value.0123456789"
START, END = date(2025, 10, 13), date(2025, 11, 14)
N, K = 8, 2


def client(fake):
    return DhanClient(TOKEN, "1100000001", 5, transport=fake, sleep=lambda s: None)


@pytest.fixture()
def master(tmp_path):
    p = tmp_path / "master.csv"
    p.write_text(F.scrip_master_csv())
    return S.load_scrip_master(str(p))


def pull(tmp_path, master, fake=None, instrument="options", **kw):
    fake = fake or F.FakeStockDhan()
    cache = Cache(tmp_path / "cache.sqlite")
    cfg = make_mom_config({"universe_n": N, "k": K, "exclude_circuit": False, "instrument": instrument})
    res = S.build_stock_dataset(client(fake), cache, S.fo_stocks(master), START, END, cfg, str(tmp_path / "out"), printer=lambda *a: None, **kw)
    return res, fake, cache, cfg


def expected_picks(cfg):
    """The ranking recomputed independently from the fake's own prices."""
    days = [d for d in F.days_between("2025-10-01", "2025-11-15")]
    out = {}
    for i in range(2, len(days)):
        d, p1, p0 = days[i], days[i - 1], days[i - 2]
        if not (START <= d <= END):
            continue
        rows = sorted(F.SYMS, key=lambda s: (-F.close_of(s, p1) * F.volume_of(s, p1), s))[: cfg["universe_n"]]
        ranked = sorted(rows, key=lambda s: (-(F.close_of(s, p1) / F.close_of(s, p0) - 1), s))
        out[d.isoformat()] = sorted(set(ranked[: cfg["k"]] + ranked[-cfg["k"]:]))
    return out


def test_scrip_master_keeps_only_nse_fo_stocks_with_their_cash_security_id(master):
    fo = S.fo_stocks(master)
    assert sorted(fo) == F.SYMS and "NOTFO" not in fo and "BSEONLY" not in fo
    assert fo["S03"].security_id == F.IDS["S03"] and fo["S03"].lot == F.LOTS["S03"]


def test_scrip_master_without_the_expected_columns_is_refused(tmp_path):
    p = tmp_path / "m.csv"
    p.write_text("a,b\n1,2\n")
    with pytest.raises(SystemExit, match="no column"):
        S.load_scrip_master(str(p))


def test_only_the_ranked_stock_days_are_downloaded_and_they_are_the_right_ones(tmp_path, master):
    res, fake, cache, cfg = pull(tmp_path, master)
    assert res["stopped"] is None
    want = expected_picks(cfg)
    stock = pd.read_csv(tmp_path / "out" / "data_stock_bars.csv")
    got = {d: sorted(g["symbol"].unique()) for d, g in stock.groupby("date")}
    assert got == want
    # no 1-minute request for a stock-day nobody picked
    picked_ids = {F.IDS[s] for ss in want.values() for s in ss}
    minute_ids = {str(b["securityId"]) for ep, b in fake.calls if ep == "/charts/intraday"}
    assert minute_ids <= picked_ids
    option_ids = {str(b["securityId"]) for ep, b in fake.calls if ep == "/charts/rollingoption"}
    assert option_ids <= picked_ids
    # one option request per picked stock-day and side
    n_opt = sum(1 for ep, _ in fake.calls if ep == "/charts/rollingoption")
    assert n_opt == 2 * sum(len(v) for v in want.values())
    assert all(b["instrument"] == "OPTSTK" and b["exchangeSegment"] == "NSE_FNO" and b["strike"] == "ATM" and b["expiryFlag"] == "MONTH"
               for ep, b in fake.calls if ep == "/charts/rollingoption")


def test_the_dataset_passes_the_validator_and_the_engine_runs_on_it(tmp_path, master):
    res, fake, cache, cfg = pull(tmp_path, master)
    assert res["report"]["verdict"] in ("PASS", "INFO", "WARN"), res["report"]["checks"]
    assert os.path.exists(res["dataset"])
    o = json.load(open(res["dataset"]))
    assert o["report"]["verdict"] == res["report"]["verdict"] and len(o["ds"]["calendar"]) > 20
    assert "CURRENT lot size" in o["label"] and "approximation" in o["label"]
    ds, rep = load_momentum(res["files"]["daily"], res["files"]["stock"], res["files"]["option"], cfg)
    r = run_momentum(ds, cfg)
    assert any(x["status"] == "traded" for x in r["results"])
    lots = sorted({int(v["lot"]) for s in ds["opts"].values() for d in s.values() for v in d.values()})
    assert set(lots) <= set(F.LOTS.values())


def test_expiry_follows_the_monthly_rule_and_lot_table_wins_over_the_scrip_master(tmp_path, master):
    table = tmp_path / "lots.csv"
    table.write_text("symbol,expiry,lot_size\n" + "".join(f"{s},2025-10-28,7\n{s},2025-11-25,7\n" for s in F.SYMS))
    res, fake, cache, cfg = pull(tmp_path, master, lots=S.read_lot_table(str(table)))
    opt = pd.read_csv(res["files"]["option"])
    assert set(opt["expiry"]) == {"2025-10-28", "2025-11-25"}          # last Tuesday of Oct and Nov 2025
    assert set(opt["lot_size"]) == {7}
    assert (opt[opt["date"] <= "2025-10-28"]["expiry"] == "2025-10-28").all()
    assert (opt[opt["date"] > "2025-10-28"]["expiry"] == "2025-11-25").all()


def test_a_second_run_asks_dhan_for_nothing(tmp_path, master):
    res, fake, cache, cfg = pull(tmp_path, master)
    n = len(fake.calls)
    fake2 = F.FakeStockDhan()
    res2 = S.build_stock_dataset(client(fake2), cache, S.fo_stocks(master), START, END, cfg, str(tmp_path / "out2"), printer=lambda *a: None)
    assert fake2.calls == [] and n > 0
    assert res2["report"]["verdict"] == res["report"]["verdict"]


def test_an_auth_failure_stops_cleanly_and_keeps_what_arrived(tmp_path, master):
    res, fake, cache, cfg = pull(tmp_path, master, fake=F.FakeStockDhan(fail_auth_after=3))
    assert res["stopped"] and "unauthorised" in res["stopped"]
    assert "dataset" not in res


def test_the_token_is_only_ever_in_the_request_header(tmp_path, master):
    res, fake, cache, cfg = pull(tmp_path, master)
    assert all(h["access-token"] == TOKEN for h in fake.headers_seen)
    cache.db.commit()
    for root, _, files in os.walk(tmp_path):
        for f in files:
            assert TOKEN.encode() not in open(os.path.join(root, f), "rb").read(), f


def test_stock_mode_needs_no_option_candles(tmp_path, master):
    res, fake, cache, cfg = pull(tmp_path, master, instrument="stock", with_options=False)
    assert not any(ep == "/charts/rollingoption" for ep, _ in fake.calls)
    assert res["report"]["verdict"] != "FAIL"


def test_the_token_is_also_read_from_the_repository_root_env(tmp_path, monkeypatch):
    from straddle_lab.dhan import envfile
    paths = envfile.default_env_paths()
    root = paths[1].parent.parent
    assert paths[2] == root / ".env", "the repository root's .env is searched after the lab folder's"
    (tmp_path / ".env").write_text('DHAN_ACCESS_TOKEN="from-root-env-123456"\nDHAN_CLIENT_ID=42\n')
    monkeypatch.delenv("DHAN_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("DHAN_CLIENT_ID", raising=False)
    monkeypatch.setattr(envfile, "default_env_paths", lambda: [tmp_path / ".env"])
    assert envfile.get_credentials() == ("from-root-env-123456", "42")
