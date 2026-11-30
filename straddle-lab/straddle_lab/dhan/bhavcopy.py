"""NSE F&O bhavcopy -> contract master (real expiry dates and lot sizes).

Dhan's rolling-option data has neither: it only says "nearest expiry" (expiryCode 1). One bhavcopy lists
every live contract with its actual expiry date, so one file per week is enough to know every expiry; the
UDiFF layout (from 8 Jul 2024) also carries the lot size (NewBrdLotQty).

Layouts read:
* UDiFF "BhavCopy_NSE_FO_0_0_0_YYYYMMDD_F_0000.csv(.zip)": TradDt, FinInstrmTp (IDO/STO/IDF/STF),
  TckrSymb, XpryDt, NewBrdLotQty ...
* Old "foDDMONYYYYbhav.csv(.zip)" (before Jul 2024): INSTRUMENT (OPTIDX/OPTSTK/FUTIDX/FUTSTK), SYMBOL,
  EXPIRY_DT, CONTRACTS, VAL_INLAKH, SETTLE_PR, TIMESTAMP. It has no lot-size column, so the lot is
  ESTIMATED from the futures rows (turnover / contracts / price) and marked as estimated.
BSE (SENSEX) bhavcopies are not read.
"""
from __future__ import annotations

import csv
import io
import zipfile
from collections import Counter
from datetime import date, datetime
from pathlib import Path

OPT_UDIFF, FUT_UDIFF = {"IDO", "STO"}, {"IDF", "STF"}
OPT_OLD, FUT_OLD = {"OPTIDX", "OPTSTK"}, {"FUTIDX", "FUTSTK"}

MASTER_SCHEMA = """
CREATE TABLE IF NOT EXISTS contract_master (
  symbol TEXT NOT NULL, expiry TEXT NOT NULL, lot_size INTEGER, lot_source TEXT,
  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, lots_seen TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (symbol, expiry)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS bhavcopy_files (trade_date TEXT PRIMARY KEY, name TEXT, layout TEXT, rows INTEGER);
"""


class BhavcopyError(ValueError):
    pass


def _date(v: str) -> str:
    v = (v or "").strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%d-%b-%y", "%Y%m%d"):
        try:
            return datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            pass
    raise BhavcopyError(f"unrecognised date {v!r}")


def _num(v):
    v = (v or "").strip()
    try:
        return float(v) if v not in ("", "-") else None
    except ValueError:
        return None


def read_text(path: Path) -> str:
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            if len(names) != 1:
                raise BhavcopyError(f"{path.name}: expected one CSV inside, found {names}")
            return zf.read(names[0]).decode("utf-8-sig", "replace")
    return path.read_text(encoding="utf-8-sig", errors="replace")


def parse(path: Path, symbols: set[str] | None = None) -> dict:
    """-> {trade_date, layout, contracts: {(symbol, expiry): (lot, source)}}"""
    rows = list(csv.DictReader(io.StringIO(read_text(path))))
    if not rows:
        raise BhavcopyError(f"{path.name}: empty")
    rows = [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in rows]
    head = set(rows[0])
    out: dict = {"contracts": {}}
    if {"TckrSymb", "XpryDt", "FinInstrmTp"} <= head:
        out["layout"] = "udiff"
        out["trade_date"] = _date(rows[0].get("TradDt", ""))
        for r in rows:
            if r["FinInstrmTp"] not in OPT_UDIFF or (symbols and r["TckrSymb"] not in symbols):
                continue
            lot = _num(r.get("NewBrdLotQty", ""))
            exp = _date(r.get("FininstrmActlXpryDt") or r["XpryDt"])
            out["contracts"][(r["TckrSymb"], exp)] = (int(lot) if lot else None, "bhavcopy NewBrdLotQty")
        return out
    if {"SYMBOL", "EXPIRY_DT", "INSTRUMENT"} <= head:
        out["layout"] = "old"
        out["trade_date"] = _date(rows[0].get("TIMESTAMP", ""))
        est: dict[str, Counter] = {}
        for r in rows:
            if r["INSTRUMENT"] in FUT_OLD:
                c, v, px = _num(r.get("CONTRACTS")), _num(r.get("VAL_INLAKH")), _num(r.get("SETTLE_PR")) or _num(r.get("CLOSE"))
                if c and v and px and c > 0:
                    est.setdefault(r["SYMBOL"], Counter())[round(v * 1e5 / (c * px))] += int(c)
        lots = {s: c.most_common(1)[0][0] for s, c in est.items()}
        for r in rows:
            if r["INSTRUMENT"] not in OPT_OLD or (symbols and r["SYMBOL"] not in symbols):
                continue
            lot = lots.get(r["SYMBOL"])
            out["contracts"][(r["SYMBOL"], _date(r["EXPIRY_DT"]))] = (lot, "ESTIMATED from futures turnover" if lot else None)
        return out
    raise BhavcopyError(f"{path.name}: not an NSE F&O bhavcopy (columns: {sorted(head)[:8]}...)")


