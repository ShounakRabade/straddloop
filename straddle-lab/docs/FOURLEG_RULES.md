# Strategy 3: monthly four-leg stock-options structure. Formal rules.

Module: `straddle_lab/fourleg.py` (engine), `straddle_lab/fourleg_data.py` (CSV import, synthetic
data), `web/fourleg_engine.js` (browser port, parity-checked by `tools/parity_fourleg.py`). It
shares the cost schedule, tick rounding, Black-Scholes, RNG and CSV tokenizer with the other two
modules. None of its parameters touch them, and their tests are unchanged.

The only specification received was the "final correction" message (strike distance, four-leg
structure and exit rules). Anything it did not define has a configurable default, marked
**[DEFAULT]** below with the alternatives.

Universe: RELIANCE, HDFCBANK, ICICIBANK, SBIN (any symbol in imported data can be added).
Data: **daily** (one row per contract per day). Decisions and fills use the day's close.

## 1. Calendar [DEFAULT]

One position per stock per monthly expiry.

* `entry_rule = after_expiry` (default): enter at the close of the trading day `entry_delay`
  (default 0) days after the previous monthly expiry, in the next monthly contract. Alternative
  `dte`: the first trading day with `entry_dte` (default 30) or fewer calendar days to expiry.
* Skip the month if fewer than `min_dte` (default 15) calendar days remain at entry.
* The first expiry in a dataset has no previous expiry, so under `after_expiry` it is skipped.
* Expiries come from the data. NSE stock-option expiry days have changed over time, so they are
  never assumed. The synthetic model uses the last Tuesday of each month.

## 2. Strikes

Entry price `S` = underlying close on the entry day.

* Short call theoretical strike = `S × (1 + short_call_pct/100)`; short put = `S × (1 − short_put_pct/100)`
  (both default 5%).
* The listed strike (a contract with a price that day, same expiry) is chosen by `strike_round`
  **[DEFAULT]**: `nearest` (ties go further out of the money), `outward` (first listed at or beyond
  the theoretical strike) or `inward` (first listed at or inside it). A short strike must be out of
  the money or the month is skipped (`no_otm_short_strike`).
* Protective strikes come from the **actual** short strikes: long call = short call + `wing_width`,
  long put = short put − `wing_width`, `wing_width` = ₹50 of strike price (not of the stock price,
  not of premium).
* If that exact strike is not listed: the month is **skipped** (`wing_unavailable`), with the wanted
  strike and the nearest listed strike beyond the short strike reported (ties go further out). The
  user may authorize the nearest strike for that stock-month (`wing_authorized: ["SBIN:2099-03"]`,
  or the buttons in the Month and Backtest views), or for all months (`missing_wing = nearest`).
  An authorized substitute shows its real wing distance. The engine never substitutes on its own.
* The interface shows theoretical strike, actual strike and actual wing distance for every leg.

## 3. Quantities

`short_call_lots`, `long_call_lots`, `short_put_lots`, `long_put_lots` (baseline 3 / 5 / 3 / 5),
each times the lot size valid on the entry date from the data. Ratio presets 1.0×, 1.25×, 1.5×,
1.75× and 2.0× keep the short lots and set long lots = round-half-up(short × ratio), so 3 short at
1.25× is 4 long (1.33×). With 4 short lots every preset is exact (4, 5, 6, 7, 8 long); the ratio
sweep uses 4. The baseline 3:5 is 1.67×, which is not one of the five presets.

**Payoff.** Not an iron condor. At expiry, net of entry cash flow `C` and costs:
between the short strikes the payoff is `C`; it falls by `short qty` per ₹1 from each short strike
to its long strike (worst at the long strikes: `C − short qty × 50`); beyond the long strikes it
rises by `(long − short) qty` per ₹1, so both tails become profitable. The opening cash flow can be
a credit or a debit depending on premiums. The engine computes the full four-leg payoff from actual
quantities, lot sizes, fills and costs; breakevens are found numerically.

## 4. Fills and costs

* Sell at the bid and buy at the ask when the file has quotes (`use_quotes`); otherwise the close ×
  (1 ∓ `slip_pct`%) ∓ `slip_ticks` ticks (default 1.5% + 1 tick, an assumption for stock options),
  rounded to the 0.05 tick against the strategy. `price_field = settle` uses settlement prices.
