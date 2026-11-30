# Test report

Run on 2026-10-22 in the build container (Python 3.13, pandas 3.0, Node 22, Chromium via Playwright).

## Verified

**Rule tests (`pytest`): 90 passed** (34 straddle rules, 8 data and metrics, 26 ORB, 22 four-leg).

### Strategy 1: short straddle (42 tests, unchanged by the ORB work)

Hand-built 5-minute sessions with exact prices:

* Entry uses the completed 09:45–09:50 candle and trades at 09:50; `at_or_end` checks the
  09:40 candle against the first five. All four entry conditions on wick/body/close breaks.
* No look-ahead: rewriting every bar after 09:50 leaves entry, strike and fills unchanged.
* Incomplete opening range and missing entry prices exclude the day; ATM falls back to the nearest
  strike with both legs listed (tie goes to the lower strike).
* Stop at exactly 36% fills at the trigger; a gap fills at the open; slippage multiplier applied.
* Same-bar double stop: both filled, flagged, no re-entry.
* Missing bar during a spike: stop flagged as unmonitored, then gap-filled when data resumes.
* The spec's example: call ₹100 stopped at ₹136, put at ₹66, replacement call sold at ₹64 with
  stop ₹87.05 (87.04 rounded up to the 0.05 tick), at the next bar's open.
* Re-entry cap, no re-entry after a second stop (and allowed when enabled), opposite-decay trigger
  waits for the put to fall to 66%, cutoff time, ATM-only and closest-premium strike modes, never
  using a stale price.
* Strategy target exits at the next open; intrabar touches are not credited; initial-position mode
  ignores replacement P&L; %-of-premium target; daily loss limit; combined stop as a separate mode.
* EOD exit with a missing 15:15 bar uses the next bar and flags it; expiry `next` and lot size from
  data; lots scale quantity; cost schedule arithmetic; net = gross − costs; initial + replacement = net.
* CSV: round trip reproduces the simulation; validation catches duplicates, pre/post-session rows,
  bad timestamps, inconsistent OHLC, crossed quotes, bad option types; UTC offsets convert to IST;
  a missing `lot_size` column is an error.
* Metrics on a known series (win rate, profit factor, drawdown, streak, ES).

### Strategy 2: opening range breakout (26 tests, `tests/test_orb.py`)

* OR high, low, width and midpoint from the 09:15–09:40 candles.
* Bullish and bearish entries: 10:00 wick breakout, 10:05 candle breaks its high, call bought at
  the 10:10 open (never at the instant the level was crossed); mirror for puts.
* Strict one-candle window records a failed breakout; rolling vs first-only setups; close breakouts
  ignore wick-only candles; an outside candle is ignored, skips the day or follows its close.
* Cancel-inside-range and cancel-on-opposite rules; max chase; latest entry time.
* Premium target needs a trade-through (touch alone does not fill) and fills at the open on a gap;
  index-point target sells at the next open.
* Reversal level at the reversal candle's low minus buffer, active only after that candle closes
  (no self-trigger); close-only trigger; IV crush with the index flat loses money and the optional
  emergency stop fills gap-aware.
* Same-bar target and structural trigger: stop_first by default, target_first optional, flagged.
* EOD with a missing 15:15 bar; missing entry price cancels the entry and flags it.
* Max trades, a second trade after a new breakout, strike offsets (ITM/OTM, unlisted strike),
  computed-delta selection.
* No look-ahead: rewriting every bar after the entry leaves the entry unchanged.
* Costs reconcile (net = gross − costs, per fill); the gap filter uses the previous session only;
  ORB configs reject straddle keys and the straddle simulator ignores ORB settings.

**Engine parity (`tools/parity_check.py`).** The browser engine reproduces the Python engine:

* Straddle: 40 sessions × 12 configurations, 480 runs, 1,778 fills, 0 mismatches in fill time,
  side, strike, action or price; metrics match.
* ORB: 41 sessions (11 ORB scenarios + 30 calendar days) × 12 configurations covering every
  breakout, confirmation, strike, target, exit and session option: 492 runs (439 traded), 956
  fills, 0 mismatches in time, side, strike, action, price or reason; 312 metric values identical.
* The synthetic generator matches on 5.64 million values.

**UI smoke test (Playwright).** Every tab rendered; parameter changes re-simulated; all ten
scenarios loaded; chart tooltips worked; backtest, 29-variant comparison, sensitivity sweep,
walk-forward, scenario matrix and the CSV importer ran with no console errors; no horizontal
scroll at 400 px. The same run for the ORB module: strategy switch, all 11 scenarios (lifecycle
steps matched each label), rail changes and Reset to baseline, chart tooltips, backtest (120
synthetic sessions, figures identical to the Python CLI), opening a backtest day in the Session tab,
29 variants, sensitivity, walk-forward and scenario matrix, switching back to the straddle with its
settings intact, no console errors, no horizontal scroll at 400 px.

