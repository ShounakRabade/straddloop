# Strategy 2 research report: opening range breakout with long options

## Status

No real NSE data was available, so **there is no evidence either way about this strategy's
real performance.** Everything below that has a number on it comes from the lab's synthetic model
(Black-Scholes prices on simulated paths, dates in 2099). Those numbers show how the rules
interact with an assumed market; they say nothing about NIFTY or BANK NIFTY.

Reproduce: `python -m straddle_lab.cli synthetic --strategy orb --days 120` and
`compare --strategy orb` on the same calendar (seed 1), or the Backtest and Experiments tabs with
the default synthetic settings. The browser and Python give identical figures.

## Structural weaknesses (true whatever the data)

1. **Index points are not premium points.** A 30-point index move moves an ATM option about 15
   premium points before theta and IV. The default premium target therefore needs roughly a
   60-point index move, while the default exit can trigger on a few points of pullback.
2. **The exit is asymmetric to the target.** The opposite-colour reversal candle is a very common
   event on 5-minute bars. With buffer 0, the exit level often sits a few points under price, so
   most trades end on noise long before the target. On the synthetic calendar 86% of baseline
   trades exited on the structural level after an average of 14 minutes.
3. **The structural exit is not a loss limit.** Until the first reversal candle closes there is no
   exit at all, and a jump fills at the next open wherever it is. In the gap scenario a ₹9,060
   position lost ₹5,449 in one bar.
4. **Strict next-candle confirmation enters late.** By the time the confirming candle has closed,
   the entry is one or two candles past the breakout, at a worse premium.
5. **Long options pay for time.** Theta and post-open IV declines work against every trade; the
   IV-crush scenario lost money while the index rose.
6. **Costs and spread are paid on both legs** and weigh most on cheap OTM strikes.
7. **Breakouts on 5-minute bars are frequent.** On the synthetic calendar there were about two
   breakout candles per day and a trade on every day, so "no breakout" days are rare unless a
   filter is added.

## What the synthetic runs show (model-dependent, 120 sessions)

| Configuration | Trades | Net | Per trade | Trade win % | t (trades) |
|---|---|---|---|---|---|
| Baseline rules | 120 | −₹14,372 | −₹120 | 35.0% | −1.13 |
| Close breakout | 119 | −₹10,535 | −₹89 | 36.1% | −0.80 |
| Strong-body breakout | 119 | ₹4,124 | ₹35 | 39.5% | 0.30 |
| Target 30 index pts | 120 | −₹8,414 | −₹70 | 41.7% | −0.74 |
| No target (structural / EOD only) | 120 | ₹35,687 | ₹297 | 35.0% | 0.76 |
| Second trade, opposite direction | 197 | −₹45,921 | −₹233 | 31.0% | −2.64 |

* No variant is distinguishable from zero except the second-trade variant, which is reliably worse.
  Of 29 variants tested on the same data, the best is expected to look good by chance.
* Average best open gain per trade (₹921) is larger than the average worst open loss (−₹683), but
  the realised average is negative: the exit gives back moves.
* Sensitivity: no target-points or stop-buffer value between 10 and 60 (or 0 and 30) is
  profitable; the curve is not stable.
* Walk-forward (4 folds, 12 configurations per fold, chosen by expectancy): out of sample 89
  trades, −₹2,246, −₹25 per trade, t = −0.18. The in-sample choice did not carry forward.
* "No target" doing best is a property of the synthetic calendar's trend days; it should be
  checked on real data before being believed.

## Experiments to run first on real data

1. Baseline vs close breakout vs strong-body breakout (Experiment A).
2. Reversal definition and buffer (E): opposite colour vs close below previous low, buffer 0/5/10.
3. Premium vs index targets and no target (D), with MFE vs realised P&L to measure give-back.
4. ATM vs one strike ITM (C), since ITM reduces the theta share of the premium.
5. Regime breakdown by gap and OR width tercile (ex-ante only), then walk-forward on any filter.
