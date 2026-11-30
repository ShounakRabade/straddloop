# Data sources and assumptions

## What a real backtest needs

| Data | Why | Status here |
|---|---|---|
| Intraday index candles (1- or 5-minute) | opening range, entry candle, spot for ATM | **not available**, import CSV |
| Intraday option candles for strikes near the money, each expiry | entry prices, stops, re-entry selection, exits | **not available**, import CSV |
| Contract metadata: strike list, expiry, lot size per date | correct contract and quantity | taken from the options CSV (`lot_size` column is mandatory) |
| Bid/ask snapshots | realistic fills | optional `bid`, `ask` columns; otherwise % + tick slippage |
| Cost schedule valid on each date | net P&L | configurable; defaults are an assumption (below) |
| Margin (SPAN + exposure) | return on margin only | not modelled; user may enter a per-lot figure |

Daily bhavcopy files are not sufficient: the rules act on 5-minute bars. Intraday option history
has to come from a licensed vendor or a broker historical-data API whose terms permit research
use. The build environment's network policy blocked nseindia.com and other market-data hosts,
so no data was fetched and no real-data result exists in this project.

Things to check in any dataset: lot sizes change over time (take them per date, never from a
table); BANK NIFTY weekly expiries were discontinued, so its nearest expiry is often a monthly
with more days left; NIFTY's weekly expiry weekday has changed over the years; option bars
with zero volume may carry stale prices.

## CSV format

`underlying.csv`: `timestamp, open, high, low, close[, symbol]`
`options.csv`: `timestamp, expiry, strike, option_type, open, high, low, close, lot_size[, bid, ask, volume, oi]`

`timestamp` is the bar **start** in IST (`YYYY-MM-DD HH:MM`). An explicit offset (`+05:30`, `Z`)
is converted to IST. The importer drops and reports: unparseable timestamps, inconsistent or
non-positive OHLC, duplicates, rows outside 09:15–15:30, option rows after their expiry, unknown
option types, bad strike/expiry/lot rows. It blanks crossed quotes, infers the bar interval,
ignores off-grid bars and counts missing bars per day.

## Execution assumptions (defaults, all configurable)

* Decisions use only completed bars and execute at the next bar's open.
* Sell at bid / buy at ask when quotes exist. Otherwise sell at open × (1 − 0.5%) − 1 tick and buy at
  open × (1 + 0.5%) + 1 tick.
* Stops trigger on bar high ≥ stop and fill at max(stop, open) + 2× slippage. The `trigger` model
  (fill at the stop) is optimistic and kept only for comparison.
* Both legs stopping in one bar: both filled conservatively, flagged, and no re-entry until the
  bar closes.
* Targets and loss limits are checked on bar closes, never on intrabar touches.
* Tick 0.05. Prices are always rounded against the strategy.

## Cost assumptions (verify; not authoritative)

Brokerage ₹20/order; STT 0.1% of sell premium; NSE transaction charge 0.03503%; SEBI 0.0001%;
stamp duty 0.003% on buys; GST 18% on brokerage + exchange + SEBI. These reflect a post-October-2024
schedule as understood at build time. Older dates had lower STT and different exchange charges;
set the schedule that applied to the period you test.

## Synthetic model (illustrative only)

1-minute bars from 4 sub-steps of a log-price process (trend, mean reversion, jumps, realised-vol
shocks); options priced by Black-Scholes with zero rates, an ATM IV path with a smile, an
optional premium dislocation, a %-of-price bid/ask spread and optional missing bars. Lot size
75 (NIFTY) / 35 (BANK NIFTY) and strike step 50 / 100 are placeholders. Dates are in 2099.
The model's main lever on profitability is implied vol relative to realised vol; any synthetic
P&L is a statement about those inputs, not about NSE options.

## Strategy 2 (ORB) additions

* The same CSV files serve both strategies. ORB additionally needs strikes a few steps either side
  of the money (for ITM/OTM and delta selection) for the whole session, since entries can happen
  any time up to `latest_entry`.
* The overnight-gap filter and the OR-width-vs-recent-average filter need the previous sessions in
  the same file; the first session has no gap figure.
* Long-option fills: buy at the ask, sell at the bid when quotes exist, otherwise open ± slippage.
  Exits on a structural signal, loss limit or time use `stop_slip_mult`. The premium target is a
  resting limit that needs a trade-through by one tick.
* Computed deltas (Black-Scholes, r = 0, IV from the bar's own price, calendar-day time to expiry)
  are an approximation, not vendor Greeks.
* ORB synthetic scenarios (`ORB.SCENARIOS` / `orb.ORB_SCENARIOS`) reuse the straddle generator,
  with a second trend leg (`trend2_*`) to model reversals. Seeds were chosen so each session shows
  its label under the baseline rules. They illustrate mechanics only.

## Strategy 3 (four-leg stock options) additions

* Daily data is enough: one row per contract per day. NSE F&O bhavcopy files contain it (stock
  options: OPTSTK, or STO in the newer layout). Known bhavcopy headers are mapped automatically;
  check the import report. Required: date, symbol, expiry, strike, option_type, close, lot_size.
  Optional: open/high/low, settle, bid/ask, volume, oi, underlying.
* Underlying daily closes come from a separate file or the options file's `underlying` column.
  Physical settlement uses the next day's open.
* Margin needs SPAN data the lab does not have: choose the approximate model, a fixed figure per
  stock, or a margin CSV (`date, symbol, margin`). The model is not NSE SPAN.
* Stock-option assumptions: slippage default 1.5% + 1 tick without quotes; strike intervals and lot
  sizes always from the data; corporate actions are not adjusted automatically (a lot-size change
  inside an expiry is reported).
* Synthetic model (`fourleg_data.generate_fl`, `FourLegEngine.generate`): daily log-price with a
  realised-vol regime, quarterly earnings jumps, a mean-reverting ATM IV with skew and smile, BS
  prices (r = 0), %-of-price spreads widening out of the money, synthetic volume. Spots, strike steps
  and lot sizes in `FL_SYMBOLS` are placeholders. Dates are in 2099.
