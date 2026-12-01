# Dhan expired options data

`straddle_lab/dhan/` downloads DhanHQ's expired-options candles (`POST /v2/charts/rollingoption`) and index
candles (`POST /v2/charts/intraday`) into a local SQLite cache, checks the data, attaches real expiry dates
and lot sizes from NSE bhavcopies, converts everything into the lab's CSV formats and runs the existing
engines over any date range. The engines are unchanged apart from one new straddle parameter,
`entry_strike_offset` (section 5).

## What the live API actually does (measured 19 Nov 2026)

| Docs say | Live API does | What the loader does |
|---|---|---|
| up to 30 days per call, `toDate` exclusive | **one day per call**, `fromDate` = `toDate` = the day (inclusive); any longer span returns DH-905 | one request per weekday per series |
| expiryCode 0 = near | **0 is rejected; 1 = nearest, 2 = next** | `--expiry-code near` means 1 |
| ATM±10 for near-expiry index options | ATM±10 works, ATM+11 comes back empty | strike labels are limited to ±10 (±3 for other series) |
| - | weekends return an empty 200 | weekends are never requested; holidays are logged as empty |
| - | `iv`, `oi`, `strike`, `spot` populated, no duplicate timestamps | strikes come from the per-candle `strike` field |

## 1. Setup and token

```bash
pip install -r requirements.txt          # pandas, tzdata (needed on Windows for IST times), pytest
```

Put the token in a `.env` file in the folder you run commands from, or in the lab root. `.env` is gitignored.

```
DHAN_ACCESS_TOKEN=eyJ...
```

The token is read only from that variable and goes only into the `access-token` request header. It is never
written to the cache, logs, reports or error messages (a test checks every file the loader writes).

## 2. Sample pull (1-2 weeks, ATM only)

```bash
python -m straddle_lab.dhan sample --underlying NIFTY --from 2025-10-06 --to 2025-10-17
```

1. **Format check** (`diagnose`, 1-9 calls on one day): tries securityId and interval as text and as
   numbers, expiryCode 1 then 2, WEEK then MONTH, and prints Dhan's exact answer to each (HTTP status and
   body, never the token). The first format that returns candles is saved.
2. **Download**: ATM CE + PE and the index candles, 1-minute.
3. **Quality report**: `data/dhan_sample/quality.md`.
4. **Convert** to `data/dhan_sample/underlying.csv` and `options.csv`, which `python -m straddle_lab.cli
   validate|backtest` and the web app's Data tab accept as they are.

## 3. Real expiry dates and lot sizes (do this before trusting any P&L)

Dhan returns only "nearest expiry", never the date, and no lot size. Both come from NSE F&O bhavcopies. One
file per week is enough, because each file lists every live contract with its actual expiry date.

```bash
# best effort: NSE's archive sometimes blocks scripts; failures are listed for manual download
python -m straddle_lab.dhan fetch-bhavcopy --from 2021-12-01 --to 2026-10-31 --every week
# or import files you downloaded from https://www.nseindia.com/all-reports-derivatives
python -m straddle_lab.dhan import-bhavcopy "downloads/BhavCopy_NSE_FO_*.zip" "downloads/fo*bhav.csv.zip"
```

* UDiFF files (from 8 Jul 2024) carry the lot size (`NewBrdLotQty`): used as is.
* Older `foDDMONYYYYbhav` files have no lot-size column. The lot is **estimated** from the futures rows
  (turnover ÷ contracts ÷ price) and marked ESTIMATED in every report.
* Expiry dates from bhavcopies replace the weekday rules. The quality report still compares them with the roll
  points in the data and warns about expiries more than 8 days apart (a missing week of files).

Then write the table the converter will use and check it:

```bash
python -m straddle_lab.dhan expiry-table --from 2021-12-01 --to 2026-10-31 --out data/expiries_to_check.csv
```

It lists every expiry with its weekday, lot size, and where each came from (`NSE bhavcopy`, `ESTIMATED`,
`bundled table (UNVERIFIED)` or `weekday rules`). Correct any row, fill `verified` if you like, and pass it
back to `quality`, `convert` and `backtest` with `--expiries-csv data/expiries_to_check.csv`; its expiry
dates and lot sizes then take precedence over everything else.