### Strategy 3: four-leg stock options (22 tests, `tests/test_fourleg.py`)

* The spec example: entry 1,000 → short 1,050 CE / 950 PE, long 1,100 CE / 900 PE, 3 and 5 lots.
* Wings measured from the actual short strike (1,060.5 theoretical → 1,050 listed → 1,100 wing).
* Unlisted ₹50 wing skips the month and reports wanted and nearest strikes; per-month and global
  authorization use the nearest strike beyond the short and show the real distance.
* Nearest / outward / inward rounding; ratio presets and whole-lot rounding; independent lots.
* Expiry payoff with unequal quantities, tail slopes and breakevens.
* Target = 10% of entry margin, net of costs; costs can delay it; it stays fixed when margin rises.
* Policy A scheduled exit and Policy B exit the day before expiry on identical entries; independent
  max loss; next-close target execution; a missing price postpones the exit.
* Physical settlement arithmetic (net short delivery, liquidation at the next open, delivery charges).
* Entry calendar rules, liquidity filter, cost reconciliation (exit net equals the path mark), no
  look-ahead, model margin and delivery margin, CSV round trip, bhavcopy (UDiFF) column mapping.

**Four-leg parity (`tools/parity_fourleg.py`):** 5.0 million generator values identical within a
tick; 84 runs over 12 configurations (including physical settlement, fixed margin, settle prices,
liquidity filters, the dte entry rule and authorized wings): 960 month × policy results, 614 traded,
0 mismatches in status, reason, strikes, entry and exit fills, exit date and reason, net P&L or
initial margin; metrics and A-vs-B comparison identical.

**UI smoke test (Playwright), four-leg:** strategy switch, Month view for every scenario, the
unlisted-wing card and one-click authorization, backtest (96 stock-months), opening a backtest month
in the Month view, ratio sweep, synthetic CSV sample through the importer, rules pane, switching back
to the straddle and ORB, no console errors, no horizontal scroll at 400 px.

## Not verified

* **Any result on real NSE data, for any of the three strategies.** None was available. All performance figures produced so far
  are synthetic.
* Margin, historical lot-size tables and historical cost schedules are not modelled from data.
* The importer has been exercised only on synthetic data written in the import format and on
  hand-made malformed files, not on a real vendor export.
* Very large CSVs in the browser (a year of 1-minute chains) are untested; use the Python CLI.
* ORB computed deltas use Black-Scholes with r = 0 and implied vol solved from the option's own bar
  price; they are not checked against vendor Greeks.
* Four-leg: the margin model against NSE SPAN files; current lot sizes and strike intervals for
  the four stocks; corporate-action adjustments; physical-settlement costs and settlement-price rules.

## Dhan loader (added 19 Nov 2026)

