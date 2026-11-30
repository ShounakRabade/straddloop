# Strategy 4: previous-day gainers/losers momentum. Formal rules.

Module: `straddle_lab/momentum.py` (engine), `straddle_lab/momentum_data.py` (CSV import, data-quality
validator, synthetic data, dashboard export), `web/momentum_engine.js` (browser port, parity-checked
by `tools/parity_momentum.py`) and `web/momentum_ui.js` (the panel). It shares the cost schedule
(`costs.fill_cost`), tick rounding, Black-Scholes, RNG and session metrics (`metrics.daily_core`)
with the other three modules. None of its parameters touch them, and their tests are unchanged.

Specification received: rank the top-N F&O stocks by previous-day % change; take the top K gainers
and K losers (N = 50 and K = 5 by default, both editable); on Monday, Wednesday and Friday buy the
ATM call on each gainer and buy the ATM put or short the stock on each loser; on Tuesday and
Thursday do the opposite; trade either F&O options or the stock itself, with optional margin; enter
at 09:30 and exit at 14:30, both editable. Anything it did not define has a configurable default,
marked **[DEFAULT]** below.

Data: **intraday bars** (stock and option, 5-minute by default) plus **daily** closes and turnover.
Decisions use data known before the entry time; fills use the open of the bar at the chosen time.

## 1. Universe and ranking

On trading day D, with P the previous trading day in the daily file and P2 the one before it:

1. Universe: the `universe_n` stocks (default 50) with the highest turnover on P among stocks flagged
   F&O (`in_fo`; a file without that column treats every symbol as F&O) that have closes on P and
   P2. **[DEFAULT: liquidity = previous-day turnover; market cap is not used because it is not in
   the data.]** Ties break by symbol.
2. Move: `100 × (close_P / close_P2 − 1)`. Closes must be split/bonus adjusted (§7).
3. Circuit exclusion `exclude_circuit` (default on): a stock whose `|move|` is within
   `circuit_tol_pct` (default 0.25 points) of its `band_pct` on P is dropped from the ranking and
   listed on that day's record. A stock with no band is kept; the data report warns about that.
   **[DEFAULT: a stock stuck at its band has an artificially capped move and usually no real
   liquidity.]**
4. Top `k` (default 5) by move are the gainers, the bottom `k` the losers. Losers are the lowest
   moves, not only negative ones **[DEFAULT]**. With fewer than `2k` ranked stocks the day is
   excluded (`universe_too_small`). `universe_n` must be at least `2k`.

Monday ranks on Friday, because P is the previous *trading* day **[DEFAULT]**.

## 2. Direction by weekday

`weekday_modes` maps each of Mon..Fri to `momentum`, `reversal` or `skip`. The weekday that counts is
the trading day D. Defaults: Mon, Wed, Fri momentum; Tue, Thu reversal.

| mode | gainers | losers |
|---|---|---|
| momentum | bullish | bearish |
| reversal | bearish | bullish |
| skip | no trades (day excluded as `weekday_skip`) | |

## 3. Instruments

`instrument = options` (default):

* bullish leg: `bullish_instrument` = `call` (buy the ATM call, default) or `long_stock`;
* bearish leg: `bearish_instrument` = `put` (buy the ATM put, default) or `short_stock`.

`instrument = stock`: bullish legs buy the stock, bearish legs short it. No option data is read.

Options are only ever **bought**. A bought call and a bought put are both long positions in the
option; only stock legs can be short.

## 4. Option contract selection

* Expiry `expiry_choice`: `nearest` (default) or `next`, among expiries listed on D that are on or
  after D. With `skip_expiry_day` (default on) the nearest choice moves to the following expiry when
  the nearest *is* D, because an expiring contract is mostly gamma and spread. **[DEFAULT]**
* Strike: the listed strike nearest the stock's **open at the entry bar**; ties go to the lower
  strike. If that strike has no bar at the entry time, the leg is not opened (`no_atm_bar_at_entry`);
  the engine never moves to a neighbouring strike.
* Size: `lots_per_leg` (default 1) × the lot size listed with the contract on D. A stock leg in
  options mode is also lot-sized, so it needs the contract's lot size.
* Stock mode: `capital_per_leg` (default ₹2,00,000) × `leverage` (default 1) ÷ the entry fill,
  rounded down to whole shares; if that is below one share the day is not traded (`unaffordable`).

## 5. Timing, fills and costs

* Entry at the open of the bar starting at `entry_time` (default 09:30); exit at the open of the bar
  starting at `exit_time` (default 14:30). Both must be inside 09:15-15:30 with entry first, and on
  the bar grid of the data (the validator fails the run otherwise).
