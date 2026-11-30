# Strategy guide: the three strategies at a glance

Rules, conditions and default parameters only. Times are IST. Defaults are in brackets; every one
is configurable in the lab. Full rule text: `RULES.md`, `ORB_RULES.md`, `FOURLEG_RULES.md`.

---

## 1. Intraday ATM short straddle (NIFTY / BANK NIFTY)

**Step 1: Mark the opening range.** Take the 5-minute candles from 09:15 to 09:45. OR high = highest
high, OR low = lowest low of the index.

**Step 2: Check the entry candle.** Look at the 09:45–09:50 candle once it closes.
- Enter only if it stays inside the range: high ≤ OR high and low ≥ OR low.
- Otherwise, no trade today.

**Step 3: Sell the straddle at 09:50.** Sell one ATM call and one ATM put (the strike nearest
spot) on the nearest expiry, 1 lot each.

**Step 4: Set a stop on each leg.** Stop = sell price × 1.36 (36% above entry), separately for
the call and the put.

**Step 5: Re-enter once if a leg is stopped.** If the call is stopped while the put is still
open, sell a new call whose premium is at or below the put's current premium (mirror for puts).
The new leg gets its own 36% stop.
- At most 1 re-entry per side.
- No new positions after 14:30.

**Step 6: Exit.**
- Close everything when total net P&L (after costs) reaches ₹1,000 per lot.
- Otherwise close everything at 15:15.

| Parameter | Default |
|---|---|
| Opening range | 30 min, 5-min candles |
| Entry condition | full candle inside range |
| Strike / expiry | ATM, nearest expiry |
| Stop per leg | 36% above entry |
| Re-entries per side | 1 |
| Re-entry cutoff | 14:30 |
| Profit target | ₹1,000 per lot, net |
| Daily loss limit | off |
| Exit time | 15:15 |

---

## 2. Opening range breakout with long options (NIFTY / BANK NIFTY)

**Step 1: Mark the opening range.** Take the 5-minute candles from 09:15 to 09:45 (ORH, ORL).

**Step 2: Wait for a breakout candle.**
- Bullish: a candle's high goes above ORH.
- Bearish: a candle's low goes below ORL.
- A candle that breaks both sides is ignored.

**Step 3: Confirm on the next candle.**
- Bullish: the next candle must trade above the breakout candle's high.
- Bearish: the next candle must trade below the breakout candle's low.
- If the next candle doesn't confirm, the breakout has failed. Wait for a new one.

**Step 4: Buy the option.** When the confirming candle closes, buy at the next bar's open:
- Bullish: buy the ATM call.
- Bearish: buy the ATM put.

Use the nearest expiry, 1 lot. No new entry after 14:30.

**Step 5: Take profit.** Sell when the premium reaches entry + 30 points.

**Step 6: Structural exit.** After entry, each opposite-colour candle sets an exit level:
- For a call: each red candle sets the level at its low.
- For a put: each green candle sets the level at its high.

The level moves to each newer reversal candle. When the index trades through the level, sell at
the next bar's open.

**Step 7: Exit at day end.** Sell anything still open at 15:15.
- 1 trade per day.
- No automatic reversal.

| Parameter | Default |
|---|---|
| Opening range | 30 min, 5-min candles |
| Breakout | wick beyond ORH / ORL |
| Confirmation window | next 1 candle |
| Strike | ATM (or ±N strikes, or by delta) |
| Target | +30 premium points |
| Reversal candle | opposite colour |
| Stop buffer | 0 index points |
| Emergency premium stop | off |
| Max trades per day | 1 |
| Latest entry / exit time | 14:30 / 15:15 |

---

## 3. Monthly four-leg stock-options structure (RELIANCE, HDFCBANK, ICICIBANK, SBIN)

**Step 1: Pick the entry day.** First trading day after the previous monthly expiry. Trade the
next monthly contract. Skip the month if fewer than 15 days are left to expiry.

**Step 2: Find the short strikes.** Entry price = the stock's close on the entry day.
- Short call theoretical strike = entry × 1.05.
- Short put theoretical strike = entry × 0.95.
- Round each to the nearest listed strike.

**Step 3: Find the protective strikes.** Use exactly ₹50 of strike beyond each *actual* short
strike:
- Long call = short call + ₹50.
- Long put = short put − ₹50.

If that exact strike isn't listed, skip the stock for the month, or explicitly authorize the
nearest listed strike.

**Step 4: Check liquidity.** Every leg must have traded on the entry day.

**Step 5: Place the four legs.**

| Leg | Action | Lots |
|---|---|---:|
| Short call | Sell | 3 |
| Long call | Buy | 5 |
| Short put | Sell | 3 |
| Long put | Buy | 5 |

Example at ₹1,000: sell 1,050 CE, buy 1,100 CE, sell 950 PE, buy 900 PE.

**Step 6: Record the margin and set the target.**
- Target net P&L = 10% of the initial margin for the full four-leg position.
- Fix the target at entry. Don't change it later.
- Net P&L counts brokerage, taxes and slippage.

**Step 7: Check daily at the close.** If net P&L at executable prices has reached the target,
close all four legs.

**Step 8: Otherwise, exit by policy.**
- **Policy A:** exit on the last trading day with at least 7 days to expiry. Max loss: 25% of
  initial margin.
- **Policy B:** hold until the day before expiry. Max loss: 25% of initial margin.
- **Policy B, experimental:** hold through expiry with physical delivery. Use this only when
  delivery, funding and costs are accounted for.

| Parameter | Default |
|---|---|
| Entry day | 1st trading day after previous expiry |
| Minimum days to expiry at entry | 15 |
| Short call / put distance | +5% / −5% of entry price |
| Strike rounding | nearest listed |
| Wing distance | ₹50 strike-to-strike |
| Missing wing | skip (or authorize nearest) |
| Lots (SC / LC / SP / LP) | 3 / 5 / 3 / 5 |
| Ratio presets | 1.0×, 1.25×, 1.5×, 1.75×, 2.0× |
| Target | 10% of initial margin, net |
| Policy A exit | ≥ 7 days before expiry |
| Policy B exit | 1 day before expiry |
| Max loss (A and B) | 25% of initial margin |
| Margin source | broker figure / margin CSV / approximate model |

**Note on the payoff:** 5 long lots against 3 short makes this a ratio structure, not an iron
condor:
- The worst point at expiry is at the long strikes.
- Beyond the long strikes, the extra long lots gain.