`tests/test_dhan.py`, 30 tests, all offline against `tests/dhan_fake.py` (a fake API that answers in Dhan's
documented response shape from a Black-Scholes model with NIFTY's expiry rules and a holiday list).
api.dhan.co was not reachable from the build environment, so **no real Dhan response has been parsed yet**.

Verified: token only in the request header and absent from every file written, stdout and stderr (including
when the server echoes it in an error); 401 and Dhan's auth codes stop the run with instructions; 429/5xx
retried with backoff; refused requests logged as gaps; rate limiter spacing; windows ≤ 30 days with an
exclusive end; a run stopped by a 401 and resumed gives byte-identical candles to an uninterrupted run; the
probe identifies the nearest-expiry code; converted CSVs load through the lab's importer with no warnings,
with strikes taken from the per-candle field; holiday-shifted expiries; quality report detects dropped minutes,
holidays and a deliberately wrong expiry mapping; backtest from the cache (month-chunked) equals the lab CLI on
the fully converted CSV for straddle and ORB; strangle offset and slippage overrides reach the engine; 5-minute
resampling; daily four-leg export.

Not verified until a real pull: Dhan's actual expiryCode numbering (the probe decides it), the direction of
`ATM+n` for puts (the quality report measures it), whether `spot` is a close or something else, the intraday
endpoint's `toDate` semantics (handled either way), lot sizes and expiry rules (bundled tables are unverified).

The straddle's new `entry_strike_offset` parameter (default 0 = original rules) is covered by two rule tests
and by two extra configurations in `tools/parity_check.py` (Python and browser engines agree).

Added after the first real attempt failed (details unknown): every refusal now shows Dhan's HTTP status and body;
the option window (1 to 45 days) and the securityId/interval formats are switchable; `diagnose` tries the
variants and saves the one that works. Tested against a strict fake that only accepts a numeric securityId and
1-day windows: diagnose finds that combination, the sample then completes using it, and a run with the wrong
format stops after 5 refusals showing Dhan's message.

Live findings folded in (19 Nov 2026, measured by the user against the real API): one day per call with
fromDate = toDate, expiryCode 1 = nearest and 0 rejected, weekends empty, ATM+11 empty. The fake API now behaves
the same way and the tests check one inclusive request per weekday, expiryCode 1 by default, resume skipping
cached days, and refusal of code 0. NSE bhavcopy import (UDiFF and the older layout with estimated lots), the
expiry table round trip and precedence over the bundled lot table are tested with hand-made files. fetch-bhavcopy
could not be tried here (NSE is blocked from the build environment).


## Strategy 4: previous-day gainers/losers momentum (added 2026-11-30)

Run in the build container (Python 3.13, pandas 3.0, Node 22, headless Chrome over the DevTools protocol).

**Rule tests (`pytest tests/test_momentum.py`): 54 passed.** The full suite is 176 passed: the 122
earlier tests are unchanged and `tools/parity_check.py` and `tools/parity_fourleg.py` still show 0 mismatches.

Hand-built data with exactly known prices (`tests/mom_helpers.py`):

* Defaults are N = 50, K = 5, Mon/Wed/Fri momentum, Tue/Thu reversal, 09:30 entry, 14:30 exit; config
  validation (unknown keys, N < 2K, times, modes, leverage); partial weekday overrides merge.
* Ranking uses only the previous day (trading-day closes are ignored); universe = top N by turnover;
  circuit-limited stocks are excluded and listed; too few ranked stocks excludes the day.
* Momentum days buy calls on gainers and puts on losers; reversal days flip every leg; skip excludes
  the day; K and weekday modes are editable. Every option leg is long (a bought put is not a short),
  and each leg records its view.
* ATM strike nearest the stock's entry open, ties to the lower strike; nearest/next expiry; the next
  expiry on expiry day; an already-expired contract is never used; lots scale quantity.
* Stock mode: long gainers/short losers, exact P&L, no option data needed; reversal shorts gainers;
  short-stock alternative in options mode is lot-sized; leverage interest and borrow fee arithmetic;
  an unaffordable leg stops the day.
* Slippage direction and tick rounding; option costs equal the shared `fill_cost`; equity uses its own
  rates; entry and exit times are editable.
* Missing data is never estimated: no stock entry bar, no ATM option bar (no move to another strike),
  no exit bar (session excluded), no option listing; bars missing during the hold are flagged.
* Metrics reconcile (net = gross − costs, by-mode/side/instrument totals).

Validator tests on deliberately corrupted synthetic data: clean data passes; duplicate rows, an
unadjusted halving, a zero price (dropped and counted, not repaired), an expiry before the trade date,
a missing lot size, an entry time off the bar grid, a symbol-day with no options, a missing band
column, stale closes, circuit-limit days, bars that disagree with the daily close, a bhavcopy that
matches or does not, and missing columns. The CLI refuses FAIL data without `--allow-flagged` (and
labels the run when allowed); a CSV round trip reproduces the in-memory run; stock mode runs without an
option file.

**Browser engine parity (`tools/parity_momentum.py`):** the JS generator reproduces Python's dataset
(1,260,480 values, 0 differing by more than a cent) and the JS engine reproduces 280 sessions over 14
configurations (stock mode, leverage, weekday schemes, time changes, slippage, circuit and expiry
options), with 0 session and 0 metric mismatches.

**Dashboard (headless Chrome):** the fourth strategy switch loads with no console errors; all five
panes render; a validated dataset exported by the CLI imports and runs; a dataset with an unadjusted
split is refused with the validator's reasons, and "Run anyway" labels the data tag and every run
DATA FLAGGED. Not exercised: a phone-width layout, and very large imports.

## Not verified (Strategy 4)

* Any result on real data: none was available. The Dhan stock-candle and stock-option downloaders are
  not built, so nothing here has touched the Dhan API or a Dhan key.
* The Supabase-loaded data (index options, for the website) is not read by this strategy.
* Equity intraday cost rates and the margin-interest and borrow-fee defaults: they are assumptions to
  check against your broker's schedule.
* Dividend and rights adjustments of closes: only splits and bonuses can be detected from prices.
