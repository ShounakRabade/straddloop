# Strategy 2: Opening Range Breakout with long options. Formal rules.

This module is separate from the short straddle (`docs/RULES.md`). It shares the data format,
CSV importer, synthetic generator, cost model, fill rounding, metrics core, backtest runner and
charts. It has its own parameters (`straddle_lab/orb.py: ORB_DEFAULTS`, `engine.js: ORB.DEFAULTS`)
and none of its settings can change the straddle's rules. Ambiguities are marked **[AMBIGUOUS]**,
with the default and the alternatives.

Conventions are the same as the straddle module. Bars are labelled by start time (IST). A
decision based on a bar that closes at *t* executes at the open of the execution bar starting
at *t*. Underlying index levels decide breakouts and reversals. Option premiums decide fills and
P&L. **Index points and premium points are never mixed:** every target and level states its unit.

## 1. Opening range

Signal candles of `candle_minutes` (default 5) starting in `[09:15, 09:15 + or_minutes)`
(default 30, i.e. 09:15–09:40). ORH = max high, ORL = min low, width = ORH − ORL,
midpoint = (ORH + ORL)/2. The range is fixed when the last OR candle closes (09:45). If any OR
candle is incomplete, the session is excluded.

## 2. Breakout candle **[AMBIGUOUS: what "breaks" means]**

Candles starting at or after the OR end and before `latest_entry` are scanned in order, using
only completed candles.

| `breakout_def` | Bullish | Bearish |
|---|---|---|
| `wick` (default) | high > ORH | low < ORL |
| `close` | close > ORH | close < ORL |
| `close_buffer` | close > ORH + `breakout_buffer` | close < ORL − `breakout_buffer` |
| `body_strength` | close > ORH and close > open and body/range ≥ `min_body_ratio` | mirror |

The timeline labels each breakout candle as *wick only* (extreme outside, close inside) or
*closed outside*.

**Outside candle (breaks ORH and ORL by wick in the same candle)**, `both_sides_rule`:
`ignore_candle` (default; the candle forms no setup and confirms nothing, and scanning goes on),
`skip_day` (no trade today), or `close_direction` (direction of close vs open, which is known
when the candle closes). The engine never picks the side that turned out better.

## 3. Confirmation **[AMBIGUOUS: what happens when the next candle does not confirm]**

The baseline is strict: the **next** completed candle must break the breakout candle's extreme
(bull: high > breakout high + `confirm_buffer`; bear: low < breakout low − `confirm_buffer`).

* `confirm_window` (default 1): number of candles after the breakout candle that may confirm it.
* `setup_refresh`: `rolling` (default). A later candle that is itself a breakout candle replaces
  the pending setup, in either direction. `first_only`: only the first breakout candle of each
  direction counts, and once it fails that direction is finished for the day.
* `cancel_inside_range` (default off): a pending bull setup is cancelled when a candle closes
  ≤ ORH (bear: ≥ ORL).
* `cancel_on_opposite` (default off): if the opposite side breaks while a setup is pending, the
  day is finished with no trade. If this is off, the opposite breakout becomes the new setup
  under `rolling`.
* `min_break_dist` (index pts, 0 = off): the confirmation close must be at least this far
  beyond ORH/ORL. The baseline has no such requirement: the confirming candle only has to break
  the breakout candle's extreme, wherever it closes.
* `max_chase` (index pts, 0 = off): skip if the confirmation close is more than this beyond the
  breakout candle's extreme.
* `latest_entry` (default 14:30): no entry signal from a candle closing after this time.

A breakout that is not confirmed in its window is recorded as a **failed breakout**.

**Execution (`entry_exec`)**:
* `candle_close` (default, conservative): the confirmation is known when the confirming candle
  closes. Buy at the open of the next execution bar. The engine never assumes a fill at the
  moment the breakout extreme was crossed.
* `fine_break`: with execution bars finer than the candle (for example 1-minute data and 5-minute
  candles), confirmation is the first execution bar whose high (low) crosses the level. Buy at
  the next execution bar's open. The distance filters use that bar's close.

## 4. Option selection

At the entry bar: spot = close of the last underlying bar ending at the decision time. Expiry =
nearest (or next) expiry with data. Listed strikes with a price at the entry bar are sorted.

* `strike_mode = offset` (default, `strike_offset` 0 = ATM): the ATM strike is the one nearest
  spot (ties go to the lower strike). Offset +1 is one strike ITM (call: lower strike, put: higher
  strike) and −1 is one strike OTM.
