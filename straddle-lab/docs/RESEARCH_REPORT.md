# Research report: what can and cannot be said yet

## Status

The strategy has **not** been tested on market data. Nothing below is evidence that it makes or
loses money on NIFTY or BANK NIFTY. Statements are labelled **structural** (follows from the
rules), **synthetic** (observed in the illustrative model, so a consequence of its assumptions)
or **hypothesis** (to test on real data).

## Structural weaknesses

1. **Asymmetric payoff.** A ₹1,000 target per lot caps the good days while the loss side is
   bounded only by the stops' ability to fill. A short straddle's maximum profit is the premium.
2. **The 36% stop is not a loss limit.** It is a trigger on a bar high. Gaps, a premium
   dislocation or missing bars fill beyond it; the gap-aware model shows this directly.
3. **Re-entry adds exposure after the market has proved the position wrong.** The replacement is
   sold further out of the money in the direction of the move, so a continuation or a reversal
   can stop it too. It is capped at one per side by default for that reason.
4. **Win rate is misleading here.** Frequent small target hits with occasional multi-stop days is
   the expected shape; the lab therefore leads with expectancy, its confidence interval, ES and
   drawdown.
5. **The entry filter selects quiet first hours, not quiet days.** An inside 09:45 candle says
   nothing about an afternoon trend or volatility event (scenarios 2, 3, 7, 8).
6. **Costs are material relative to the target.** At default rates a day costs roughly ₹110–240 per
   lot (four to six fills), up to a quarter of the ₹1,000 target, before slippage.

## What the synthetic runs show (model-dependent)

Default rules, 120-session synthetic calendar (seed 1), base realised vol 12% scaled 0.6–1.4× per
day, with a mix of range, trend, shock and jump days. Same sessions, varying only the model's
implied vol:

| Model IV | Traded days | Net P&L | Win rate | Re-entry net | Net with re-entry off |
|---|---:|---:|---:|---:|---:|
| 10% | 63 | −₹62,266 | 60.3% | −₹26,916 | −₹23,247 |
| 13% | 63 | −₹32,791 | 71.4% | −₹7,068 | −₹20,415 |
| 16% | 63 | −₹5,797 | 84.1% | −₹16,471 | −₹682 |
| 20% | 63 | +₹14,370 | 88.9% | −₹12,665 | +₹15,154 |

Costs averaged about ₹170 per traded day. In this model re-entry legs lost money at every IV
level, and the sign of the whole strategy is set by how far implied vol sits above realised vol.
**These are properties of the model's inputs.** They say which quantities to measure on real
data (the intraday variance premium, the frequency of trend and shock days, the true cost of
fills), not what the answer is.

## Experiments to run first on real data

1. Original rules, 2+ years, with costs for the period. Report mean day with CI and walk-forward.
2. Re-entry on vs off (Experiment C). Hypothesis: re-entry reduces expectancy and fattens the tail.
3. Stop sweep 20–75% (Experiment B). Look for a broad plateau; a single best value is fragile.
4. Target vs no target, plus a daily loss cap (Experiment D/F).
5. Expiry vs non-expiry days and the IV-proxy filter (Experiment E), chosen on training folds only.
6. Execution sensitivity: slippage 0–2% with and without quotes. If the edge disappears at 1%,
   it is not tradeable.

Report the number of configurations tried alongside any best result.
