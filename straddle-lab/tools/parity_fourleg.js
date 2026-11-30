const fs = require('fs');
const F = require('../web/fourleg_engine.js');
const d = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
let genN = 0, genBad = 0, genMax = 0;
const close = (a, b, tol) => (a == null && b == null) || (a != null && b != null && Math.abs(a - b) <= tol);
d.datasets.forEach((ds, i) => {
  const g = F.generate(d.params[i]);
  if (JSON.stringify(g.dates) !== JSON.stringify(ds.dates) || JSON.stringify(g.expiries) !== JSON.stringify(ds.expiries)) { genBad++; console.log('calendar mismatch', ds.symbol); return; }
  for (const k of ['o', 'h', 'l', 'c']) ds.und[k].forEach((v, j) => { genN++; const e = Math.abs(v - g.und[k][j]); genMax = Math.max(genMax, e); if (e > 0.011) genBad++; });
  for (const ex of ds.expiries) {
    const pc = ds.chains[ex], jc = g.chains[ex];
    if (JSON.stringify(pc.strikes) !== JSON.stringify(jc.strikes)) { genBad++; console.log('strike list mismatch', ds.symbol, ex); continue; }
    for (const key of Object.keys(pc.con)) for (const f of ['o', 'h', 'l', 'c', 'bid', 'ask', 'vol'])
      pc.con[key][f].forEach((v, j) => { genN++; const w = jc.con[key][f][j]; const tol = f === 'vol' ? 1 : 0.051; if (!close(v, w, tol)) genBad++; else if (v != null && f !== 'vol') genMax = Math.max(genMax, Math.abs(v - w)); });
  }
});
console.log(`generator: ${genN} values compared, ${genBad} differ beyond one tick, max abs diff ${genMax.toFixed(4)}`);
const uni = d.datasets.slice(0, d.n_uni), scen = d.datasets.slice(d.n_uni);
let runs = 0, months = 0, traded = 0, bad = 0, mBad = 0, cBad = 0;
const first = [];
for (const r of d.runs) {
  const group = r.gi === 0 ? uni : [scen[r.oi]];
  const out = F.run(group, F.makeConfig(r.cfg));
  runs++;
  const js = out.A.concat(out.B);
  if (js.length !== r.results.length) { bad++; console.log('result count mismatch', r.ci, r.gi); continue; }
  js.forEach((x, k) => {
    const p = r.results[k];
    months++; if (p.status === 'traded') traded++;
    const legs = x.legs || [];
    const same = x.status === p.status && x.reason === p.reason && x.symbol === p.symbol && x.expiry === p.expiry &&
      JSON.stringify(legs.map(l => l.strike)) === JSON.stringify(p.strikes) && JSON.stringify(legs.map(l => l.entry_px)) === JSON.stringify(p.entry) &&
      JSON.stringify(legs.map(l => (l.exit_px == null ? null : l.exit_px))) === JSON.stringify(p.exit) &&
      (x.exit_date || null) === p.exit_date && (x.exit_reason || null) === p.exit_reason &&
      close(x.net == null ? null : x.net, p.net, 1e-6) && close(x.margin0 == null ? null : x.margin0, p.margin0, 1e-6 * Math.max(1, Math.abs(p.margin0 || 0)));
    if (!same) { bad++; if (first.length < 3) first.push({ ci: r.ci, gi: r.gi, k, py: p, js: { status: x.status, reason: x.reason, strikes: legs.map(l => l.strike), entry: legs.map(l => l.entry_px), exit: legs.map(l => l.exit_px), exit_date: x.exit_date, exit_reason: x.exit_reason, net: x.net, margin0: x.margin0 } }); }
  });
  for (const pol of ['A', 'B']) for (const [k, a] of Object.entries(r.metrics[pol])) {
    const b = out.metrics[pol][k];
    if (!close(a, b == null ? null : b, 1e-6 * Math.max(1, Math.abs(a || 0)))) { mBad++; if (mBad < 5) console.log('metric mismatch', r.ci, r.gi, pol, k, a, b); }
  }
  for (const [k, a] of Object.entries(r.compare)) {
    const b = out.comparison[k];
    if (!close(a, b == null ? null : b, 1e-6 * Math.max(1, Math.abs(a || 0)))) { cBad++; if (cBad < 5) console.log('compare mismatch', r.ci, r.gi, k, a, b); }
  }
}
console.log(`simulator: ${runs} runs, ${months} month×policy results (${traded} traded), ${bad} mismatches`);
if (first.length) console.log(JSON.stringify(first, null, 1).slice(0, 4000));
console.log(`metrics: ${mBad} mismatches; A-vs-B comparison: ${cBad} mismatches`);
process.exit(genBad || bad || mBad || cBad ? 1 : 0);
