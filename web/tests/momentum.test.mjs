// Strategy 05, previous-day gainers and losers, as the Lab runs it: the flat Lab parameters must become the engine
// config they say, the run must be deterministic, and the rules (weekday modes, direction of each view, skipped days,
// stock mode) must show up in the result. The engine's own rules are tested against the Python reference in the
// straddle-lab package (parity: tools/parity_momentum.*); this file tests the website wiring.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const E = require('../public/engine/engine.js');
const F = require('../public/engine/fourleg_engine.js');
const L = require('../public/engine/ledger.js');
const M = require('../public/engine/momentum_engine.js');
const compute = require('../public/engine/compute.js')(E, F, L, undefined, M);

const small = { strategy: 'momentum', days: 30, universe_n: 20, k: 3 };
const run = (o = {}) => compute.run({ ...small, ...o });
const sum = (xs) => xs.reduce((a, b) => a + b, 0);

test('a default run is deterministic and has the headline shape the Lab reads', () => {
  const a = run(), b = run();
  assert.deepEqual(a, b);
  assert.equal(a.strategy, 'momentum');
  assert.equal(a.unit, 'day');
  assert.equal(a.sessions, 30);
  assert.equal(a.days.length, 30);
  assert.ok(a.traded > 0 && a.traded <= a.sessions);
  assert.equal(a.curve.length, a.traded);
  assert.ok(Math.abs(a.curve[a.curve.length - 1].v - a.net) < 1e-6, 'the curve ends at the net');
  assert.ok(Math.abs(a.net - (a.gross - a.costs)) < 1e-6, 'net = gross - costs');
  assert.ok(Math.abs(sum(a.days.map((d) => d.net)) - a.net) < 1e-6, 'day outcomes add up to the net');
  assert.equal(a.account, undefined, 'no account ledger: this strategy has its own costs');
});

test('the seed and the length change the market; nothing else is hidden', () => {
  assert.notEqual(run({ seed: 2 }).net, run({ seed: 1 }).net);
  assert.equal(run({ days: 40 }).sessions, 40);
});

test('weekday modes: skipping every day trades nothing; skipping Tuesday and Thursday removes those days only', () => {
  const all = run({ mode_mon: 'skip', mode_tue: 'skip', mode_wed: 'skip', mode_thu: 'skip', mode_fri: 'skip' });
  assert.equal(all.traded, 0);
  assert.equal(all.net, 0);
  const base = run(), noTT = run({ mode_tue: 'skip', mode_thu: 'skip' });
  const wd = (s) => (new Date(s + 'T00:00:00Z').getUTCDay() + 6) % 7;
  const traded = (r) => r.days.filter((d) => d.status === 'traded').map((d) => wd(d.date));
  assert.ok(traded(base).some((w) => w === 1 || w === 3), 'default trades Tue/Thu (reversal)');
  assert.ok(!traded(noTT).some((w) => w === 1 || w === 3), 'skipped weekdays never trade');
  assert.ok(traded(noTT).length < traded(base).length);
});

test('momentum and reversal on the same weekday are opposite views of the same picks', () => {
  const mom = run({ mode_mon: 'momentum', mode_tue: 'skip', mode_wed: 'skip', mode_thu: 'skip', mode_fri: 'skip' });
  const rev = run({ mode_mon: 'reversal', mode_tue: 'skip', mode_wed: 'skip', mode_thu: 'skip', mode_fri: 'skip' });
  assert.equal(mom.traded, rev.traded);
  const names = (r) => r.extra.map((e) => e[0]).join('|');
  assert.match(names(mom), /Net, momentum days/);
  assert.match(names(rev), /Net, reversal days/);
  assert.notEqual(mom.net, rev.net);
});

test('stock mode trades the stock: long on the bullish view, short on the bearish one, and pays financing', () => {
  const r = run({ instrument: 'stock', leverage: 3, mode_tue: 'skip', mode_thu: 'skip' });
  const label = (k) => (r.extra.find((e) => e[0] === k) || [])[1];
  assert.ok(label('Net, long_stock') !== undefined && label('Net, short_stock') !== undefined);
  assert.equal(label('Net, call'), undefined);
  const fin = (r.extra.find((e) => /^Interest and borrow/.test(e[0])) || [])[1];
  assert.ok(fin > 0, 'interest is charged in stock mode');
  assert.equal((run({ instrument: 'stock', leverage: 1, short_borrow_pct_pa: 0 }).extra.find((e) => /^Interest and borrow/.test(e[0])) || [])[1], 0, 'no leverage, no borrow fee: no financing');
  assert.ok(r.costs > 0);
});

test('a bought put is a long position: options mode with a short-stock bearish view only shorts the stock', () => {
  const opt = run({ bearish_instrument: 'put' }), mix = run({ bearish_instrument: 'short_stock' });
  const ins = (r) => r.extra.filter((e) => /^Net, (call|put|long_stock|short_stock)$/.test(e[0])).map((e) => e[0]);
  assert.ok(ins(opt).includes('Net, put') && !ins(opt).includes('Net, short_stock'));
  assert.ok(ins(mix).includes('Net, short_stock') && !ins(mix).includes('Net, put'));
});

test('slippage and brokerage cost what they should: more of either, a lower net, same trades', () => {
  const base = run(), worse = run({ opt_slip_pct: 2, brokerage_per_order: 60 });
  assert.equal(worse.traded, base.traded);
  assert.ok(worse.net < base.net);
});

test('an invalid setting is refused, not silently fixed', () => {
  assert.throws(() => run({ k: 15, universe_n: 20 }), /universe_n/);
  assert.throws(() => run({ entry_time: '14:45', exit_time: '09:30' }), /entry_time/);
  assert.throws(() => run({ leverage: 0.5 }), /leverage/);
  assert.throws(() => run({ instrument: 'futures' }), /instrument/);
  assert.throws(() => run({ mode_mon: 'sideways' }), /weekday_modes/);
});

test('entry and exit times are honoured', () => {
  const r = run({ entry_time: '10:00', exit_time: '13:00' });
  assert.equal(r.momentum.config.entry_time, '10:00');
  assert.equal(r.momentum.config.exit_time, '13:00');
  assert.ok(r.traded > 0);
});

test('without the momentum engine loaded the strategy says so', () => {
  const bare = require('../public/engine/compute.js')(E, F, L);
  assert.throws(() => bare.run(small), /momentum engine is not loaded/);
});

test('the config hash identifies the settings', () => {
  assert.equal(run().momentum.config_hash, run().momentum.config_hash);
  assert.notEqual(run().momentum.config_hash, run({ k: 4 }).momentum.config_hash);
});
