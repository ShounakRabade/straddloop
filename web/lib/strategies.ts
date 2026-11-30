import type { Params, StrategySlug } from './types';
import { fmtLevel, type Bounds, type LevelRole, type LevelUnit } from './levels.ts';
import type { TimeRole } from './sessionTime';

export type Field =
  /** zeroOff: 0 means the rule is off, and reads "Off". */
  | { key: string; label: string; help: string; kind: 'range'; min: number; max: number; step: number; unit?: string; prefix?: string; zeroOff?: boolean }
  | { key: string; label: string; help: string; kind: 'choice'; options: { value: string | number | boolean; label: string }[] }
  /** A time of day ('HH:MM'), set with the session time picker. grain: the engine's resolution for it, in minutes. */
  | { key: string; label: string; help: string; kind: 'time'; role: TimeRole; min: string; max: string; grain: 1 | 5 }
  /** A stop or target. With more than one unit, the unit is stored under unitKey. optional: 0 means off. */
  | { key: string; label: string; help: string; kind: 'level'; role: LevelRole; units: LevelUnit[]; unitKey?: string; bounds?: Partial<Record<LevelUnit, Bounds>>; optional?: boolean }
  /** The strategy builder's legs, edited in the legs table: a JSON list, or '' for the structure's own legs. */
  | { key: string; label: string; help: string; kind: 'legs' };

/** The unit a level field is in, for these parameters. */
export const unitOf = (f: Extract<Field, { kind: 'level' }>, p: Params): LevelUnit => (f.unitKey && f.units.includes(p[f.unitKey] as LevelUnit) ? (p[f.unitKey] as LevelUnit) : f.units[0]);

/** Whether a field differs from its default; a level also counts a change of unit while it is on. */
export function fieldChanged(f: Field, p: Params, d: Params): boolean {
  if (f.kind === 'legs') return !!p[f.key] && p[f.key] !== (d[f.key] ?? '');
  if (p[f.key] === undefined) return false;
  if (p[f.key] !== d[f.key]) return true;
  return f.kind === 'level' && !!f.unitKey && Number(p[f.key]) > 0 && unitOf(f, p) !== unitOf(f, d);
}

export interface Strategy {
  slug: StrategySlug;
  number: string;
  name: string;
  short: string;
  oneLine: string;
  market: string;
  cadence: string;
  stance: string;
  payoff: 'short-straddle' | 'long-option' | 'ratio';
  steps: { title: string; body: string; points?: string[] }[];
  params: [string, string][];
  weaknesses: { title: string; body: string }[];
  synthetic: string;
  experiments: string[];
  defaults: Params;
  fields: Field[];
}

/** Keys of the synthetic-model settings. They are hidden when the Lab runs on real data. */
export const SYNTHETIC_KEYS = ['days', 'seed', 'iv'];

const trade = (offsetHelp: string): Field[] => [
  { key: 'lots', label: 'Lots', help: 'Lots per leg. Quantity = lots × lot size; costs and the per-lot target scale with it.', kind: 'range', min: 1, max: 20, step: 1 },
  { key: 'strike_offset', label: 'Strike', help: offsetHelp, kind: 'range', min: -5, max: 5, step: 1, unit: ' from ATM' },
  { key: 'slip_pct', label: 'Slippage per fill', help: 'Taken off every sell and added to every buy, on top of the candle price. Stops pay double. Real data has no bid/ask, so keep this above zero.', kind: 'range', min: 0, max: 3, step: 0.25, unit: '%' },
];

const sample: Field[] = [
  { key: 'days', label: 'Sessions', help: 'How many synthetic trading days to run.', kind: 'choice',
    options: [{ value: 60, label: '60' }, { value: 120, label: '120' }, { value: 240, label: '240' }] },
  { key: 'seed', label: 'Market seed', help: 'A different seed is a different imaginary market. If the result flips with the seed, it was luck.', kind: 'range', min: 1, max: 20, step: 1 },
  { key: 'iv', label: 'Model implied vol', help: 'Realised vol in the model is 12%. Above that, option sellers are overpaid; below, underpaid.', kind: 'range', min: 9, max: 22, step: 1, unit: '%' },
];

/** Account and margin settings, shared by the two intraday strategies. Margin is ESTIMATED, never actual. */
export const ACCOUNT_DEFAULTS = { capital: 500000, margin_policy: 'reject', margin_span_pct: 9, margin_exposure_pct: 2, brokerage_per_order: 20 };
const account: Field[] = [
  { key: 'capital', label: 'Starting capital', help: 'Cash in the account before the first trade. Margin, the available balance and every return are measured against it.', kind: 'choice',
    options: [{ value: 200000, label: '₹2 lakh' }, { value: 500000, label: '₹5 lakh' }, { value: 1000000, label: '₹10 lakh' }, { value: 2500000, label: '₹25 lakh' }, { value: 10000000, label: '₹1 crore' }] },
  { key: 'margin_policy', label: 'If margin is short', help: 'What the account does when a new position needs more margin than is free. Every case is listed in the report.', kind: 'choice',
    options: [{ value: 'reject', label: 'Reject the trade' }, { value: 'partial', label: 'Fewer lots' }, { value: 'liquidate', label: 'Force-close' }, { value: 'record', label: 'Record only' }] },
  { key: 'margin_span_pct', label: 'Margin model: SPAN-like', help: 'ESTIMATED margin on a short option = this % + the exposure % below, of strike × quantity. It is not exchange SPAN output and not your broker’s historical margin.', kind: 'range', min: 4, max: 20, step: 0.5, unit: '%' },
  { key: 'margin_exposure_pct', label: 'Margin model: exposure', help: 'Exposure margin, same base. Long options need only their premium.', kind: 'range', min: 0, max: 5, step: 0.5, unit: '%' },
  { key: 'brokerage_per_order', label: 'Brokerage per order', help: 'Flat fee on every executed order. Statutory charges use the rates in force on each trade date.', kind: 'range', min: 0, max: 60, step: 5, prefix: '₹' },
];

