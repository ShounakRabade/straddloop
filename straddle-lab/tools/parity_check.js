const fs = require('fs');
const E = require('../web/engine.js');
const d = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
let genMax = 0, genBad = 0, genN = 0;
d.sessions.forEach((s, i) => {
  const g = E.generate(d.params[i], s.date);
  for (const k of ['o', 'h', 'l', 'c']) s.und[k].forEach((v, j) => { genN++; const e = Math.abs(v - g.und[k][j]); genMax = Math.max(genMax, e); if (e > 0.011) genBad++; });
  const pc = s.expiries[0].contracts, jc = g.expiries[0].contracts;
  for (const key of Object.keys(pc)) for (const k of ['o', 'h', 'l', 'c', 'bid', 'ask'])
    pc[key][k].forEach((v, j) => { genN++; const w = jc[key][k][j]; if ((v == null) !== (w == null) || (v != null && Math.abs(v - w) > 0.051)) genBad++; else if (v != null) genMax = Math.max(genMax, Math.abs(v - w)); });
});
console.log(`generator: ${genN} values compared, ${genBad} differ beyond one tick, max abs diff ${genMax.toFixed(4)}`);
let simBad = 0, fillsN = 0;
const firstBad = [];
for (const p of d.py) {
  const r = E.simulate(d.sessions[p.si], E.makeConfig(d.configs[p.ci]));
  const jf = r.fills.map(f => [f.t, f.side, f.strike, f.action, f.px]);
  fillsN += p.fills.length;
  const same = r.status === p.status && JSON.stringify(jf) === JSON.stringify(p.fills) && (p.net == null || Math.abs(p.net - r.net) < 1e-6);
  if (!same) { simBad++; if (firstBad.length < 3) firstBad.push({ ci: p.ci, si: p.si, py: p, js: { status: r.status, net: r.net, fills: jf } }); }
}
console.log(`simulator: ${d.py.length} session×config runs, ${fillsN} fills, ${simBad} mismatches`);
if (firstBad.length) console.log(JSON.stringify(firstBad, null, 1).slice(0, 3000));
const m = E.computeMetrics(d.sessions.slice(10).map(s => E.simulate(s, E.makeConfig({}))));
let mBad = 0;
for (const k of Object.keys(d.pm)) { const a = d.pm[k], b = m[k]; if (!(a == null && b == null) && Math.abs(a - b) > 1e-6) { mBad++; console.log('metric mismatch', k, a, b); } }
console.log(`metrics: ${Object.keys(d.pm).length} compared, ${mBad} mismatches`);
// ---- Strategy 2: ORB
let orbBad = 0, orbRuns = 0, orbFills = 0, orbMBad = 0, orbTraded = 0;
const orbFirst = [];
const groups = [d.orb_sessions, d.sessions.slice(10)];
for (const o of d.orb) {
  const run = E.ORB.run(groups[o.gi], E.ORB.makeConfig(d.orb_configs[o.ci]));
  run.results.forEach((r, i) => {
    const p = o.results[i];
    orbRuns++; orbFills += p.fills.length; if (p.status === 'traded') orbTraded++;
    const jf = r.fills.map(f => [f.t, f.side, f.strike, f.action, f.px, f.reason]);
    const same = r.status === p.status && JSON.stringify(jf) === JSON.stringify(p.fills) && (p.net == null || Math.abs(p.net - r.net) < 1e-6);
    if (!same) { orbBad++; if (orbFirst.length < 3) orbFirst.push({ ci: o.ci, gi: o.gi, i, py: p, js: { status: r.status, reason: r.reason, net: r.net, fills: jf } }); }
  });
  for (const k of Object.keys(o.metrics)) {
    const a = o.metrics[k], b = run.metrics[k];
    if (!(a == null && b == null) && !(a != null && b != null && Math.abs(a - b) < 1e-6)) { orbMBad++; if (orbMBad < 5) console.log('orb metric mismatch', o.ci, o.gi, k, a, b); }
  }
}
console.log(`orb simulator: ${orbRuns} session×config runs (${orbTraded} traded), ${orbFills} fills, ${orbBad} mismatches`);
if (orbFirst.length) console.log(JSON.stringify(orbFirst, null, 1).slice(0, 4000));
console.log(`orb metrics: ${d.orb.length * Object.keys(d.orb[0].metrics).length} compared, ${orbMBad} mismatches`);
process.exit(simBad || mBad || genBad || orbBad || orbMBad ? 1 : 0);