Order of precedence: `--lot-size N` > your table (`--expiries-csv`) > bhavcopy master > bundled
`straddle_lab/dhan/data/lot_sizes.csv` (unverified). Expiry dates: your table > bhavcopy master > weekday rules.

## 4. Full pull

```bash
python -m straddle_lab.dhan download --underlying NIFTY --from 2021-12-01 --to 2026-10-31 --strikes ATM+-10
python -m straddle_lab.dhan status   --underlying NIFTY --from 2021-12-01 --to 2026-10-31
python -m straddle_lab.dhan quality  --underlying NIFTY --from 2021-12-01 --to 2026-10-31
```

* One request per weekday per series. ATM±10 with CE and PE is 42 series, so about 42 × 1,250 ≈ 52,500
  requests for five years: about 3.6 hours at the default 4 per second, within Dhan's 100,000 a day. The
  loader stops itself at 95,000 in a day.
* **Resumable**: every finished day is stored in one transaction and skipped next time. Ctrl+C, a dropped
  connection or an expired token (401, DH-901, 807-809) only costs the current request: fix the cause and run
  the same command again. `status` lists anything missing.
* Holidays come back empty, are logged, and are not asked again (`--refetch-empty` re-asks).
* Refused requests print the HTTP status, Dhan's code and full response body, and the request body sent. Five
  refusals in a row stop the run and point to `diagnose`. `--debug` prints every request and answer.
* The cache is about 2 GB for five years (`data/dhan_cache.sqlite`). `--keep-raw` also archives raw responses.
* Why ±10: a strike sold at 09:50 is only in the data while it stays within ±10 strikes of the current ATM
  (±500 points on NIFTY). On days spot moves further, the sold strike's bars stop and the engine flags
  missing bars during the trade. The quality report counts these days.

## 5. Backtest straight from the cache

```bash
python -m straddle_lab.dhan backtest --strategy straddle --from 2022-01-01 --to 2026-10-31 --lots 2
python -m straddle_lab.dhan backtest --strategy straddle --from 2024-01-01 --to 2024-12-31 --strike-offset 2   # strangle
python -m straddle_lab.dhan backtest --strategy orb      --from 2023-01-01 --to 2026-10-31 --strike-offset -1  # 1 OTM
python -m straddle_lab.dhan backtest --strategy straddle --from 2025-01-01 --to 2025-06-30 --config my.json --slip-pct 1.0 --day-type non_expiry
```

It converts one month at a time, loads it through the lab's normal importer (same validation) and runs the
unchanged engines; ORB's previous-close and average-range filters see the sessions before each month. Output:
`trades.csv`/`daily.csv` (or `orb_trades.csv`) and `run.json` with the config, date range, expiry and lot
sources and import warnings. A test checks it matches converting the whole range and running
`python -m straddle_lab.cli backtest`.

`--strike-offset n` for the straddle sets `entry_strike_offset`: the call is sold n listed strikes above ATM
and the put n below (a strangle; negative = both in the money; 0 = the original rules). For ORB it is the
existing `strike_offset` (+ = in the money). The web app has the same control under Universe & session.

## 6. Fills without bid/ask

Dhan returns candles only, so every fill is the bar open moved against you by `slip_pct` % plus `slip_ticks`
ticks (defaults 0.5% and 1 tick); stop fills use `stop_slip_mult` (default 2×). Each backtest prints the model
and `run.json` records it. Run 0.25%, 0.5% and 1% before reading anything into a result.

## 7. Quality report

| Check | Meaning |
|---|---|
| coverage / gaps | every weekday fetched; every series has data on every trading day |
| holidays | weekdays with no data in any series |
| missing option / index bars | series-days under 95% of 375 one-minute bars |
| bad prices | non-positive, missing or inconsistent OHLC; share of zero-volume bars |
| strike field / reconstruction | strikes on the grid, ATM within one step of spot, which way `ATM+n` moves for puts |
| spot vs index | Dhan's `spot` field against the index close |
| put-call parity (ATM) | C − P against S − K |
| expiry mapping | expiry dates against roll points in the data (the ATM straddle jumps the morning after an expiry); FAIL = wrong dates |
| expiry source | bhavcopy, your table, or weekday rules (WARN); flags missing weeks |
| lot sizes | per expiry, with source; WARN for ESTIMATED or UNVERIFIED |
| entry strike stays in window | days on which the 09:50 ATM strike keeps CE and PE bars to 15:15 |