def ensure_schema(db):
    db.executescript(MASTER_SCHEMA)


def import_files(db, paths: list[Path], symbols: set[str] | None = None, out=None) -> dict:
    ensure_schema(db)
    stats = {"files": 0, "contracts": 0, "errors": []}
    for p in paths:
        try:
            res = parse(Path(p), symbols)
        except (BhavcopyError, OSError, zipfile.BadZipFile) as e:
            stats["errors"].append(f"{Path(p).name}: {e}")
            continue
        td = res["trade_date"]
        with db:
            for (sym, exp), (lot, src) in res["contracts"].items():
                if exp < td:
                    continue
                row = db.execute("SELECT lot_size, lot_source, first_seen, last_seen, lots_seen FROM contract_master "
                                 "WHERE symbol=? AND expiry=?", (sym, exp)).fetchone()
                seen = set(filter(None, (row[4] if row else "").split(",")))
                if lot:
                    seen.add(str(lot))
                if row is None:
                    db.execute("INSERT INTO contract_master VALUES (?,?,?,?,?,?,?)", (sym, exp, lot, src, td, td, ",".join(sorted(seen))))
                else:
                    keep_new = lot and (td >= row[3] or row[0] is None) and not (row[1] and "NewBrdLotQty" in row[1] and src and "ESTIMATED" in src)
                    db.execute("UPDATE contract_master SET lot_size=?, lot_source=?, first_seen=min(first_seen, ?), "
                               "last_seen=max(last_seen, ?), lots_seen=? WHERE symbol=? AND expiry=?",
                               (lot if keep_new else row[0], src if keep_new else row[1], td, td, ",".join(sorted(seen)), sym, exp))
            db.execute("INSERT OR REPLACE INTO bhavcopy_files VALUES (?,?,?,?)", (td, Path(p).name, res["layout"], len(res["contracts"])))
        stats["files"] += 1
        stats["contracts"] += len(res["contracts"])
        if out:
            print(f"{Path(p).name}: {res['layout']} layout, trade date {td}, {len(res['contracts'])} option expiries/symbols", file=out)
    return stats


def master(db, symbol: str) -> list[tuple[str, int | None, str | None, str, str]]:
    ensure_schema(db)
    return db.execute("SELECT expiry, lot_size, lot_source, lots_seen, first_seen FROM contract_master WHERE symbol=? "
                      "ORDER BY expiry", (symbol.upper(),)).fetchall()


def monthly(expiries: list[str]) -> list[str]:
    last: dict[str, str] = {}
    for e in expiries:
        last[e[:7]] = max(last.get(e[:7], e), e)
    return sorted(last.values())


def file_dates(db) -> list[str]:
    ensure_schema(db)
    return [r[0] for r in db.execute("SELECT trade_date FROM bhavcopy_files ORDER BY trade_date")]


# ------------------------------------------------------------------ fetching from NSE (best effort)
UDIFF_URL = "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{ymd}_F_0000.csv.zip"
OLD_URL = "https://nsearchives.nseindia.com/content/historical/DERIVATIVES/{y}/{mon}/fo{dd}{mon}{y}bhav.csv.zip"


def bhavcopy_urls(d: date) -> list[str]:
    mon = d.strftime("%b").upper()
    old = OLD_URL.format(y=d.year, mon=mon, dd=f"{d.day:02d}")
    new = UDIFF_URL.format(ymd=d.strftime("%Y%m%d"))
    return [new, old] if d >= date(2024, 7, 8) else [old, new]
