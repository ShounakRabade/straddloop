// Strategy 05 on an imported dataset: the export file is read strictly, a dataset the Python validator failed is
// refused unless the person overrides it, and the engine runs on the imported rows (not the synthetic model).
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { parseMomentumExport, refused } from '../lib/momentumExport.ts';
const require = createRequire(import.meta.url);
const E = require('../public/engine/engine.js');
const F = require('../public/engine/fourleg_engine.js');
const L = require('../public/engine/ledger.js');
const M = require('../public/engine/momentum_engine.js');
const compute = require('../public/engine/compute.js')(E, F, L, undefined, M);

const ds = M.generate({ n_symbols: 12, n_days: 25, seed: 3, n_strikes: 1 });
const file = (verdict: string, extra: object = {}) => JSON.stringify({ label: 'unit.json', ds, report: { verdict, checks: [{ level: verdict, check: 'x', detail: 'y' }], counts: {} }, ...extra });

test('a valid export is read with its label, size and verdict', () => {
  const d = parseMomentumExport(file('PASS'), 'f.json');
  assert.equal(d.label, 'unit.json');
  assert.equal(d.days, 25);
  assert.equal(d.stocks, 12);
  assert.equal(d.report.verdict, 'PASS');
  assert.equal(parseMomentumExport(file('PASS', { label: '' }), 'fallback.json').label, 'fallback.json');
});

test('anything that is not a validated export is refused in words', () => {
  assert.throws(() => parseMomentumExport('not json', 'f'), /not JSON/);
  assert.throws(() => parseMomentumExport('{}', 'f'), /"ds" and "report"/);
  assert.throws(() => parseMomentumExport(JSON.stringify({ ds: { calendar: [] }, report: { verdict: 'PASS', checks: [] } }), 'f'), /missing ds\./);
  assert.throws(() => parseMomentumExport(JSON.stringify({ ds, report: { checks: [] } }), 'f'), /no data-quality verdict/);
  assert.throws(() => parseMomentumExport(JSON.stringify({ ds: { ...ds, calendar: ds.calendar.slice(0, 2) }, report: { verdict: 'PASS', checks: [] } }), 'f'), /fewer than 3/);
});

test('only a FAIL verdict is refused, and only until the person overrides it', () => {
  assert.equal(refused(parseMomentumExport(file('FAIL'), 'f'), false), true);
  assert.equal(refused(parseMomentumExport(file('FAIL'), 'f'), true), false);
  for (const v of ['PASS', 'INFO', 'WARN']) assert.equal(refused(parseMomentumExport(file(v), 'f'), false), false, v);
  assert.equal(refused(null, false), false);
});

test('the engine runs on the imported rows and says so', () => {
  const info = { label: 'unit.json', verdict: 'PASS', flagged: false };
  const p = { strategy: 'momentum', universe_n: 10, k: 3 };
  const imp = compute.run(p, { momentum: ds, info });
  assert.equal(imp.sessions, 25);
  assert.equal(imp.momentum.imported, true);
  assert.deepEqual(imp.momentum.data, info);
  const direct = M.run(ds, M.makeConfig({ universe_n: 10, k: 3 }));
  assert.ok(Math.abs(imp.net - direct.metrics.net_pnl) < 1e-6, 'same figure as the engine on the same rows');
  const syn = compute.run({ ...p, days: 25, seed: 3 });
  assert.equal(syn.momentum.imported, false);
  assert.equal(syn.momentum.data, null);
});

test('a bad dataset fails loudly, not quietly', () => {
  const broken = JSON.parse(JSON.stringify(ds));
  const sym = Object.keys(broken.bars)[0];
  const d = Object.keys(broken.bars[sym])[2];
  delete broken.bars[sym][d];
  const r = compute.run({ strategy: 'momentum', universe_n: 10, k: 3 }, { momentum: broken, info: { label: 'b', verdict: 'FAIL', flagged: true } });
  assert.equal(r.momentum.data.flagged, true, 'a forced run carries its DATA FLAGGED label');
  assert.ok(r.days.length === 25);
});