* Costs per order use the shared schedule: brokerage ₹20, STT 0.1% of sell premium, exchange
  0.03503%, SEBI 0.0001%, stamp 0.003% on buys, GST 18%. Assumptions to verify for the period tested.
* Liquidity at entry: each leg needs at least `min_volume` contracts traded that day (default 1;
  checked only when the file has volume), optional `min_oi` and `max_spread_pct`. A leg with no
  trades makes the month `illiquid`.

## 5. Margin and capital

Stock-option margin needs SPAN files the lab does not have, so the source is explicit:

* `margin_mode = model` (default): **approximation, not NSE SPAN.** Worst loss of the four legs over
  price moves of 0, ±⅓, ±⅔, ±1 × `scan_pct` (10%) with each leg's implied vol × (1 ± `vol_scan_pct`%
  = 25%), plus ±2 × `scan_pct` at 35% weight, revalued by Black-Scholes (r = 0) at the same time to
  expiry with each leg's own implied vol; plus `exposure_pct` (3.5%) × spot × short quantity; plus,
  over the last 4 trading days, a delivery margin of 10/25/45/70% × (scan + exposure)% × net
  in-the-money deliverable notional (`delivery_margin`, schedule configurable; verify against the
  current NSE circular). Recomputed daily for the margin path.
* `fixed`: a rupee figure per stock you enter (e.g. from your broker's calculator).
* `csv`: a margin file `date, symbol, margin`, giving the entry margin and, optionally, the path.
* Allocated capital = initial margin × (1 + `capital_buffer_pct`/100, default 25%) + any net debit
  and entry costs not covered by premium.

## 6. Target

`target = target_pct_margin% (10%) × initial margin recorded at entry`, fixed for the life of the
position. On each close, net P&L = entry cash flow + cash from closing all four legs at executable
prices − entry costs − costs of the closing orders. When it is ≥ target, all four legs are closed at
that close (`target_exec = same_close`) or the next close (`next_close`). No intraday touch is
credited. Return on initial margin and return on allocated capital are reported separately.

## 7. Exit policies (identical entries)

* **Policy A:** target, else exit at the close of the last trading day with at least `a_exit_dte`
  (default 7) calendar days to expiry. Max loss `a_max_loss_pct` (default 25% of initial margin,
  0 = off), checked on closes.
* **Policy B:** target, else hold to the close of the last trading day with at least `b_exit_dte`
  (default 1) day to expiry, i.e. the day before expiry. Max loss `b_max_loss_pct` (default 25%).
* **Policy B, `b_mode = physical` (EXPERIMENTAL):** target or max loss, else hold through expiry.
  Each in-the-money leg settles by delivery at the expiry close (long call buys, short call sells,
  long put sells, short put buys `qty` shares at the strike). Net shares are closed at the next
  trading day's open ± `delivery_slip_pct`; `delivery_stt_pct` + `delivery_other_pct` apply to the
  gross delivery value and the closing trade; funding at `funding_rate_pct` for `funding_days` on a
  net buy obligation. A net short delivery is flagged (`short_delivery_risk`); auction penalties,
  close-to-money settlement rules and exact NSE settlement price methods are not modelled.
* Missing option price on a day: no check that day, flagged; a due scheduled exit moves to the next
  priced day. If data runs out before an exit, the month is excluded.

## 8. Reports

Per policy: months traded and skipped (by reason), % reaching target, average days to target, net
P&L per stock-month and per calendar month with a 95% interval, return on initial margin and on
allocated capital, maximum adverse MTM, maximum drawdown of daily portfolio equity (realised plus
open positions at close-out value), margin changes, exit reasons, months with an in-the-money leg at
exit and the largest net deliverable notional, months settled by delivery. A-vs-B: incremental P&L
(B − A) per month and its interval; for months where A took its scheduled exit: extra days held,
incremental P&L, cost of capital for those days (`capital_cost_pct`), worst MTM after A had exited,
extra margin. Earlier/later sample split. Payoff: expiry payoff and Black-Scholes MTM before expiry
on any day of the position, shown separately.
