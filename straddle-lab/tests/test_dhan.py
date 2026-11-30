"""Dhan loader: client errors, rate limiting, resumable download, token hygiene, conversion, quality
checks and backtests from the cache. Everything runs against tests/dhan_fake.py; no network."""
import io
import json
import os
import sqlite3
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from dhan_fake import FakeDhan  # noqa: E402

import straddle_lab.dhan.__main__ as M  # noqa: E402
from straddle_lab.data import load  # noqa: E402
from straddle_lab.dhan.cache import Cache  # noqa: E402
from straddle_lab.dhan.client import AuthError, DhanClient, RateLimiter, RequestError  # noqa: E402
from straddle_lab.dhan.download import Downloader, index_series, option_series, plan_windows  # noqa: E402
from straddle_lab.dhan.instruments import INDICES, ExpiryCalendar, LotSizes, parse_strikes  # noqa: E402

TOKEN = "eyFAKE.token.value.0123456789"
NIFTY = INDICES["NIFTY"]


def client(fake, **kw):
    return DhanClient(TOKEN, "1100000001", 5, transport=fake, sleep=lambda s: None, **kw)


def run_cli(argv, fake):
    M._client = lambda args: client(fake)
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = M.main(argv)
    return rc, out.getvalue() + err.getvalue()


# ---------------------------------------------------------------- client
def test_token_goes_only_into_the_header():
    f = FakeDhan()
    c = client(f)
    c.post("/charts/rollingoption", {"strike": "ATM", "drvOptionType": "CALL", "expiryCode": 1, "interval": "1",
                                      "fromDate": "2024-03-18", "toDate": "2024-03-18"})
    assert f.headers_seen[0]["access-token"] == TOKEN
    assert TOKEN not in repr(c)


def test_401_raises_auth_error_with_instructions_and_no_token():
    def t(url, body, headers, timeout):
        return 401, json.dumps({"errorCode": "DH-901", "errorMessage": f"token {TOKEN} expired"})
    with pytest.raises(AuthError) as e:
        DhanClient(TOKEN, transport=t, sleep=lambda s: None).post("/charts/rollingoption", {})
    msg = str(e.value)
    assert "DHAN_ACCESS_TOKEN" in msg and "run the same command again" in msg
    assert TOKEN not in msg


@pytest.mark.parametrize("code", ["806", "807", "808", "809", "DH-902"])
def test_data_api_auth_codes_stop(code):
    t = lambda *a: (400, json.dumps({"errorCode": code, "errorMessage": "x"}))
    with pytest.raises(AuthError):
        DhanClient(TOKEN, transport=t, sleep=lambda s: None).post("/x", {})


def test_rate_limit_and_server_errors_are_retried():
    seq = [(429, '{"errorCode":"DH-904"}'), (500, "oops"), (200, '{"data": {"ce": null, "pe": null}}')]
    sleeps = []
    c = DhanClient(TOKEN, transport=lambda *a: seq.pop(0), sleep=sleeps.append)
    assert c.post("/x", {}) == {"data": {"ce": None, "pe": None}}
    assert c.requests_made == 3 and len([s for s in sleeps if s >= 1]) == 2


def test_bad_request_is_a_request_error_and_no_data_is_empty():
    c = DhanClient(TOKEN, transport=lambda *a: (400, '{"errorCode":"DH-905","errorMessage":"bad strike"}'), sleep=lambda s: None)
    with pytest.raises(RequestError):
        c.post("/x", {})
    c = DhanClient(TOKEN, transport=lambda *a: (400, '{"errorCode":"DH-907","errorMessage":"no data"}'), sleep=lambda s: None)
    assert c.post("/x", {})["_no_data"]


def test_missing_token_and_too_fast():
    with pytest.raises(AuthError):
        DhanClient("")
    with pytest.raises(Exception):
        DhanClient(TOKEN, requests_per_second=6)


