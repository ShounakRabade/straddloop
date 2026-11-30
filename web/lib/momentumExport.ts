/** What the Python validator (straddle-lab `--export-dataset`) wrote next to the dataset. The browser never re-validates. */
export interface MomentumReport {
  verdict: 'PASS' | 'INFO' | 'WARN' | 'FAIL';
  checks: { level: string; check: string; detail: string }[];
  counts?: Record<string, unknown>;
}
export interface MomentumDataset { label: string; ds: Record<string, unknown>; report: MomentumReport; days: number; stocks: number; first: string; last: string }

const LEVELS = ['PASS', 'INFO', 'WARN', 'FAIL'];

/** Reads an exported dataset file. Throws a message in words if it is not one; nothing is guessed or repaired. */
export function parseMomentumExport(text: string, fallbackLabel: string): MomentumDataset {
  let o: { label?: unknown; ds?: Record<string, unknown>; report?: MomentumReport };
  try { o = JSON.parse(text); } catch { throw new Error('This file is not JSON. Use the file `momentum_cli --export-dataset` wrote.'); }
  if (!o || typeof o !== 'object' || !o.ds || !o.report) throw new Error('This is not a momentum dataset export: it needs "ds" and "report".');
  for (const k of ['calendar', 'daily', 'bars', 'opts']) if (!(k in o.ds)) throw new Error(`The export is missing ds.${k}.`);
  if (!LEVELS.includes(o.report.verdict) || !Array.isArray(o.report.checks)) throw new Error('The export has no data-quality verdict from the Python validator, so it cannot be used.');
  const cal = o.ds.calendar as string[];
  if (!Array.isArray(cal) || cal.length < 3) throw new Error('The export holds fewer than 3 trading days.');
  return { label: typeof o.label === 'string' && o.label ? o.label : fallbackLabel, ds: o.ds, report: o.report, days: cal.length, stocks: Object.keys(o.ds.daily as object).length, first: cal[0], last: cal[cal.length - 1] };
}

export const refused = (d: MomentumDataset | null, force: boolean) => !!d && d.report.verdict === 'FAIL' && !force;