* `strike_mode = delta`: the strike whose Black-Scholes delta (r = 0, implied vol solved from that
  option's own price at the entry bar, calendar-day time to expiry) is nearest to `target_delta`.
  These are **computed, not vendor Greeks**. They are only as good as the price data.

Buy `lots × lot_size` (lot size from the data). Fill at the ask, or open × (1 + slip%) + ticks.

## 5. Profit target **[AMBIGUOUS: "20–40 points" of what]**

`target_points` (default 30; 20/25/30/35/40 or custom), interpreted by `target_basis`:

* `premium` (default): target premium = entry fill + T. ₹100 + 30 → ₹130 before costs.
* `index`: target level = entry spot reference ± T index points (bull: +, bear: −). The option
  P&L at that moment depends on delta, gamma, IV and time. A 30-point index move is **not** a
  30-point premium gain.
* `none`: no target.

`target_exec`:
* `limit` (premium basis only, default): a resting sell limit at the target. It fills when an
  execution bar's high ≥ target + 1 tick (a trade-through, so a touch alone does not fill the
  queue), at the target, or at the bar's open if the bar opens above it.
* `trigger_next_open`: the target is seen when an execution bar's high crosses it (premium high,
  or index high/low for the index basis), then the option is sold at the next bar's open (market,
  with slippage). This is used automatically for the index basis when `limit` is selected.
* `close_next_open`: only execution-bar closes count, then sell at the next open.

## 6. Structural exit (reversal candle) **[AMBIGUOUS: what a reversal candle is]**

Only signal candles that **start at or after the entry time** are considered.

| `reversal_def` | Long call: reversal candle | Long put: reversal candle |
|---|---|---|
| `opposite_color` (default) | close < open | close > open |
| `close_below_prev` | close < previous candle's low | close > previous candle's high |
| `close_inside_range` | close < ORH | close > ORL |
| `body_threshold` | bearish with body/range ≥ `rev_min_body_ratio` | mirror |

When a reversal candle closes: level = its low − `stop_buffer` (call) or its high + `stop_buffer`
(put), in index points, default 0. `rev_update = latest` (default) moves the level to each newer
reversal candle. `first` keeps the first level.

Trigger (`stop_trigger`): `wick` (default) means the first later execution bar whose low < level
(call) or high > level (put). `close` means an execution bar close beyond the level. The option is
then sold at the **next execution bar's open** (market, with slippage × `stop_slip_mult`). The
level only exists after its candle has closed, so it cannot be breached inside the candle that
created it.

**This is a price-structure exit, not a loss limit.** Before a reversal candle appears there is
no exit at all. The premium can also fall through IV contraction and time decay while the index
holds above the level. A gap through the level fills at the next available price, wherever that
is. Optional guards, off in the baseline:
* `emergency_stop_pct`: a resting stop on the option at entry × (1 − x%), filled gap-aware like the
  straddle's stops (at the lower of stop and bar open, minus slippage).
* `max_hold_minutes`: time exit.

**Same-bar conflicts.** If, in one execution bar, the target fills and a structural or emergency
trigger also fires, the order is unknown. `same_bar_rule = stop_first` (default, conservative)
assumes the stop came first: no target fill, sell at the next open. `target_first` is the
optimistic alternative. Both are flagged `same_bar_target_stop`.

## 7. Session rules

* One open position at a time. `max_trades` per session (default 1).
* After an exit, a new trade needs a new breakout candle that starts after the exit.
  `allow_same_dir` and `allow_opposite_dir` (both off by default) decide which directions may
  trade again. There is never an automatic reversal.
* `max_consecutive_losses` (within the session; default 0 = off) and `max_loss_per_lot` (daily net
  loss limit; checked at execution-bar closes, exit at next open, then no new trades).
* `exit_time` (default 15:15): everything is sold at that bar's open. If the bar is missing, the
  next available bar is used and flagged.
* Missing option bars: a limit target cannot fill and a stop cannot be checked on a missing bar
  (flagged). Exits use the next bar that has a price.

## 8. Ex-ante filters and regimes

The filters only use information known at the decision time: OR width % of spot (min/max),
overnight gap % (session open vs previous session close, when the previous session is in the
data), expiry day, and OR width relative to the average OR width of the previous
`or_avg_lookback` sessions (`max_or_width_rel`). Trend/range and high/low-volatility labels
use the whole day, so they are **ex-post** and only used to segment results.

## 9. Not bounded

A long option cannot lose more than its premium plus costs per unit. That is the maximum loss
per trade, and with `max_trades` > 1 per day it applies to each trade. The structural exit does
not bound the loss below the full premium.