def test_rate_limiter_spacing():
    now = [0.0]
    slept = []
    rl = RateLimiter(4, clock=lambda: now[0], sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    for _ in range(5):
        rl.wait()
    assert slept and all(abs(s - 0.25) < 1e-9 for s in slept) and len(slept) == 4


# ---------------------------------------------------------------- planning
def test_windows_are_at_most_30_days_with_exclusive_end():
    days = [d.isoformat() for d in (date(2024, 1, 1) + __import__("datetime").timedelta(days=i) for i in range(70)) if d.weekday() < 5]
    w = plan_windows(days, 30)
    for frm, to, ds in w:
        assert (date.fromisoformat(to) - date.fromisoformat(frm)).days <= 30
        assert ds[0] == frm and ds[-1] < to
    assert sum(len(x[2]) for x in w) == len(days)


def test_strike_labels_respect_dhan_window():
    assert parse_strikes("ATM+-2", NIFTY, 0) == ["ATM-2", "ATM-1", "ATM", "ATM+1", "ATM+2"]
    assert len(parse_strikes("ATM+-10", NIFTY, 1)) == 21
    with pytest.raises(SystemExit):
        parse_strikes("ATM+-4", NIFTY, 2)  # far expiry: +-3 only


# ---------------------------------------------------------------- resumable download + token hygiene
def test_download_stops_on_401_and_resumes_to_the_same_result(tmp_path):
    a, b = tmp_path / "a.sqlite", tmp_path / "b.sqlite"
    series = [index_series(NIFTY, 1)] + option_series(NIFTY, "WEEK", 1, ["ATM", "ATM+1"], 1)
    s1, s2 = date(2024, 2, 1), date(2024, 4, 15)
    one = Downloader(Cache(a), client(FakeDhan()), out=io.StringIO()).run(series, s1, s2)
    assert one["stopped"] is None
    ca = Cache(b)
    err = io.StringIO()
    first = Downloader(ca, client(FakeDhan(fail_auth_after=4)), out=err).run(series, s1, s2)
    assert "refused the request as unauthorised" in first["stopped"] and first["windows_done"] == 4
    second = Downloader(ca, client(FakeDhan()), out=err).run(series, s1, s2)
    assert second["stopped"] is None and second["windows_planned"] == one["windows_planned"] - 4
    third = Downloader(ca, client(FakeDhan()), out=err).run(series, s1, s2)
    assert third["windows_planned"] == 0
    q = "SELECT series_id, ts, open, high, low, close, strike FROM opt_candles ORDER BY series_id, ts"
    assert sqlite3.connect(a).execute(q).fetchall() == sqlite3.connect(b).execute(q).fetchall()
    assert TOKEN not in err.getvalue()


def test_token_never_reaches_cache_output_or_reports(tmp_path):
    f = FakeDhan(fail_auth_after=80)
    cache = str(tmp_path / "c.sqlite")
    rc, text = run_cli(["sample", "--from", "2024-03-18", "--to", "2024-03-22", "--cache", cache,
                        "--out", str(tmp_path / "s"), "--strikes", "ATM+-1"], f)
    assert rc == 0
    rc2, text2 = run_cli(["download", "--from", "2024-01-01", "--to", "2024-03-22", "--cache", cache, "--strikes", "ATM+-2"],
                         FakeDhan(fail_auth_after=0))
    assert rc2 == 2 and "refused the request as unauthorised" in text2
    for p in tmp_path.rglob("*"):
        if p.is_file():
            assert TOKEN.encode() not in p.read_bytes(), p
    assert TOKEN not in text + text2


# ---------------------------------------------------------------- calendar, lots
def test_expiry_calendar_weekday_eras_and_holiday_shift():
    td = {"2024-03-26", "2024-03-27", "2024-04-01"}  # 2024-03-28 (Thu) missing -> shifts to Wed 27
    cal = ExpiryCalendar("NIFTY", "WEEK", td)
    assert cal.expiry_for("2024-03-26") == "2024-03-27"
    cal = ExpiryCalendar("NIFTY", "WEEK", {"2025-09-01", "2025-09-02", "2025-09-03"})
    assert cal.expiry_for("2025-09-01") == "2025-09-02"            # Tuesday from Sep 2025
    assert cal.expiry_for("2025-09-03", 1) == "2025-09-09"
    cal = ExpiryCalendar("NIFTY", "MONTH", {"2024-03-01"})
    assert cal.expiry_for("2024-03-01") == "2024-03-28"            # last Thursday
    assert ExpiryCalendar("NIFTY", "WEEK", set(), ["2024-03-21", "2024-03-27"]).expiry_for("2024-03-22") == "2024-03-27"


def test_lot_sizes_by_expiry_and_fixed():
    lots = LotSizes()
    assert lots.unverified
    assert lots.for_expiry("NIFTY", "2024-03-28") == 50 and lots.for_expiry("NIFTY", "2024-05-02") == 25
    assert LotSizes(fixed=75).for_expiry("NIFTY", "2024-05-02") == 75


# ---------------------------------------------------------------- end to end
@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    d = tmp_path_factory.mktemp("dhan")
    cache = str(d / "c.sqlite")
    f = FakeDhan(drop_minutes={("2024-03-05", 600), ("2024-03-05", 601)})
    rc, text = run_cli(["sample", "--from", "2024-03-04", "--to", "2024-03-08", "--cache", cache, "--out", str(d / "s")], f)
    assert rc == 0, text
    rc, text = run_cli(["download", "--from", "2024-02-19", "--to", "2024-03-15", "--cache", cache, "--strikes", "ATM+-4"], f)
    assert rc == 0, text
    return d, cache


def test_default_code_is_one_and_optional_probe_ranks_codes(filled, tmp_path):
    d, cache = filled
    assert Cache(cache).get_meta("near_code:NIFTY:13:WEEK") is None   # no probe needed: 1 = nearest
    c2 = str(tmp_path / "p.sqlite")
    rc, text = run_cli(["probe", "--from", "2024-03-18", "--to", "2024-03-22", "--cache", c2], FakeDhan())
    assert rc == 0, text
    c = Cache(c2)
    assert c.get_meta("near_code:NIFTY:13:WEEK") == "1" and c.get_meta("code_rank:NIFTY:13:WEEK:2") == "2"


def test_converted_csv_loads_cleanly_with_real_strikes(filled):
    d, cache = filled
    rc, _ = run_cli(["convert", "--from", "2024-02-19", "--to", "2024-03-15", "--cache", cache, "--out", str(d / "csv")], FakeDhan())
    assert rc == 0
    sessions, rep = load(str(d / "csv" / "underlying.csv"), str(d / "csv" / "options.csv"))
    assert not rep["errors"] and len(sessions) == 19  # 20 weekdays minus the 2024-03-08 holiday
    s = sessions[0]
    assert s["expiries"][0]["expiry"] == "2024-02-22" and s["expiries"][0]["lot_size"] == 50
    ks = sorted({int(k.split(":")[1]) for k in s["expiries"][0]["contracts"]})
    assert all(k % 50 == 0 for k in ks) and len(ks) > 9   # strikes move with spot during the day
    exp = {x["date"]: x["expiries"][0]["expiry"] for x in sessions}
    assert exp["2024-03-07"] == "2024-03-07" and exp["2024-03-11"] == "2024-03-14"


def test_quality_flags_gaps_and_wrong_expiry_mapping(filled, tmp_path):
    d, cache = filled
    rc, text = run_cli(["quality", "--from", "2024-02-19", "--to", "2024-03-15", "--cache", cache, "--out", str(tmp_path)], FakeDhan())
    rep = json.load(open(tmp_path / "quality.json"))
    lv = {c["check"]: c["level"] for c in rep["checks"]}
    assert lv["expiry mapping"] == "PASS" and lv["strike reconstruction"] == "PASS"
    assert "2024-03-08" in rep["coverage"]["inferred_holidays"]
    assert rep["option_bars_per_series_day"]["min"] < 375  # the dropped minutes are seen
    run_cli(["quality", "--from", "2024-02-19", "--to", "2024-03-15", "--cache", cache, "--out", str(tmp_path),
             "--expiry-rank", "2"], FakeDhan())
    rep = json.load(open(tmp_path / "quality.json"))
    assert {c["check"]: c["level"] for c in rep["checks"]}["expiry mapping"] == "FAIL"


def test_status_reports_never_fetched_days(filled):
    d, cache = filled
    rc, text = run_cli(["status", "--from", "2024-02-12", "--to", "2024-03-15", "--cache", cache], FakeDhan())
    assert '"2024-02-12"' in text


def test_backtest_from_cache_matches_lab_cli_on_converted_csv(filled, tmp_path):
    from straddle_lab.cli import main as lab
    d, cache = filled
    for strat, extra in (("straddle", ["--lots", "2"]), ("orb", [])):
        rc, _ = run_cli(["backtest", "--strategy", strat, "--from", "2024-02-19", "--to", "2024-03-15", "--cache", cache,
                         "--out", str(tmp_path / strat)] + extra, FakeDhan())
        assert rc == 0
        cfg = tmp_path / "cfg.json"
        cfg.write_text(json.dumps({"lots": 2} if extra else {}))
        with redirect_stdout(io.StringIO()):
            lab(["backtest", "--strategy", strat, "--underlying", str(d / "csv" / "underlying.csv"), "--options",
                 str(d / "csv" / "options.csv"), "--config", str(cfg), "--out", str(tmp_path / (strat + "_lab"))])
        a = json.load(open(tmp_path / strat / "run.json"))["metrics"]
        b = json.load(open(tmp_path / (strat + "_lab") / "run.json"))["metrics"]
        assert a["net_pnl"] == pytest.approx(b["net_pnl"]) and a["sessions_traded"] == b["sessions_traded"]


def test_backtest_strangle_and_slippage_overrides(filled, tmp_path):
    d, cache = filled
    rc, text = run_cli(["backtest", "--from", "2024-03-04", "--to", "2024-03-15", "--cache", cache, "--out", str(tmp_path),
                        "--strike-offset", "2", "--slip-pct", "1.5"], FakeDhan())
    assert rc == 0 and "1.5%" in text
    run = json.load(open(tmp_path / "run.json"))
    assert run["config"]["entry_strike_offset"] == 2 and run["config"]["slip_pct"] == 1.5
    import csv
    rows = list(csv.DictReader(open(tmp_path / "daily.csv")))
    fills = list(csv.DictReader(open(tmp_path / "trades.csv")))
    first = [f for f in fills if f["date"] == rows[0]["date"] and f["kind"] == "initial" and f["action"] == "SELL"]
    if first:
        ce = next(f for f in first if f["side"] == "CE")
        pe = next(f for f in first if f["side"] == "PE")
        assert float(ce["strike"]) - float(pe["strike"]) == 200  # ATM+2 call, ATM-2 put, 50 steps


def test_resampled_5_minute_export(filled, tmp_path):
    d, cache = filled
    rc, _ = run_cli(["convert", "--from", "2024-03-04", "--to", "2024-03-08", "--cache", cache, "--out", str(tmp_path),
                     "--bar-minutes", "5"], FakeDhan())
    sessions, rep = load(str(tmp_path / "underlying.csv"), str(tmp_path / "options.csv"))
    assert rep["bar_minutes"] == 5 and sessions and not rep["errors"]


def test_daily_fourleg_export(filled, tmp_path):
    d, cache = filled
    rc, _ = run_cli(["convert", "--format", "daily", "--from", "2024-03-04", "--to", "2024-03-08", "--cache", cache,
                     "--out", str(tmp_path)], FakeDhan())
    import pandas as pd
    df = pd.read_csv(tmp_path / "fourleg_options.csv")
    assert {"date", "symbol", "expiry", "strike", "option_type", "close", "lot_size", "underlying"} <= set(df.columns)
    assert not df.duplicated(["date", "expiry", "strike", "option_type"]).any()


# ---------------------------------------------------------------- request-format diagnosis
STRICT = {"security_id": int, "interval": str}


def test_refused_request_shows_status_and_dhan_body_not_token():
    def t(url, body, headers, timeout):
        return 400, json.dumps({"errorType": "Input_Exception", "errorCode": "DH-905", "errorMessage": f"Invalid SecurityId {TOKEN}"})
    with pytest.raises(RequestError) as e:
        DhanClient(TOKEN, transport=t, sleep=lambda s: None).post("/charts/rollingoption", {})
    msg = str(e.value)
    assert "HTTP 400" in msg and "DH-905" in msg and "Invalid SecurityId" in msg and "Input_Exception" in msg
    assert TOKEN not in msg


def test_diagnose_finds_accepted_format(tmp_path):
    f = FakeDhan(strict=STRICT)
    cache = str(tmp_path / "c.sqlite")
    rc, text = run_cli(["diagnose", "--date", "2024-03-20", "--cache", cache], f)
    assert rc == 0, text
    assert "REFUSED" in text and "Invalid SecurityId" in text and "HTTP 400" in text
    assert "securityId as int, interval as str" in text
    assert json.loads(Cache(cache).get_meta("body_style:NIFTY:13:WEEK")) == {"security_id": "int", "interval": "str"}
    assert TOKEN not in text
    assert all(b["fromDate"] == b["toDate"] == "2024-03-20" for b in f.bodies if "strike" in b)


def test_sample_against_strict_server_uses_what_diagnose_found(tmp_path):
    f = FakeDhan(strict=STRICT)
    rc, text = run_cli(["sample", "--from", "2024-03-18", "--to", "2024-03-22", "--cache", str(tmp_path / "c.sqlite"),
                        "--out", str(tmp_path / "s")], f)
    assert rc == 0, text
    opt = [b for b in f.bodies if "strike" in b and isinstance(b["securityId"], int)]
    assert len(opt) >= 10 and all(b["fromDate"] == b["toDate"] for b in opt)
    assert os.path.exists(tmp_path / "s" / "options.csv")


def test_one_call_per_weekday_inclusive_and_refusals_stop(tmp_path):
    cache = str(tmp_path / "c.sqlite")
    f = FakeDhan()
    rc, _ = run_cli(["download", "--from", "2024-03-01", "--to", "2024-03-15", "--strikes", "ATM", "--types", "CE",
                     "--no-index", "--cache", cache], f)
    assert rc == 0
    days = [b["fromDate"] for b in f.bodies]
    assert all(b["fromDate"] == b["toDate"] and b["expiryCode"] == 1 for b in f.bodies)
    assert len(days) == 11 and all(date.fromisoformat(x).weekday() < 5 for x in days)  # weekends never asked
    rc, _ = run_cli(["download", "--from", "2024-03-01", "--to", "2024-03-15", "--strikes", "ATM", "--types", "CE",
                     "--no-index", "--cache", cache], (g := FakeDhan()))
    assert rc == 0 and not g.bodies                                        # resume: nothing left to fetch
    rc, text = run_cli(["download", "--expiry-code", "0", "--from", "2024-04-01", "--to", "2024-04-30", "--strikes", "ATM",
                        "--no-index", "--cache", cache], FakeDhan())
    assert rc == 2 and "5 refused requests in a row" in text and "Invalid Expiry" in text and "diagnose" in text


# ---------------------------------------------------------------- bhavcopy contract master
def _write_udiff(path, td, expiries, lot):
    hdr = "TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,ClsPric,NewBrdLotQty\n"
    rows = [f"{td},{td},FO,NSE,IDO,1,,NIFTY,,{e},{e},22000,CE,100,{lot}" for e in expiries]
    rows += [f"{td},{td},FO,NSE,IDF,2,,NIFTY,,{expiries[-1]},{expiries[-1]},,,22100,{lot}",
             f"{td},{td},FO,NSE,STO,3,,RELIANCE,,{expiries[-1]},{expiries[-1]},2900,CE,10,250"]
    path.write_text(hdr + "\n".join(rows) + "\n")


def _write_old(path, td, expiries, lot):
    d = date.fromisoformat(td).strftime("%d-%b-%Y").upper()
    hdr = "INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYP,OPEN,HIGH,LOW,CLOSE,SETTLE_PR,CONTRACTS,VAL_INLAKH,OPEN_INT,CHG_IN_OI,TIMESTAMP\n"
    fe = date.fromisoformat(expiries[-1]).strftime("%d-%b-%Y")
    rows = [f"OPTIDX,NIFTY,{date.fromisoformat(e).strftime('%d-%b-%Y')},22000,CE,1,1,1,1,1,10,1,0,0,{d}" for e in expiries]
    rows.append(f"FUTIDX,NIFTY,{fe},0,XX,1,1,1,22000,22000,1000,{1000 * lot * 22000 / 1e5},0,0,{d}")
    path.write_text(hdr + "\n".join(rows) + "\n")


def test_bhavcopy_master_gives_real_expiries_and_lots(filled, tmp_path):
    from dhan_fake import expiries_after
    d, cache = filled
    c2 = tmp_path / "c.sqlite"
    import shutil
    shutil.copy(cache, c2)
    files = []
    for i, td in enumerate(["2024-02-19", "2024-02-26", "2024-03-04", "2024-03-11"]):
        exps = [expiries_after(date.fromisoformat(td), n).isoformat() for n in (1, 2, 3, 4)]
        p = tmp_path / (f"BhavCopy_NSE_FO_0_0_0_{td.replace('-', '')}_F_0000.csv" if i % 2 else f"fo{td}bhav.csv")
        (_write_udiff if i % 2 else _write_old)(p, td, exps, 75 if i % 2 else 50)
        files.append(str(p))
    rc, text = run_cli(["import-bhavcopy", *files, "--cache", str(c2)], FakeDhan())
    assert rc == 0 and "udiff layout" in text and "old layout" in text
    from straddle_lab.dhan import bhavcopy as BC
    m = {r[0]: r for r in BC.master(Cache(c2).db, "NIFTY")}
    assert "2024-03-28" in m and "RELIANCE" not in str(m)
    assert m["2024-03-07"][1] == 75 and "NewBrdLotQty" in m["2024-03-07"][2]   # UDiFF wins over the estimate
    rc, _ = run_cli(["quality", "--from", "2024-02-19", "--to", "2024-03-15", "--cache", str(c2), "--out", str(tmp_path / "q")], FakeDhan())
    rep = json.load(open(tmp_path / "q" / "quality.json"))
    lv = {c["check"]: c for c in rep["checks"]}
    assert lv["expiry mapping"]["level"] == "PASS" and "bhavcopy" in lv["expiry source"]["detail"]
    assert rep["lot_sizes"]["by_expiry"]["2024-03-07"] == 75
    rc, text = run_cli(["expiry-table", "--from", "2024-02-19", "--to", "2024-03-15", "--cache", str(c2),
                        "--out", str(tmp_path / "exp.csv")], FakeDhan())
    import csv
    rows = list(csv.DictReader(open(tmp_path / "exp.csv")))
    assert [r["expiry"] for r in rows] == ["2024-02-22", "2024-02-29", "2024-03-07", "2024-03-14", "2024-03-21"]
    assert rows[0]["lot_size"] == "50" and "ESTIMATED" in rows[0]["lot_source"] and rows[2]["lot_size"] == "75"
    rows[1]["lot_size"] = "40"
    with open(tmp_path / "exp.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    rc, _ = run_cli(["convert", "--from", "2024-02-26", "--to", "2024-02-29", "--cache", str(c2), "--out", str(tmp_path / "o"),
                     "--expiries-csv", str(tmp_path / "exp.csv")], FakeDhan())
    sessions, rep = load(str(tmp_path / "o" / "underlying.csv"), str(tmp_path / "o" / "options.csv"))
    assert {s["expiries"][0]["lot_size"] for s in sessions} == {40}