## 8. Web app

Export a month or two at 5-minute bars and import both files in the Data tab:

```bash
python -m straddle_lab.dhan convert --from 2025-09-01 --to 2025-10-31 --bar-minutes 5 --out data/web
```

## 9. Four-leg (stock options)

`convert --format daily` and `backtest --strategy fourleg` work for stocks (`--underlying RELIANCE
--security-id <id from Dhan's scrip master> --expiry-flag MONTH`), but Dhan's window for stock options is
ATM±3, a few percent of spot. The four-leg rules sell about 5% out of the money, so most of those strikes are
not in this data. Use bhavcopy files for four-leg.

## Limits

* Rolling (ATM-relative) data: a fixed contract is visible only while within the window of the current ATM.
* No bid/ask. Volume and OI are kept; zero-volume bars may carry stale prices.
* Five years of history. BSE (SENSEX) bhavcopies are not read; use `--expiries-csv` for SENSEX.

## 8. Stock data for Strategy 4 (previous-day gainers / losers)

`python -m straddle_lab.dhan momentum-data` builds the dataset the website Lab imports. It uses the same client,
cache, rate limiter and token handling as everything above, and adds the stock endpoints:

| Data | Dhan endpoint | Asked for |
|---|---|---|
| Daily candles | `POST /v2/charts/historical` (NSE_EQ, EQUITY) | every F&O stock, for ranking |
| 1-minute stock candles | `POST /v2/charts/intraday` (NSE_EQ, EQUITY) | only the stock-days the ranking picks |
| ATM CE/PE candles | `POST /v2/charts/rollingoption` (NSE_FNO, OPTSTK, MONTH, code 1, ATM) | only the stock-days the ranking picks |

The ranking is the engine's own (`rank_universe`), so only stock-days that can be traded are downloaded: top K
gainers and K losers of the top N by previous-day turnover. Stock options are monthly, so expiry code 1 is the
nearest monthly expiry. The F&O stock list and each stock's security id come from Dhan's public scrip master
(`api-scrip-master.csv`, downloaded without a token, or pass `--scrip-master FILE`).

```bash
# 1. token in .env (DHAN_ACCESS_TOKEN, DHAN_CLIENT_ID), then a few live calls to confirm Dhan answers
python -m straddle_lab.dhan momentum-data --check

# 2. a small pull first: 3 weeks, 12 stocks
python -m straddle_lab.dhan momentum-data --from 2026-10-12 --to 2026-10-30 --top-n 12 --k 3 --symbols RELIANCE,TCS,HDFCBANK,INFY,ICICIBANK,SBIN,ITC,LT,AXISBANK,KOTAKBANK,BHARTIARTL,MARUTI

# 3. the real one (resumable: run it again after any stop)
python -m straddle_lab.dhan momentum-data --from 2026-04-01 --to 2026-10-30 --top-n 50 --k 5
```

It prints the validator's verdict and writes `data/dhan_momentum/` with the three CSVs and `dataset.json`. In the
Lab: Gainers / losers, Data & period, Import a validated dataset. `--top-n` and `--k` must match what you then
run in the Lab (a larger K needs a new pull; the cache makes that cheap). Use `--no-options` to trade the stock
itself.

**What it does not know, and how it says so** (the dataset's label lists these):

* Turnover is close x volume of the daily candle, not the exchange's traded value.
* Price bands are not in the data, so circuit exclusion has nothing to work with (the report warns).
* Lot sizes are the scrip master's CURRENT lot. Lots change; pass `--lot-sizes-csv` (symbol, expiry, lot_size, exact
  expiry match) for the history, or check against bhavcopies before trusting P&L.
* Expiry dates follow the monthly weekday rule (last Tuesday from Sep 2025, last Thursday before). Pass
  `--expiries-csv` to replace it.
* On an expiry day only the nearest expiry is downloaded, so an option leg that day is excluded (the engine's
  "skip on expiry day" would need the next expiry).
* The stock endpoints follow Dhan's published request shapes. They were tested against an offline fake, not live
  (api.dhan.co is unreachable from the build environment). `momentum-data --check` is the first thing to run: it
  prints Dhan's exact answer if a request is refused.