* Buys fill at the open + slippage, sells at the open − slippage, rounded to the tick (up for buys, down
  for sells). Options: `opt_slip_pct` (0.5) and `opt_slip_ticks` (1). Stock: `eq_slip_pct` (0.05)
  and `eq_slip_ticks` (0). **[DEFAULT: the data is candles without bid/ask.]**
* All legs are opened or none are: if any intended leg lacks a price at entry the day is `no_entry`
  and the reason is the first missing item. A missing exit price excludes the session
  (`missing_exit_bar`) because an open position cannot be closed from an estimate.
* Costs: `costs.fill_cost` per order, with the option keys (`brokerage_per_order`, `stt_sell_pct`,
  `exch_pct`, `sebi_pct`, `stamp_buy_pct`, `gst_pct`). Equity legs use the same function with their own
  rates `eq_stt_sell_pct` (0.025%), `eq_exch_pct` (0.00297%), `eq_stamp_buy_pct` (0.003%).
  **[DEFAULT: check against your broker's current intraday equity schedule.]**
* Financing, stock legs only: borrowed = notional × (1 − 1/`leverage`); interest = borrowed ×
  `margin_interest_pct_pa`/100 × `interest_days`/365 (default 15% a year, 1 day). Short legs also pay
  `short_borrow_pct_pa` (default 0) on notional. **[DEFAULT: assumptions, not a quote. Short stock
  uses the same margin model as long stock.]** Financing is reported inside `costs`.

## 6. Reports

Per day: mode, ranked count, circuit-excluded names, the gainers and losers with their moves, every
leg (instrument, expiry, strike, quantity, fills, gross, costs, net), and path extremes. MAE/MFE are
the sum of each leg's worst and best bar excursion between entry and exit, so they are not
simultaneous. Session metrics come from `daily_core` plus net by weekday mode, by gainer/loser leg,
by instrument, costs by kind and leg win rate.

## 7. Data and the data-quality report

Three CSVs (formats in `momentum_data.py`): daily (date, symbol, close, turnover[, band_pct, in_fo]),
stock bars, option bars (with lot size and expiry). `validate` runs these checks; any **FAIL** makes
the verdict FAIL, and the CLI and dashboard **refuse to backtest** unless you override (`--allow-flagged`
or "Run anyway"), after which every output is labelled DATA FLAGGED.

| check | FAIL / WARN |
|---|---|
| schema, duplicate rows | FAIL |
| unusable prices (missing, non-positive, OHLC inconsistent) | rows dropped and counted, never repaired; WARN up to 0.5% of rows, FAIL above |
| unadjusted split or bonus (a >20% day move whose ratio is within 2% of ½, ⅓, ¼, ⅕, 1/10, 2, 3, 4, 5, 10) | FAIL |
| other moves over 20%; stale closes (5+ identical); calendar gaps; missing days per symbol | WARN |
| circuit-limit days (counted); missing `band_pct` | INFO; WARN |
| stock bars vs daily close (over 1% apart) | WARN; FAIL above 5% of symbol-days |
| daily close vs NSE bhavcopy (over 0.1% apart), when `--bhavcopy` is given | WARN; FAIL above 1%; INFO if not supplied |
| option expiry before the trade date; missing or non-positive lot size | FAIL |
| lot size changing within a contract; irregular strike grid | WARN |
| ATM call and put priced at entry and exit on each F&O symbol-day | WARN below 98%, FAIL below 90% |
| entry and exit times on the bar grid; entry and exit stock bars present | FAIL; WARN below 99.9%, FAIL below 95% |
| enough ranked stocks each day | WARN |

What is **not** checked automatically: that the closes are *correctly* adjusted for dividends and
rights issues (only splits and bonuses are detectable from prices); that the F&O flag is right on each
date; lot sizes against the exchange circulars, because the lot comes from the file. Cross-check a
sample against NSE's bhavcopy and lot-size circulars.

**Dhan.** The existing Dhan loader (`straddle_lab/dhan/`) downloads *index* options and cannot supply
this strategy's equity candles or stock options beyond ATM±3. The stock and option files here must be
exported from whatever source you hold (Dhan historical candles for the stocks, the expired-options
endpoint for ATM option candles, NSE bhavcopy for daily closes and lot sizes). No downloader for
those was built or run, and no API key is read by this module. Keys stay in `.env`, which is
git-ignored.

**Supabase.** The Dhan-to-Supabase market-data layout in `supabase-setup/market_data.sql` holds index
option candles for the Straddloop website. Nothing here reads it.

**Browser.** The dashboard does not re-validate. `--export-dataset` writes the dataset and the report
the Python validator produced; the Data tab shows that report and blocks runs on FAIL.

## 8. Not bounded

No stops, targets or re-entries: each leg is held from entry to exit. Overlapping sector concentration,
market-wide days, liquidity and spread of mid-cap ATM options, and corporate-action days are not
modelled. Nothing in the synthetic runs says anything about real markets.
