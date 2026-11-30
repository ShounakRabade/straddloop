const fs = require('fs');
const M = require('../web/momentum_engine.js');
const d = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const close = (a, b, tol) => (a == null && b == null) || (a != null && b != null && Math.abs(a - b) <= tol);

// 1. generator parity
const g = M.generate(d.params), p = d.ds;
let n = 0, bad = 0, maxd = 0;
const note = (what) => { bad++; if (bad <= 5) console.log('generator mismatch:', what); };
if (JSON.stringify(g.calendar) !== JSON.stringify(p.calendar)) note('calendar');
for (const sym of Object.keys(p.daily)) {
  for (const dt of p.calendar) {
    const a = p.daily[sym][dt], b = g.daily[sym][dt];
    for (const f of ['close', 'turnover', 'band_pct']) { n++; if (!close(a[f], b[f], 0.011)) note(`daily ${sym} ${dt} ${f}`); }
    const pb = p.bars[sym][dt], gb = g.bars[sym][dt];
    for (const m of Object.keys(pb)) for (let i = 0; i < 5; i++) { n++; const e = Math.abs(pb[m][i] - gb[m][i]); maxd = Math.max(maxd, e); if (e > 0.011) note(`bar ${sym} ${dt} ${m}`); }
    const pe = p.opts[sym][dt], ge = g.opts[sym][dt];
    if (JSON.stringify(Object.keys(pe).sort()) !== JSON.stringify(Object.keys(ge).sort())) { note(`expiries ${sym} ${dt}`); continue; }
    for (const e of Object.keys(pe)) {
      if (pe[e].lot !== ge[e].lot) note(`lot ${sym} ${dt} ${e}`);
      const pk = Object.keys(pe[e].strikes).map(Number).sort((a, b) => a - b), gk = Object.keys(ge[e].strikes).map(Number).sort((a, b) => a - b);
      if (JSON.stringify(pk) !== JSON.stringify(gk)) { note(`strikes ${sym} ${dt} ${e}`); continue; }
      for (const k of pk) {
        const ps = Object.entries(pe[e].strikes).find(([key]) => +key === k)[1], gs = ge[e].strikes[String(k)];
        for (const cp of ['CE', 'PE']) for (const m of Object.keys(ps[cp])) for (let i = 0; i < 5; i++) {
          n++; const x = Math.abs(ps[cp][m][i] - gs[cp][m][i]); maxd = Math.max(maxd, x); if (x > 0.011) note(`option ${sym} ${dt} ${e} ${k} ${cp} ${m}`);
        }
      }
    }
  }
}
console.log(`generator: ${n} values compared, ${bad} differ by more than one cent, max abs diff ${maxd.toFixed(4)}`);

// 2. simulator parity on the Python-built dataset
let sessions = 0, traded = 0, sBad = 0, mBad = 0;
const first = [];
for (const r of d.runs) {
  const out = M.run(p, M.makeConfig(Object.fromEntries(Object.entries(r.cfg))));
  if (out.results.length !== r.results.length) { sBad++; console.log('result count mismatch', r.ci); continue; }
  out.results.forEach((x, i) => {
    const y = r.results[i];
    sessions++; if (y.status === 'traded') traded++;
    const legs = (x.legs || []).map(l => [l.symbol, l.instrument, l.bias, l.strike, l.qty, l.entry_px, l.exit_px, l.net, l.expiry]);
    let same = x.status === y.status && x.reason === y.reason && x.mode === y.mode &&
      JSON.stringify((x.gainers || []).map(a => a[0])) === JSON.stringify(y.gainers) && JSON.stringify((x.losers || []).map(a => a[0])) === JSON.stringify(y.losers) &&
      legs.length === y.legs.length && close(x.net == null ? null : x.net, y.net, 1e-6) && close(x.mae == null ? null : x.mae, y.mae, 1e-6) &&
      JSON.stringify(x.flags) === JSON.stringify(y.flags);
    if (same) for (let j = 0; j < legs.length; j++) for (let c = 0; c < 9; c++) {
      const a = legs[j][c], b = y.legs[j][c];
      if (typeof a === 'number' ? !close(a, b, 1e-6 * Math.max(1, Math.abs(b))) : a !== b) same = false;
    }
    if (!same) { sBad++; if (first.length < 3) first.push({ ci: r.ci, date: y.date, py: y, js: { status: x.status, reason: x.reason, legs, net: x.net } }); }
  });
  for (const [k, a] of Object.entries(r.metrics)) {
    const b = out.metrics[k];
    if (!close(a, b == null ? null : b, 1e-6 * Math.max(1, Math.abs(a || 0)))) { mBad++; if (mBad < 5) console.log('metric mismatch', r.ci, k, a, b); }
  }
}
console.log(`simulator: ${d.runs.length} configs, ${sessions} sessions (${traded} traded), ${sBad} session mismatches, ${mBad} metric mismatches`);
if (first.length) console.log(JSON.stringify(first, null, 1).slice(0, 2500));
process.exit(bad || sBad || mBad ? 1 : 0);
