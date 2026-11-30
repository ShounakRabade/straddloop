# Formal rule definition: intraday ATM short straddle

This document turns the original, informal instructions into rules a simulator can execute
without guessing. Every place where the original wording was ambiguous is marked
**[AMBIGUOUS]**, followed by the default interpretation and the configurable alternatives.
Parameter names in `code font` are the keys used by both the Python engine
(`straddle_lab/config.py`) and the browser engine (`web/engine.js`).

## 0. Time and bar conventions

* All timestamps are exchange-local (IST, Asia/Kolkata). Each bar is labelled by its **start**
  time. The bar labelled 09:45 covers 09:45:00 to 09:49:59 and is complete, and therefore
  known, only at 09:50.
* Session open is `session_open` (default 09:15). NSE regular market closes at 15:30.
* The engine works on two resolutions:
  * **Execution bars**: the finest bars in the data (1-minute in the synthetic generator,
    whatever the CSV holds otherwise). Stops are checked on these bars.
  * **Signal candles**: execution bars resampled to `candle_minutes` (default 5), aligned to the
    session open. The opening range and entry candle use these.
  `candle_minutes` must be a whole multiple of the execution-bar interval.
* A decision taken on information from a bar that closes at time *t* is executed at the
  **open of the execution bar that starts at *t***. Nothing that happens after *t* is used to
  make that decision.

## 1. Opening range

* Opening-range candles are the signal candles that start in
  `[session_open, session_open + or_minutes)`. Default: six 5-minute candles 09:15 to 09:40.
* OR high = max(high), OR low = min(low) of the **underlying index** over those candles.
* If any opening-range candle is missing, the session is excluded ("incomplete opening range").

## 2. Entry candle and entry time **[AMBIGUOUS]**

"The 9:45-minute candle" can mean two different candles.

| `entry_mode` | Check candle | Range compared against | Decision / entry time |
|---|---|---|---|
| `confirm` (default) | first candle **after** the opening range (09:45 to 09:50) | all OR candles (09:15 to 09:45) | 09:50 |
| `at_or_end` | **last** OR candle (09:40 to 09:45) | the OR candles before it (09:15 to 09:40) | 09:45 |

In `at_or_end` mode the check candle is compared against the earlier candles only, because a
candle that is itself part of the six-candle range is always inside that range, which would make
the condition meaningless. This is the reading for "the entry was meant to happen at 9:45".

## 3. Entry condition **[AMBIGUOUS]**

"Between the high and low band" is selectable through `entry_condition`:

| Value | Passes when | Strictness |
|---|---|---|
| `full` (default) | candle high ≤ OR high **and** candle low ≥ OR low | strictest |
| `body` | max(open, close) ≤ OR high and min(open, close) ≥ OR low | wicks may poke out |
| `close` | OR low ≤ close ≤ OR high | only the close matters |
| `overlap` | candle high ≥ OR low and candle low ≤ OR high | loosest: any touch |

Each row passes on every day the row above it passes, so they produce a nested set of trading
days. If the condition fails, no position is opened that day.

Optional **ex-ante filters** (Experiment E) can block an entry. All of them use only information
available at the decision time: OR width as % of spot, an ATM implied-volatility proxy from the
entry straddle price, the bid/ask spread at entry, days to expiry, expiry-day exclusion and the
weekday.

## 4. Initial position

1. Spot reference = close of the last underlying execution bar that ended at or before the
   decision time.
2. Expiry = nearest listed expiry on or after the trade date for which both ATM legs have
   data (`expiry_choice`: `nearest` or `next`).
3. ATM strike = listed strike (with call **and** put data at the entry bar) nearest to the
   spot reference. Ties go to the lower strike.
4. Sell one call and one put at that strike, each for `lots × lot_size` units. `lot_size` comes
   from the data row for that contract and date, never from a hardcoded table.
5. Fill: see §8. If either leg lacks a price at the entry bar, the session is excluded
   ("missing option data at entry"). The engine never fills one leg alone at entry.

## 5. Stop-loss

* `stop_type = leg` (default): each short leg has its own stop at
  `stop = entry_fill × (1 + sl_pct/100)`, rounded **up** to the tick (0.05). Default `sl_pct` 36,
  so ₹100 gives ₹136.00 and ₹64 gives ₹87.05 (87.04 rounded up to the tick).
* A leg's stop triggers in any execution bar whose **high ≥ stop**, including the bar it was
  sold in (the high of that bar comes after its open).
* `stop_type = combined` (a **separate alternative strategy**, never a silent substitute): exit
  both legs when (call close + put close) ≥ (call entry + put entry) × (1 + sl_pct/100), checked
  at execution-bar closes and filled at the next bar's open. Re-entry is disabled in this mode.
  OHLC bars cannot show the intrabar combined premium, because the two legs' highs need not be
  simultaneous.

## 6. Re-entry **[AMBIGUOUS]**

Original wording: "If the call premium goes to 136 and the put comes down to 66, short the call
option again whose premium is matching or lower than 66."

Candidate interpretation (default, `reentry_trigger = on_stop`), for a stopped call (puts are the
mirror image):