export const STRATEGIES: Strategy[] = [
  {
    slug: 'straddle',
    number: '01',
    name: 'Intraday ATM short straddle',
    short: 'Short straddle',
    oneLine: 'Sell the at-the-money call and put at 09:50 if the first half hour was quiet. Stop each leg at 36%.',
    market: 'NIFTY · BANK NIFTY',
    cadence: 'Intraday, 5-minute candles',
    stance: 'Short premium',
    payoff: 'short-straddle',
    steps: [
      { title: 'Mark the opening range', body: 'Take the 5-minute candles from 09:15 to 09:45. The opening-range high is the highest high of the index; the low is the lowest low.' },
      { title: 'Check the entry candle', body: 'Look at the 09:45–09:50 candle once it has closed.', points: ['Enter only if it stays inside the range: high ≤ OR high and low ≥ OR low.', 'Otherwise there is no trade today.'] },
      { title: 'Sell the straddle at 09:50', body: 'Sell one ATM call and one ATM put (the strike nearest spot) on the nearest expiry, one lot each.' },
      { title: 'Set a stop on each leg', body: 'Stop = sell price × 1.36, separately for the call and the put.' },
      { title: 'Re-enter once if a leg is stopped', body: 'If the call is stopped while the put is open, sell a new call whose premium is at or below the put’s current premium. Mirror for puts. The new leg gets its own 36% stop.', points: ['At most one re-entry per side.', 'No new positions after 14:30.'] },
      { title: 'Exit', body: 'Close everything when total net P&L after costs reaches ₹1,000 per lot. Otherwise close everything at 15:15.' },
    ],
    params: [
      ['Opening range', '30 min, 5-min candles'], ['Entry condition', 'Full candle inside range'], ['Strike / expiry', 'ATM, nearest expiry'],
      ['Stop per leg', '36% above entry'], ['Re-entries per side', '1'], ['Re-entry cutoff', '14:30'],
      ['Profit target', '₹1,000 per lot, net'], ['Daily loss limit', 'Off'], ['Exit time', '15:15'],
    ],
    weaknesses: [
      { title: 'The payoff is lopsided', body: 'A ₹1,000 target caps the good days. The loss side is bounded only by how well the stops fill.' },
      { title: 'A 36% stop is a trigger, not a limit', body: 'Gaps, a premium dislocation or missing bars fill beyond it. The gap-aware fill model shows this directly.' },
      { title: 'Re-entry adds exposure after the market disagreed', body: 'The replacement leg is sold in the direction of the move, so a continuation or a reversal can stop it too.' },
      { title: 'Win rate flatters it', body: 'Many small target hits and an occasional multi-stop day is the expected shape. Read expectancy and drawdown first.' },
      { title: 'The filter selects quiet first hours, not quiet days', body: 'An inside 09:45 candle says nothing about an afternoon trend or a volatility event.' },
      { title: 'Costs are a quarter of the target', body: 'At default rates a day costs roughly ₹110–240 per lot across four to six fills, before slippage.' },
    ],
    synthetic: 'On 120 synthetic sessions it traded 63 days, won 71% of them and still lost ₹32,885 after costs: the average losing day was about four times the average winner. Re-entry legs lost money at every implied-vol level tested.',
    experiments: ['Original rules on 2+ years of real data, with costs for the period', 'Re-entry on against re-entry off', 'Stop sweep from 20% to 75%: look for a plateau, not a peak', 'Target against no target, plus a daily loss cap', 'Slippage from 0 to 2%: if the result dies at 1%, it is not tradeable'],
    defaults: { strategy: 'straddle', days: 120, seed: 1, iv: 13, sl_pct: 36, target_per_lot: 1000, max_loss_per_lot: 0, reentry_enabled: true, entry_condition: 'full', entry_time: '09:50', reentry_cutoff: '14:30', exit_time: '15:15', min_vix: 0, max_vix: 100, lots: 1, strike_offset: 0, slip_pct: 0.5, ...ACCOUNT_DEFAULTS },
    fields: [
      { key: 'entry_time', label: 'Entry', help: 'Sell at the open of this minute, after the 5-minute candle before it has closed inside the opening range. On the 5-minute candle grid, from 09:50.', kind: 'time', role: 'entry', min: '09:50', max: '15:00', grain: 5 },
      { key: 'reentry_cutoff', label: 'Last new entry', help: 'No re-entry leg is sold at or after this time. The published rule is 14:30.', kind: 'time', role: 'last_entry', min: '09:50', max: '15:28', grain: 1 },
      { key: 'exit_time', label: 'Square-off', help: 'Everything still open is bought back at the open of this minute.', kind: 'time', role: 'exit', min: '09:56', max: '15:29', grain: 1 },
      { key: 'min_vix', label: 'Minimum India VIX', help: 'Filter entry using actual VIX at the entry minute. Missing values only block when a filter is active.', kind: 'range', min: 0, max: 60, step: 1 },
      { key: 'max_vix', label: 'Maximum India VIX', help: 'Filter entry using actual VIX at the entry minute.', kind: 'range', min: 1, max: 100, step: 1 },
      { key: 'sl_pct', label: 'Stop per leg', help: 'How far above its sell price a leg may rise before it is bought back, as % of that price. A short option can rise many times over, so the range goes to 500%.', kind: 'level', role: 'short_stop', units: ['pct'] },
      { key: 'target_per_lot', label: 'Profit target per lot', help: 'Net of costs. Everything closes when the position has made this much per lot.', kind: 'level', role: 'position_target', units: ['rupees_per_lot'], bounds: { rupees_per_lot: { min: 100, max: 50000, step: 50 } } },
      { key: 'max_loss_per_lot', label: 'Daily loss cap per lot', help: 'A stop for the whole straddle: net loss per lot that closes everything for the day. Not part of the published rules, so it is off by default.', kind: 'level', role: 'position_stop', units: ['rupees_per_lot'], optional: true },
      { key: 'reentry_enabled', label: 'Re-entry after a stop', help: 'Sell a replacement leg when one side is stopped.', kind: 'choice', options: [{ value: true, label: 'On' }, { value: false, label: 'Off' }] },
      { key: 'entry_condition', label: 'Entry candle must', help: 'How strictly the 09:45 candle has to sit inside the opening range.', kind: 'choice',
        options: [{ value: 'full', label: 'Stay fully inside' }, { value: 'body', label: 'Body inside' }, { value: 'close', label: 'Close inside' }, { value: 'overlap', label: 'Touch the range' }] },
      ...trade('0 sells the ATM straddle. +N sells the call N strikes above and the put N strikes below ATM (a strangle); −N sells both in the money.'),
      ...account,
      ...sample,
    ],
  },
  {
    slug: 'orb',
    number: '02',
    name: 'Opening range breakout with long options',
    short: 'Opening range breakout',
    oneLine: 'Buy the ATM call or put when the index breaks the first half hour’s range and the next candle confirms.',
    market: 'NIFTY · BANK NIFTY',
    cadence: 'Intraday, 5-minute candles',
    stance: 'Long premium',
    payoff: 'long-option',
    steps: [
      { title: 'Mark the opening range', body: 'Take the 5-minute candles from 09:15 to 09:45. Call the high ORH and the low ORL.' },
      { title: 'Wait for a breakout candle', body: 'A candle that breaks both sides is ignored.', points: ['Bullish: a candle’s high goes above ORH.', 'Bearish: a candle’s low goes below ORL.'] },
      { title: 'Confirm on the next candle', body: 'If the next candle does not confirm, the breakout has failed. Wait for a new one.', points: ['Bullish: it must trade above the breakout candle’s high.', 'Bearish: it must trade below the breakout candle’s low.'] },
      { title: 'Buy the option', body: 'When the confirming candle closes, buy at the next bar’s open: the ATM call if bullish, the ATM put if bearish. Nearest expiry, one lot, no new entry after 14:30.' },
      { title: 'Take profit', body: 'Sell when the premium reaches entry + 30 points.' },
      { title: 'Structural exit', body: 'After entry, each opposite-colour candle sets an exit level: a red candle’s low for a call, a green candle’s high for a put. The level moves to each newer reversal candle. When the index trades through it, sell at the next bar’s open.' },
      { title: 'Exit at day end', body: 'Sell anything still open at 15:15. One trade per day, no automatic reversal.' },
    ],
    params: [
      ['Opening range', '30 min, 5-min candles'], ['Breakout', 'Wick beyond ORH / ORL'], ['Confirmation window', 'Next 1 candle'],
      ['Strike', 'ATM (or ±N strikes, or by delta)'], ['Target', '+30 premium points'], ['Reversal candle', 'Opposite colour'],
      ['Stop buffer', '0 index points'], ['Max trades per day', '1'], ['Latest entry / exit', '14:30 / 15:15'],
    ],
    weaknesses: [
      { title: 'Index points are not premium points', body: 'A 30-point index move lifts an ATM option about 15 points. The default target needs roughly a 60-point move.' },
      { title: 'The exit is far tighter than the target', body: 'An opposite-colour candle is very common on 5-minute bars. Most trades end on noise long before the target.' },
      { title: 'The structural exit is not a loss limit', body: 'Until the first reversal candle closes there is no exit at all, and a jump fills at the next open wherever that is.' },
      { title: 'Confirmation enters late', body: 'By the time the confirming candle has closed, the entry is one or two candles past the breakout, at a worse premium.' },
      { title: 'Long options pay for time', body: 'Theta and falling implied vol after the open work against every trade.' },
      { title: 'Breakouts are frequent', body: 'About two breakout candles a day on the synthetic calendar, so “no breakout” days are rare without a filter.' },
    ],
    synthetic: 'On 120 synthetic sessions it traded every day, won 35% of trades and lost ₹14,856. 86% of trades left on the reversal level after about 14 minutes. Of 29 variants tried, none was distinguishable from zero except taking a second trade, which was reliably worse.',
    experiments: ['Wick breakout against close and strong-body breakouts', 'Reversal definition and buffer of 0, 5 and 10 points', 'Premium target against index target against no target', 'ATM against one strike in the money', 'Regimes by gap and opening-range width, then walk-forward'],
    defaults: { strategy: 'orb', days: 120, seed: 1, iv: 13, target_points: 30, stop_buffer: 0, breakout_def: 'wick', target_basis: 'premium', latest_entry: '14:30', exit_time: '15:15', min_vix: 0, max_vix: 100, lots: 1, strike_offset: 0, slip_pct: 0.5, ...ACCOUNT_DEFAULTS },
    fields: [
      { key: 'latest_entry', label: 'Last new entry', help: 'No trade opens after this time. Breakouts are read on 5-minute candles, so it is on that grid.', kind: 'time', role: 'last_entry', min: '09:50', max: '15:00', grain: 5 },
      { key: 'exit_time', label: 'Square-off', help: 'An option still held is sold at the open of this minute.', kind: 'time', role: 'exit', min: '09:56', max: '15:29', grain: 1 },
      { key: 'min_vix', label: 'Minimum India VIX', help: 'Filter entry using actual VIX at the entry minute. Missing values only block when a filter is active.', kind: 'range', min: 0, max: 60, step: 1 },
      { key: 'max_vix', label: 'Maximum India VIX', help: 'Filter entry using actual VIX at the entry minute.', kind: 'range', min: 1, max: 100, step: 1 },
      { key: 'target_points', label: 'Target', help: 'Premium points above the entry price. Turn the target off under Profit target.', kind: 'level', role: 'long_target', units: ['points'], bounds: { points: { min: 1, max: 500, step: 1 } } },
      { key: 'stop_buffer', label: 'Stop buffer', help: 'Index points of room beyond the reversal candle before exiting.', kind: 'range', min: 0, max: 100, step: 1, unit: ' index pts' },
      { key: 'breakout_def', label: 'A breakout is', help: 'What the breakout candle has to do to count.', kind: 'choice',
        options: [{ value: 'wick', label: 'A wick beyond the range' }, { value: 'close', label: 'A close beyond the range' }, { value: 'body_strength', label: 'A strong-body close' }] },
      { key: 'target_basis', label: 'Profit target', help: 'Turn the target off to exit only on the reversal level or at day end.', kind: 'choice',
        options: [{ value: 'premium', label: 'On' }, { value: 'none', label: 'Off' }] },
      ...trade('0 buys the ATM option. +N buys N strikes out of the money, −N in the money.'),
      ...account,
      ...sample,
    ],
  },
  {
    slug: 'ema_pullback',
    number: '03',
    name: 'NIFTY EMA 10/20 pullback scalping',
    short: 'EMA pullback scalping',
    oneLine: 'Trade a confirmed pullback towards the 10/20 EMA zone with historical NIFTY options.',
    market: 'NIFTY', cadence: 'Intraday, 5-minute signals / 1-minute execution', stance: 'Long options', payoff: 'long-option',
    steps: [
      { title: 'Build completed 5-minute candles', body: 'The 1-minute NIFTY index bars are grouped from 09:15. EMA 10 and EMA 20 use completed candles only.' },
      { title: 'Wait for trend and pullback', body: 'EMA order and slope establish direction. Price must first extend away from the EMA zone, then retrace towards it.' },
      { title: 'Require confirmation', body: 'Enter only after the confirmation candle closes, at the next available 1-minute NIFTY option open. No crossover-only entries.' },
      { title: 'Use underlying risk and real option fills', body: 'Stops and targets are NIFTY index points. Option P&L uses the selected historical contract OHLC, lot size, slippage, and dated costs.' },
      { title: 'Close intraday', body: 'At most one position is open at a time. No entries in Bronze (14:00–15:30); all positions close by the selected exit time.' },
    ],
    params: [['Signal', 'EMA 10/20 on completed 5-minute NIFTY candles'], ['Entry window', 'Golden / Silver, configurable'], ['Option', 'Historical NIFTY CE / PE, nearest expiry'], ['Stop', '10 / 15 / 20 index points or pullback structure'], ['Exit comparison', '1R / partial at 1R then 2R / EMA or swing trail'], ['VIX', 'Actual India VIX bars only; missing bars are flagged']],
    weaknesses: [
      { title: 'OHLC cannot reveal every fill', body: 'When stop and target are both touched in one 1-minute bar, the engine takes the adverse stop first. Missing option bars are flagged.' },
      { title: 'Strike availability is limited by stored series', body: 'The engine will skip a signal if the selected historical contract has no executable price; it never substitutes a different premium.' },
      { title: 'VIX coverage is separate', body: 'VIX is optional for historical coverage. Filters require a real VIX close at entry and skip missing observations.' },
      { title: 'The signals are a testable interpretation', body: 'Trend expansion, pullback shape, and confirmation are configurable rules, not a guarantee of the original author’s exact discretionary judgment.' },
    ],
    synthetic: 'This strategy requires real NIFTY index and option history; synthetic mode is disabled.',
    experiments: ['Fixed 10, 15 and 20-point underlying stops', 'Structural stop with maximum-risk rejection', 'Engulfing / rejection / morning or evening star confirmation', 'Liquidity sweep required versus optional', 'Fixed 1R, partial at 1R then 2R, and trailing exit'],
    defaults: { strategy: 'ema_pullback', days: 120, seed: 1, iv: 13, entry_time: '09:50', exit_time: '15:15', stop_points: 15, stop_kind: 'fixed', max_structural_stop: 30, exit_method: 'rr1', confirmation: 'engulf_or_rejection', max_hold_minutes: 120, max_trades: 3, strike_offset: 0, min_vix: 0, max_vix: 100, liquidity_sweep: false, golden_enabled: true, silver_enabled: true, lots: 1, slip_pct: 0.5, ...ACCOUNT_DEFAULTS },
    fields: [
      { key: 'entry_time', label: 'First entry', help: 'Earliest signal candle close. Execution is the next available 1-minute option open. Signals are 5-minute candles, so it is on that grid.', kind: 'time', role: 'entry', min: '09:30', max: '13:55', grain: 5 },
      { key: 'exit_time', label: 'Square-off', help: 'All open positions close at or before this time.', kind: 'time', role: 'exit', min: '09:36', max: '15:29', grain: 1 },
      { key: 'stop_points', label: 'Fixed NIFTY stop', help: 'Underlying index points. Ignored when using the structural stop.', kind: 'level', role: 'long_stop', units: ['index_points'], bounds: { index_points: { min: 3, max: 150, step: 1 } } },
      { key: 'stop_kind', label: 'Stop type', help: 'Structural stop uses the pullback low/high and rejects risk wider than the maximum.', kind: 'choice', options: [{ value: 'fixed', label: 'Fixed points' }, { value: 'structural', label: 'Pullback structure' }] },
      { key: 'max_structural_stop', label: 'Maximum structural risk', help: 'Reject a setup if its structural stop is farther away.', kind: 'level', role: 'long_stop', units: ['index_points'], bounds: { index_points: { min: 5, max: 300, step: 5 } } },
      { key: 'exit_method', label: 'Exit method', help: 'Compare the baseline 1R target, partial profit and trailing exits.', kind: 'choice', options: [{ value: 'rr1', label: 'Fixed 1:1' }, { value: 'partial_2r', label: '50% at 1R, rest at 2R / breakeven stop' }, { value: 'trailing_ema', label: 'Trail EMA 10 after 1R' }] },
      { key: 'confirmation', label: 'Confirmation candle', help: 'Use a completed trend-direction candle at the EMA zone.', kind: 'choice', options: [{ value: 'engulf_or_rejection', label: 'Engulfing or rejection' }, { value: 'engulfing', label: 'Engulfing (includes morning/evening star)' }, { value: 'rejection', label: 'Rejection wick' }] },
      { key: 'liquidity_sweep', label: 'Require liquidity sweep', help: 'Require a prior swing to be swept and reclaimed before confirmation.', kind: 'choice', options: [{ value: false, label: 'Off' }, { value: true, label: 'On' }] },
      { key: 'golden_enabled', label: 'Golden session (09:15–12:00)', help: 'Allow new positions during Golden.', kind: 'choice', options: [{ value: true, label: 'On' }, { value: false, label: 'Off' }] },
      { key: 'silver_enabled', label: 'Silver session (12:00–14:00)', help: 'Allow new positions during Silver.', kind: 'choice', options: [{ value: true, label: 'On' }, { value: false, label: 'Off' }] },
      { key: 'min_vix', label: 'Minimum India VIX', help: 'Requires a real India VIX 1-minute observation at entry; missing values skip that signal.', kind: 'range', min: 0, max: 60, step: 1 },
      { key: 'max_vix', label: 'Maximum India VIX', help: 'Requires a real India VIX 1-minute observation at entry; missing values skip that signal.', kind: 'range', min: 1, max: 100, step: 1 },
      ...trade('0 buys ATM. Positive buys slightly ITM (CE below spot / PE above spot); negative buys OTM.'),
      ...account,
    ],
  },
  {
    slug: 'fourleg',
    number: '04',
    name: 'Monthly four-leg stock-options structure',
    short: 'Four-leg ratio',
    oneLine: 'Sell a call and a put 5% out, buy more lots ₹50 beyond each. Target 10% of margin.',
    market: 'RELIANCE · HDFCBANK · ICICIBANK · SBIN',
    cadence: 'Monthly, daily closes',
    stance: 'Ratio: 3 short, 5 long',
    payoff: 'ratio',
    steps: [
      { title: 'Pick the entry day', body: 'The first trading day after the previous monthly expiry. Trade the next monthly contract. Skip the month if fewer than 15 days are left to expiry.' },
      { title: 'Find the short strikes', body: 'Entry price is the stock’s close on the entry day. Round each to the nearest listed strike.', points: ['Short call: entry × 1.05.', 'Short put: entry × 0.95.'] },
      { title: 'Find the protective strikes', body: 'Exactly ₹50 of strike beyond each actual short strike. If that strike is not listed, skip the stock for the month.', points: ['Long call = short call + ₹50.', 'Long put = short put − ₹50.'] },
      { title: 'Check liquidity', body: 'Every leg must have traded on the entry day.' },
      { title: 'Place the four legs', body: 'Sell 3 lots of the call and 3 of the put. Buy 5 lots of each protective option. At ₹1,000: sell 1,050 CE, buy 1,100 CE, sell 950 PE, buy 900 PE.' },
      { title: 'Record the margin and fix the target', body: 'Target net P&L = 10% of the initial margin for the full position. Fix it at entry. Net counts brokerage, taxes and slippage.' },
      { title: 'Check daily at the close', body: 'If net P&L at executable prices has reached the target, close all four legs.' },
      { title: 'Otherwise, exit by policy', body: 'Both policies cap the loss at 25% of initial margin.', points: ['Policy A: exit on the last trading day with at least 7 days to expiry.', 'Policy B: hold until the day before expiry.'] },
    ],
    params: [
      ['Entry day', '1st trading day after expiry'], ['Minimum days to expiry', '15'], ['Short call / put', '+5% / −5% of entry'],
      ['Wing distance', '₹50 strike to strike'], ['Missing wing', 'Skip the month'], ['Lots (SC / LC / SP / LP)', '3 / 5 / 3 / 5'],
      ['Target', '10% of initial margin, net'], ['Policy A exit', '≥ 7 days before expiry'], ['Policy B exit', '1 day before expiry'], ['Max loss', '25% of initial margin'],
    ],
    weaknesses: [
      { title: 'It is not an iron condor', body: 'With 5 long lots against 3 short, the worst expiry outcome is at the long strikes. Beyond them the extra two lots gain, so big moves help and moderate moves hurt most.' },
      { title: 'The opening cash flow depends on skew', body: 'Three short premiums against five wing premiums. With flat skew it can open as a debit, and then time works against the position.' },
      { title: 'The 10% target is large for the structure', body: 'Margin is dominated by exposure on the short notional, so the target can exceed the whole opening credit. Then only a big move reaches it.' },
      { title: 'Holding longer has a price', body: 'Policy B earns the remaining decay only if the stock stays between the short strikes, and it carries rising delivery margin in expiry week.' },
    ],
    synthetic: 'Across 96 synthetic stock-months, Policy A reached the target in 13.5% of months and lost ₹2,42,953. Policy B reached it in 33.3% and lost ₹1,14,550. The difference between them, ₹1,338 a month, has a 95% interval of −₹1,695 to +₹4,370: not distinguishable from zero.',
    experiments: ['3+ years of daily bhavcopy for the four stocks, checking lot sizes and corporate actions', 'Broker margin figures in place of the model margin', 'Ratio, target, distance and slippage sweeps on the first 60% of months only', 'A against B on identical entries: read the interval, not the mean', 'How many months are skipped for an unlisted ₹50 wing'],
    defaults: { strategy: 'fourleg', months: 24, policy: 'A', long_lots: 5, short_pct: 5, target_pct_margin: 10 },
    fields: [
      { key: 'policy', label: 'Exit policy', help: 'A leaves a week before expiry. B holds to the day before.', kind: 'choice', options: [{ value: 'A', label: 'A: exit a week early' }, { value: 'B', label: 'B: hold to the last day' }] },
      { key: 'long_lots', label: 'Protective lots per side', help: 'Against 3 short lots. 3 makes it an iron condor; 5 is the baseline ratio.', kind: 'range', min: 3, max: 6, step: 1 },
      { key: 'short_pct', label: 'Short strike distance', help: 'How far out of the money the short call and put are sold.', kind: 'range', min: 3, max: 8, step: 0.5, unit: '%' },
      { key: 'target_pct_margin', label: 'Target, share of margin', help: 'Net profit, as a share of initial margin, that closes the position.', kind: 'range', min: 2, max: 15, step: 1, unit: '%' },
      { key: 'months', label: 'History', help: 'Months of synthetic daily data for the four stocks.', kind: 'choice', options: [{ value: 12, label: '12 months' }, { value: 24, label: '24 months' }, { value: 36, label: '36 months' }] },
    ],
  },

  {
    slug: 'momentum',
    number: '05',
    name: 'Previous-day gainers and losers momentum',
    short: 'Gainers / losers',
    oneLine: 'Rank F&O stocks by yesterday’s turnover, buy the ATM call on the top gainers and the put on the top losers at 09:30, flip it on Tuesday and Thursday, close at 14:30.',
    market: 'F&O stocks · top N by turnover',
    cadence: 'Intraday, 1-minute bars',
    stance: 'Long premium, or stock with margin',
    payoff: 'long-option',
    steps: [
      { title: 'Build the universe', body: 'Take the F&O stocks and keep the top N (50 by default) by the previous trading day’s turnover. N is a setting; it is the liquidity filter, so lowering it keeps only the most traded names.' },
      { title: 'Rank by yesterday’s move', body: 'Move = previous close ÷ the close before it − 1. Stocks that closed at their price band (circuit) are dropped, because their move is not a tradable signal. The K biggest risers are the gainers and the K biggest fallers the losers (K is 5 by default). If fewer than 2K stocks can be ranked, the day is skipped.' },
      { title: 'Pick the mode for the weekday', body: 'Each weekday is momentum, reversal or skip. The defaults follow the weekday of the entry day (Monday ranks on Friday’s close).', points: ['Monday, Wednesday, Friday: momentum. Trade with yesterday’s move: bullish on gainers, bearish on losers.', 'Tuesday, Thursday: reversal. Trade against it: bearish on gainers, bullish on losers.'] },
      { title: 'Choose the instrument', body: 'Options or the stock itself. A bullish view buys the ATM call, or the stock. A bearish view buys the ATM put, or shorts the stock. A bought put is a long position, so only short stock is a short.' },
      { title: 'Enter at 09:30', body: 'Fill at the open of the entry minute, with slippage against you. Options use the nearest expiry (a setting), ATM at the stock’s own price, one lot each. Stock trades size from capital per leg × leverage. All legs open or the day does not trade.' },
      { title: 'Exit at 14:30', body: 'Close every leg at the open of the exit minute. A missing exit bar excludes the day rather than guessing a price.' },
      { title: 'Charge everything', body: 'Option charges use the same schedule as strategies 01 to 04. Stock trades pay equity charges plus interest on the borrowed part of the position, and an optional borrow fee on shorts.' },
    ],
    params: [
      ['Universe', 'Top 50 F&O by turnover'], ['Gainers / losers', '5 each'], ['Mon / Wed / Fri', 'Momentum'], ['Tue / Thu', 'Reversal'],
      ['Instrument', 'ATM option, nearest expiry'], ['Entry / exit', '09:30 / 14:30'], ['Size', '1 lot per option leg'],
      ['Stock mode', '₹2 lakh a leg, 1× leverage'], ['Slippage', '0.5% option, 0.05% stock'], ['Circuit stocks', 'Excluded'],
    ],
    weaknesses: [
      { title: 'Yesterday’s move is a weak signal', body: 'Daily reversal and momentum effects in large caps are small and flip between periods. A positive backtest is not evidence until it survives other periods and costs.' },
      { title: 'Long options pay twice', body: 'Buying ATM options on ten stocks means ten spreads and ten sets of charges every day, and theta works against a position held for five hours.' },
      { title: 'Costs and slippage dominate', body: 'Stock options are wide and thin. If the result only holds at zero slippage, it does not hold.' },
      { title: 'Leverage cuts both ways', body: 'In stock mode, leverage multiplies the move and the interest. Shorting needs stock that can be borrowed, which this model assumes.' },
    ],
    synthetic: 'Over 60 imaginary sessions (seed 1, default settings), 58 days traded and the net was ₹1,15,050 after costs. About 48% of days won, and the deepest drawdown was ₹1,32,422. The market is made up, so this only shows the rules running. It says nothing about real stocks.',
    experiments: ['Real previous-day closes, turnover and 1-minute bars for the F&O universe, run through the Python data validator first', 'Momentum on every weekday, then reversal on every weekday, to see whether the weekday split means anything', 'Different N and K: does the effect survive in the top 20 or only in the top 100?', 'Slippage at 0.5%, 1% and 2% on options', 'Options against stock with leverage, same picks'],
    defaults: {
      strategy: 'momentum', days: 60, seed: 1, universe_n: 50, k: 5, mode_mon: 'momentum', mode_tue: 'reversal', mode_wed: 'momentum', mode_thu: 'reversal', mode_fri: 'momentum',
      instrument: 'options', bullish_instrument: 'call', bearish_instrument: 'put', entry_time: '09:30', exit_time: '14:30', expiry_choice: 'nearest', skip_expiry_day: true,
      lots_per_leg: 1, capital_per_leg: 200000, leverage: 1, margin_interest_pct_pa: 15, short_borrow_pct_pa: 0,
      exclude_circuit: true, circuit_tol_pct: 0.25, opt_slip_pct: 0.5, eq_slip_pct: 0.05, brokerage_per_order: 20,
    },
    fields: [
      { key: 'universe_n', label: 'Universe size (N)', help: 'Keep the N F&O stocks with the highest turnover on the previous trading day.', kind: 'range', min: 20, max: 100, step: 5 },
      { key: 'k', label: 'Gainers and losers (K)', help: 'How many top gainers and how many top losers to trade each day. The day is skipped if fewer than 2K stocks can be ranked.', kind: 'range', min: 1, max: 10, step: 1 },
      ...(['mon', 'tue', 'wed', 'thu', 'fri'] as const).map((d, i): Field => ({ key: `mode_${d}`, label: ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'][i], help: 'Momentum trades with yesterday’s move, reversal against it, skip stays out. Keyed to the weekday of the entry day.', kind: 'choice',
        options: [{ value: 'momentum', label: 'Momentum' }, { value: 'reversal', label: 'Reversal' }, { value: 'skip', label: 'Skip' }] })),
      { key: 'instrument', label: 'Trade', help: 'Options: each view uses the instrument chosen below. Stock: both views trade the cash stock (buy on a bullish view, short on a bearish one), with leverage, interest and equity charges.', kind: 'choice', options: [{ value: 'options', label: 'Options (choose below)' }, { value: 'stock', label: 'Stock for both views' }] },
      { key: 'bullish_instrument', label: 'Bullish view', help: 'Used when Trade is Options: buy the ATM call, or buy the stock. Stock for both views ignores it.', kind: 'choice', options: [{ value: 'call', label: 'Buy ATM call' }, { value: 'long_stock', label: 'Buy the stock' }] },
      { key: 'bearish_instrument', label: 'Bearish view', help: 'Used when Trade is Options: buy the ATM put (a long position), or short the stock.', kind: 'choice', options: [{ value: 'put', label: 'Buy ATM put' }, { value: 'short_stock', label: 'Short the stock' }] },
      { key: 'lots_per_leg', label: 'Lots per option leg', help: 'Option legs trade this many lots of each stock’s own lot size.', kind: 'range', min: 1, max: 10, step: 1 },
      { key: 'entry_time', label: 'Entry', help: 'Fills at the open of this minute. The default is 09:30.', kind: 'time', role: 'entry', min: '09:16', max: '15:00', grain: 1 },
      { key: 'exit_time', label: 'Square-off', help: 'Every leg closes at the open of this minute. The default is 14:30.', kind: 'time', role: 'exit', min: '09:17', max: '15:29', grain: 1 },
      { key: 'expiry_choice', label: 'Expiry', help: 'Nearest listed expiry, or the one after it.', kind: 'choice', options: [{ value: 'nearest', label: 'Nearest' }, { value: 'next', label: 'Next' }] },
      { key: 'skip_expiry_day', label: 'On expiry day', help: 'Skip option legs whose nearest expiry is today, where gamma and spreads are extreme.', kind: 'choice', options: [{ value: true, label: 'Skip' }, { value: false, label: 'Trade' }] },
      { key: 'exclude_circuit', label: 'Circuit-locked stocks', help: 'Drop stocks whose previous move sat at their price band; they could not trade freely.', kind: 'choice', options: [{ value: true, label: 'Exclude' }, { value: false, label: 'Keep' }] },
      { key: 'circuit_tol_pct', label: 'Circuit tolerance', help: 'A move within this many points of the band counts as a circuit hit.', kind: 'range', min: 0, max: 2, step: 0.05, unit: '%' },
      { key: 'capital_per_leg', label: 'Capital per stock leg', help: 'Stock mode only. Notional of each leg = this × leverage.', kind: 'choice', options: [{ value: 100000, label: '₹1 lakh' }, { value: 200000, label: '₹2 lakh' }, { value: 500000, label: '₹5 lakh' }, { value: 1000000, label: '₹10 lakh' }] },
      { key: 'leverage', label: 'Leverage', help: 'Stock mode only. The borrowed part of the notional pays interest.', kind: 'range', min: 1, max: 5, step: 0.5, unit: '×' },
      { key: 'margin_interest_pct_pa', label: 'Interest on borrowed amount', help: 'Stock mode only. Per year, charged for the days held.', kind: 'range', min: 0, max: 30, step: 1, unit: '% a year' },
      { key: 'short_borrow_pct_pa', label: 'Borrow fee on shorts', help: 'Stock mode only. Per year, on the notional of short stock.', kind: 'range', min: 0, max: 20, step: 0.5, unit: '% a year' },
      { key: 'opt_slip_pct', label: 'Option slippage', help: 'Added to every option buy and taken off every sell, on the bar’s open. Stock options are wide: keep this above zero.', kind: 'range', min: 0, max: 3, step: 0.25, unit: '%' },
      { key: 'eq_slip_pct', label: 'Stock slippage', help: 'Against you on every stock fill.', kind: 'range', min: 0, max: 1, step: 0.05, unit: '%' },
      { key: 'brokerage_per_order', label: 'Brokerage per order', help: 'Flat fee on every order, options and stock.', kind: 'range', min: 0, max: 60, step: 5, prefix: '₹' },
      { key: 'days', label: 'Sessions', help: 'How many synthetic trading days to run. The imaginary stocks are not real names.', kind: 'choice', options: [{ value: 40, label: '40' }, { value: 60, label: '60' }, { value: 120, label: '120' }] },
      { key: 'seed', label: 'Market seed', help: 'A different seed is a different imaginary market. If the result flips with the seed, it was luck.', kind: 'range', min: 1, max: 20, step: 1 },
    ],
  },
];

export const bySlug = (slug: string) => STRATEGIES.find((s) => s.slug === slug);

export function describeParams(s: { fields: Field[]; defaults: Params }, params: Params): string[] {
  return s.fields
    .filter((f) => fieldChanged(f, params, s.defaults))
    .map((f) => {
      const v = params[f.key];
      if (f.kind === 'choice') return `${f.label}: ${f.options.find((o) => o.value === v)?.label ?? v}`;
      if (f.kind === 'time') return `${f.label}: ${v}`;
      if (f.kind === 'legs') { let n = 0; try { n = (JSON.parse(String(v)) as unknown[]).length; } catch { /* shown as edited */ } return `Legs: edited${n ? ` (${n})` : ''}`; }
      if (f.kind === 'level') return Number(v) === 0 && f.optional ? `${f.label}: off` : `${f.label}: ${fmtLevel(unitOf(f, params), Number(v))}`;
      if (f.zeroOff && Number(v) === 0) return `${f.label}: off`;
      return `${f.label}: ${f.prefix ?? ''}${v}${f.unit ?? ''}`;
    });
}
