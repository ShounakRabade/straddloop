"""python -m straddle_lab.dhan <command>

  diagnose  try request variants on one day, print Dhan's exact answer to each, save the settings that work
  probe     optional check that expiryCode 1 is the nearest expiry and 2 the next (a few calls)
  sample    format check + small download (default ATM only) + quality report + converted CSVs
  download  resumable bulk download into the SQLite cache
  status    what is cached for a range, and the gaps
  quality   data-quality report (quality.md / quality.json)
  convert   write the lab's CSVs (intraday for straddle/ORB, daily for four-leg) for a date range
  import-bhavcopy / fetch-bhavcopy   real expiry dates and lot sizes from NSE F&O bhavcopies
  expiry-table  write the expiries and lot sizes in use to a CSV you can check and pass back
  backtest  run straddle / orb / fourleg straight from the cache over any date range
  momentum-data  stock data for the gainers/losers strategy: ranks, downloads, validates, writes dataset.json for the Lab

The token is read from DHAN_ACCESS_TOKEN (environment or .env). It is never printed or stored.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import date, timedelta

from .cache import Cache
from .client import AuthError, DhanClient, DhanError, RequestError
from .convert import Conversion, cached_days, month_chunks
from .download import BodyStyle, Downloader, index_body, index_series, option_body, option_series
from .envfile import get_credentials
from .instruments import LotSizes, labels, parse_strikes, read_expiries_csv, resolve_underlying
from . import quality as Q

DEFAULT_CACHE = os.path.join("data", "dhan_cache.sqlite")


def _common(p, dates=True):
    p.add_argument("--underlying", default="NIFTY", help="NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, SENSEX or a stock symbol")
    p.add_argument("--security-id", help="Dhan security id (needed for stocks)")
    p.add_argument("--expiry-flag", default="WEEK", choices=["WEEK", "MONTH"])
    p.add_argument("--expiry-code", default="near", help="'near' = 1 (Dhan: 1 nearest, 2 next; 0 is rejected), or a number")
    p.add_argument("--interval", type=int, default=1, choices=[1, 5, 15, 25, 60])
    p.add_argument("--cache", default=DEFAULT_CACHE)
    if dates:
        p.add_argument("--from", dest="date_from", required=True, help="YYYY-MM-DD inclusive")
        p.add_argument("--to", dest="date_to", required=True, help="YYYY-MM-DD inclusive")


def _req_args(p):
    p.add_argument("--security-id-as", choices=["str", "int"], help="send securityId as a string or a number")
    p.add_argument("--interval-as", choices=["str", "int"], help="send interval as a string or a number")
    p.add_argument("--debug", action="store_true", help="print each request body and Dhan's raw answer (never the token)")
    p.add_argument("--rps", type=float, default=4.0, help="requests per second (Dhan allows 5)")


def _conv_args(p):
    p.add_argument("--expiry-rank", type=int, help="which contract the series holds: 1 = nearest (default: from the probe)")
    p.add_argument("--expiries-csv", help="explicit expiry dates (column 'expiry'); replaces the weekday rules")
    p.add_argument("--lot-sizes-csv", help="symbol, from_expiry, lot_size (default: bundled, unverified)")
    p.add_argument("--lot-size", type=int, help="use one lot size for every contract")
    p.add_argument("--bar-minutes", type=int, help="resample 1-minute data to N-minute bars (e.g. 5 for the web app)")
    p.add_argument("--underlying-source", default="auto", choices=["auto", "index", "spot"])


def _client(args) -> DhanClient:
    token, client_id = get_credentials()
    return DhanClient(token, client_id, requests_per_second=getattr(args, "rps", 4.0), debug=getattr(args, "debug", False))


def request_settings(cache: Cache, u, args) -> BodyStyle:
    """Body format: command-line flags, else what diagnose saved, else the documented format."""
    saved = BodyStyle.parse(cache.get_meta("body_style:" + _meta_key(u, args.expiry_flag)))
    return BodyStyle(getattr(args, "security_id_as", None) or saved.security_id, getattr(args, "interval_as", None) or saved.interval)


def _meta_key(u, flag):
    return f"{u.symbol}:{u.security_id}:{flag}"


def resolve_code(cache: Cache, u, flag: str, code: str) -> int:
    if str(code).lower() != "near":
        return int(code)
    v = cache.get_meta("near_code:" + _meta_key(u, flag))
    return int(v) if v is not None else 1   # live API: 1 = nearest, 2 = next (0 is rejected)


def resolve_rank(cache: Cache, u, flag: str, code: int, rank: int | None) -> int:
    if rank:
        return rank
    v = cache.get_meta(f"code_rank:{_meta_key(u, flag)}:{code}")
    return int(v) if v is not None else code


def make_conversion(cache, args, u, code) -> Conversion:
    """Expiry dates: --expiries-csv, else the imported bhavcopy master, else weekday rules.
    Lot sizes: --lot-size, else lot_size in --expiries-csv, else the bhavcopy master, else the bundled table."""
    from . import bhavcopy as BC
    rank = resolve_rank(cache, u, args.expiry_flag, code, getattr(args, "expiry_rank", None))
    exact, override, esrc = {}, None, "weekday rules (unverified; import bhavcopies or pass --expiries-csv)"
    m = BC.master(cache.db, u.symbol)
    if m:
        exps = [r[0] for r in m]
        override = BC.monthly(exps) if args.expiry_flag == "MONTH" else exps
        esrc = f"NSE bhavcopy ({len(BC.file_dates(cache.db))} files imported)"
        exact.update({(u.symbol, r[0]): (r[1], r[2]) for r in m if r[1]})
    if args.expiries_csv:
        override, lots_csv = read_expiries_csv(args.expiries_csv, u.symbol)
        exact.update(lots_csv)
        esrc = f"your table {args.expiries_csv}"
    lots = LotSizes(args.lot_sizes_csv, args.lot_size, exact)
    return Conversion(cache, u, args.expiry_flag, code, args.interval, rank, lots, override,
                      args.bar_minutes, args.underlying_source, esrc)


# ------------------------------------------------------------------------------------------------ diagnose
def _default_diag_day() -> date:
    d = date.today() - timedelta(days=35)
    while d.weekday() != 2:  # a Wednesday: never an expiry day for NIFTY in either era
        d -= timedelta(days=1)
    return d


def _days_in(payload, kind, opt_type="CE"):
    from .download import parse_index, parse_option
    by = parse_option(payload, opt_type) if kind == "opt" else parse_index(payload)
    return {d: len(v) for d, v in by.items()}


def cmd_diagnose(args) -> int:
    """Tries request variants on one past day and prints Dhan's answer to each (status and body, never the
    token). Saves the first body format that returns candles and the widest option window that works."""
    u = resolve_underlying(args.underlying, args.security_id)
    cache = Cache(args.cache)
    client = _client(args)
    client.max_retries = 2
    day = date.fromisoformat(args.date) if getattr(args, "date", None) else _default_diag_day()
    nxt = (day + timedelta(days=1)).isoformat()
    rows = []

    def attempt(label, endpoint, body, kind):
        try:
            payload = client.post(endpoint, body)
        except AuthError:
            raise
        except DhanError as e:
            rows.append((label, "REFUSED", str(e)))
            return None
        days = _days_in(payload, kind)
        if days:
            rows.append((label, "OK", f"{sum(days.values())} candles on {len(days)} day(s)"))
        else:
            rows.append((label, "EMPTY", payload.get("_detail") or f"HTTP 200 but no candles: {json.dumps(payload)[:300]}"))
        return days

    found = None
    codes = [int(c) for c in args.codes.split(",")]
    flags = [args.expiry_flag] + (["MONTH"] if args.expiry_flag == "WEEK" else [])
    print(f"Diagnosing {u.symbol} (securityId {u.security_id}, {u.fno_segment}/{u.option_instrument}) on {day}; "
          "each line is one request and Dhan's answer.")
    try:
        for flag in flags:
            for code in codes:
                for sid_t in ("str", "int"):
                    for iv_t in ("str", "int"):
                        st = BodyStyle(sid_t, iv_t)
                        ser = option_series(u, flag, code, ["ATM"], args.interval, ("CE",))[0]
                        body = option_body(ser, day.isoformat(), st)
                        lab = f"{flag} code {code}, securityId {sid_t}, interval {iv_t}"
                        if attempt(lab, "/charts/rollingoption", body, "opt"):
                            found = (flag, code, st)
                            break
                    if found:
                        break
                if found:
                    break
            if found:
                break
        if found:
            flag, code, st = found
            ib = index_body(index_series(u, args.interval), (day - timedelta(days=4)).isoformat(), nxt, st)
            attempt("index candles (/charts/intraday), 5 days", "/charts/intraday", ib, "idx")
    except AuthError as e:
        for r in rows:
            print(f"  {r[1]:7s} {r[0]}: {r[2]}")
        print(f"  STOPPED {e}")
        return 2
    for r in rows:
        print(f"  {r[1]:7s} {r[0]}: {r[2]}")
    if not found:
        print("No variant returned candles. The answers above are Dhan's own words; the usual causes are a day "
              f"outside the last 5 years, a holiday (try --date), or the account lacking the Data API. Re-run with "
              "--debug to see each request body.")
        return 1
    flag, code, st = found
    cache.set_meta("body_style:" + _meta_key(u, args.expiry_flag), st.dump())
    if flag != args.expiry_flag:
        print(f"Note: only expiryFlag {flag} returned data; pass --expiry-flag {flag}.")
        cache.set_meta("body_style:" + _meta_key(u, flag), st.dump())
    print(f"Saved: securityId as {st.security_id}, interval as {st.interval} (worked with expiryCode {code}). "
          "Override with --security-id-as / --interval-as.")
    return 0


# ------------------------------------------------------------------------------------------------ probe
def cmd_probe(args) -> int:
    u = resolve_underlying(args.underlying, args.security_id)
    cache = Cache(args.cache)
    client = _client(args)
    start = date.fromisoformat(args.date_from)
    end = min(date.fromisoformat(args.date_to), start + timedelta(days=13), date.today() - timedelta(days=1))
    codes = [int(c) for c in args.codes.split(",")]
    series = [index_series(u, args.interval)]
    for c in codes:
        series += option_series(u, args.expiry_flag, c, ["ATM"], args.interval)
    summary = Downloader(cache, client, style=request_settings(cache, u, args)).run(series, start, end)
    if summary["stopped"]:
        print("STOPPED:", summary["stopped"], file=sys.stderr)
        return 2
    # mean ATM straddle as % of spot per code: the nearest expiry carries the least time value
    res = {}
    for c in codes:
        conv = Conversion(cache, u, args.expiry_flag, c, args.interval, 1, LotSizes(fixed=1))
        o_raw, idx = Q.raw_frames(cache, u, args.expiry_flag, c, args.interval, start.isoformat(), end.isoformat())
        if not len(o_raw):
            res[c] = None
            continue
        spot = dict(zip(idx["ts"], idx["close"])) if idx is not None and len(idx) else \
            dict(o_raw.dropna(subset=["spot"]).drop_duplicates("ts")[["ts", "spot"]].values)
        piv = o_raw.pivot_table(index=["ts", "strike"], columns="option_type", values="close").reset_index().dropna()
        if not len(piv) or "CE" not in piv or "PE" not in piv:
            res[c] = None
            continue
        piv["S"] = piv["ts"].map(spot)
        piv = piv.dropna()
        res[c] = {"mean_straddle_pct": round(float((100 * (piv["CE"] + piv["PE"]) / piv["S"]).mean()), 3),
                  "first_close": {"ts": int(piv["ts"].iloc[0]), "CE": float(piv["CE"].iloc[0])}}
    have = {c: v for c, v in res.items() if v}
    if not have:
        print("No option data came back for any expiry code in this window. Try a different --from (Dhan keeps the "
              "last 5 years of expired contracts) or check --security-id / --expiry-flag.")
        return 1
    # identical data under two codes means they address the same contract
    order = sorted(have, key=lambda c: have[c]["mean_straddle_pct"])
    rank, prev, ranks = 0, None, {}
    for c in order:
        v = have[c]["mean_straddle_pct"]
        if prev is None or abs(v - prev) > 1e-6:
            rank += 1
        ranks[c] = rank
        prev = v
    near = min((c for c in order if ranks[c] == 1))
    cache.set_meta("near_code:" + _meta_key(u, args.expiry_flag), str(near))
    for c, r in ranks.items():
        cache.set_meta(f"code_rank:{_meta_key(u, args.expiry_flag)}:{c}", str(r))
    print(f"{u.symbol} {args.expiry_flag}, {start}..{end}: mean ATM straddle as % of spot by expiryCode:")
    for c in codes:
        print(f"  code {c}: " + (f"{res[c]['mean_straddle_pct']:.3f}%  -> expiry rank {ranks[c]}" if res[c] else "no data"))
    print(f"Using expiryCode {near} as the nearest expiry (saved in the cache; '--expiry-code near' now means {near}).")
    cache.close()
    return 0


# ------------------------------------------------------------------------------------------------ download
def _download(args, labels_list, start, end, cache, u, code, client=None) -> dict:
    types = tuple(t.strip().upper() for t in args.types.split(","))
    series = option_series(u, args.expiry_flag, code, labels_list, args.interval, types)
    if not args.no_index:
        series = [index_series(u, args.interval)] + series
    keep_raw = (not args.no_raw) if hasattr(args, "no_raw") else args.keep_raw
    dl = Downloader(cache, client or _client(args), keep_raw=keep_raw, refetch_empty=args.refetch_empty,
                    style=request_settings(cache, u, args))
    return dl.run(series, start, min(end, date.today() - timedelta(days=1)))


def _report_stop(summary) -> int:
    print(f"Fetched {summary['windows_done']} of {summary['windows_planned']} requests, {summary['bars']:,} bars, "
          f"{summary['request_errors']} refused requests.")
    if summary["stopped"]:
        print("STOPPED:", summary["stopped"])
        return 2
    return 0


def cmd_download(args) -> int:
    u = resolve_underlying(args.underlying, args.security_id)
    cache = Cache(args.cache)
    code = resolve_code(cache, u, args.expiry_flag, args.expiry_code)
    labs = parse_strikes(args.strikes, u, code)
    start, end = date.fromisoformat(args.date_from), date.fromisoformat(args.date_to)
    n_series = len(labs) * len(args.types.split(",")) + (0 if args.no_index else 1)
    print(f"{u.symbol} {args.expiry_flag} expiryCode {code}, strikes {labs[0]}..{labs[-1]} ({len(labs)}), {args.interval}-minute, "
          f"{start}..{end}: {n_series} series. Cache: {args.cache}")
    rc = _report_stop(_download(args, labs, start, end, cache, u, code))
    cache.close()
    return rc


def cmd_sample(args) -> int:
    u = resolve_underlying(args.underlying, args.security_id)
    cache = Cache(args.cache)
    client = _client(args)
    if args.rediagnose or cache.get_meta("body_style:" + _meta_key(u, args.expiry_flag)) is None:
        print("Step 1/4: checking which request format Dhan accepts")
        d0 = date.fromisoformat(args.date_from)
        wed = next((d0 + timedelta(days=i) for i in range(7) if (d0 + timedelta(days=i)).weekday() == 2
                    and d0 + timedelta(days=i) <= date.fromisoformat(args.date_to)), d0)
        da = argparse.Namespace(**{**vars(args), "codes": "1,2", "date": wed.isoformat()})
        if cmd_diagnose(da) != 0:
            return 2
    code = resolve_code(cache, u, args.expiry_flag, args.expiry_code)
    labs = parse_strikes(args.strikes, u, code)
    start, end = date.fromisoformat(args.date_from), date.fromisoformat(args.date_to)
    if (end - start).days > 31:
        raise SystemExit("sample is for 1-2 weeks; use download for longer ranges")
    print(f"Step 2/4: downloading {labs} {args.types} for {start}..{end}")
    s = _download(args, labs, start, end, cache, u, code, client)
    if _report_stop(s):
        return 2
    print("Step 3/4: quality checks")
    conv = make_conversion(cache, args, u, code)
    rep = Q.run_quality(cache, conv, start.isoformat(), end.isoformat())
    j, m = Q.write(rep, args.out)
    for c in rep["checks"]:
        print(f"  {c['level']:4s} {c['check']}: {c['detail']}")
    print("Step 4/4: converting to the lab's CSV format")
    _write_intraday(conv, start.isoformat(), end.isoformat(), args.out, u.symbol, cache)
    print(f"Quality report: {m}\nNext: python -m straddle_lab.cli validate --underlying {args.out}/underlying.csv --options {args.out}/options.csv")
    return 0


# ------------------------------------------------------------------------------------------------ status / quality / convert
def cmd_status(args) -> int:
    u = resolve_underlying(args.underlying, args.security_id)
    cache = Cache(args.cache)
    code = resolve_code(cache, u, args.expiry_flag, args.expiry_code)
    conv = Conversion(cache, u, args.expiry_flag, code, args.interval, 1, LotSizes(fixed=1))
    cov = Q.coverage(cache, conv, args.date_from, args.date_to)
    print(json.dumps({k: v for k, v in cov.items() if k != "series"}, indent=1))
    for name, x in cov["series"].items():
        print(f"{name:42s} ok {x['ok']:5d} empty {x['empty']:4d} error {x['error']:3d} not fetched {x['not_fetched']:5d} "
              f"no data on trading days {x['n_no_data_on_trading_days']}")
    return 0


def cmd_quality(args) -> int:
    u = resolve_underlying(args.underlying, args.security_id)
    cache = Cache(args.cache)
    code = resolve_code(cache, u, args.expiry_flag, args.expiry_code)
    conv = make_conversion(cache, args, u, code)
    rep = Q.run_quality(cache, conv, args.date_from, args.date_to)
    j, m = Q.write(rep, args.out)
    for c in rep["checks"]:
        print(f"{c['level']:4s} {c['check']}: {c['detail']}")
    print(f"written {m} and {j}")
    return 1 if any(c["level"] == "FAIL" for c in rep["checks"]) else 0


def _write_intraday(conv, start, end, out, symbol, cache):
    os.makedirs(out, exist_ok=True)
    up, op = os.path.join(out, "underlying.csv"), os.path.join(out, "options.csv")
    cal_days = cached_days(cache, conv.u, conv.flag, conv.code, conv.interval)
    first, nu, no = True, 0, 0
    meta = {"source": "DhanHQ /v2/charts/rollingoption + /v2/charts/intraday", "bid_ask": "none: fills use open +- slippage",
            "expiries": {}, "lot_sizes": {}}
    for a, b in month_chunks(start, end):
        und, o, info = conv.frames(a, b, cal_days)
        U, O = Conversion.to_lab_intraday(und, o, symbol)
        U.to_csv(up, index=False, mode="w" if first else "a", header=first)
        O.to_csv(op, index=False, mode="w" if first else "a", header=first)
        first = False
        nu, no = nu + len(U), no + len(O)
        meta["expiries"].update(info["expiry_by_day"])
        meta["lot_sizes"].update(info["lot_sizes"])
        meta["underlying_source"], meta["lot_source"] = info["underlying_source"], info["lot_source"]
    json.dump(meta, open(os.path.join(out, "conversion.json"), "w"), indent=1)
    print(f"wrote {up} ({nu:,} rows) and {op} ({no:,} rows); expiries and lot sizes used: {out}/conversion.json")


def cmd_convert(args) -> int:
    u = resolve_underlying(args.underlying, args.security_id)
    cache = Cache(args.cache)
    code = resolve_code(cache, u, args.expiry_flag, args.expiry_code)
    conv = make_conversion(cache, args, u, code)
    if args.format == "intraday":
        _write_intraday(conv, args.date_from, args.date_to, args.out, u.symbol, cache)
    else:
        os.makedirs(args.out, exist_ok=True)
        path = os.path.join(args.out, "fourleg_options.csv")
        cal_days = cached_days(cache, u, args.expiry_flag, code, args.interval)
        first, n = True, 0
        for a, b in month_chunks(args.date_from, args.date_to):
            _, o, _ = conv.frames(a, b, cal_days)
            D = Conversion.to_lab_daily(o, u.symbol)
            D.to_csv(path, index=False, mode="w" if first else "a", header=first)
            first, n = False, n + len(D)
        print(f"wrote {path} ({n:,} daily rows). Note: Dhan's window for stock options is ATM+-3, so strikes ~5% "
              "out of the money that the four-leg rules sell are often not in this data.")
    return 0


# ------------------------------------------------------------------------------------------------ expiries and lot sizes
def cmd_import_bhavcopy(args) -> int:
    import glob
    from . import bhavcopy as BC
    cache = Cache(args.cache)
    paths = sorted({p for pat in args.files for p in (glob.glob(pat) or [pat])})
    syms = {x.strip().upper() for x in args.symbols.split(",")} if args.symbols else None
    st = BC.import_files(cache.db, [__import__("pathlib").Path(p) for p in paths], syms, out=sys.stdout)
    for e in st["errors"]:
        print("SKIPPED:", e)
    print(f"Imported {st['files']} of {len(paths)} files into the contract master in {args.cache}.")
    return 0 if st["files"] else 1


def cmd_fetch_bhavcopy(args) -> int:
    """Best effort: NSE's archive blocks some automated clients. Files that cannot be fetched are listed so
    they can be downloaded by hand from nseindia.com and imported with import-bhavcopy."""
    import urllib.error
    import urllib.request
    from pathlib import Path
    from . import bhavcopy as BC
    out = Path(args.dir)
    out.mkdir(parents=True, exist_ok=True)
    d, end = date.fromisoformat(args.date_from), min(date.fromisoformat(args.date_to), date.today() - timedelta(days=1))
    weeks: dict = {}
    while d <= end:
        if d.weekday() < 5:
            weeks.setdefault(d.isocalendar()[:2] if args.every == "week" else d, []).append(d)
        d += timedelta(days=1)
    hdr = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
           "Accept": "*/*", "Referer": "https://www.nseindia.com/"}
    got, failed = [], []
    for key, days in weeks.items():
        ok = None
        for day in days:
            for url in BC.bhavcopy_urls(day):
                dest = out / url.rsplit("/", 1)[1]
                if dest.exists() and dest.stat().st_size > 0:
                    ok = dest
                    break
                try:
                    time.sleep(1.0)
                    with urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=30) as r:
                        dest.write_bytes(r.read())
                    ok = dest
                    break
                except (urllib.error.URLError, OSError):
                    continue
            if ok:
                break
        (got if ok else failed).append(ok or days[0])
        print(f"{days[0]}: {'ok ' + ok.name if ok else 'not available (holiday week or blocked)'}")
    if failed:
        print(f"{len(failed)} periods without a file: {[str(x) for x in failed[:10]]}. Download them from "
              "https://www.nseindia.com/all-reports-derivatives (F&O bhavcopy) and run import-bhavcopy.")
    if got:
        st = BC.import_files(Cache(args.cache).db, got, {x.strip().upper() for x in args.symbols.split(",")})
        print(f"Imported {st['files']} files into the contract master.")
    return 0 if got else 1


def cmd_expiry_table(args) -> int:
    """Writes the expiries and lot sizes the converter would use, with their sources, for you to check.
    Edit it, set verified to yes, and pass it back with --expiries-csv."""
    u = resolve_underlying(args.underlying, args.security_id)
    cache = Cache(args.cache)
    code = resolve_code(cache, u, args.expiry_flag, args.expiry_code)
    conv = make_conversion(cache, args, u, code)
    days = sorted(cached_days(cache, u, args.expiry_flag, code, args.interval) | set(
        __import__("straddle_lab.dhan.download", fromlist=["x"]).weekdays(date.fromisoformat(args.date_from), date.fromisoformat(args.date_to))))
    from .instruments import ExpiryCalendar
    cal = ExpiryCalendar(u.symbol, args.expiry_flag, set(cached_days(cache, u, args.expiry_flag, code, args.interval)), conv.override)
    exps = sorted({e for d in days if args.date_from <= d <= args.date_to for e in [cal.expiry_for(d, conv.rank)] if e})
    import csv as _csv
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", newline="") as f:
        w = _csv.writer(f)
        w.writerow(["symbol", "expiry", "weekday", "lot_size", "expiry_source", "lot_source", "verified"])
        for e in exps:
            lot, src = conv.lots.lookup(u.symbol, e)
            w.writerow([u.symbol, e, date.fromisoformat(e).strftime("%a"), lot or "", conv.expiry_source, src, ""])
    print(f"wrote {args.out}: {len(exps)} expiries. Check them against NSE, correct any row, then pass "
          f"--expiries-csv {args.out} to quality, convert and backtest.")
    return 0


# ------------------------------------------------------------------------------------------------ backtest
def cmd_backtest(args) -> int:
    from .. import backtest as bt
    from .. import orb as _orb
    from ..data import load
    from ..metrics import compute
    from ..simulator import simulate

    u = resolve_underlying(args.underlying, args.security_id)
    cache = Cache(args.cache)
    code = resolve_code(cache, u, args.expiry_flag, args.expiry_code)
    conv = make_conversion(cache, args, u, code)
    overrides = json.load(open(args.config)) if args.config else {}
    if args.lots:
        overrides["lots"] = args.lots
    for k in ("slip_pct", "slip_ticks", "stop_slip_mult"):
        if getattr(args, k) is not None:
            overrides[k] = getattr(args, k)
    if args.strike_offset is not None:
        overrides["entry_strike_offset" if args.strategy == "straddle" else "strike_offset"] = args.strike_offset
    os.makedirs(args.out, exist_ok=True)

    if args.strategy == "fourleg":
        from ..cli import main as lab_main
        with tempfile.TemporaryDirectory() as td:
            ns = argparse.Namespace(**{**vars(args), "format": "daily", "out": td})
            cmd_convert(ns)
            cfgp = os.path.join(td, "cfg.json")
            json.dump({k: v for k, v in overrides.items() if k not in ("entry_strike_offset",)}, open(cfgp, "w"))
            lab_main(["backtest", "--strategy", "fourleg", "--options", os.path.join(td, "fourleg_options.csv"),
                      "--symbol", u.symbol, "--config", cfgp, "--out", args.out])
        return 0

    cfg = bt._make(args.strategy, overrides)
    print(f"Fills: Dhan has no bid/ask, so every fill is the bar open moved {cfg['slip_pct']}% and "
          f"{cfg['slip_ticks']} tick(s) against you; stop fills use x{cfg['stop_slip_mult']} slippage.")
    t0 = time.time()
    cal_days = cached_days(cache, u, args.expiry_flag, code, args.interval)
    results, warnings, tail = [], [], []
    lookback = cfg.get("or_avg_lookback", 10)
    with tempfile.TemporaryDirectory() as td:
        up, op = os.path.join(td, "u.csv"), os.path.join(td, "o.csv")
        for a, b in month_chunks(args.date_from, args.date_to):
            und, o, info = conv.frames(a, b, cal_days)
            if not len(o):
                warnings.append(f"{a[:7]}: no option data in the cache")
                continue
            U, O = Conversion.to_lab_intraday(und, o, u.symbol)
            U.to_csv(up, index=False)
            O.to_csv(op, index=False)
            sessions, rep = load(up, op, u.symbol)
            warnings += [f"{a[:7]}: {w}" for w in rep["warnings"] + rep["errors"]]
            for s in sessions:
                s["source"] = "dhan"
            sel = bt.select_sessions(sessions, args.date_from, args.date_to, args.day_type)
            if args.strategy == "straddle":
                results += [simulate(s, cfg) for s in sel]
            else:
                ctxs = _orb.contexts(tail + sessions, lookback, cfg["or_minutes"], cfg["candle_minutes"])
                results += [_orb.simulate_orb(s, cfg, ctxs[s["date"]]) for s in sel]
                tail = (tail + sessions)[-lookback:]
            print(f"  {a[:7]}: {len(sel)} sessions", file=sys.stderr)
    if args.strategy == "straddle":
        metrics = compute(results, cfg["lots"], args.margin_per_lot)
        bt.export_trades(results, os.path.join(args.out, "trades.csv"))
        bt.export_daily(results, os.path.join(args.out, "daily.csv"))
    else:
        metrics = _orb.orb_metrics(results, cfg["lots"], args.margin_per_lot)
        bt.export_orb_trades(results, os.path.join(args.out, "orb_trades.csv"))
    out = {"config": cfg, "config_hash": __import__("straddle_lab.config", fromlist=["x"]).config_hash(cfg), "results": results,
           "metrics": metrics, "data_sources": ["dhan"], "runtime_s": time.time() - t0}
    bt.save_run_record(out, os.path.join(args.out, "run.json"),
                       {"range": [args.date_from, args.date_to], "underlying": u.symbol, "expiry_flag": args.expiry_flag,
                        "expiry_code": code, "lot_source": conv.lots.source, "fill_model": "no bid/ask: open +- slippage",
                        "import_warnings": warnings[:200]})
    for w in warnings[:20]:
        print("WARNING:", w)
    for k, v in metrics.items():
        if k not in ("equity_curve", "monthly", "worst_5pct_days", "worst_days"):
            print(f"{k:32s} {v:,.2f}" if isinstance(v, float) else f"{k:32s} {v}")
    print(f"written to {args.out}/")
    return 0


def cmd_momentum_data(args) -> int:
    from . import stocks as S
    from ..momentum import make_mom_config
    cache = Cache(args.cache)
    master = S.load_scrip_master(args.scrip_master)
    universe = S.fo_stocks(master)
    if args.symbols:
        want = [x.strip().upper() for x in args.symbols.split(",") if x.strip()]
        unknown = [x for x in want if x not in universe]
        if unknown:
            raise SystemExit(f"Not F&O stocks in the scrip master: {unknown}")
        universe = {k: universe[k] for k in want}
    print(f"{len(universe)} F&O stocks with a security id.")
    client = _client(args)
    if args.check:
        return _momentum_check(args, client, cache, universe)
    start, end = date.fromisoformat(args.date_from), min(date.fromisoformat(args.date_to), date.today() - timedelta(days=1))
    cfg = make_mom_config({"universe_n": args.top_n, "k": args.k, "exclude_circuit": False,
                           "instrument": "stock" if args.no_options else "options"})
    lots = S.read_lot_table(args.lot_sizes_csv) if args.lot_sizes_csv else None
    expiries = read_expiries_csv(args.expiries_csv)[0] if args.expiries_csv else None
    res = S.build_stock_dataset(client, cache, universe, start, end, cfg, args.out, with_options=not args.no_options,
                                keep_raw=args.keep_raw, lots=lots, expiries=expiries,
                                style=BodyStyle(args.security_id_as or "str", args.interval_as or "str"))
    if res["stopped"]:
        print("STOPPED:", res["stopped"])
        return 2
    rep = res["report"]
    print(f"\nData check: {rep['verdict']}  ({res['stock_days']} stock-days over {res['picked_days']} ranked days)")
    for c in rep["checks"]:
        if c["level"] in ("FAIL", "WARN"):
            print(f"  {c['level']}  {c['check']}: {c['detail']}")
    for n in res["notes"]:
        print("  note:", n)
    if "dataset" in res:
        print(f"\nWrote {res['dataset']}. In the Lab: Gainers / losers > Data & period > Import a validated dataset.")
    if rep["verdict"] == "FAIL":
        print("The validator FAILED this data: the Lab will refuse it unless you choose 'Run anyway' (then labelled DATA FLAGGED).")
    return 0 if rep["verdict"] != "FAIL" else 3


def _momentum_check(args, client, cache, universe) -> int:
    """A few live calls on one stock, printing Dhan's exact answer to each. Nothing is stored except the cache."""
    from . import stocks as S
    sym = next(iter(universe))
    st = universe[sym]
    end = date.today() - timedelta(days=1)
    while end.weekday() >= 5:
        end -= timedelta(days=1)
    start = end - timedelta(days=21)
    dl = Downloader(cache, client, keep_raw=False, style=BodyStyle(args.security_id_as or "str", args.interval_as or "str"))
    ok = True
    for what, series, a in (("daily candles", [S.daily_series(st)], start), ("1-minute candles, one day", [S.minute_series(st)], end)):
        r = dl.run(series, a, end)
        got = r["bars"]
        print(f"CHECK {sym} {what}: {got} bars" + (f" | STOPPED: {r['stopped']}" if r["stopped"] else ""))
        ok = ok and got > 0 and not r["stopped"]
    u = resolve_underlying(sym, st.security_id)
    r = dl.run(option_series(u, "MONTH", 1, ["ATM"], 1), end, end)
    print(f"CHECK {sym} ATM options, one day: {r['bars']} bars" + (f" | STOPPED: {r['stopped']}" if r["stopped"] else ""))
    ok = ok and r["bars"] > 0
    print("Everything answered." if ok else "Something came back empty or was refused: send me the lines above.")
    return 0 if ok else 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m straddle_lab.dhan", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("diagnose", help="try request variants on one day and show Dhan's answers")
    _common(p, dates=False)
    _req_args(p)
    p.add_argument("--date", help="a past trading day, YYYY-MM-DD (default: a Wednesday about 5 weeks ago)")
    p.add_argument("--codes", default="1,2", help="expiry codes to try, in order")
    p = sub.add_parser("probe", help="find the nearest-expiry expiryCode")
    _common(p)
    _req_args(p)
    p.add_argument("--codes", default="1,2,3")

    for name in ("download", "sample"):
        p = sub.add_parser(name)
        _common(p)
        p.add_argument("--strikes", default="ATM+-10" if name == "download" else "ATM",
                       help="'ATM', 'ATM+-10', '-3:+5' or a list 'ATM,ATM+1'")
        p.add_argument("--types", default="CE,PE")
        p.add_argument("--no-index", action="store_true", help="skip the index candles")
        if name == "sample":
            p.add_argument("--no-raw", action="store_true", help="don't archive raw responses in the cache")
        else:
            p.add_argument("--keep-raw", action="store_true", help="also archive every raw response (adds ~0.5 GB for 5 years)")
        p.add_argument("--refetch-empty", action="store_true", help="re-request days that came back empty before")
        _req_args(p)
        if name == "sample":
            _conv_args(p)
            p.add_argument("--rediagnose", action="store_true", help="re-run the request-format check")
            p.add_argument("--out", default="data/dhan_sample")

    p = sub.add_parser("status")
    _common(p)
    p = sub.add_parser("quality")
    _common(p)
    _conv_args(p)
    p.add_argument("--out", default="data/dhan_quality")
    p = sub.add_parser("convert")
    _common(p)
    _conv_args(p)
    p.add_argument("--format", default="intraday", choices=["intraday", "daily"])
    p.add_argument("--out", default="data/dhan_csv")
    p = sub.add_parser("import-bhavcopy", help="read NSE F&O bhavcopy files: real expiry dates and lot sizes")
    p.add_argument("files", nargs="+", help="CSV or ZIP files, globs allowed")
    p.add_argument("--symbols", default="NIFTY,BANKNIFTY,FINNIFTY,MIDCPNIFTY")
    p.add_argument("--cache", default=DEFAULT_CACHE)
    p = sub.add_parser("fetch-bhavcopy", help="download NSE F&O bhavcopies (one per week is enough) and import them")
    p.add_argument("--from", dest="date_from", required=True)
    p.add_argument("--to", dest="date_to", required=True)
    p.add_argument("--every", default="week", choices=["week", "day"])
    p.add_argument("--dir", default=os.path.join("data", "bhavcopy"))
    p.add_argument("--symbols", default="NIFTY,BANKNIFTY,FINNIFTY,MIDCPNIFTY")
    p.add_argument("--cache", default=DEFAULT_CACHE)
    p = sub.add_parser("expiry-table", help="write the expiries and lot sizes in use, for you to check")
    _common(p)
    _conv_args(p)
    p.add_argument("--out", default=os.path.join("data", "expiries_to_check.csv"))
    p = sub.add_parser("backtest")
    _common(p)
    _conv_args(p)
    p.add_argument("--strategy", default="straddle", choices=["straddle", "orb", "fourleg"])
    p.add_argument("--lots", type=int)
    p.add_argument("--strike-offset", type=int, help="straddle: strikes from ATM per leg (strangle); orb: ITM(+)/OTM(-) steps")
    p.add_argument("--slip-pct", dest="slip_pct", type=float)
    p.add_argument("--slip-ticks", dest="slip_ticks", type=int)
    p.add_argument("--stop-slip-mult", dest="stop_slip_mult", type=float)
    p.add_argument("--margin-per-lot", type=float)
    p.add_argument("--day-type", default="all", choices=["all", "expiry", "non_expiry"])
    p.add_argument("--config", help="JSON parameter overrides")
    p.add_argument("--out", default="results/dhan")
    p = sub.add_parser("momentum-data", help="stock data for the gainers/losers strategy -> dataset.json for the Lab")
    p.add_argument("--from", dest="date_from", required=False, help="first trading day, YYYY-MM-DD")
    p.add_argument("--to", dest="date_to", required=False, help="last trading day, YYYY-MM-DD")
    p.add_argument("--top-n", type=int, default=50, help="liquidity universe: top N by previous-day turnover")
    p.add_argument("--k", type=int, default=5, help="gainers and losers per day")
    p.add_argument("--symbols", help="only these F&O stocks, comma separated (a quick sample)")
    p.add_argument("--scrip-master", help="path to Dhan's api-scrip-master.csv (default: download it)")
    p.add_argument("--lot-sizes-csv", help="symbol, expiry, lot_size rows (exact expiry match); default: scrip master's CURRENT lot")
    p.add_argument("--expiries-csv", help="explicit monthly expiry dates (column 'expiry'); default: monthly weekday rule")
    p.add_argument("--no-options", action="store_true", help="trade the stock itself: skip the option candles and validate for stock mode")
    p.add_argument("--keep-raw", action="store_true", help="archive every raw response in the cache")
    p.add_argument("--check", action="store_true", help="a few live calls on one stock to confirm Dhan answers, then stop")
    p.add_argument("--cache", default=DEFAULT_CACHE)
    p.add_argument("--out", default=os.path.join("data", "dhan_momentum"))
    _req_args(p)
    args = ap.parse_args(argv)
    if args.cmd == "momentum-data" and not args.check and not (args.date_from and args.date_to):
        ap.error("momentum-data needs --from and --to (or --check)")
    try:
        return {"import-bhavcopy": cmd_import_bhavcopy, "fetch-bhavcopy": cmd_fetch_bhavcopy, "expiry-table": cmd_expiry_table,
                "diagnose": cmd_diagnose, "probe": cmd_probe, "download": cmd_download, "sample": cmd_sample, "status": cmd_status,
                "quality": cmd_quality, "convert": cmd_convert, "backtest": cmd_backtest, "momentum-data": cmd_momentum_data}[args.cmd](args)
    except AuthError as e:
        print("STOPPED:", e, file=sys.stderr)
        return 2
    except DhanError as e:
        print("STOPPED:", e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
