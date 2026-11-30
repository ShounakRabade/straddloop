# Strategy 3 research notes: what can and cannot be said yet

## Status

**No test on real RELIANCE, HDFCBANK, ICICIBANK or SBIN option data has been run.** NSE's data hosts
were blocked from the build environment, so the mandatory validation (historically valid
contracts, actual specifications, execution costs, margin, out-of-sample results) is still to be
done by importing daily option data (Data tab or `--strategy fourleg --options`). Nothing below is
evidence that the strategy makes or loses money. Labels: **structural** (follows from the rules),
**synthetic** (a consequence of the model's assumptions), **to test**.

## Structural points

1. **Not an iron condor (structural).** With 5 long against 3 short lots, the worst expiry outcome
   is at the long strikes: 3 lots × ₹50 × lot size minus the opening cash flow. For a 500-share lot
   that is −₹75,000 plus the credit. Beyond the wings the extra 2 lots gain ₹1,000 per ₹1 (500-share
   lot), so large moves help and moderate moves to the wings hurt most.
2. **The opening cash flow depends on skew (structural).** 3 × short premium against 5 × wing
   premium ₹50 further out. With steep OTM decay it is a credit; with flat skew it can be a debit,
   and then time decay works against the position between the strikes.
3. **The 10% target is large relative to the structure (structural).** Under the approximate margin
   model the initial margin is dominated by exposure margin on the short notional (about ₹1.4–1.6 lakh
   per stock at the placeholder sizes), so the target (~₹15,000) can exceed the whole opening credit.
   Then the target is reachable only through a big move into a tail, not through decay. Real margin
   figures from a broker can change this materially; that is why the margin source is explicit.
4. **Holding longer (structural).** Policy B earns the remaining decay only if the stock stays
   between the short strikes; it also carries rising margin (delivery margins in expiry week) and,
   in the experimental mode, delivery obligations. A net short delivery cannot be met without shares.

## Synthetic illustration (model-dependent, not market evidence)

Baseline settings, synthetic 24-month history for the four placeholder stocks (96 stock-months),
model margin. Policy A: 13.5% of months reached the target, net −₹2,42,953, return on initial margin
−1.7%. Policy B: 33.3% reached the target, net −₹1,14,550, −0.8%. B − A: +₹1,338 per month with a
95% interval of −₹1,695 to +₹4,370, i.e. not distinguishable from zero. Peak margin rose 17.6% on
average under A and 47.0% under B. These figures follow from the model's implied-vs-realised vol,
skew and spread settings; change them and the sign can change.

## Next experiments on real data

1. Import 3+ years of daily bhavcopy for the four stocks; check lot sizes and corporate actions
   (bonus issues and splits change strikes and lots mid-contract).
2. Replace model margin with broker margin figures (fixed or CSV mode) for a sample of months and
   compare.
3. Run the baseline once, then the ratio, target, short-distance and slippage sweeps on the first
   60% of months only; judge the chosen settings on the last 40%.
4. Compare A and B on identical entries and read the interval of the incremental P&L, not the mean.
5. Check how many months are skipped for an unlisted ₹50 wing at each stock's strike interval.
