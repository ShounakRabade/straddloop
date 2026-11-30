/* Strategy 4 engine: previous-day gainers/losers momentum.
 * Browser + Node port of straddle_lab/momentum.py (engine) and the synthetic generator in momentum_data.py.
 * Pure calculations, no DOM. Shares Black-Scholes, the RNG, the cost schedule and dailyCore with engine.js.
 * Rules: docs/MOMENTUM_RULES.md. Parity with Python: tools/parity_momentum.py.
 * Data validation is NOT ported: the Python validator is the single source of truth, and the browser imports its
 * dataset together with the report it produced (see MomentumEngine.loadExport).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory(require('./engine.js'));
  else root.MomentumEngine = factory(root.StraddleEngine);
})(typeof self !== 'undefined' ? self : this, function (SE) {
  'use strict';
  const { bs, mulberry32, fillCost, dailyCore } = SE;

  // ------------------------------------------------------------------ helpers
  const r2dp = x => Math.round(x * 100 + (x >= 0 ? 1e-9 : -1e-9)) / 100;
  const roundDown = (px, tick) => r2dp(Math.floor(px / tick + 1e-9) * tick);
  const roundUp = (px, tick) => r2dp(Math.ceil(px / tick - 1e-9) * tick);
  const rHalf = x => Math.floor(x * 100 + 0.5) / 100;
  const dnum = s => Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10)) / 86400000;
  const iso = n => new Date(n * 86400000).toISOString().slice(0, 10);
  const wday = s => (new Date(dnum(s) * 86400000).getUTCDay() + 6) % 7;   // 0 = Monday
  const hm = s => { const [h, m] = String(s).split(':'); return (+h) * 60 + (+m); };
  const fmtM = m => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
  const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri'];
  const MODES = ['momentum', 'reversal', 'skip'];
  const SESSION_MIN = 9 * 60 + 15, SESSION_MAX = 15 * 60 + 30;
  const clone = x => JSON.parse(JSON.stringify(x));
  const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  const sum = a => a.reduce((x, y) => x + y, 0);

  // ------------------------------------------------------------------ config
  const DEFAULTS = {
    universe_n: 50, k: 5, exclude_circuit: true, circuit_tol_pct: 0.25,
    weekday_modes: { Mon: 'momentum', Tue: 'reversal', Wed: 'momentum', Thu: 'reversal', Fri: 'momentum' },
    instrument: 'options', bullish_instrument: 'call', bearish_instrument: 'put',
    entry_time: '09:30', exit_time: '14:30',
    expiry_choice: 'nearest', skip_expiry_day: true,
    lots_per_leg: 1, capital_per_leg: 200000.0, leverage: 1.0,
    margin_interest_pct_pa: 15.0, interest_days: 1, short_borrow_pct_pa: 0.0,
    tick: 0.05,
    opt_slip_pct: 0.5, opt_slip_ticks: 1, eq_slip_pct: 0.05, eq_slip_ticks: 0,
    brokerage_per_order: 20.0, stt_sell_pct: 0.1, exch_pct: 0.03503, sebi_pct: 0.0001, stamp_buy_pct: 0.003, gst_pct: 18.0,
    eq_stt_sell_pct: 0.025, eq_exch_pct: 0.00297, eq_stamp_buy_pct: 0.003,
  };
  const ENUMS = {
    instrument: ['options', 'stock'], bullish_instrument: ['call', 'long_stock'],
    bearish_instrument: ['put', 'short_stock'], expiry_choice: ['nearest', 'next'],
  };

  function makeConfig(overrides) {
    const cfg = clone(DEFAULTS);
    for (const [k, v] of Object.entries(overrides || {})) {
      if (!(k in DEFAULTS)) throw new Error('unknown momentum parameter: ' + k);
      cfg[k] = k === 'weekday_modes' ? Object.assign({}, DEFAULTS.weekday_modes, v) : v;
    }
    validate(cfg);
    return cfg;
  }
  function validate(cfg) {
    for (const [k, allowed] of Object.entries(ENUMS)) if (!allowed.includes(cfg[k])) throw new Error(`${k}=${JSON.stringify(cfg[k])} not in ${allowed.join(', ')}`);
    const ks = Object.keys(cfg.weekday_modes).sort().join(',');
    if (ks !== WEEKDAYS.slice().sort().join(',')) throw new Error('weekday_modes must have exactly the keys ' + WEEKDAYS.join(', '));
    for (const [d, m] of Object.entries(cfg.weekday_modes)) if (!MODES.includes(m)) throw new Error(`weekday_modes ${d}: ${m} is not one of ${MODES.join(', ')}`);
    if (!Number.isInteger(cfg.k) || cfg.k < 1) throw new Error('k must be a whole number >= 1');
    if (!Number.isInteger(cfg.universe_n) || cfg.universe_n < 2 * cfg.k) throw new Error('universe_n must be a whole number of at least 2k');
    if (!Number.isInteger(cfg.lots_per_leg) || cfg.lots_per_leg < 1) throw new Error('lots_per_leg must be a whole number >= 1');
    if (!(cfg.capital_per_leg > 0)) throw new Error('capital_per_leg must be positive');
    if (!(cfg.leverage >= 1)) throw new Error('leverage must be >= 1 (1 = no borrowing)');
    for (const k of ['margin_interest_pct_pa', 'short_borrow_pct_pa', 'circuit_tol_pct', 'opt_slip_pct', 'eq_slip_pct']) if (!(cfg[k] >= 0)) throw new Error(k + ' must not be negative');
    if (!(cfg.tick > 0)) throw new Error('tick must be positive');
    if (!Number.isInteger(cfg.interest_days) || cfg.interest_days < 0) throw new Error('interest_days must be a whole number >= 0');
    const en = hm(cfg.entry_time), ex = hm(cfg.exit_time);
    if (!(SESSION_MIN <= en && en < ex && ex <= SESSION_MAX)) throw new Error('entry_time and exit_time must be inside 09:15-15:30 with entry before exit');
  }
  function hashConfig(cfg) { return SE.hashConfig(cfg); }

  // ------------------------------------------------------------------ dataset helpers
  function pickExpiry(ds, sym, d, cfg) {
    const listed = Object.keys(((ds.opts[sym] || {})[d]) || {}).filter(e => e >= d).sort();
    if (!listed.length) return [null, 'no_options_listed'];
    let idx = cfg.expiry_choice === 'next' ? 1 : 0;
    if (idx === 0 && cfg.skip_expiry_day && listed[0] === d) idx = 1;
    if (idx >= listed.length) return [null, 'no_expiry_listed'];
    return [listed[idx], null];
  }
  function atmStrike(strikes, spot, cp, em) {
    const keyOf = new Map(Object.keys(strikes).map(k => [parseFloat(k), k]));
    const listed = [...keyOf.keys()].sort((a, b) => a - b);
    if (!listed.length) return [null, null, 'no_strikes_listed'];
    let best = listed[0];
    for (const x of listed) if (Math.abs(x - spot) < Math.abs(best - spot)) best = x;   // strict <: ties keep the lower strike
    const key = keyOf.get(best);
    if (strikes[key][cp][em] == null) return [null, null, 'no_atm_bar_at_entry'];
    return [best, key, null];
  }

  // ------------------------------------------------------------------ fills and costs
  function fillPx(openPx, action, kind, cfg) {
    const pct = kind === 'opt' ? cfg.opt_slip_pct : cfg.eq_slip_pct, ticks = kind === 'opt' ? cfg.opt_slip_ticks : cfg.eq_slip_ticks, t = cfg.tick;
    if (action === 'BUY') return roundUp(openPx * (1 + pct / 100) + ticks * t, t);
    return Math.max(t, roundDown(openPx * (1 - pct / 100) - ticks * t, t));
  }
  function charges(action, px, qty, kind, cfg) {
    const c = kind === 'opt' ? cfg : Object.assign({}, cfg, { stt_sell_pct: cfg.eq_stt_sell_pct, exch_pct: cfg.eq_exch_pct, stamp_buy_pct: cfg.eq_stamp_buy_pct });
    return fillCost(action, px, qty, c).total;
  }

  // ------------------------------------------------------------------ ranking
  function rankUniverse(ds, prev, prev2, cfg) {
    const rows = [];
    for (const [sym, days] of Object.entries(ds.daily)) {
      const p1 = days[prev], p0 = days[prev2];
      if (!p1 || !p0 || p1.in_fo === false) continue;
      rows.push({ sym, to: p1.turnover || 0, p1, p0 });
    }
    rows.sort((a, b) => (b.to - a.to) || cmp(a.sym, b.sym));
    const top = rows.slice(0, cfg.universe_n);
    const ranked = [], circuit = [];
    for (const r of top) {
      const pct = 100 * (r.p1.close / r.p0.close - 1);
      const band = r.p1.band_pct;
      if (cfg.exclude_circuit && band != null && Math.abs(pct) >= band - cfg.circuit_tol_pct) { circuit.push(r.sym); continue; }
      ranked.push({ symbol: r.sym, pct, turnover: r.to, band_pct: band == null ? null : band });
    }
    ranked.sort((a, b) => (b.pct - a.pct) || cmp(a.symbol, b.symbol));
    return { ranked, circuit, size: top.length };
  }
  function instrumentFor(bias, cfg) {
    if (cfg.instrument === 'stock') return bias > 0 ? 'long_stock' : 'short_stock';
    return bias > 0 ? cfg.bullish_instrument : cfg.bearish_instrument;
  }

  // ------------------------------------------------------------------ legs
  function openLeg(ds, d, r, side, bias, cfg, em) {
    const sym = r.symbol;
    const sbar = (((ds.bars[sym] || {})[d]) || {})[em];
    if (sbar == null) return [null, 'no_stock_bar_at_entry'];
    const instr = instrumentFor(bias, cfg);
    const direction = instr === 'short_stock' ? -1 : 1;
    const buy = direction > 0;
    let expiry = null, ex = null;
    if (instr === 'call' || instr === 'put' || cfg.instrument === 'options') {
      const [e, why] = pickExpiry(ds, sym, d, cfg);
      if (e == null) return [null, why];
      expiry = e; ex = ds.opts[sym][d][e];
    }
    let strike = null, cp = null, kind, lot, qty, px, path;
    if (instr === 'call' || instr === 'put') {
      cp = instr === 'call' ? 'CE' : 'PE';
      const [k, key, why] = atmStrike(ex.strikes, sbar[0], cp, em);
      if (k == null) return [null, why];
      strike = k;
      path = ex.strikes[key][cp];
      kind = 'opt'; lot = ex.lot; qty = cfg.lots_per_leg * lot;
      px = fillPx(path[em][0], buy ? 'BUY' : 'SELL', kind, cfg);
    } else {
      kind = 'eq';
      path = ds.bars[sym][d];
      px = fillPx(sbar[0], buy ? 'BUY' : 'SELL', kind, cfg);
      if (cfg.instrument === 'stock') { lot = null; qty = Math.floor(cfg.capital_per_leg * cfg.leverage / px); }
      else { lot = ex.lot; qty = cfg.lots_per_leg * lot; }
      if (qty < 1) return [null, 'unaffordable'];
      if (cfg.instrument !== 'options') expiry = null;
    }
    return [{ symbol: sym, side, bias: bias > 0 ? 'bullish' : 'bearish', instrument: instr, direction, kind, expiry,
      strike, cp, lot, qty, pct: r.pct, entry_m: em, entry_px: px, path }, null];
  }
  function closeLeg(leg, xm, cfg, barMinutes) {
    const bar = leg.path[xm];
    if (bar == null) return null;
    const action = leg.direction > 0 ? 'SELL' : 'BUY';
    const px = fillPx(bar[0], action, leg.kind, cfg);
    const entryAction = leg.direction > 0 ? 'BUY' : 'SELL';
    const qty = leg.qty;
    const cIn = charges(entryAction, leg.entry_px, qty, leg.kind, cfg), cOut = charges(action, px, qty, leg.kind, cfg);
    const gross = (px - leg.entry_px) * qty * leg.direction;
    let fin = 0;
    if (leg.kind === 'eq') {
      const notional = qty * leg.entry_px, days = cfg.interest_days;
      const borrowed = notional * (1 - 1 / cfg.leverage);
      fin += borrowed * cfg.margin_interest_pct_pa / 100 * days / 365;
      if (leg.direction < 0) fin += notional * cfg.short_borrow_pct_pa / 100 * days / 365;
    }
    const costs = cIn + cOut + fin;
    const ms = Object.keys(leg.path).map(Number).filter(m => leg.entry_m <= m && m <= xm);
    const highs = ms.map(m => leg.path[m][1]), lows = ms.map(m => leg.path[m][2]);
    const e = leg.entry_px, s = leg.direction;
    const best = (s > 0 ? Math.max(...highs) - e : e - Math.min(...lows)) * qty;
    const worst = (s > 0 ? Math.min(...lows) - e : e - Math.max(...highs)) * qty;
    const expected = Math.floor((xm - leg.entry_m) / barMinutes) + 1;
    return { exit_px: px, exit_m: xm, gross, costs, financing: fin, net: gross - costs, mae: Math.min(0, worst), mfe: Math.max(0, best),
      hold_bars_missing: Math.max(0, expected - ms.length) };
  }
  const excluded = (d, mode, reason, extra) => Object.assign({ date: d, mode, status: 'excluded', reason, flags: [] }, extra || {});

  function runSession(ds, i, cfg, barMinutes) {
    const cal = ds.calendar, d = cal[i], wd = wday(d);
    if (wd > 4) return excluded(d, null, 'weekend');
    const mode = cfg.weekday_modes[WEEKDAYS[wd]];
    if (mode === 'skip') return excluded(d, mode, 'weekday_skip');
    if (i < 2) return excluded(d, mode, 'insufficient_history');
    const { ranked, circuit } = rankUniverse(ds, cal[i - 1], cal[i - 2], cfg);
    const k = cfg.k;
    if (ranked.length < 2 * k) return excluded(d, mode, 'universe_too_small', { ranked: ranked.length, circuit_excluded: circuit });
    const gainers = ranked.slice(0, k), losers = ranked.slice(ranked.length - k);
    const biasG = mode === 'momentum' ? 1 : -1;
    const plan = gainers.map(r => [r, 'gainer', biasG]).concat(losers.map(r => [r, 'loser', -biasG]));
    const em = hm(cfg.entry_time), xm = hm(cfg.exit_time);
    const base = { date: d, mode, ranked: ranked.length, circuit_excluded: circuit,
      gainers: gainers.map(r => [r.symbol, Math.round(r.pct * 1000) / 1000]), losers: losers.map(r => [r.symbol, Math.round(r.pct * 1000) / 1000]) };
    const legs = [], why = [];
    for (const [r, side, bias] of plan) {
      const [leg, reason] = openLeg(ds, d, r, side, bias, cfg, em);
      if (leg == null) why.push(r.symbol + ':' + reason); else legs.push(leg);
    }
    if (why.length) return Object.assign({}, base, { status: 'no_entry', reason: why[0].split(':')[1], detail: why, flags: [] });
    const closes = legs.map(l => closeLeg(l, xm, cfg, barMinutes));
    if (closes.some(c => c == null)) return Object.assign({}, base, { status: 'excluded', reason: 'missing_exit_bar', detail: legs.filter((l, j) => closes[j] == null).map(l => l.symbol), flags: [] });
    const outLegs = [], flags = [];
    legs.forEach((leg, j) => {
      const c = closes[j], rec = Object.assign({}, leg, c, { entry_t: fmtM(leg.entry_m), exit_t: fmtM(xm) });
      delete rec.path;
      outLegs.push(rec);
      if (c.hold_bars_missing) flags.push('hold_bars_missing');
    });
    return Object.assign({}, base, { status: 'traded', reason: '', legs: outLegs, gross: sum(closes.map(c => c.gross)), costs: sum(closes.map(c => c.costs)),
      net: sum(closes.map(c => c.net)), mae: sum(closes.map(c => c.mae)), mfe: sum(closes.map(c => c.mfe)), flags: [...new Set(flags)].sort(), exit_reason: 'scheduled' });
  }

  function run(ds, cfg) {
    const bm = ds.bar_minutes || 5;
    const results = [];
    for (let i = 0; i < ds.calendar.length; i++) results.push(runSession(ds, i, cfg, bm));
    return { config: cfg, config_hash: hashConfig(cfg), results, metrics: metrics(results, cfg) };
  }
  function countBy(arr) { const o = {}; for (const x of arr) o[x] = (o[x] || 0) + 1; return o; }
  function metrics(results, cfg) {
    const m = dailyCore(results, cfg.lots_per_leg);
    const traded = results.filter(r => r.status === 'traded');
    if (!traded.length) return m;
    const legs = traded.flatMap(r => r.legs);
    m.legs_traded = legs.length;
    m.avg_legs_per_day = legs.length / traded.length;
    m.net_by_mode = { momentum: sum(traded.filter(r => r.mode === 'momentum').map(r => r.net)), reversal: sum(traded.filter(r => r.mode === 'reversal').map(r => r.net)) };
    m.days_by_mode = countBy(traded.map(r => r.mode));
    m.net_by_side = { gainer: sum(legs.filter(l => l.side === 'gainer').map(l => l.net)), loser: sum(legs.filter(l => l.side === 'loser').map(l => l.net)) };
    m.net_by_instrument = {};
    for (const ins of [...new Set(legs.map(l => l.instrument))].sort()) m.net_by_instrument[ins] = sum(legs.filter(l => l.instrument === ins).map(l => l.net));
    m.costs_by_kind = { opt: sum(legs.filter(l => l.kind === 'opt').map(l => l.costs)), eq: sum(legs.filter(l => l.kind === 'eq').map(l => l.costs)) };
    m.leg_win_rate = 100 * legs.filter(l => l.net > 0).length / legs.length;
    return m;
  }

  // ------------------------------------------------------------------ synthetic generator (ILLUSTRATIVE)
  // Mirrors momentum_data.synthetic_frames draw for draw, so the same seed gives the same dataset.
  function lastThursday(y, m) {   // m is 1-12
    let n = Date.UTC(y + (m === 12 ? 1 : 0), m % 12, 1) / 86400000 - 1;
    while (((new Date(n * 86400000).getUTCDay() + 6) % 7) !== 3) n -= 1;
    return n;
  }
  function expiriesFrom(dn, count) {
    const out = [], dt = new Date(dn * 86400000);
    let y = dt.getUTCFullYear(), m = dt.getUTCMonth() + 1;
    while (out.length < count) {
      const e = lastThursday(y, m);
      if (e >= dn) out.push(e);
      m += 1;
      if (m === 13) { y += 1; m = 1; }
    }
    return out;
  }
  const SYN_BASE = { n_symbols: 6, n_days: 40, seed: 3, start: '2099-01-05', n_strikes: 2, vol: 0.35, daily_sd: 0.018 };
  function generate(params) {
    const p = Object.assign({}, SYN_BASE, params || {});
    const rnd = mulberry32(p.seed);
    const gauss = () => { const u1 = Math.max(rnd(), 1e-12), u2 = rnd(); return Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2); };
    const cal = [];
    let d = dnum(p.start);
    while (cal.length < p.n_days) { if (((new Date(d * 86400000).getUTCDay() + 6) % 7) < 5) cal.push(d); d += 1; }
    const barMin = Array.from({ length: 75 }, (_, j) => 555 + 5 * j);
    const sbBar = p.daily_sd / Math.sqrt(barMin.length);
    const ds = { calendar: cal.map(iso), bar_minutes: 5, daily: {}, bars: {}, opts: {} };
    for (let s = 0; s < p.n_symbols; s++) {
      const sym = 'SYN' + String(s + 1).padStart(2, '0');
      let px = 200 + rnd() * 2800;
      const step = px < 1000 ? 5.0 : 10.0;
      const lot = [250, 500, 1000][Math.floor(rnd() * 3)];
      ds.daily[sym] = {}; ds.bars[sym] = {}; ds.opts[sym] = {};
      for (const dn of cal) {
        const dt = iso(dn);
        let oPrev = px;
        const path = [];
        const bars = {};
        for (const m of barMin) {
          const o = oPrev;
          const c = o * Math.exp(sbBar * gauss());
          const h = Math.max(o, c) * (1 + Math.abs(gauss()) * sbBar * 0.3);
          const lo = Math.min(o, c) * (1 - Math.abs(gauss()) * sbBar * 0.3);
          const v = Math.floor(rnd() * 5000) + 1000;
          path.push([m, o, h, lo, c, v]);
          bars[m] = [rHalf(o), rHalf(h), rHalf(lo), rHalf(c), v];
          oPrev = c;
        }
        ds.bars[sym][dt] = bars;
        const turnover = sum(path.map(q => q[4] * q[5]));
        ds.daily[sym][dt] = { close: rHalf(path[path.length - 1][4]), turnover: rHalf(turnover), band_pct: 20.0, in_fo: true };
        const base = Math.floor(path[0][1] / step + 0.5) * step;
        const strikes = [];
        for (let j = -p.n_strikes; j <= p.n_strikes; j++) strikes.push(base + j * step);
        ds.opts[sym][dt] = {};
        for (const e of expiriesFrom(dn, 2)) {
          const daysLeft = e - dn;
          const rec = { lot, strikes: {} };
          for (const k of strikes) rec.strikes[String(k)] = { CE: {}, PE: {} };
          const prev = {};
          for (const [m, , , , c] of path) {
            const T = Math.max(1e-6, (daysLeft + (930 - m) / 1440) / 365);
            for (const k of strikes) for (const cp of ['CE', 'PE']) {
              const pr = Math.max(0.05, Math.floor(bs(cp, c, k, T, p.vol) * 20 + 0.5) / 20);
              const key = cp + k;
              const po = key in prev ? prev[key] : pr;
              prev[key] = pr;
              rec.strikes[String(k)][cp][m] = [po, rHalf(Math.max(po, pr) * 1.001), rHalf(Math.min(po, pr) * 0.999), pr, 1000];
            }
          }
          ds.opts[sym][dt][iso(e)] = rec;
        }
        px = path[path.length - 1][4];
      }
    }
    return ds;
  }

  // The browser reads the dataset and data report that `momentum_cli --export-dataset` wrote; it never re-validates.
  function loadExport(text) {
    const o = JSON.parse(text);
    if (!o || !o.ds || !o.report) throw new Error('not a momentum dataset export (needs "ds" and "report")');
    for (const k of ['calendar', 'daily', 'bars', 'opts']) if (!(k in o.ds)) throw new Error('export is missing ds.' + k);
    return o;
  }

  return { DEFAULTS, ENUMS, WEEKDAYS, MODES, makeConfig, hashConfig, run, runSession, metrics, rankUniverse, pickExpiry, atmStrike,
    fillPx, generate, SYN_BASE, loadExport, hm, fmtM };
});