1. The call stop fills. The put stays open.
2. At each re-entry evaluation point (`reentry_eval`: `every_bar` = every execution-bar close;
   `candle_close` = only at signal-candle closes), with *X* = the current close of the open put:
   threshold = *X* × `reentry_mult` × (1 + `reentry_tol_pct`/100).
3. Qualifying calls: same expiry, have a fresh (non-stale) close at this bar,
   `min_reentry_premium` ≤ close ≤ threshold.
4. Choice among qualifying strikes (`reentry_strike`):
   * `nearest` (default): strike nearest to spot. For calls this is also the highest qualifying
     premium.
   * `nearest_otm`: nearest strike that is OTM (call K ≥ spot, put K ≤ spot).
   * `atm_only`: only the current ATM strike, and only if it qualifies.
   * `closest_premium`: premium closest to the threshold from below.
5. Sell it at the next bar's open, with a fresh stop of `fill × (1 + sl_pct/100)`.

Guards, all configurable:

| Key | Default | Meaning |
|---|---|---|
| `reentry_enabled` | true | master switch |
| `max_reentries_per_side` | 1 | replacement sales allowed per side per day |
| `reentry_after_second_stop` | false | once a side has been stopped twice, it is never re-sold |
| `reentry_require_opposite_open` | true | the opposite leg must still be open. If false, its last contract's current price is the reference |
| `reentry_cutoff` | 14:30 | no new positions at or after this time |
| `max_concurrent_legs` | 2 | at most one open short per side at once, by construction |

Alternative trigger (`reentry_trigger = opposite_decay`) for the literal reading "call reached
its stop **and** the put has fallen to 66": in addition to the stop, re-entry waits until
opposite close ≤ opposite entry × `opposite_decay_pct`/100 (default 66). The threshold and strike
selection then work as above.

These guards stop the engine from repeatedly selling options just because their premiums have
fallen.

## 7. Profit target, loss limit and end-of-day exit

* `target_mode`:
  * `strategy` (default): **net strategy P&L** = realized net P&L of every leg today (initial and
    replacements, after costs) + unrealized P&L of open legs at the bar close − the estimated
    cost of closing them. When it reaches the target, exit everything at the next bar's open.
  * `initial`: the same calculation over the **two initial legs only**. Replacement legs are
    tracked and reported separately. When the initial-position P&L reaches the target, all open
    legs are closed.
  * `none`: no target.
* `target_basis`: `absolute` (₹ `target_per_lot` × lots, default ₹1,000 per strategy lot) or
  `pct_premium` (`target_pct`% of initial premium collected × quantity).
* The target is checked at bar **closes** only. An intrabar touch is never credited, since
  nothing shows it could have been executed.
* `max_loss_per_lot` (0 = off): exit all when net strategy P&L ≤ −limit × lots, at the next open.
* The ₹1,000 is a **target, not a cap on loss and not a guaranteed profit**. Nothing in these
  rules limits the size of a loss.
* End of day: all open legs are bought back at the open of the bar starting at `exit_time`
  (default 15:15) with exit slippage and costs. If that bar is missing, the next available bar is
  used and the session is flagged.

## 8. Execution model

* Prices are rounded to the 0.05 tick, always against the strategy.
* **With bid/ask data** (`use_quotes`): sell at bid, buy at ask, at the execution bar.
* **Without quotes**: sell at open × (1 − `slip_pct`%) − `slip_ticks` ticks; buy at
  open × (1 + `slip_pct`%) + `slip_ticks` ticks.
* Stop fills (`stop_fill`):
  * `gap_aware` (default): base = max(stop, bar open). A bar that opens above the stop fills at
    the open, not at the stop. Then adverse slippage × `stop_slip_mult` (default 2).
  * `trigger`: base = stop. **Optimistic**, kept only for comparison.
  * `bar_high`: base = bar high. Worst case.
* **Both legs stopping in the same bar**: both stops are filled. The order of events inside the
  bar is unknown, so no re-entry is evaluated until that bar's close, and both fills use the
  conservative price above. The session is flagged `same_bar_double_stop`.
* **Missing or stale option bars**: a leg with no bar cannot be checked for its stop, and the
  session gets a `stop_unmonitored` flag. When data resumes, an open above the stop fills at that
  open (gap logic). Re-entry never selects a contract with a stale price.

## 9. Transaction costs (configurable; verify against current circulars and your broker)

Per fill, on premium turnover = price × quantity:

| Item | Default | Side |
|---|---|---|
| Brokerage | ₹20 per order | both |
| STT | 0.1% of premium | sell |
| Exchange transaction charge | 0.03503% | both |
| SEBI fee | 0.0001% | both |
| Stamp duty | 0.003% | buy |
| GST | 18% of (brokerage + exchange + SEBI) | both |

These are **assumptions**, not authoritative current rates. Historical rates changed (for
example, options STT before October 2024 was lower). A backtest over older dates should set the
schedule that applied then.

## 10. What these rules cannot bound

* Short call loss is theoretically unlimited. Short put loss is bounded only by strike × quantity.
* A stop is a trigger, not a guaranteed price. Gaps, halts and illiquidity can fill far beyond it.
* Re-entry adds a new short option and so adds exposure. It can compound losses.
* The maximum daily loss is therefore **not bounded** by these rules. With `max_loss_per_lot`
  set, it is bounded only to the extent that exits can be executed.
