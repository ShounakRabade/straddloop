/* Options Strategy Lab UI. Strategy 1 (short straddle) lives here; Strategy 2 (ORB, long options) is in orb_ui.js
   and plugs into the same rail, charts, data and run log. Strategy 3 (four-leg stock options, daily data) is in
   fourleg_ui.js and takes over the rail and panes while selected, as does Strategy 4 (previous-day gainers/losers
   momentum) in momentum_ui.js. All numbers come from the engines at run time. */
(function () {
  'use strict';
  const E = window.StraddleEngine;
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => [...(el || document).querySelectorAll(s)];
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  // ------------------------------------------------------------------ formatting
  const inr = (x, dp) => {
    if (x == null || !isFinite(x)) return '—';
    const v = Math.abs(x).toLocaleString('en-IN', { minimumFractionDigits: dp || 0, maximumFractionDigits: dp || 0 });
    return (x < 0 ? '−₹' : '₹') + v;
  };
  const sgn = x => (x == null || !isFinite(x) ? '' : x > 0 ? 'pos' : x < 0 ? 'neg' : '');
  const f2 = x => (x == null || !isFinite(x) ? '—' : x.toFixed(2));
  const f1 = x => (x == null || !isFinite(x) ? '—' : x.toFixed(1));
  const pct = x => (x == null || !isFinite(x) ? '—' : x.toFixed(1) + '%');
  const T = E.fmtHM;

  // ------------------------------------------------------------------ storage (per-viewer convenience only)
  const store = {
    get(k, d) { try { const v = localStorage.getItem('sl:' + k); return v ? JSON.parse(v) : d; } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem('sl:' + k, JSON.stringify(v)); } catch (e) { /* storage unavailable */ } },
  };

  // ------------------------------------------------------------------ state
  const ORIGINAL = E.makeConfig({});
  const ORB_ORIGINAL = E.ORB.makeConfig({});
  const STRAT_LABEL = { straddle: 'intraday ATM short straddle · NSE index options', orb: 'opening range breakout · long options · NSE index options',
    fourleg: 'monthly four-leg structure · NSE stock options',
    momentum: 'previous-day gainers/losers momentum · NSE F&O stocks · options or stock' };
  const cfgKey = st => (st === 'orb' ? 'cfg_orb' : 'cfg');
  const SYMBOLS = {
    NIFTY: { spot: 24000, strike_step: 50, lot_size: 75 },
    BANKNIFTY: { spot: 51000, strike_step: 100, lot_size: 35 },
  };
  const initStrat = ['orb', 'fourleg', 'momentum'].includes(store.get('strategy', 'straddle')) ? store.get('strategy') : 'straddle';
  const ownsShell = st => st === 'fourleg' || st === 'momentum';       // these strategies bring their own rail and panes
  const state = {
    strategy: initStrat,
    cfgs: { straddle: Object.assign({}, ORIGINAL, store.get('cfg', {})), orb: Object.assign({}, ORB_ORIGINAL, store.get('cfg_orb', {})) },
    scenarios: { straddle: 'one_leg_stop', orb: 'clean_bull' },
    cfg: null,
    cfgError: null,
    tab: 'session',
    source: 'synthetic',
    scenario: 'one_leg_stop',
    syn: {},
    csv: null,
    csvDate: null,
    override: null,          // a session opened from the backtest list
    view: { und: 'candle', range: 'full' },
    margin: store.get('margin', null),
    bt: { nDays: 120, seed: 1, rv: 12, iv: 13, from: '', to: '', dayType: 'all', direction: 'all', vol: 'all', result: null, busy: false },
    saved: store.get('saved', []),
    runLog: [],
    exp: { base: 'original', compare: null, sens: null, sensParam: 'sl_pct', wf: null, folds: 4, scen: null, slipSweep: null },
  };
  try { state.cfgs.straddle = E.makeConfig(state.cfgs.straddle); } catch (e) { state.cfgs.straddle = E.makeConfig({}); }
  try { state.cfgs.orb = E.ORB.makeConfig(state.cfgs.orb); } catch (e) { state.cfgs.orb = E.ORB.makeConfig({}); }
  state.cfg = state.cfgs[ownsShell(state.strategy) ? 'straddle' : state.strategy];
  state.scenario = state.scenarios[ownsShell(state.strategy) ? 'straddle' : state.strategy];
  let orbUI = null, flUI = null, moUI = null;
  const FL = () => flUI || (flUI = window.LabFourLeg(labCtx()));
  const isFL = () => state.strategy === 'fourleg';
  const MO = () => moUI || (moUI = window.LabMomentum(labCtx()));
  const isMO = () => state.strategy === 'momentum';
  const O = () => orbUI || (orbUI = window.LabORB(labCtx()));
  const isOrb = () => state.strategy === 'orb';
  const mk = c => (isOrb() ? E.ORB.makeConfig(c) : E.makeConfig(c));
  const baseCfg = () => (isOrb() ? ORB_ORIGINAL : ORIGINAL);
  const scenList = () => (isOrb() ? E.ORB.SCENARIOS : E.SCENARIOS);
  resetSyn();

  function resetSyn() {
    const sym = SYMBOLS[state.cfg.symbol] || SYMBOLS.NIFTY;
    state.syn = Object.assign({}, E.SYN_BASE, sym, { symbol: state.cfg.symbol }, scenList()[state.scenario]);
  }
  function setStrategy(st) {
    if (st === state.strategy) return;
    if (!ownsShell(state.strategy)) { state.cfgs[state.strategy] = state.cfg; state.scenarios[state.strategy] = state.scenario; }
    state.strategy = st;
    store.set('strategy', st);
    if (ownsShell(st)) { renderHeader(); renderRail(); renderActive(); return; }
    state.cfg = state.cfgs[st]; state.cfgError = null;
    state.scenario = state.scenarios[st];
    state.override = null; state.bt.result = null;
    Object.assign(state.exp, { compare: null, sens: null, wf: null, scen: null, slipSweep: null, sensParam: st === 'orb' ? 'target_points' : 'sl_pct' });
    store.set('strategy', st);
    resetSyn();
    renderHeader(); renderRail(); renderActive();
  }
  function renderHeader() {
    $('#stratName').textContent = STRAT_LABEL[state.strategy];
    $$('#strat button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.st === state.strategy)));
    const sb = $('#tabs button[data-tab="session"]');
    if (sb) sb.textContent = isFL() ? 'Month' : isMO() ? 'Day' : 'Session';
  }
  $('#strat').addEventListener('click', ev => { const b = ev.target.closest('button[data-st]'); if (b) setStrategy(b.dataset.st); });
  function labCtx() {
    return { E, $, $$, esc, inr, sgn, f2, f1, pct, T, store, state, chart, niceTicks, kv, step, segBtn, copyText, fmtMetric, SYMBOLS, synSession, showTab, renderActive };
  }

  // ------------------------------------------------------------------ parameter rail
  const TIMES = [];
  for (let m = 9 * 60 + 30; m <= 15 * 60 + 25; m += 5) TIMES.push(T(m));
  const opt = (v, l) => ({ v, l: l || String(v) });
  const GROUPS = [
    ['Universe & session', [
      { k: 'symbol', t: 'select', label: 'Index', opts: [opt('NIFTY', 'NIFTY 50'), opt('BANKNIFTY', 'BANK NIFTY')], hint: 'Synthetic mode uses an illustrative spot, strike step and lot size. CSV mode takes contracts and lot sizes from the file.' },
      { k: 'lots', t: 'range', label: 'Strategy lots', min: 1, max: 20, step: 1, unit: 'lot' },
      { k: 'exit_time', t: 'select', label: 'End-of-day exit', opts: TIMES.map(x => opt(x)) },
      { k: 'expiry_choice', t: 'select', label: 'Expiry', opts: [opt('nearest'), opt('next')] },
      { k: 'entry_strike_offset', t: 'range', label: 'Entry strikes from ATM (0 = straddle)', min: -3, max: 10, step: 1, unit: 'strikes', hint: 'n > 0 sells the call n listed strikes above ATM and the put n below (a strangle). Needs those strikes in the data.' },
    ]],
    ['Opening range & entry', [
      { k: 'or_minutes', t: 'range', label: 'Opening-range length', min: 15, max: 60, step: 5, unit: 'min' },
      { k: 'candle_minutes', t: 'select', label: 'Candle interval', opts: [1, 3, 5, 10, 15].map(x => opt(x, x + ' min')), num: true },
      { k: 'entry_mode', t: 'select', label: 'Entry candle', opts: [opt('confirm', 'After 09:45–09:50 closes'), opt('at_or_end', 'At 09:45 (09:40 candle)')] },
      { k: 'entry_condition', t: 'select', label: 'Entry condition', opts: [opt('full', 'Entire candle inside'), opt('body', 'Body inside'), opt('close', 'Close inside'), opt('overlap', 'Overlaps range')] },
    ]],
    ['Stop-loss', [
      { k: 'sl_pct', t: 'range', label: 'Stop above entry premium', min: 10, max: 100, step: 1, unit: '%' },
      { k: 'stop_type', t: 'select', label: 'Stop type', opts: [opt('leg', 'Per leg'), opt('combined', 'Combined premium')] },
      { k: 'stop_fill', t: 'select', label: 'Stop fill model', opts: [opt('gap_aware', 'Gap-aware (default)'), opt('trigger', 'At trigger (optimistic)'), opt('bar_high', 'Bar high (worst)')] },
    ]],
    ['Profit target & loss limit', [
      { k: 'target_mode', t: 'select', label: 'Target applies to', opts: [opt('strategy', 'Whole strategy'), opt('initial', 'Initial straddle only'), opt('none', 'No target')] },
      { k: 'target_basis', t: 'select', label: 'Target basis', opts: [opt('absolute', '₹ per strategy lot'), opt('pct_premium', '% of premium')] },
      { k: 'target_per_lot', t: 'range', label: 'Target per strategy lot', min: 250, max: 5000, step: 50, unit: '₹' },
      { k: 'target_pct', t: 'range', label: 'Target as % of premium', min: 5, max: 100, step: 1, unit: '%' },
      { k: 'max_loss_per_lot', t: 'range', label: 'Daily loss limit per lot (0 = off)', min: 0, max: 10000, step: 250, unit: '₹' },
    ]],
    ['Re-entry', [
      { k: 'reentry_enabled', t: 'toggle', label: 'Re-entry enabled' },
      { k: 'max_reentries_per_side', t: 'range', label: 'Max re-entries per side', min: 0, max: 5, step: 1, unit: '' },
      { k: 'reentry_trigger', t: 'select', label: 'Trigger', opts: [opt('on_stop', 'After the stop'), opt('opposite_decay', 'Stop + opposite decayed')] },
      { k: 'opposite_decay_pct', t: 'range', label: 'Opposite leg at or below', min: 10, max: 100, step: 1, unit: '% of entry' },
      { k: 'reentry_mult', t: 'range', label: 'Threshold × opposite premium', min: 0.5, max: 1.5, step: 0.05, unit: '×' },
      { k: 'reentry_tol_pct', t: 'range', label: 'Matching tolerance', min: 0, max: 20, step: 0.5, unit: '%' },
      { k: 'reentry_strike', t: 'select', label: 'Replacement strike', opts: [opt('nearest', 'Nearest qualifying'), opt('nearest_otm', 'Nearest qualifying OTM'), opt('atm_only', 'ATM only'), opt('closest_premium', 'Closest premium')] },
      { k: 'reentry_require_opposite_open', t: 'toggle', label: 'Opposite leg must be open' },
      { k: 'reentry_after_second_stop', t: 'toggle', label: 'Allow after a 2nd stop on that side' },
      { k: 'reentry_eval', t: 'select', label: 'Evaluate', opts: [opt('every_bar', 'Every data bar'), opt('candle_close', 'Candle closes only')] },
      { k: 'reentry_cutoff', t: 'select', label: 'No new positions from', opts: TIMES.map(x => opt(x)) },
      { k: 'min_reentry_premium', t: 'range', label: 'Minimum replacement premium', min: 0, max: 50, step: 1, unit: 'pts' },
    ]],
    ['Execution & costs', [
      { k: 'use_quotes', t: 'toggle', label: 'Fill at bid/ask when present' },
      { k: 'slip_pct', t: 'range', label: 'Slippage (no quotes)', min: 0, max: 5, step: 0.1, unit: '%' },
      { k: 'slip_ticks', t: 'range', label: 'Extra slippage', min: 0, max: 10, step: 1, unit: 'ticks' },
      { k: 'stop_slip_mult', t: 'range', label: 'Stop-fill slippage multiplier', min: 1, max: 5, step: 0.5, unit: '×' },
      { k: 'brokerage_per_order', t: 'number', label: 'Brokerage per order', step: 1, unit: '₹' },
      { k: 'stt_sell_pct', t: 'number', label: 'STT, sell side', step: 0.0001, unit: '%' },
      { k: 'exch_pct', t: 'number', label: 'Exchange charge', step: 0.00001, unit: '%' },
      { k: 'sebi_pct', t: 'number', label: 'SEBI fee', step: 0.00001, unit: '%' },
      { k: 'stamp_buy_pct', t: 'number', label: 'Stamp duty, buy side', step: 0.0001, unit: '%' },
      { k: 'gst_pct', t: 'number', label: 'GST on fees', step: 1, unit: '%' },
    ]],
    ['Entry filters (ex-ante)', [
      { k: 'skip_expiry_day', t: 'toggle', label: 'Skip expiry day' },
      { k: 'min_or_width_pct', t: 'number', label: 'Min OR width', step: 0.05, unit: '% spot' },
      { k: 'max_or_width_pct', t: 'number', label: 'Max OR width', step: 0.05, unit: '% spot' },
      { k: 'max_entry_spread_pct', t: 'number', label: 'Max entry spread', step: 0.5, unit: '% prem' },
      { k: 'min_iv_proxy', t: 'number', label: 'Min IV proxy', step: 1, unit: '%' },
      { k: 'max_iv_proxy', t: 'number', label: 'Max IV proxy', step: 1, unit: '%' },
    ]],
  ];
  const openGroups = new Set(store.get('openGroups', ['Opening range & entry', 'Stop-loss', 'Profit target & loss limit', 'Re-entry',
    'Opening range & breakout', 'Confirmation & entry', 'Profit target', 'Structural exit']));

  function renderRail() {
    if (isFL()) { FL().renderRail($('#rail')); return; }
    if (isMO()) { MO().renderRail($('#rail')); return; }
    const c = state.cfg;
    const ctl = d => {
      const v = c[d.k], ch = JSON.stringify(v) !== JSON.stringify(baseCfg()[d.k]) ? ' changed' : '';
      const id = 'p_' + d.k;
      if (d.t === 'range') return `<div class="ctl${ch}"><label for="${id}">${d.label}</label>
        <input type="number" id="${id}n" data-k="${d.k}" data-num="1" value="${v}" min="${d.min}" max="${d.max}" step="${d.step}" aria-label="${d.label} value${d.unit ? ' in ' + d.unit : ''}">
        <input type="range" id="${id}" data-k="${d.k}" data-num="1" value="${v}" min="${d.min}" max="${d.max}" step="${d.step}">
        ${d.unit ? `<span class="hint">${esc(fmtUnit(v, d.unit))}</span>` : ''}</div>`;
      if (d.t === 'select') return `<div class="ctl sel${ch}"><label for="${id}">${d.label}</label><select id="${id}" data-k="${d.k}" ${d.num ? 'data-num="1"' : ''}>
        ${d.opts.map(o => `<option value="${o.v}" ${String(o.v) === String(v) ? 'selected' : ''}>${esc(o.l)}</option>`).join('')}</select>
        ${d.hint ? `<span class="hint">${esc(d.hint)}</span>` : ''}</div>`;
      if (d.t === 'toggle') return `<div class="ctl tog${ch}"><label for="${id}">${d.label}</label><input type="checkbox" id="${id}" data-k="${d.k}" data-bool="1" ${v ? 'checked' : ''}></div>`;
      return `<div class="ctl${ch}"><label for="${id}">${d.label} <span class="hint" style="display:inline">(${d.unit})</span></label><input type="number" id="${id}" data-k="${d.k}" data-num="1" value="${v}" step="${d.step}"></div>`;
    };
    const mine = state.saved.map((s, i) => [s, i]).filter(([s]) => (s.strategy || 'straddle') === state.strategy);
    const savedHtml = mine.length ? mine.map(([s, i]) => `<div class="row" style="justify-content:space-between;margin-top:6px;gap:6px">
        <span class="mono" style="font-size:12px;min-width:0;overflow-wrap:anywhere">${esc(s.name)}</span>
        <span style="display:flex;gap:4px"><button class="btn small" data-load="${i}">Load</button><button class="btn small" data-dup="${i}">Copy</button><button class="btn small" data-del="${i}" aria-label="Delete ${esc(s.name)}">✕</button></span></div>`).join('')
      : '<p class="note" style="margin:6px 0 0">No saved configurations yet.</p>';
    $('#rail').innerHTML = `
      <div class="rail-actions">
        <button class="btn" id="resetCfg" title="Restore every parameter to the baseline rules">${isOrb() ? 'Reset to baseline ORB rules' : 'Reset to original strategy'}</button>
      </div>
      <div class="note" style="margin-bottom:8px">${isOrb() ? 'Strategy 2 parameters. ' : ''}Every change re-runs the simulation. ● marks a parameter that differs from the ${isOrb() ? 'baseline' : 'original'} rules.</div>
      ${state.cfgError ? `<div class="errbox" style="margin-bottom:8px">${esc(state.cfgError)}</div>` : ''}
      ${(isOrb() ? O().GROUPS : GROUPS).map(([g, list]) => `<details class="grp" data-g="${esc(g)}" ${openGroups.has(g) ? 'open' : ''}><summary><h3>${g}</h3></summary>${list.map(ctl).join('')}</details>`).join('')}
      <details class="grp" data-g="Saved" ${openGroups.has('Saved') ? 'open' : ''}><summary><h3>Saved configurations</h3></summary>
        <div class="row" style="margin-top:8px;gap:6px;align-items:center"><input id="saveName" class="mono" placeholder="Name" style="flex:1;min-width:0;background:var(--bg);border:1px solid var(--line-2);padding:4px 6px;border-radius:2px"><button class="btn small" id="saveCfg">Save</button></div>
        ${savedHtml}
        <div class="row" style="margin-top:8px;gap:6px"><button class="btn small" id="exportCfg">Export JSON</button><button class="btn small" id="importCfg">Import JSON</button></div>
        <textarea id="cfgJson" class="out" style="height:90px;margin-top:6px" hidden aria-label="Configuration JSON"></textarea>
        <p class="note" style="margin:6px 0 0">Saved in this browser only.</p>
      </details>`;
  }
  function fmtUnit(v, u) {
    if (u === '₹') return inr(+v) + (state.cfg.lots > 1 ? ` per lot (× ${state.cfg.lots} = ${inr(v * state.cfg.lots)})` : ' per lot');
    if (u === '%') return v + '%';
    return v + ' ' + u;
  }

  let recalcTimer = null;
  function setParam(k, v) {
    const next = Object.assign({}, state.cfg, { [k]: v });
    if (k === 'or_minutes' && next.or_minutes % next.candle_minutes) next.or_minutes = Math.max(next.candle_minutes, Math.round(next.or_minutes / next.candle_minutes) * next.candle_minutes);
    if (k === 'candle_minutes' && next.or_minutes % next.candle_minutes) next.or_minutes = Math.max(v, Math.round(next.or_minutes / v) * v);
    try { state.cfg = mk(next); state.cfgError = null; }
    catch (e) { state.cfgError = e.message; state.cfg = next; }
    if (k === 'symbol') { resetSyn(); state.override = null; }
    state.cfgs[state.strategy] = state.cfg;
    store.set(cfgKey(state.strategy), diffFromOriginal(state.cfg));
    clearTimeout(recalcTimer);
    recalcTimer = setTimeout(() => { renderRail(); renderActive(); }, 60);
  }
  function diffFromOriginal(c, base) { base = base || baseCfg(); const d = {}; for (const k of Object.keys(c)) if (JSON.stringify(c[k]) !== JSON.stringify(base[k])) d[k] = c[k]; return d; }
  function persistCfg() { state.cfgs[state.strategy] = state.cfg; store.set(cfgKey(state.strategy), diffFromOriginal(state.cfg)); }

  $('#rail').addEventListener('input', ev => {
    const el = ev.target;
    if (!el.dataset.k) return;
    let v = el.dataset.bool ? el.checked : el.dataset.num ? parseFloat(el.value) : el.value;
    if (el.dataset.num && !isFinite(v)) return;
    if (el.type === 'range') { const n = $('#p_' + el.dataset.k + 'n'); if (n) n.value = v; }
    setParam(el.dataset.k, v);
  });
  $('#rail').addEventListener('toggle', ev => {
    const d = ev.target.closest && ev.target.closest('details.grp');
    if (!d) return;
    if (d.open) openGroups.add(d.dataset.g); else openGroups.delete(d.dataset.g);
    store.set('openGroups', [...openGroups]);
  }, true);
  $('#rail').addEventListener('click', ev => {
    const b = ev.target.closest('button');
    if (!b) return;
    if (b.id === 'resetCfg') { state.cfg = mk({}); state.cfgError = null; resetSyn(); persistCfg(); renderRail(); renderActive(); }
    if (b.id === 'saveCfg') {
      const name = ($('#saveName').value || '').trim() || 'Config ' + (state.saved.length + 1);
      state.saved.push({ name, strategy: state.strategy, cfg: diffFromOriginal(state.cfg) }); store.set('saved', state.saved); openGroups.add('Saved'); renderRail();
    }
    if (b.dataset.load != null) { try { state.cfg = mk(state.saved[+b.dataset.load].cfg); state.cfgError = null; resetSyn(); } catch (e) { state.cfgError = e.message; } persistCfg(); renderRail(); renderActive(); }
    if (b.dataset.dup != null) { const s = state.saved[+b.dataset.dup]; state.saved.push({ name: s.name + ' (copy)', strategy: s.strategy || 'straddle', cfg: Object.assign({}, s.cfg) }); store.set('saved', state.saved); renderRail(); }
    if (b.dataset.del != null) { state.saved.splice(+b.dataset.del, 1); store.set('saved', state.saved); renderRail(); }
    if (b.id === 'exportCfg') { const ta = $('#cfgJson'); ta.hidden = false; ta.value = JSON.stringify(state.cfg, null, 1); copyText(ta.value, b); }
    if (b.id === 'importCfg') {
      const ta = $('#cfgJson');
      if (ta.hidden || !ta.value.trim()) { ta.hidden = false; ta.value = ''; ta.placeholder = 'Paste a configuration JSON here, then press Import JSON again'; ta.focus(); return; }
      try { state.cfg = mk(Object.assign({}, baseCfg(), JSON.parse(ta.value))); state.cfgError = null; resetSyn(); persistCfg(); }
      catch (e) { state.cfgError = 'Import failed: ' + e.message; }
      renderRail(); renderActive();
    }
  });

  function copyText(text, btn) {
    const done = ok => { if (btn) { const t = btn.textContent; btn.textContent = ok ? 'Copied' : 'Select the text below'; setTimeout(() => { btn.textContent = t; }, 1400); } };
    try { navigator.clipboard.writeText(text).then(() => done(true), () => done(false)); } catch (e) { done(false); }
  }

  // ------------------------------------------------------------------ tabs
  $('#tabs').addEventListener('click', ev => {
    const b = ev.target.closest('button[data-tab]');
    if (!b) return;
    showTab(b.dataset.tab);
  });
  function showTab(tab) {
    state.tab = tab;
    $$('#tabs button').forEach(x => x.setAttribute('aria-selected', String(x.dataset.tab === tab)));
    $$('main > section').forEach(s => { s.hidden = s.dataset.pane !== tab; });
    try { history.replaceState(null, '', '#' + tab); } catch (e) { /* ignore */ }
    renderActive();
  }
  function renderActive() {
    if (isFL()) { FL().render(state.tab); return; }
    if (isMO()) { MO().render(state.tab); return; }
    updateDataTag();
    if (state.tab === 'session') renderSession();
    else if (state.tab === 'backtest') renderBacktest();
    else if (state.tab === 'experiments') renderExperiments();
    else if (state.tab === 'data') renderData();
    else renderRules();
  }
  function updateDataTag() {
    const t = $('#datatag');
    if (state.source === 'csv' && state.csv && state.csv.sample) { t.textContent = 'Synthetic sample via CSV importer, not market data'; t.className = 'datatag'; }
    else if (state.source === 'csv') { t.textContent = 'User CSV data'; t.className = 'datatag csv'; }
    else { t.textContent = 'Illustrative synthetic data, not market history'; t.className = 'datatag'; }
  }

  // ------------------------------------------------------------------ SVG charts
  const charts = new Map();
  const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(entries => {
    for (const en of entries) { const spec = charts.get(en.target); if (spec && Math.abs((spec._w || 0) - en.contentRect.width) > 2) drawChart(en.target, spec); }
  }) : null;

  function chart(el, spec) {
    if (!el) return;
    charts.set(el, spec);
    if (ro) ro.observe(el);
    drawChart(el, spec);
  }

  function niceTicks(lo, hi, n) {
    const span = hi - lo || 1, raw = span / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => span / s <= n) || 10 * mag;
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
    return out;
  }

  function drawChart(el, sp) {
    const W = Math.max(280, el.clientWidth || 600), H = sp.h || 220;
    sp._w = el.clientWidth;
    const m = { l: 8, r: 62, t: 10, b: 22 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const ys = [];
    (sp.series || []).forEach(s => s.pts.forEach(p => { if (p[1] != null && isFinite(p[1])) ys.push(p[1]); }));
    (sp.candles || []).forEach(c => ys.push(c.h, c.l));
    (sp.segs || []).forEach(s => { if (!s.noScale) ys.push(s.y); });
    (sp.markers || []).forEach(k => ys.push(k.y));
    (sp.bars || []).forEach(b => ys.push(b.y, 0));
    if (sp.yInclude) ys.push(...sp.yInclude);
    if (!ys.length) { el.innerHTML = `<div class="empty">${sp.empty || 'No data'}</div>`; return; }
    let y0 = Math.min(...ys), y1 = Math.max(...ys);
    const pad = (y1 - y0) * 0.08 || Math.abs(y1) * 0.01 || 1;
    y0 -= pad; y1 += pad;
    const x0 = sp.x0, x1 = sp.x1;
    const X = x => m.l + (x - x0) / (x1 - x0) * iw;
    const Y = y => m.t + (1 - (y - y0) / (y1 - y0)) * ih;
    const clipId = 'c' + Math.random().toString(36).slice(2, 8);
    let g = `<defs><clipPath id="${clipId}"><rect x="${m.l}" y="${m.t}" width="${iw}" height="${ih}"/></clipPath></defs>`;
    for (const v of niceTicks(y0, y1, sp.yTicks || 5)) {
      g += `<line x1="${m.l}" x2="${m.l + iw}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)" stroke-width="1"/>`;
      g += `<text x="${m.l + iw + 6}" y="${Y(v) + 3.5}" fill="var(--muted)" font-size="10" font-family="var(--font-mono)">${(sp.yfmt || f2)(v)}</text>`;
    }
    const xt = sp.xTicks || defaultXTicks(x0, x1);
    for (const v of xt) {
      g += `<line x1="${X(v)}" x2="${X(v)}" y1="${m.t}" y2="${m.t + ih}" stroke="var(--line)" stroke-width="1"/>`;
      g += `<text x="${X(v)}" y="${H - 6}" fill="var(--muted)" font-size="10" text-anchor="middle" font-family="var(--font-mono)">${(sp.xfmt || T)(v)}</text>`;
    }
    g += `<g clip-path="url(#${clipId})">`;
    (sp.vbands || []).forEach(b => { g += `<rect x="${X(b.x0)}" y="${b.y1 != null ? Y(b.y1) : m.t}" width="${Math.max(0, X(b.x1) - X(b.x0))}" height="${b.y1 != null ? Math.max(0, Y(b.y0) - Y(b.y1)) : ih}" fill="${b.fill}"/>`; });
    if (sp.zero && y0 < 0 && y1 > 0) g += `<line x1="${m.l}" x2="${m.l + iw}" y1="${Y(0)}" y2="${Y(0)}" stroke="var(--line-2)" stroke-width="1"/>`;
    (sp.bars || []).forEach(b => {
      const bw = Math.max(1, (X(b.x + (sp.barW || 1)) - X(b.x)) - 2);
      const top = Math.min(Y(b.y), Y(0)), hh = Math.max(1, Math.abs(Y(b.y) - Y(0)));
      g += `<rect x="${X(b.x) + 1}" y="${top}" width="${bw}" height="${hh}" fill="${b.color}" rx="1"/>`;
    });
    (sp.candles || []).forEach(c => {
      const cx = X(c.t + c.w / 2), bw = Math.max(1.5, (X(c.t + c.w) - X(c.t)) * 0.62);
      const up = c.c >= c.o, col = c.hl ? 'var(--accent)' : up ? 'var(--ink-2)' : 'var(--muted)';
      g += `<line x1="${cx}" x2="${cx}" y1="${Y(c.h)}" y2="${Y(c.l)}" stroke="${col}" stroke-width="1"/>`;
      const top = Y(Math.max(c.o, c.c)), hh = Math.max(1, Math.abs(Y(c.o) - Y(c.c)));
      g += `<rect x="${cx - bw / 2}" y="${top}" width="${bw}" height="${hh}" fill="${up ? 'var(--panel)' : col}" stroke="${col}" stroke-width="1"/>`;
    });
    (sp.segs || []).forEach(s => {
      g += `<line x1="${X(s.x0)}" x2="${X(s.x1)}" y1="${Y(s.y)}" y2="${Y(s.y)}" stroke="${s.color}" stroke-width="${s.w || 1}" ${s.dash ? `stroke-dasharray="${s.dash}"` : ''} opacity="${s.op || 1}"/>`;
    });
    (sp.series || []).forEach(s => {
      let d = '', pen = false;
      s.pts.forEach(p => {
        if (p[1] == null || !isFinite(p[1])) { pen = false; return; }
        d += (pen ? 'L' : 'M') + X(p[0]).toFixed(1) + ' ' + Y(p[1]).toFixed(1);
        pen = true;
      });
      if (s.area) {
        const first = s.pts.find(p => p[1] != null), last = [...s.pts].reverse().find(p => p[1] != null);
        if (first) g += `<path d="${d}L${X(last[0])} ${Y(Math.max(y0, Math.min(0, y1)))}L${X(first[0])} ${Y(Math.max(y0, Math.min(0, y1)))}Z" fill="${s.color}" opacity="0.14"/>`;
      }
      g += `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="${s.w || 2}" stroke-linejoin="round" stroke-linecap="round" ${s.dash ? `stroke-dasharray="${s.dash}"` : ''} opacity="${s.op || 1}"/>`;
    });
    g += '</g>';
    (sp.segs || []).filter(s => s.label).forEach(s => {
      g += `<text x="${Math.min(X(s.x1), m.l + iw) - 3}" y="${Y(s.y) - 3}" fill="var(--ink-2)" font-size="10" text-anchor="end" font-family="var(--font-mono)">${esc(s.label)}</text>`;
    });
    (sp.markers || []).forEach(k => { g += marker(k.shape, X(k.x), Y(k.y), k.color); });
    g += `<line class="xh" x1="0" x2="0" y1="${m.t}" y2="${m.t + ih}" stroke="var(--ink-2)" stroke-width="1" stroke-dasharray="2 2" visibility="hidden"/>`;
    g += `<rect class="hit" x="${m.l}" y="${m.t}" width="${iw}" height="${ih}" fill="transparent"/>`;
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(sp.aria || 'chart')}">${g}</svg><div class="tip" hidden></div>`;
    if (!sp.tip) return;
    const svg = $('svg', el), tip = $('.tip', el), xh = $('.xh', el);
    const move = ev => {
      const r = svg.getBoundingClientRect(), sx = (ev.clientX - r.left) * (W / r.width);
      let xv = x0 + (sx - m.l) / iw * (x1 - x0);
      if (sp.snap && sp.snap.length) xv = sp.snap.reduce((a, b) => (Math.abs(b - xv) < Math.abs(a - xv) ? b : a));
      const html = sp.tip(xv);
      if (!html) { tip.hidden = true; xh.setAttribute('visibility', 'hidden'); return; }
      xh.setAttribute('x1', X(xv)); xh.setAttribute('x2', X(xv)); xh.setAttribute('visibility', 'visible');
      tip.innerHTML = html; tip.hidden = false;
      const px = X(xv) * (r.width / W), tw = tip.offsetWidth;
      tip.style.left = Math.max(0, Math.min(r.width - tw, px + (px > r.width / 2 ? -tw - 12 : 12))) + 'px';
      tip.style.top = '6px';
    };
    svg.addEventListener('pointermove', move);
    svg.addEventListener('pointerdown', move);
    svg.addEventListener('pointerleave', () => { tip.hidden = true; xh.setAttribute('visibility', 'hidden'); });
  }
  function defaultXTicks(x0, x1) {
    const span = x1 - x0, st = span > 240 ? 60 : span > 90 ? 30 : span > 40 ? 10 : 5;
    const out = [];
    for (let v = Math.ceil(x0 / st) * st; v <= x1; v += st) out.push(v);
    return out;
  }
  function marker(shape, x, y, c) {
    const ring = 'stroke="var(--panel)" stroke-width="2"';
    if (shape === 'down') return `<path d="M${x - 6} ${y - 9}L${x + 6} ${y - 9}L${x} ${y - 1}Z" fill="${c}" ${ring}/>`;
    if (shape === 'x') return `<g stroke="var(--panel)" stroke-width="5"><path d="M${x - 5} ${y - 5}L${x + 5} ${y + 5}M${x + 5} ${y - 5}L${x - 5} ${y + 5}"/></g><g stroke="${c}" stroke-width="2.4"><path d="M${x - 5} ${y - 5}L${x + 5} ${y + 5}M${x + 5} ${y - 5}L${x - 5} ${y + 5}"/></g>`;
    if (shape === 'diamond') return `<path d="M${x} ${y - 7}L${x + 6} ${y}L${x} ${y + 7}L${x - 6} ${y}Z" fill="${c}" ${ring}/>`;
    if (shape === 'ring') return `<circle cx="${x}" cy="${y}" r="5" fill="var(--panel)" stroke="${c}" stroke-width="2"/>`;
    if (shape === 'square') return `<rect x="${x - 4.5}" y="${y - 4.5}" width="9" height="9" fill="${c}" ${ring}/>`;
    return `<circle cx="${x}" cy="${y}" r="5" fill="${c}" ${ring}/>`;
  }

  // ------------------------------------------------------------------ session data
  const genCache = new Map();
  function synSession() {
    const key = JSON.stringify(state.syn);
    if (!genCache.has(key)) { if (genCache.size > 30) genCache.clear(); genCache.set(key, E.generate(state.syn, '2099-01-06')); }
    return genCache.get(key);
  }
  function currentSession() {
    if (state.override) return state.override;
    if (state.source === 'csv' && state.csv) return state.csv.sessions.find(s => s.date === state.csvDate) || state.csv.sessions[0];
    return synSession();
  }

  // ------------------------------------------------------------------ SESSION pane
  const SYN_KNOBS = [
    ['rv', 'Realised vol', 2, 40, 0.5, '% ann.'], ['iv', 'Implied vol (ATM)', 5, 40, 0.5, '% ann.'], ['iv_drift', 'IV change by close', -6, 6, 0.5, 'vol pts'],
    ['trend_pct', 'Trend move', -3, 3, 0.05, '% of spot'], ['mean_revert', 'Mean reversion', 0, 0.05, 0.005, ''],
    ['jump_pct', 'Jump size', -3, 3, 0.1, '%'], ['shock_rv_mult', 'Vol shock ×', 1, 5, 0.25, '×'], ['shock_iv_pts', 'IV shock', 0, 15, 0.5, 'vol pts'],
    ['opt_gap_pct', 'Premium gap', 0, 50, 1, '%'], ['spread_pct', 'Bid/ask spread', 0.1, 8, 0.1, '% of premium'],
    ['missing_prob', 'Missing option bars', 0, 0.3, 0.01, 'prob.'], ['dte', 'Days to expiry', 0, 7, 1, 'days'], ['seed', 'Random seed', 1, 500, 1, ''],
  ];

  function renderSession() {
    const pane = $('#pane-session');
    const s = currentSession();
    const cfg = state.cfg;
    let head;
    if (state.override) {
      head = `<div class="card"><div class="card-h"><h2>Session ${esc(state.override.date)}</h2><span class="sp"></span><button class="btn small" id="clearOverride">Back to ${state.source === 'csv' ? 'CSV date picker' : 'scenario builder'}</button></div>
        <p class="note" style="margin:0">Opened from the backtest list. ${state.override.source === 'synthetic' ? 'This is a <b>synthetic</b> session from the illustrative calendar, not a real trading day.' : 'User-supplied data.'}</p></div>`;
    } else if (state.source === 'csv' && state.csv) {
      head = `<div class="card"><div class="card-h"><h2>${state.csv.sample ? 'Synthetic sample (via CSV importer)' : 'Session from your CSV'}</h2><span class="sp"></span>
        <label class="field"><span>Date</span><select id="csvDate">${state.csv.sessions.map(x => `<option ${x.date === s.date ? 'selected' : ''}>${x.date}</option>`).join('')}</select></label>
        <button class="btn small" id="useSyn">Switch to illustrative scenarios</button></div></div>`;
    } else {
      head = `<div class="card"><div class="card-h"><h2>Illustrative scenario</h2>
        <select id="scen" class="mono" aria-label="Scenario" style="max-width:100%;min-width:0;background:var(--bg);border:1px solid var(--line-2);padding:4px 6px;border-radius:2px">${Object.entries(scenList()).map(([k, v], i) => `<option value="${k}" ${k === state.scenario ? 'selected' : ''}>${i + 1}. ${esc(v.label)}</option>`).join('')}</select>
        <span class="sp"></span><button class="btn small" id="newSeed">New random path</button><button class="btn small" id="resetScen">Reset scenario</button></div>
        <div class="warnbox" style="margin-bottom:10px">Synthetic session from a Black-Scholes model on a simulated path. It shows how the rules react; it is not NIFTY or BANK NIFTY history and implies nothing about real performance. Prices, lot size (${state.syn.lot_size}) and strike step (${state.syn.strike_step}) are illustrative.</div>
        <details ${store.get('knobsOpen', false) ? 'open' : ''} id="knobs"><summary class="note" style="cursor:pointer">Market model controls (volatility, trend, jumps, liquidity)</summary>
        <div class="grid3" style="gap:4px 18px;margin-top:6px">${SYN_KNOBS.map(([k, l, mn, mx, st, u]) => `<div class="ctl"><label for="s_${k}">${l}</label><input type="number" id="s_${k}n" data-s="${k}" value="${state.syn[k]}" min="${mn}" max="${mx}" step="${st}" aria-label="${l}"><input type="range" id="s_${k}" data-s="${k}" value="${state.syn[k]}" min="${mn}" max="${mx}" step="${st}">${u ? `<span class="hint">${u}</span>` : ''}</div>`).join('')}</div>
        <p class="note">Jumps and shocks only apply at their scenario's time (${['jump_time', 'shock_time', 'opt_gap_time'].map(k => state.syn[k] ? k.replace('_time', '') + ' ' + state.syn[k] : null).filter(Boolean).join(', ') || 'none in this scenario'}). ${isOrb() ? 'A long option needs the index to move further than time decay and any fall in implied vol take away, so try a lower IV change or a stronger trend.' : 'Implied vol above realised vol is the variance premium a short straddle earns, so try setting them equal.'}</p></details></div>`;
    }
    if (state.cfgError) { pane.innerHTML = head + `<div class="errbox">Parameters are invalid: ${esc(state.cfgError)}. Fix the highlighted control to resume the simulation.</div>`; bindSessionHead(); return; }
    if (isOrb()) { O().sessionBody(pane, s, head); bindSessionHead(); return; }
    let r;
    try { r = E.simulate(s, cfg); } catch (e) { pane.innerHTML = head + `<div class="errbox">Simulation error: ${esc(e.message)}</div>`; bindSessionHead(); return; }
    state.lastResult = r;
    const traded = r.status === 'traded';
    const legsCE = traded ? r.legs.filter(l => l.side === 'CE') : [], legsPE = traded ? r.legs.filter(l => l.side === 'PE') : [];
    const init = traded ? r.legs.filter(l => l.kind === 'initial') : [];
    const tgt = cfg.target_mode === 'none' ? null : cfg.target_basis === 'absolute' ? cfg.target_per_lot * cfg.lots : (traded ? cfg.target_pct / 100 * r.initial_premium * r.qty : null);

    const statusPill = r.status === 'traded' ? `<span class="pill tgt">traded</span>` : r.status === 'no_entry' ? `<span class="pill">no entry</span>` : r.status === 'filtered' ? `<span class="pill">filtered</span>` : `<span class="pill stop">excluded</span>`;
    const overview = `<div class="card"><div class="card-h"><h2>Strategy overview</h2>${statusPill}<span class="note">${esc(s.date)} · ${esc(s.symbol)} · ${s.source === 'synthetic' ? 'synthetic' : 'user CSV'} · ${s.bar_minutes}-min data</span></div>
      <dl class="kv">
        ${kv('Entry time', r.decision_t != null ? T(r.decision_t) : '—')}
        ${kv('Opening range', r.or_high != null ? `${f2(r.or_low)} – ${f2(r.or_high)}` : '—')}
        ${kv('Entry candle', r.check_candle ? `${T(r.check_candle.t)}–${T(r.check_candle.t + cfg.candle_minutes)}` : '—')}
        ${kv('Condition', `${cfg.entry_condition} → ${r.status === 'no_entry' ? 'failed' : r.status === 'traded' || r.status === 'filtered' ? 'passed' : 'n/a'}`)}
        ${kv('Spot at entry', f2(r.spot_at_entry))}
        ${kv('ATM strike / expiry', r.atm != null ? `${r.atm} / ${r.expiry}` : '—')}${r.ce_strike != null && r.ce_strike !== r.atm ? kv('Strikes sold', `CE ${r.ce_strike} / PE ${r.pe_strike}`) : ''}
        ${kv('Call / put sold', init.length ? `${f2(init.find(l => l.side === 'CE').entry_px)} / ${f2(init.find(l => l.side === 'PE').entry_px)}` : '—')}
        ${kv('Quantity', traded ? `${r.qty} (${cfg.lots} × ${r.lot_size})` : '—')}
        ${kv('Premium collected', traded ? inr(r.initial_premium * r.qty) : '—')}
        ${kv('Stop-loss', `${cfg.sl_pct}% ${cfg.stop_type === 'leg' ? 'per leg' : 'combined'}`)}
        ${kv('Profit target', cfg.target_mode === 'none' ? 'none' : `${inr(tgt)} · ${cfg.target_mode === 'strategy' ? 'strategy' : 'initial legs'}`)}
        ${kv('Re-entry', cfg.reentry_enabled && cfg.stop_type === 'leg' ? `≤ ${cfg.max_reentries_per_side}/side · ${cfg.reentry_trigger === 'on_stop' ? 'after stop' : 'opp ≤ ' + cfg.opposite_decay_pct + '%'}` : 'off')}
        ${kv('EOD exit', cfg.exit_time)}
        ${kv('IV proxy at entry', r.iv_proxy != null && isFinite(r.iv_proxy) ? f1(r.iv_proxy) + '%' : '—')}
        ${kv('Margin', state.margin ? inr(state.margin * cfg.lots) + ' (your input)' : 'not available')}
      </dl>${!traded ? `<p class="note" style="margin:8px 0 0"><b>${r.status === 'no_entry' ? 'No trade today' : 'Not simulated'}:</b> ${esc(r.reason || '')}</p>` : ''}</div>`;

    const reached = {
      or: r.or_high != null, check: r.status !== 'excluded' || r.check_candle, pass: ['traded', 'filtered'].includes(r.status),
      straddle: traded, stops: traded && r.stops > 0, re: traded && r.reentries > 0, exit: traded,
    };
    const flow = `<div class="card"><div class="card-h"><h2>Rule sequence</h2><span class="note">Highlighted steps happened in this session</span></div><div class="flow">
      ${step('1 · Opening range', r.or_high != null ? `${T(E.hm(cfg.session_open))}–${T(E.hm(cfg.session_open) + cfg.or_minutes)}` : 'incomplete', reached.or)}
      ${step('2 · Entry check', r.status === 'no_entry' ? 'failed' : r.status === 'filtered' ? 'passed, then filtered' : reached.pass ? 'passed' : '—', reached.pass, r.status === 'no_entry' || r.status === 'filtered')}
      ${step(r.ce_strike != null && r.ce_strike !== r.atm ? '3 · Strangle' : '3 · ATM straddle', traded ? (r.ce_strike != null && r.ce_strike !== r.atm ? `sold ${r.ce_strike} CE + ${r.pe_strike} PE` : `sold ${r.atm} CE + PE`) : 'not opened', reached.straddle)}
      ${step('4 · Stop monitoring', traded ? `${r.stops} stop${r.stops === 1 ? '' : 's'}` : '—', reached.stops)}
      ${step('5 · Re-entry', traded ? `${r.reentries} replacement${r.reentries === 1 ? '' : 's'}` : '—', reached.re)}
      ${step('6 · Exit', traded ? r.exit_reason.replace('_', ' ') : '—', reached.exit)}
      </div></div>`;

    const undCard = `<div class="card"><div class="card-h"><h2>Underlying index</h2><span class="note">${cfg.candle_minutes}-min candles</span><span class="sp"></span>
      <div class="seg" role="group" aria-label="Chart type">${segBtn('und', 'candle', 'Candles')}${segBtn('und', 'line', 'Line')}</div>
      <div class="seg" role="group" aria-label="Range">${segBtn('range', 'full', 'Full session')}${segBtn('range', 'or', 'Opening range')}</div></div>
      <div class="legend"><span><i style="background:var(--ink-2)"></i>index</span><span><i class="d" style="color:var(--accent)"></i>OR high / low</span><span><i class="m" style="background:var(--accent)"></i>entry</span><span><i class="m" style="background:var(--bad)"></i>stop</span><span><i class="m" style="background:var(--reentry)"></i>re-entry</span><span><i class="m" style="background:var(--ink)"></i>final exit</span></div>
      <div class="chart" id="chUnd"></div></div>`;
    const premCards = `<div class="grid2">
      <div class="card"><div class="card-h"><h2>Call premium</h2><span class="note">option price, not index</span></div>${premLegend('var(--call)')}<div class="chart" id="chCE"></div></div>
      <div class="card"><div class="card-h"><h2>Put premium</h2><span class="note">option price, not index</span></div>${premLegend('var(--put)')}<div class="chart" id="chPE"></div></div></div>
      <div class="grid2">
      <div class="card"><div class="card-h"><h2>Initial straddle premium</h2><span class="note">ATM call + put</span></div><div class="legend"><span><i style="background:var(--comb)"></i>call + put</span><span><i class="d" style="color:var(--ink-2)"></i>entry premium</span>${cfg.stop_type === 'combined' ? '<span><i class="d" style="color:var(--bad)"></i>combined stop</span>' : ''}</div><div class="chart" id="chComb"></div></div>
      <div class="card"><div class="card-h"><h2>Strategy P&amp;L</h2><span class="note">net of costs, marked at bar close</span></div><div class="legend"><span><i style="background:var(--comb)"></i>net</span><span><i class="d" style="color:var(--ink-2)"></i>gross</span>${tgt ? '<span><i class="d" style="color:var(--good)"></i>target</span>' : ''}${cfg.max_loss_per_lot ? '<span><i class="d" style="color:var(--bad)"></i>loss limit</span>' : ''}</div><div class="chart" id="chPnl"></div></div></div>`;

    const risk = traded ? `<div class="card"><div class="card-h"><h2>P&amp;L and risk</h2></div><dl class="kv">
      ${kv('Premium collected (all legs)', inr(r.premium_collected))}
      ${kv('Realised P&L (gross)', `<span class="${sgn(r.gross)}">${inr(r.gross)}</span>`)}
      ${kv('Unrealised at close', '₹0 (all legs closed)')}
      ${kv('Transaction costs', inr(r.costs))}
      ${kv('Net P&L', `<span class="${sgn(r.net)}">${inr(r.net)}</span>`)}
      ${kv('Initial straddle net', `<span class="${sgn(r.by_kind.initial.net)}">${inr(r.by_kind.initial.net)}</span>`)}
      ${kv('Replacement legs net', `<span class="${sgn(r.by_kind.reentry.net)}">${inr(r.by_kind.reentry.net)}</span>`)}
      ${kv('Worst intraday MTM', `<span class="neg">${inr(r.mae)}</span>`)}
      ${kv('Best intraday MTM', inr(r.mfe))}
      ${kv('Margin requirement', `<label class="mono" style="display:flex;gap:4px;align-items:center">₹<input id="marginIn" type="number" min="0" step="1000" value="${state.margin || ''}" placeholder="per lot" style="width:100%;background:var(--bg);border:1px solid var(--line-2);padding:1px 4px"></label>`)}
      ${kv('Maximum possible loss', '<span class="neg">Not bounded</span>')}
      </dl><p class="note" style="margin:8px 0 0">Margin is what the broker blocks, not the amount at risk. No reliable historical SPAN data is available here, so enter your broker's figure if you want return on margin. The short call's loss has no upper limit. A stop is a trigger, not a guaranteed price.</p></div>` : '';

    const timeline = `<div class="card"><div class="card-h"><h2>Trade timeline</h2><span class="sp"></span>${traded ? '<button class="btn small" id="copyFills">Copy trade log CSV</button>' : ''}</div>
      ${traded ? `<div class="tbl-wrap"><table id="tl"><thead><tr><th>Time</th><th>Event</th><th>Instrument</th><th>Action</th><th class="r">Price</th><th class="r">Qty</th><th class="r">Stop</th><th>Reason</th><th class="r">Gross P&amp;L</th><th class="r">Costs</th><th class="r">Net P&amp;L</th></tr></thead><tbody>${timelineRows(r)}</tbody></table></div>
      <p class="note" style="margin:6px 0 0">P&amp;L is shown on the closing fill of each leg. Click a row for its cost breakdown. Stop fills happen inside the bar that starts at the time shown.</p>` : `<div class="empty">No orders. ${esc(r.reason || '')}</div>`}</div>`;

    const comm = `<div class="card"><div class="card-h"><h2>Research commentary</h2><span class="note">generated from this run</span></div><div class="comm">${E.commentary(r, cfg).map(([a, b]) => `<div>${esc(a)}</div><div>${esc(b)}</div>`).join('')}</div></div>`;

    pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">${head}${overview}${flow}${undCard}${premCards}${risk}${timeline}${comm}</div>`;
    bindSessionHead();

    // underlying chart
    const open = E.hm(cfg.session_open);
    const candles = E.resample(s, cfg.candle_minutes, open);
    const xr = state.view.range === 'or' ? [open, open + cfg.or_minutes + cfg.candle_minutes * 4] : [open, 930];
    const vis = candles.filter(c => c.t >= xr[0] && c.t < xr[1]);
    const und = s.und;
    const uAt = t => { const i = s.times.indexOf(t); return i >= 0 ? und.c[i] : null; };
    const uBefore = t => { let best = null; s.times.forEach((x, i) => { if (x + s.bar_minutes <= t + 1e-9 && und.c[i] != null) best = und.c[i]; }); return best; };
    const mk = [];
    if (traded) {
      mk.push({ x: r.decision_t, y: r.spot_at_entry, shape: 'down', color: 'var(--accent)' });
      r.fills.forEach(f => {
        const y = uBefore(f.t + (f.intrabar ? s.bar_minutes : 0)) || r.spot_at_entry;
        if (f.reason === 'stop') mk.push({ x: f.t + s.bar_minutes / 2, y, shape: 'x', color: 'var(--bad)' });
        else if (f.reason === 're-entry') mk.push({ x: f.t, y, shape: 'diamond', color: 'var(--reentry)' });
        else if (f.action === 'BUY') mk.push({ x: f.t, y, shape: 'square', color: 'var(--ink)' });
      });
    }
    const orLines = r.or_high != null ? [
      { x0: open, x1: xr[1], y: r.or_high, color: 'var(--accent)', dash: '4 3', label: 'OR high ' + f2(r.or_high) },
      { x0: open, x1: xr[1], y: r.or_low, color: 'var(--accent)', dash: '4 3', label: 'OR low ' + f2(r.or_low) }] : [];
    chart($('#chUnd'), {
      h: state.view.range === 'or' ? 260 : 300, x0: xr[0], x1: xr[1], aria: 'Underlying index chart',
      candles: state.view.und === 'candle' ? vis.map(c => Object.assign({ w: cfg.candle_minutes, hl: r.check_candle && c.t === r.check_candle.t }, c)) : null,
      series: state.view.und === 'line' ? [{ pts: s.times.filter(t => t >= xr[0] && t < xr[1]).map(t => [t + s.bar_minutes, uAt(t)]), color: 'var(--ink-2)', w: 1.5 }] : [],
      vbands: r.or_high != null ? [{ x0: open, x1: open + cfg.or_minutes, y0: r.or_low, y1: r.or_high, fill: 'rgba(212,165,72,0.08)' },
        r.check_candle ? { x0: r.check_candle.t, x1: r.check_candle.t + cfg.candle_minutes, fill: 'rgba(212,165,72,0.10)' } : null].filter(Boolean) : [],
      segs: orLines, markers: mk.filter(k => k.x >= xr[0] && k.x <= xr[1]),
      snap: vis.map(c => c.t + cfg.candle_minutes / 2),
      tip: x => {
        const c = vis.find(cc => Math.abs(cc.t + cfg.candle_minutes / 2 - x) < 1e-6);
        if (!c) return null;
        const evs = (r.events || []).filter(e => e.t >= c.t && e.t < c.t + cfg.candle_minutes).map(e => '· ' + esc(e.text));
        return `<b>${T(c.t)}–${T(c.t + cfg.candle_minutes)}</b><br>O ${f2(c.o)}  H ${f2(c.h)}<br>L ${f2(c.l)}  C ${f2(c.c)}${r.check_candle && c.t === r.check_candle.t ? '<br><span style="color:var(--accent)">entry-check candle</span>' : ''}${evs.length ? '<br>' + evs.join('<br>') : ''}`;
      },
    });

    // premium charts
    const ex = traded ? s.expiries.find(e => e.expiry === r.expiry) : null;
    premChart($('#chCE'), s, r, ex, legsCE, 'var(--call)', 'CE');
    premChart($('#chPE'), s, r, ex, legsPE, 'var(--put)', 'PE');
    if (traded) {
      const ce = ex.contracts['CE:' + (r.ce_strike != null ? r.ce_strike : r.atm)], pe = ex.contracts['PE:' + (r.pe_strike != null ? r.pe_strike : r.atm)];
      const pts = s.times.map((t, i) => [t + s.bar_minutes, ce.c[i] != null && pe.c[i] != null ? ce.c[i] + pe.c[i] : null]).filter(p => p[0] > r.decision_t - 30);
      chart($('#chComb'), {
        h: 200, x0: r.decision_t - 30, x1: 930, aria: 'Initial straddle premium', series: [{ pts, color: 'var(--comb)' }],
        segs: [{ x0: r.decision_t, x1: 930, y: r.initial_premium, color: 'var(--ink-2)', dash: '4 3', label: 'entry ' + f2(r.initial_premium) }]
          .concat(cfg.stop_type === 'combined' ? [{ x0: r.decision_t, x1: 930, y: r.initial_premium * (1 + cfg.sl_pct / 100), color: 'var(--bad)', dash: '4 3', label: 'stop ' + f2(r.initial_premium * (1 + cfg.sl_pct / 100)) }] : []),
        snap: pts.map(p => p[0]), tip: x => { const p = pts.find(q => q[0] === x); return p && p[1] != null ? `<b>${T(x)}</b><br>CE+PE ${f2(p[1])}<br>vs entry ${f2(p[1] - r.initial_premium)}` : null; },
      });
      const mt = r.mtm;
      const yInc = [0]; if (tgt) yInc.push(tgt); if (cfg.max_loss_per_lot) yInc.push(-cfg.max_loss_per_lot * cfg.lots);
      chart($('#chPnl'), {
        h: 200, x0: r.decision_t - 5, x1: Math.max(r.decision_t + 30, mt.length ? mt[mt.length - 1].t + 5 : 930), aria: 'Strategy P&L', zero: true, yInclude: yInc, yfmt: v => (Math.abs(v) >= 1000 ? (v / 1000).toFixed(1) + 'k' : v.toFixed(0)),
        series: [{ pts: mt.map(m => [m.t, m.gross]), color: 'var(--ink-2)', w: 1.2, dash: '3 3' }, { pts: mt.map(m => [m.t, m.net]), color: 'var(--comb)', area: true }],
        segs: [tgt ? { x0: r.decision_t, x1: 930, y: tgt, color: 'var(--good)', dash: '4 3', label: 'target ' + inr(tgt) } : null,
          cfg.max_loss_per_lot ? { x0: r.decision_t, x1: 930, y: -cfg.max_loss_per_lot * cfg.lots, color: 'var(--bad)', dash: '4 3', label: 'loss limit' } : null].filter(Boolean),
        snap: mt.map(m => m.t), tip: x => { const m = mt.find(q => q.t === x); return m ? `<b>${T(x)}</b><br>net ${inr(m.net)}<br>gross ${inr(m.gross)}<br>realised ${inr(m.realized)}<br>unrealised ${inr(m.unrealized)}` : null; },
      });
    } else {
      $('#chComb').innerHTML = '<div class="empty">No position, so there is no straddle premium to track.</div>';
      $('#chPnl').innerHTML = '<div class="empty">No position, P&amp;L is zero.</div>';
    }
    if (traded) {
      $('#copyFills').addEventListener('click', ev => copyText(fillsCSV([r]), ev.target));
      $('#tl').addEventListener('click', ev => {
        const tr = ev.target.closest('tr.clickable');
        if (!tr) return;
        const nx = tr.nextElementSibling;
        if (nx && nx.classList.contains('detail')) nx.hidden = !nx.hidden;
      });
      const mi = $('#marginIn');
      if (mi) mi.addEventListener('change', () => { const v = parseFloat(mi.value); state.margin = isFinite(v) && v > 0 ? v : null; store.set('margin', state.margin); renderSession(); });
    }
  }
  function kv(k, v) { return `<div><dt>${k}</dt><dd>${v}</dd></div>`; }
  function step(t, d, on, fail) { return `<div class="st ${on ? 'on' : ''} ${fail ? 'fail' : ''}"><b>${t}</b>${esc(d)}</div>`; }
  function segBtn(k, v, l) { return `<button data-view="${k}" data-v="${v}" aria-pressed="${state.view[k] === v}">${l}</button>`; }
  function premLegend(c) {
    return `<div class="legend"><span><i style="background:${c}"></i>initial leg</span><span><i style="background:var(--reentry)"></i>replacement</span><span><i class="d" style="color:var(--bad)"></i>stop level</span><span><i class="m" style="background:var(--accent)"></i>sell</span><span><i class="m" style="background:var(--bad)"></i>stop fill</span><span><i class="m" style="background:var(--ink)"></i>exit</span><span><i class="m" style="background:var(--panel);border:2px solid var(--reentry)"></i>re-entry threshold</span></div>`;
  }

  function premChart(el, s, r, ex, legs, color, side) {
    if (!legs.length) { el.innerHTML = `<div class="empty">${r.status === 'traded' ? 'No ' + side + ' leg.' : 'No position opened.'}</div>`; return; }
    const keys = [...new Set(legs.map(l => l.key))];
    const x0 = r.decision_t - 30;
    const series = [], segs = [], mk = [];
    keys.forEach(k => {
      const con = ex.contracts[k], kl = legs.filter(l => l.key === k), isRe = kl.every(l => l.kind === 'reentry');
      const c = isRe ? 'var(--reentry)' : color;
      const pts = s.times.map((t, i) => [t + s.bar_minutes, con.c[i]]).filter(p => p[0] > x0);
      series.push({ pts, color: c, w: 1, op: 0.35 });
      kl.forEach(l => {
        const end = l.exit_t != null ? l.exit_t + (l.exit_reason === 'stop' ? s.bar_minutes : 0) : 930;
        series.push({ pts: pts.filter(p => p[0] >= l.entry_t && p[0] <= end), color: c, w: 2 });
        segs.push({ x0: l.entry_t, x1: end, y: l.stop, color: 'var(--bad)', dash: '4 3', label: 'stop ' + f2(l.stop) });
        segs.push({ x0: l.entry_t, x1: end, y: l.entry_px, color: c, dash: '1 3', w: 1 });
        mk.push({ x: l.entry_t, y: l.entry_px, shape: 'down', color: 'var(--accent)' });
        if (l.threshold != null) mk.push({ x: l.entry_t - s.bar_minutes, y: l.threshold, shape: 'ring', color: 'var(--reentry)' });
        if (l.exit_px != null) mk.push({ x: end, y: l.exit_px, shape: l.exit_reason === 'stop' ? 'x' : 'square', color: l.exit_reason === 'stop' ? 'var(--bad)' : 'var(--ink)' });
      });
    });
    const snap = s.times.map(t => t + s.bar_minutes).filter(t => t > x0);
    chart(el, {
      h: 230, x0, x1: 930, series, segs, markers: mk, snap, aria: side + ' premium chart', yInclude: [0],
      tip: x => {
        const i = s.times.indexOf(x - s.bar_minutes);
        if (i < 0) return null;
        const rows = keys.map(k => { const c = ex.contracts[k]; return `${k.replace(':', ' ')}  ${c.c[i] == null ? 'no data' : `O ${f2(c.o[i])} H ${f2(c.h[i])} L ${f2(c.l[i])} C ${f2(c.c[i])}`}`; });
        const evs = r.fills.filter(f => f.side === side && f.t === x - s.bar_minutes).map(f => `· ${f.action} ${f.strike} @ ${f2(f.px)} (${f.reason})`);
        return `<b>bar ${T(x - s.bar_minutes)}–${T(x)}</b><br>${rows.join('<br>')}${evs.length ? '<br>' + evs.join('<br>') : ''}`;
      },
    });
  }

  function timelineRows(r) {
    const rows = [];
    const legById = Object.fromEntries(r.legs.map(l => [l.id, l]));
    const items = r.fills.map(f => ({ t: f.t, f })).concat(r.events.filter(e => ['entry_check', 'reentry_signal', 'target', 'max_loss', 'combined_stop', 'cancel'].includes(e.kind)).map(e => ({ t: e.t, e })));
    items.sort((a, b) => a.t - b.t || (a.e ? -1 : 0) - (b.e ? -1 : 0));
    for (const it of items) {
      if (it.e) {
        const cls = it.e.kind === 'reentry_signal' ? 'ev-reentry' : it.e.kind === 'entry_check' ? 'ev-entry' : 'ev-exit';
        rows.push(`<tr class="${cls}"><td>${T(it.t)}</td><td><span class="pill ${it.e.kind === 'reentry_signal' ? 're' : it.e.kind === 'target' ? 'tgt' : ''}">${it.e.kind.replace('_', ' ')}</span></td><td colspan="9" style="white-space:normal;color:var(--ink-2)">${esc(it.e.text)}</td></tr>`);
        continue;
      }
      const f = it.f, l = legById[f.leg];
      const closing = f.action === 'BUY';
      const kind = f.reason === 'stop' ? ['stop', 'stop'] : f.reason === 're-entry' ? ['re', 're-entry'] : f.reason === 'entry' ? ['', 'entry'] : f.reason === 'target' ? ['tgt', 'target exit'] : ['eod', f.reason.replace('_', ' ') + ' exit'];
      const cls = f.reason === 'stop' ? 'ev-stop' : f.reason === 're-entry' ? 'ev-reentry' : f.reason === 'entry' ? 'ev-entry' : 'ev-exit';
      rows.push(`<tr class="clickable ${cls}"><td>${T(f.t)}${f.intrabar ? '<span style="color:var(--muted)">*</span>' : ''}</td><td><span class="pill ${kind[0]}">${kind[1]}</span></td>
        <td>${f.side} ${f.strike} · ${f.expiry}</td><td>${f.action === 'SELL' ? 'Sell' : 'Buy'}</td><td class="r">${f2(f.px)}</td><td class="r">${f.qty}</td><td class="r">${f2(f.stop)}</td>
        <td>${l.kind === 'initial' ? 'initial leg' : 'replacement #' + l.n}</td>
        <td class="r ${closing ? sgn(l.gross) : ''}">${closing ? inr(l.gross) : ''}</td><td class="r">${inr(f.cost, 2)}</td><td class="r ${closing ? sgn(l.net) : ''}">${closing ? inr(l.net) : ''}</td></tr>
        <tr class="detail" hidden><td colspan="11">Brokerage ${inr(f.costs.brokerage, 2)} · STT ${inr(f.costs.stt, 2)} · exchange ${inr(f.costs.exchange, 2)} · SEBI ${inr(f.costs.sebi, 2)} · stamp ${inr(f.costs.stamp, 2)} · GST ${inr(f.costs.gst, 2)}${closing ? ` · leg held ${l.exit_t - l.entry_t} min, sold ${f2(l.entry_px)} → bought ${f2(l.exit_px)}, total leg costs ${inr(l.cost, 2)}` : ''}${f.intrabar ? ' · filled inside the bar (stop)' : ''}</td></tr>`);
    }
    return rows.join('');
  }

  function bindSessionHead() {
    const p = $('#pane-session');
    const sc = $('#scen', p);
    if (sc) sc.addEventListener('change', () => { state.scenario = sc.value; state.scenarios[state.strategy] = sc.value; resetSyn(); renderSession(); });
    const ns = $('#newSeed', p);
    if (ns) ns.addEventListener('click', () => { state.syn.seed = 1 + Math.floor(Math.random() * 500); renderSession(); });
    const rs = $('#resetScen', p);
    if (rs) rs.addEventListener('click', () => { resetSyn(); renderSession(); });
    const kn = $('#knobs', p);
    if (kn) {
      kn.addEventListener('toggle', () => store.set('knobsOpen', kn.open));
      let tmr;
      kn.addEventListener('input', ev => {
        const el = ev.target;
        if (!el.dataset.s) return;
        const v = parseFloat(el.value);
        if (!isFinite(v)) return;
        state.syn[el.dataset.s] = el.dataset.s === 'seed' || el.dataset.s === 'dte' ? Math.round(v) : v;
        const twin = el.type === 'range' ? $('#s_' + el.dataset.s + 'n') : $('#s_' + el.dataset.s);
        if (twin) twin.value = v;
        clearTimeout(tmr);
        tmr = setTimeout(() => { const y = window.scrollY; renderSession(); window.scrollTo(0, y); const k = $('#' + el.id); if (k) k.focus(); }, 120);
      });
    }
    const cd = $('#csvDate', p);
    if (cd) cd.addEventListener('change', () => { state.csvDate = cd.value; renderSession(); });
    const us = $('#useSyn', p);
    if (us) us.addEventListener('click', () => { state.source = 'synthetic'; state.override = null; state.bt.result = null; renderActive(); });
    const co = $('#clearOverride', p);
    if (co) co.addEventListener('click', () => { state.override = null; renderSession(); });
    $$('[data-view]', p).forEach(b => b.addEventListener('click', () => { state.view[b.dataset.view] = b.dataset.v; renderSession(); }));
  }

  // ------------------------------------------------------------------ BACKTEST pane
  const calCache = new Map();
  function btSessions() {
    if (state.source === 'csv' && state.csv) {
      let ss = state.csv.sessions.filter(s => (!state.bt.from || s.date >= state.bt.from) && (!state.bt.to || s.date <= state.bt.to));
      if (state.bt.dayType !== 'all') ss = ss.filter(s => s.expiries.some(e => e.expiry === s.date) === (state.bt.dayType === 'expiry'));
      if (state.bt.direction !== 'all') ss = ss.filter(s => E.regimeTags(s).direction === state.bt.direction);
      if (state.bt.vol !== 'all') {
        const vols = state.csv.sessions.map(s => E.regimeTags(s).realised_vol_pct || 0).sort((a, b) => a - b);
        const med = vols[Math.floor(vols.length / 2)] || 0;
        ss = ss.filter(s => ((E.regimeTags(s).realised_vol_pct || 0) >= med) === (state.bt.vol === 'high'));
      }
      return ss;
    }
    const sym = SYMBOLS[state.cfg.symbol] || SYMBOLS.NIFTY;
    const key = JSON.stringify([state.bt.nDays, state.bt.seed, state.bt.rv, state.bt.iv, state.cfg.symbol]);
    if (!calCache.has(key)) { calCache.clear(); calCache.set(key, E.syntheticCalendar(state.bt.nDays, Object.assign({}, sym, { symbol: state.cfg.symbol, rv: state.bt.rv, iv: state.bt.iv }), state.bt.seed)); }
    let ss = calCache.get(key);
    if (state.bt.dayType !== 'all') ss = ss.filter(s => s.expiries.some(e => e.expiry === s.date) === (state.bt.dayType === 'expiry'));
    if (state.bt.direction !== 'all') ss = ss.filter(s => E.regimeTags(s).direction === state.bt.direction);
    return ss;
  }

  function logRun(label, cfg, n) {
    state.runLog.unshift({ at: new Date().toLocaleTimeString(), strategy: isOrb() ? 'ORB' : 'Straddle', label, hash: E.hashConfig(cfg), source: state.source, sessions: n, changes: Object.keys(diffFromOriginal(cfg)).join(', ') || (isOrb() ? '(baseline rules)' : '(original rules)') });
    if (state.runLog.length > 300) state.runLog.pop();
  }

  function renderBacktest() {
    const pane = $('#pane-backtest');
    const b = state.bt;
    const isCsv = state.source === 'csv' && state.csv;
    const datasetCtl = isCsv ? `
      <label class="field"><span>From</span><input type="date" id="btFrom" value="${b.from}"></label>
      <label class="field"><span>To</span><input type="date" id="btTo" value="${b.to}"></label>
      <label class="field"><span>Volatility (ex-post)</span><select id="btVol">${['all', 'high', 'low'].map(v => `<option ${b.vol === v ? 'selected' : ''}>${v}</option>`).join('')}</select></label>`
      : `
      <label class="field"><span>Synthetic sessions</span><input type="number" id="btN" min="20" max="400" step="10" value="${b.nDays}"></label>
      <label class="field"><span>Base realised vol %</span><input type="number" id="btRv" min="3" max="40" step="0.5" value="${b.rv}"></label>
      <label class="field"><span>Implied vol %</span><input type="number" id="btIv" min="3" max="40" step="0.5" value="${b.iv}"></label>
      <label class="field"><span>Seed</span><input type="number" id="btSeed" min="1" max="99999" step="1" value="${b.seed}"></label>`;
    pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">
      <div class="card"><div class="card-h"><h2>Backtest dataset</h2><span class="note">${isCsv ? `${state.csv.sessions.length} sessions loaded from your CSV` : 'No historical data is loaded, so this runs on a synthetic calendar'}</span></div>
      ${isCsv ? '' : `<div class="warnbox" style="margin-bottom:10px"><b>Synthetic calendar, not a historical backtest.</b> Every session is simulated from the model below with a random mix of range, trend, volatility-shock and jump days. The result mostly reflects one assumption: how far implied vol sits above realised vol. Load real intraday option data on the Data tab to test the actual market.</div>`}
      <div class="row">${datasetCtl}
        <label class="field"><span>Day type</span><select id="btDay">${[['all', 'all'], ['expiry', 'expiry days'], ['non_expiry', 'non-expiry']].map(([v, l]) => `<option value="${v}" ${b.dayType === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label class="field"><span>Market direction (ex-post)</span><select id="btDir">${['all', 'bullish', 'bearish', 'range-bound'].map(v => `<option ${b.direction === v ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
        <button class="btn primary" id="btRun">${b.busy ? 'Running…' : 'Run backtest'}</button></div>
      <p class="note" style="margin:8px 0 0">Direction and volatility segments are labelled after the fact from the whole day's prices. They are for slicing results only and are never used to decide a trade.</p></div>
      <div id="btOut">${b.result ? '' : '<div class="empty">Run the backtest to see eligible sessions, performance, risk and trade logs. It uses the parameters in the left rail.</div>'}</div></div>`;
    const bind = (id, k, num) => { const el = $('#' + id, pane); if (el) el.addEventListener('change', () => { state.bt[k] = num ? parseFloat(el.value) : el.value; }); };
    bind('btN', 'nDays', 1); bind('btRv', 'rv', 1); bind('btIv', 'iv', 1); bind('btSeed', 'seed', 1); bind('btFrom', 'from'); bind('btTo', 'to'); bind('btDay', 'dayType'); bind('btDir', 'direction'); bind('btVol', 'vol');
    $('#btRun', pane).addEventListener('click', () => runBacktest());
    if (b.result) renderBtOut(b.result);
  }

  function runBacktest(then) {
    if (state.cfgError) { $('#btOut').innerHTML = `<div class="errbox">Fix the parameter error first: ${esc(state.cfgError)}</div>`; return; }
    state.bt.busy = true;
    const btn = $('#btRun'); if (btn) { btn.textContent = 'Running…'; btn.disabled = true; }
    const out = $('#btOut'); if (out) out.innerHTML = '<div class="empty"><span class="spin">Simulating sessions…</span></div>';
    setTimeout(() => {
      try {
        const t0 = performance.now();
        const ss = btSessions();
        const res = isOrb() ? E.ORB.run(ss, state.cfg) : E.runBacktest(ss, state.cfg, state.margin);
        res.sessions = ss; res.ms = performance.now() - t0; res.source = state.source; res.at = new Date().toISOString();
        if (isOrb()) state.orbCtx = E.ORB.contexts(ss, state.cfg.or_avg_lookback, state.cfg.or_minutes, state.cfg.candle_minutes);
        state.bt.result = res;
        logRun('Backtest', state.cfg, ss.length);
      } catch (e) { state.bt.result = null; if (out) out.innerHTML = `<div class="errbox">Backtest failed: ${esc(e.message)}</div>`; }
      state.bt.busy = false;
      if (state.tab === 'backtest') renderBacktest();
      if (then) then();
    }, 20);
  }

  const METRIC_DOCS = [
    ['Returns'],
    ['net_pnl', 'Net P&L', 'inr', 'Gross P&L minus every modelled charge. Slippage is already inside gross.'],
    ['gross_pnl', 'Gross P&L', 'inr', 'Sum of (sell − buy) × quantity over all legs, after fill slippage, before charges.'],
    ['avg_daily_pnl', 'Average day (traded)', 'inr', 'Mean net P&L per traded session.'],
    ['median_daily_pnl', 'Median day', 'inr', 'Typical traded day. If it sits far above the mean, a few large losses dominate.'],
    ['return_per_lot', 'Return per lot', 'inr', 'Total net divided by the number of strategy lots.'],
    ['return_on_margin_pct', 'Return on margin', 'pct', 'Only shown when you enter a margin figure. Margin is not the amount at risk.'],
    ['profit_factor', 'Profit factor', 'x', 'Gross winning days ÷ gross losing days (net). Below 1 means losses outweigh wins.'],
    ['costs', 'Transaction costs', 'inr', 'Brokerage, STT, exchange, SEBI, stamp duty and GST under the configured schedule.'],
    ['Edge test'],
    ['t_stat_mean', 't-stat of mean day', 'x', 'Mean ÷ standard error. About |2| or more is needed before the mean is distinguishable from zero, and that is before allowing for the number of configurations tried.'],
    ['ci95_mean', '95% CI, mean day', 'ci', 'If this range includes zero, the sample does not show an edge.'],
    ['Risk'],
    ['win_rate', 'Win rate', 'pct', 'Share of traded days with positive net. A high win rate can coexist with a losing strategy.'],
    ['avg_win', 'Average winning day', 'inr', ''],
    ['avg_loss', 'Average losing day', 'inr', ''],
    ['largest_win', 'Largest winning day', 'inr', ''],
    ['largest_loss', 'Largest losing day', 'inr', ''],
    ['max_drawdown', 'Maximum drawdown', 'inr', 'Largest peak-to-trough fall of cumulative net P&L, with no-trade days counted as zero.'],
    ['max_consecutive_losing_days', 'Longest losing streak', 'n', 'Consecutive traded days with net ≤ 0.'],
    ['var5', '5th percentile day', 'inr', 'One traded day in twenty was worse than this.'],
    ['es5', 'Expected shortfall (5%)', 'inr', 'Average of the worst 5% of traded days.'],
    ['max_intraday_adverse', 'Max intraday adverse excursion', 'inr', 'Worst mark-to-market seen inside any day, using bar highs of the short legs.'],
    ['max_intraday_favourable', 'Max intraday favourable excursion', 'inr', 'Best mark-to-market seen inside any day.'],
    ['stop_freq_pct', 'Days with a stop', 'pct', ''],
    ['multi_stop_freq_pct', 'Days with 2+ stops', 'pct', ''],
    ['reentry_freq_pct', 'Days with a re-entry', 'pct', ''],
    ['Trading efficiency'],
    ['pct_no_entry', 'Sessions with no entry', 'pct', 'Eligible sessions where the entry condition or a filter blocked the trade.'],
    ['avg_trades_per_session', 'Fills per traded session', 'x1', 'Each leg opened or closed is one fill.'],
    ['pct_target_hit', 'Days reaching target', 'pct', ''],
    ['pct_loss_sessions', 'Days ending with a loss', 'pct', ''],
    ['avg_holding_min', 'Average leg holding time', 'min', ''],
    ['costs_pct_of_gross_profit', 'Costs ÷ gross profit', 'pct', 'Charges as a share of gross profit on winning days.'],
    ['initial_net', 'Initial straddle contribution', 'inr', 'Net P&L from the two legs sold at entry.'],
    ['reentry_net', 'Re-entry contribution', 'inr', 'Net P&L from replacement legs. Negative means re-entry added to losses.'],
  ];
  function fmtMetric(v, t) {
    if (v == null || (typeof v === 'number' && !isFinite(v))) return '—';
    if (t === 'inr') return `<span class="${sgn(v)}">${inr(v)}</span>`;
    if (t === 'pct') return pct(v);
    if (t === 'x') return f2(v);
    if (t === 'x1') return f1(v);
    if (t === 'min') return f1(v) + ' min';
    if (t === 'ci') return `${inr(v[0])} … ${inr(v[1])}`;
    return String(v);
  }

  // equity, drawdown, distribution and monthly charts are shared by both strategies
  const sharedCharts = {
    html: (m, unit) => `<div class="grid2"><div class="card"><div class="card-h"><h2>Cumulative net P&amp;L</h2></div><div class="chart" id="chEq"></div></div>
      <div class="card"><div class="card-h"><h2>Drawdown</h2></div><div class="chart" id="chDD"></div></div></div>
      <div class="grid2"><div class="card"><div class="card-h"><h2>${unit === 'trade' ? 'Trade' : 'Daily'} net P&amp;L distribution</h2><span class="note">${unit === 'trade' ? 'all trades' : 'traded days'}</span></div><div class="legend"><span><i class="m" style="background:var(--comb)"></i>gain</span><span><i class="m" style="background:var(--bad)"></i>loss</span></div><div class="chart" id="chHist"></div></div>
      <div class="card"><div class="card-h"><h2>Monthly net P&amp;L</h2></div><div class="tbl-wrap"><table><thead><tr><th>Month</th><th class="r">Net</th></tr></thead><tbody>${Object.entries(m.monthly).map(([k, v]) => `<tr><td>${k}</td><td class="r ${sgn(v)}">${inr(v)}</td></tr>`).join('')}</tbody></table></div>
      <h3 style="margin-top:12px">Worst 5% of days</h3><div class="tbl-wrap"><table><tbody>${m.worst_5pct_days.map(d => `<tr><td>${d.date}</td><td class="r neg">${inr(d.net)}</td></tr>`).join('')}</tbody></table></div></div></div>`,
    draw: res => {
      const m = res.metrics, curve = m.equity_curve, xs = curve.map((_, i) => i);
      const dlabel = i => (curve[Math.round(i)] ? curve[Math.round(i)].date : '');
      const xt = niceTicks(0, Math.max(1, curve.length - 1), 6).filter(v => Number.isInteger(v));
      const kfmt = v => (Math.abs(v) >= 100000 ? (v / 100000).toFixed(1) + 'L' : Math.abs(v) >= 1000 ? (v / 1000).toFixed(1) + 'k' : v.toFixed(0));
      chart($('#chEq'), { h: 220, x0: 0, x1: Math.max(1, curve.length - 1), xTicks: xt, xfmt: i => dlabel(i).slice(5), yfmt: kfmt, zero: true, yInclude: [0], aria: 'Cumulative P&L',
        series: [{ pts: curve.map((c, i) => [i, c.cum]), color: 'var(--comb)' }], snap: xs,
        tip: i => { const c = curve[i]; return c ? `<b>${c.date}</b><br>day ${inr(c.pnl)}<br>cumulative ${inr(c.cum)}` : null; } });
      chart($('#chDD'), { h: 220, x0: 0, x1: Math.max(1, curve.length - 1), xTicks: xt, xfmt: i => dlabel(i).slice(5), yfmt: kfmt, zero: true, yInclude: [0], aria: 'Drawdown',
        series: [{ pts: curve.map((c, i) => [i, c.dd]), color: 'var(--bad)', area: true, w: 1.5 }], snap: xs,
        tip: i => { const c = curve[i]; return c ? `<b>${c.date}</b><br>drawdown ${inr(c.dd)}` : null; } });
      const pn = res.config && res.results[0] && res.results[0].strategy === 'orb'
        ? res.results.flatMap(r => (r.trades || []).map(t => t.net)) : res.results.filter(r => r.status === 'traded').map(r => r.net);
      const lo = Math.min(...pn), hi = Math.max(...pn), nb = Math.min(30, Math.max(8, Math.round(Math.sqrt(pn.length) * 2)));
      const bw = (hi - lo) / nb || 1;
      const bins = Array.from({ length: nb }, (_, i) => ({ x: lo + i * bw, n: 0 }));
      pn.forEach(v => { bins[Math.min(nb - 1, Math.floor((v - lo) / bw))].n++; });
      chart($('#chHist'), { h: 220, x0: lo, x1: lo + nb * bw, barW: bw, xTicks: niceTicks(lo, lo + nb * bw, 5), xfmt: kfmt, yfmt: v => v.toFixed(0), aria: 'P&L histogram',
        bars: bins.map(b => ({ x: b.x, y: b.n, color: b.x + bw / 2 >= 0 ? 'var(--comb)' : 'var(--bad)' })), snap: bins.map(b => b.x + bw / 2),
        tip: x => { const b = bins.find(q => Math.abs(q.x + bw / 2 - x) < 1e-6); return b ? `${inr(b.x)} … ${inr(b.x + bw)}<br>${b.n}` : null; } });
    },
  };

  function renderBtOut(res) {
    const m = res.metrics, out = $('#btOut');
    if (!out) return;
    if (isOrb()) { O().btOut(res, out, sharedCharts); return; }
    const src = res.source === 'csv' ? 'user CSV' : 'SYNTHETIC calendar';
    const sumHtml = `<div class="card"><div class="card-h"><h2>Sessions</h2><span class="note">${src} · config ${E.hashConfig(res.config)} · ${res.ms.toFixed(0)} ms</span></div><dl class="kv">
      ${kv('Total', m.sessions_total)}${kv('Excluded (data)', m.sessions_excluded)}${kv('Eligible', m.sessions_eligible)}${kv('Traded', m.sessions_traded)}${kv('No entry / filtered', m.sessions_eligible - m.sessions_traded)}</dl>
      ${Object.keys(m.exclusion_reasons).length ? `<p class="note" style="margin:8px 0 0">Excluded: ${Object.entries(m.exclusion_reasons).map(([k, v]) => `${esc(k)} (${v})`).join(' · ')}</p>` : ''}
      ${Object.keys(m.no_entry_reasons).length ? `<p class="note" style="margin:4px 0 0">Not entered: ${Object.entries(m.no_entry_reasons).map(([k, v]) => `${esc(k)} (${v})`).join(' · ')}</p>` : ''}
      ${m.data_flags && Object.keys(m.data_flags).length ? `<p class="note" style="margin:4px 0 0">Data and execution flags on traded days: ${Object.entries(m.data_flags).map(([k, v]) => `${esc(k)} (${v})`).join(' · ')}</p>` : ''}</div>`;
    if (!m.sessions_traded) { out.innerHTML = sumHtml + '<div class="empty" style="margin-top:14px">No session was traded with these parameters, so there are no performance figures.</div>'; return; }
    const verdict = m.ci95_mean && m.ci95_mean[0] > 0 ? `The 95% interval for the mean day is above zero on this sample (t = ${f2(m.t_stat_mean)}). Check it out of sample and across nearby parameters before reading anything into it.`
      : m.ci95_mean && m.ci95_mean[1] < 0 ? `The 95% interval for the mean day is below zero (t = ${f2(m.t_stat_mean)}). On this sample the rules lose money after costs.`
        : `The 95% interval for the mean day includes zero (t = ${f2(m.t_stat_mean)}), so this sample does not show a measurable edge.`;
    const metricsHtml = `<div class="card"><div class="card-h"><h2>Performance &amp; risk</h2></div>
      <div class="${res.source === 'csv' ? 'note' : 'warnbox'}" style="margin-bottom:10px">${res.source === 'csv' ? '' : '<b>Synthetic.</b> '}${verdict} ${esc(m.tail_sample_note === 'adequate' ? '' : 'Tail figures: ' + m.tail_sample_note + '.')}</div>
      <dl class="metrics">${METRIC_DOCS.map(d => d.length === 1 ? `<div class="sec"><h3>${d[0]}</h3></div>` : (d[0] === 'return_on_margin_pct' && m[d[0]] == null) ? '' : `<div><dt>${d[1]}</dt><dd>${fmtMetric(m[d[0]], d[2])}</dd>${d[3] ? `<p>${d[3]}</p>` : ''}</div>`).join('')}</dl>
      <p class="note" style="margin:8px 0 0">Exit reasons: ${Object.entries(m.exit_reasons).map(([k, v]) => `${esc(k.replace('_', ' '))} ${v}`).join(' · ')}</p></div>`;
    const charts2 = sharedCharts.html(m, 'day');
    const daily = `<div class="card"><div class="card-h"><h2>Sessions</h2><span class="note">click a row to open it in the Session tab</span><span class="sp"></span><button class="btn small" id="cpTrades">Copy trade log CSV</button><button class="btn small" id="cpDaily">Copy daily CSV</button><button class="btn small" id="cpRun">Copy run record JSON</button></div>
      <textarea id="btText" class="out" hidden aria-label="Export text"></textarea>
      <div class="tbl-wrap" style="max-height:420px;overflow-y:auto"><table id="btTbl"><thead><tr><th>Date</th><th>Status</th><th class="r">ATM</th><th class="r">Premium</th><th class="r">Stops</th><th class="r">Re-entries</th><th>Exit</th><th class="r">Gross</th><th class="r">Costs</th><th class="r">Net</th><th>Note</th></tr></thead><tbody>
      ${res.results.map((r, i) => `<tr class="clickable" data-i="${i}"><td>${r.date}</td><td>${r.status.replace('_', ' ')}</td><td class="r">${r.atm != null && r.status === 'traded' ? r.atm : ''}</td><td class="r">${r.status === 'traded' ? f2(r.initial_premium) : ''}</td><td class="r">${r.status === 'traded' ? r.stops : ''}</td><td class="r">${r.status === 'traded' ? r.reentries : ''}</td><td>${r.status === 'traded' ? esc(r.exit_reason.replace('_', ' ')) : ''}</td><td class="r ${sgn(r.gross)}">${r.status === 'traded' ? inr(r.gross) : ''}</td><td class="r">${r.status === 'traded' ? inr(r.costs) : ''}</td><td class="r ${sgn(r.net)}">${r.status === 'traded' ? inr(r.net) : ''}</td><td style="color:var(--muted)">${esc(r.reason || r.flags.join(', '))}</td></tr>`).join('')}</tbody></table></div></div>`;
    out.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">${sumHtml}${metricsHtml}${charts2}${daily}</div>`;

    sharedCharts.draw(res);

    const ta = $('#btText');
    const exp = (txt, btn) => { ta.hidden = false; ta.value = txt; copyText(txt, btn); };
    $('#cpTrades').addEventListener('click', e => exp(fillsCSV(res.results), e.target));
    $('#cpDaily').addEventListener('click', e => exp(dailyCSV(res.results), e.target));
    $('#cpRun').addEventListener('click', e => exp(JSON.stringify({ generated: res.at, data_source: res.source === 'csv' ? 'user CSV' : 'synthetic (illustrative)', config_hash: E.hashConfig(res.config), config: res.config,
      sessions: res.sessions.length, metrics: Object.fromEntries(Object.entries(m).filter(([k]) => k !== 'equity_curve')) }, null, 1), e.target));
    $('#btTbl').addEventListener('click', ev => {
      const tr = ev.target.closest('tr[data-i]');
      if (!tr) return;
      state.override = res.sessions[+tr.dataset.i];
      showTab('session');
      window.scrollTo(0, 0);
    });
  }

  function fillsCSV(results) {
    const lines = ['date,time,leg,kind,side,strike,expiry,action,price,qty,stop,reason,intrabar,costs'];
    for (const r of results) for (const f of r.fills || []) lines.push([r.date, T(f.t), f.leg, f.kind, f.side, f.strike, f.expiry, f.action, f.px, f.qty, f.stop, f.reason, f.intrabar, f.cost.toFixed(2)].join(','));
    return lines.join('\n');
  }
  function dailyCSV(results) {
    const lines = ['date,status,reason,atm,expiry,initial_premium,gross,costs,net,initial_net,reentry_net,stops,reentries,exit_reason,mae,mfe,flags'];
    for (const r of results) {
      const t = r.status === 'traded';
      lines.push([r.date, r.status, '"' + (r.reason || '') + '"', t ? r.atm : '', t ? r.expiry : '', t ? r.initial_premium : '', t ? r.gross.toFixed(2) : '', t ? r.costs.toFixed(2) : '', t ? r.net.toFixed(2) : '',
        t ? r.by_kind.initial.net.toFixed(2) : '', t ? r.by_kind.reentry.net.toFixed(2) : '', t ? r.stops : '', t ? r.reentries : '', t ? r.exit_reason : '', t ? r.mae.toFixed(2) : '', t ? r.mfe.toFixed(2) : '', (r.flags || []).join(';')].join(','));
    }
    return lines.join('\n');
  }

  // ------------------------------------------------------------------ EXPERIMENTS pane
  const EXEC_KEYS = ['lots', 'use_quotes', 'slip_pct', 'slip_ticks', 'stop_slip_mult', 'brokerage_per_order', 'stt_sell_pct', 'exch_pct', 'sebi_pct', 'stamp_buy_pct', 'gst_pct', 'symbol'];
  function expBase() {
    if (state.exp.base === 'current') return Object.assign({}, state.cfg);
    const b = Object.assign({}, ORIGINAL);
    EXEC_KEYS.forEach(k => { b[k] = state.cfg[k]; });
    return b;
  }
  const SENS = {
    sl_pct: { label: 'Stop-loss %', values: [10, 15, 20, 25, 30, 36, 45, 55, 65, 80, 100] },
    target_per_lot: { label: 'Target ₹ per lot', values: [250, 500, 750, 1000, 1500, 2000, 3000, 5000] },
    or_minutes: { label: 'Opening-range minutes', values: [15, 20, 30, 45, 60] },
    max_reentries_per_side: { label: 'Max re-entries per side', values: [0, 1, 2, 3, 4, 5] },
    slip_pct: { label: 'Slippage % (no quotes)', values: [0, 0.25, 0.5, 1, 1.5, 2, 3], extra: { use_quotes: false } },
    exit_time: { label: 'Exit time', values: ['12:00', '13:00', '13:30', '14:00', '14:30', '15:00', '15:15', '15:25'] },
  };

  function runLogHtml() {
    const n = state.runLog.length;
    return `<div class="card"><div class="card-h"><h2>Record of tested configurations</h2><span class="note">${n} runs in this browser session, both strategies</span></div>
        ${n ? `<div class="tbl-wrap" style="max-height:260px;overflow-y:auto"><table><thead><tr><th>Time</th><th>Strategy</th><th>Run</th><th>Config</th><th>Data</th><th class="r">Sessions</th><th>Changes vs baseline</th></tr></thead><tbody>${state.runLog.map(l => `<tr><td>${l.at}</td><td>${l.strategy}</td><td>${esc(l.label)}</td><td>${l.hash}</td><td>${l.source}</td><td class="r">${l.sessions}</td><td style="white-space:normal">${esc(l.changes)}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">Nothing run yet.</div>'}</div>`;
  }
  function renderExperiments() {
    const pane = $('#pane-experiments');
    if (isOrb()) { O().experiments(pane, logRun, runBacktest, runLogHtml); return; }
    const x = state.exp;
    const hasData = !!state.bt.result;
    const nTested = state.runLog.length;
    pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">
      <div class="card"><div class="card-h"><h2>Experiment setup</h2><span class="sp"></span>
        <label class="field"><span>Base configuration</span><select id="expBase"><option value="original" ${x.base === 'original' ? 'selected' : ''}>Original rules + current costs and execution</option><option value="current" ${x.base === 'current' ? 'selected' : ''}>Current rail settings</option></select></label></div>
        <p class="note" style="margin:0">Experiments run on the backtest dataset (${hasData ? `${state.bt.result.sessions.length} ${state.bt.result.source === 'csv' ? 'CSV' : '<b>synthetic</b>'} sessions` : 'not built yet, it is built when you run an experiment'}). Every configuration evaluated in this browser session is recorded below: <b>${nTested}</b> so far. The more variants you try on the same data, the more the best one is likely to be luck.</p></div>
      <div class="card"><div class="card-h"><h2>Original vs variants (Experiments A–F)</h2><span class="sp"></span><button class="btn primary" id="runCmp">Run ${E.VARIANTS.length} variants</button></div><div id="cmpOut">${x.compare ? '' : '<div class="empty">Compares entry, stop, re-entry, target, filter and risk-control variants side by side.</div>'}</div></div>
      <div class="card"><div class="card-h"><h2>Sensitivity sweep</h2><span class="sp"></span>
        <select id="sensParam" class="mono" aria-label="Parameter to sweep" style="background:var(--bg);border:1px solid var(--line-2);padding:4px;border-radius:2px">${Object.entries(SENS).map(([k, v]) => `<option value="${k}" ${k === x.sensParam ? 'selected' : ''}>${v.label}</option>`).join('')}</select>
        <button class="btn primary" id="runSens">Run sweep</button></div><div id="sensOut">${x.sens ? '' : '<div class="empty">A result that only works at one setting is fragile. The sweep shows net P&amp;L across neighbouring values.</div>'}</div></div>
      <div class="card"><div class="card-h"><h2>Walk-forward validation</h2><span class="sp"></span>
        <label class="field"><span>Folds</span><select id="wfFolds">${[3, 4, 5, 6].map(v => `<option ${x.folds === v ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
        <button class="btn primary" id="runWf">Run walk-forward</button></div>
        <p class="note" style="margin:0 0 8px">Splits sessions chronologically. For each fold it picks the best of 12 configurations (stop 25/36/50/75% × re-entry 0/1 × target ₹1,000/none) on all earlier sessions, then reports the next fold untouched. Only the out-of-sample folds count.</p>
        <div id="wfOut">${x.wf ? '' : '<div class="empty">Needs enough sessions for every fold to contain trades.</div>'}</div></div>
      ${state.source !== 'csv' ? `<div class="card"><div class="card-h"><h2>Scenario matrix (illustrative)</h2><span class="sp"></span><button class="btn primary" id="runScen">Run 10 scenarios</button></div>
        <p class="note" style="margin:0 0 8px">Each synthetic scenario under the current rail settings, then the current scenario's gross and net P&amp;L as slippage and brokerage rise.</p><div id="scenOut">${x.scen ? '' : '<div class="empty">Shows which market shapes the rules survive and which they do not.</div>'}</div></div>` : ''}
      ${savedStraddle().length ? `<div class="card"><div class="card-h"><h2>Saved configurations compared</h2><span class="sp"></span><button class="btn primary" id="runSaved">Compare ${savedStraddle().length} saved</button></div><div id="savedOut"></div></div>` : ''}
      ${runLogHtml()}
    </div>`;
    $('#expBase', pane).addEventListener('change', e => { x.base = e.target.value; x.compare = x.sens = x.wf = null; renderExperiments(); });
    $('#sensParam', pane).addEventListener('change', e => { x.sensParam = e.target.value; });
    $('#wfFolds', pane).addEventListener('change', e => { x.folds = +e.target.value; });
    const withData = (btnId, fn) => { const b = $('#' + btnId, pane); if (!b) return; b.addEventListener('click', () => {
      if (state.cfgError) return;
      b.textContent = 'Running…'; b.disabled = true;
      const go = () => setTimeout(() => { let err = null; try { fn(); } catch (e) { err = e.message; } renderExperiments(); if (err) { const box = document.createElement('div'); box.className = 'errbox'; box.textContent = 'Experiment failed: ' + err; $('#pane-experiments').prepend(box); } }, 20);
      if (!state.bt.result) runBacktest(go); else go();
    }); };
    withData('runCmp', () => {
      const ss = state.bt.result.sessions, base = expBase();
      x.compare = E.VARIANTS.map(([ex, name, ov]) => {
        const cfg = E.makeConfig(Object.assign({}, base, ov));
        const m = E.runBacktest(ss, cfg).metrics;
        logRun('Variant: ' + name, cfg, ss.length);
        return { ex, name, m };
      });
    });
    withData('runSens', () => {
      const ss = state.bt.result.sessions, sp = SENS[x.sensParam];
      const base = Object.assign({}, expBase(), sp.extra || {});
      const res = E.sensitivity(ss, x.sensParam, sp.values, base);
      sp.values.forEach(v => logRun(`Sweep ${x.sensParam}=${v}`, E.makeConfig(Object.assign({}, base, { [x.sensParam]: v })), ss.length));
      x.sens = { param: x.sensParam, res };
    });
    withData('runWf', () => {
      const ss = state.bt.result.sessions, base = expBase();
      const grid = [];
      for (const sl of [25, 36, 50, 75]) for (const re of [0, 1]) for (const tm of ['strategy', 'none']) grid.push({ sl_pct: sl, max_reentries_per_side: re, target_mode: tm });
      const res = E.walkForward(ss, grid, x.folds, 'avg_daily_pnl', base);
      grid.forEach(g => logRun('Walk-forward grid ' + JSON.stringify(g), E.makeConfig(Object.assign({}, base, g)), ss.length));
      const full = E.runBacktest(ss, E.makeConfig(base)).metrics;
      x.wf = { res, full };
    });
    const sb = $('#runScen', pane);
    if (sb) sb.addEventListener('click', () => {
      sb.textContent = 'Running…'; sb.disabled = true;
      setTimeout(() => {
        const sym = SYMBOLS[state.cfg.symbol] || SYMBOLS.NIFTY;
        x.scen = Object.entries(E.SCENARIOS).map(([k, sc]) => ({ k, label: sc.label, r: E.simulate(E.generate(Object.assign({}, E.SYN_BASE, sym, sc), '2099-01-06'), state.cfg) }));
        const s = synSession();
        x.slipSweep = [0, 0.5, 1, 2, 3, 5].map(sl => [0, 20, 40].map(br => { const r = E.simulate(s, E.makeConfig(Object.assign({}, state.cfg, { use_quotes: false, slip_pct: sl, brokerage_per_order: br }))); return { sl, br, r }; }));
        logRun('Scenario matrix', state.cfg, 10);
        renderExperiments();
      }, 20);
    });
    const sv = $('#runSaved', pane);
    if (sv) sv.addEventListener('click', () => {
      const go = () => {
        const ss = state.bt.result.sessions;
        const rows = [{ name: 'Original rules', cfg: {} }].concat(savedStraddle()).map(s => { const cfg = E.makeConfig(Object.assign({}, ORIGINAL, s.cfg)); logRun('Saved: ' + s.name, cfg, ss.length); return { name: s.name, m: E.runBacktest(ss, cfg).metrics }; });
        renderExperiments();
        $('#savedOut').innerHTML = cmpTable(rows.map(r => ({ ex: '', name: r.name, m: r.m })));
      };
      if (!state.bt.result) runBacktest(go); else go();
    });
    if (x.compare) $('#cmpOut').innerHTML = cmpTable(x.compare) + `<p class="note" style="margin:8px 0 0">${x.compare.length} configurations evaluated on the same ${state.bt.result ? state.bt.result.sessions.length : ''} sessions. The best row was selected in-sample, so its figures overstate what to expect; confirm it with walk-forward and on data it was not chosen on.</p>`;
    if (x.sens) renderSens();
    if (x.wf) renderWf();
    if (x.scen) renderScen();
  }

  function savedStraddle() { return state.saved.filter(s => (s.strategy || 'straddle') === 'straddle'); }
  function cmpTable(rows) {
    const base = rows[0].m;
    const c = (v, t) => fmtMetric(v, t);
    return `<div class="tbl-wrap"><table><thead><tr><th>Exp</th><th>Variant</th><th class="r">Traded</th><th class="r">Net</th><th class="r">Δ vs base</th><th class="r">Avg day</th><th class="r">Win %</th><th class="r">PF</th><th class="r">Max DD</th><th class="r">ES 5%</th><th class="r">Worst day</th><th class="r">Stop days</th><th class="r">Re-entry net</th><th class="r">Costs</th><th class="r">t-stat</th></tr></thead><tbody>
      ${rows.map((r, i) => { const m = r.m; const d = m.net_pnl != null && base.net_pnl != null ? m.net_pnl - base.net_pnl : null; return `<tr ${i === 0 ? 'style="background:var(--panel-2)"' : ''}><td>${r.ex}</td><td style="font-family:var(--font-sans)">${esc(r.name)}</td><td class="r">${m.sessions_traded}</td><td class="r">${c(m.net_pnl, 'inr')}</td><td class="r">${i === 0 ? '' : c(d, 'inr')}</td><td class="r">${c(m.avg_daily_pnl, 'inr')}</td><td class="r">${c(m.win_rate, 'pct')}</td><td class="r">${c(m.profit_factor, 'x')}</td><td class="r">${c(m.max_drawdown, 'inr')}</td><td class="r">${c(m.es5, 'inr')}</td><td class="r">${c(m.largest_loss, 'inr')}</td><td class="r">${c(m.stop_freq_pct, 'pct')}</td><td class="r">${c(m.reentry_net, 'inr')}</td><td class="r">${c(m.costs, 'inr')}</td><td class="r">${c(m.t_stat_mean, 'x')}</td></tr>`; }).join('')}</tbody></table></div>`;
  }

  function renderSens() {
    const { param, res } = state.exp.sens, rows = res.rows;
    const isTime = typeof rows[0].value === 'string';
    const xv = r => (isTime ? E.hm(r.value) : r.value);
    const el = $('#sensOut');
    el.innerHTML = `<div class="${res.fragile ? 'warnbox' : 'note'}" style="margin-bottom:8px">${esc(res.note)}. Best value on this sample: ${esc(res.best_value)} (in-sample).</div>
      <div class="legend"><span><i style="background:var(--comb)"></i>net P&amp;L</span><span><i class="d" style="color:var(--bad)"></i>max drawdown</span></div><div class="chart" id="chSens"></div>
      <div class="tbl-wrap"><table><thead><tr><th>${esc(SENS[param].label)}</th><th class="r">Net</th><th class="r">Avg day</th><th class="r">Max DD</th><th class="r">ES 5%</th><th class="r">Stop days</th></tr></thead><tbody>${rows.map(r => `<tr><td>${r.value}</td><td class="r">${fmtMetric(r.net_pnl, 'inr')}</td><td class="r">${fmtMetric(r.avg_daily_pnl, 'inr')}</td><td class="r">${fmtMetric(r.max_drawdown, 'inr')}</td><td class="r">${fmtMetric(r.es5, 'inr')}</td><td class="r">${fmtMetric(r.stop_freq_pct, 'pct')}</td></tr>`).join('')}</tbody></table></div>`;
    const xs = rows.map(xv), lo = Math.min(...xs), hi = Math.max(...xs), padX = (hi - lo) * 0.04 || 1;
    chart($('#chSens'), { h: 220, x0: lo - padX, x1: hi + padX, xTicks: xs, xfmt: v => (isTime ? T(v) : String(v)), zero: true, yInclude: [0], aria: 'Sensitivity chart',
      yfmt: v => (Math.abs(v) >= 1000 ? (v / 1000).toFixed(1) + 'k' : v.toFixed(0)),
      series: [{ pts: rows.map(r => [xv(r), r.net_pnl]), color: 'var(--comb)' }, { pts: rows.map(r => [xv(r), r.max_drawdown]), color: 'var(--bad)', dash: '4 3', w: 1.5 }],
      markers: rows.map(r => ({ x: xv(r), y: r.net_pnl || 0, shape: 'dot', color: 'var(--comb)' })), snap: xs,
      tip: x => { const r = rows.find(q => xv(q) === x); return r ? `<b>${esc(SENS[param].label)} ${r.value}</b><br>net ${inr(r.net_pnl)}<br>max DD ${inr(r.max_drawdown)}<br>stop days ${pct(r.stop_freq_pct)}` : null; } });
  }

  function renderWf() {
    const { res, full } = state.exp.wf, o = res.oos_metrics;
    $('#wfOut').innerHTML = res.folds.length ? `<div class="tbl-wrap"><table><thead><tr><th>Fold</th><th>Train</th><th>Test</th><th>Chosen on train</th><th class="r">In-sample avg day</th><th class="r">Out-of-sample avg day</th></tr></thead><tbody>
      ${res.folds.map(f => `<tr><td>${f.fold}</td><td>${f.train[0]} → ${f.train[1]}</td><td>${f.test[0]} → ${f.test[1]}</td><td>stop ${f.chosen.sl_pct}% · re-entry ${f.chosen.max_reentries_per_side} · ${f.chosen.target_mode === 'none' ? 'no target' : 'target'}</td><td class="r">${fmtMetric(f.in_sample_score, 'inr')}</td><td class="r">${fmtMetric(f.oos_score, 'inr')}</td></tr>`).join('')}</tbody></table></div>
      <dl class="kv" style="margin-top:10px">${kv('OOS sessions traded', o.sessions_traded || 0)}${kv('OOS net', fmtMetric(o.net_pnl, 'inr'))}${kv('OOS avg day', fmtMetric(o.avg_daily_pnl, 'inr'))}${kv('OOS t-stat', fmtMetric(o.t_stat_mean, 'x'))}${kv('OOS max DD', fmtMetric(o.max_drawdown, 'inr'))}${kv('Base config, full sample avg day', fmtMetric(full.avg_daily_pnl, 'inr'))}${kv('Configs tested per fold', res.configs_tested_per_fold)}</dl>
      <p class="note" style="margin:8px 0 0">If in-sample figures are consistently better than out-of-sample, parameter choice is fitting noise. If the chosen configuration changes from fold to fold, no setting is stable.</p>` : '<div class="empty">Not enough sessions to form folds.</div>';
  }

  function renderScen() {
    const x = state.exp;
    const rows = x.scen.map(({ label, r }) => `<tr><td style="font-family:var(--font-sans)">${esc(label)}</td><td>${r.status.replace('_', ' ')}</td><td class="r">${r.status === 'traded' ? r.stops : ''}</td><td class="r">${r.status === 'traded' ? r.reentries : ''}</td><td>${r.status === 'traded' ? esc(r.exit_reason.replace('_', ' ')) : esc(r.reason || '')}</td><td class="r">${r.status === 'traded' ? fmtMetric(r.gross, 'inr') : ''}</td><td class="r">${r.status === 'traded' ? fmtMetric(r.net, 'inr') : ''}</td><td class="r">${r.status === 'traded' ? fmtMetric(r.mae, 'inr') : ''}</td></tr>`).join('');
    const sw = x.slipSweep;
    $('#scenOut').innerHTML = `<div class="tbl-wrap"><table><thead><tr><th>Scenario (synthetic)</th><th>Status</th><th class="r">Stops</th><th class="r">Re-entries</th><th>Exit</th><th class="r">Gross</th><th class="r">Net</th><th class="r">Worst MTM</th></tr></thead><tbody>${rows}</tbody></table></div>
      <h3 style="margin-top:12px">Current scenario: net P&amp;L as execution costs rise</h3>
      ${sw[0][0].r.status === 'traded' ? `<div class="tbl-wrap"><table><thead><tr><th>Slippage</th>${sw[0].map(c => `<th class="r">Gross @ ₹${c.br}/order</th><th class="r">Net @ ₹${c.br}/order</th>`).join('')}</tr></thead><tbody>
      ${sw.map(row => `<tr><td>${row[0].sl}%</td>${row.map(c => `<td class="r">${fmtMetric(c.r.gross, 'inr')}</td><td class="r">${fmtMetric(c.r.net, 'inr')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
      <p class="note" style="margin:6px 0 0">Slippage changes fill prices and so gross. Brokerage adds to costs, and because the target is measured net of costs it can also move the exit time, which is why gross shifts slightly across brokerage columns. Rows use percentage slippage with quotes switched off.</p>` : '<div class="empty">The current scenario has no trade, so there is nothing to cost.</div>'}`;
  }

  // ------------------------------------------------------------------ DATA pane
  function renderData() {
    const pane = $('#pane-data');
    const rep = state.csv && state.csv.report;
    pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">
      <div class="card"><div class="card-h"><h2>Data status</h2></div>
        <dl class="kv">${kv('Active source', state.source === 'csv' ? 'User CSV' : 'Illustrative synthetic model')}${kv('Real historical NSE data', 'Not available here')}${kv('Sessions loaded from CSV', state.csv ? state.csv.sessions.length : 0)}</dl>
        <p class="note" style="margin:8px 0 0">This lab ships with no market data. A genuine backtest needs intraday underlying candles and intraday option prices for every listed strike near the money, with the expiry and lot size valid on each date. Daily bhavcopy files are not enough because the rules act on 5-minute bars. Obtain intraday option history from a licensed data vendor or a broker historical-data API whose terms allow this use, export it in the format below, and import it here or run the Python engine on it for large files.</p></div>
      <div class="card"><div class="card-h"><h2>Import CSV</h2></div>
        <div class="row">
          <label class="field"><span>Underlying candles CSV</span><input type="file" id="fU" accept=".csv,text/csv"></label>
          <label class="field"><span>Option candles CSV</span><input type="file" id="fO" accept=".csv,text/csv"></label>
          <label class="field"><span>Index</span><select id="fSym"><option>NIFTY</option><option>BANKNIFTY</option><option>FINNIFTY</option><option>MIDCPNIFTY</option><option>SENSEX</option></select></label>
          <button class="btn primary" id="fLoad">Validate and load</button>
          <button class="btn" id="fSample">Load a synthetic sample through the importer</button>
        </div>
        <p class="note" style="margin:8px 0 0">Files are read in your browser and never uploaded. Very large files (a year of 1-minute chains) are better handled by the Python engine: <code class="mono">python -m straddle_lab.cli backtest --underlying u.csv --options o.csv</code>.</p>
        <div id="impOut" style="margin-top:10px">${rep ? reportHtml(rep) : ''}</div></div>
      <div class="card"><div class="card-h"><h2>Dhan expired options data</h2></div>
        <p class="note" style="margin:0 0 8px">The Python loader downloads DhanHQ's expired-options candles into a local cache and writes them in this importer's format. Your access token stays in a <code>.env</code> file on your machine; nothing here sees it. For the browser, export a month or two at 5-minute bars:</p>
        <textarea class="out" readonly style="height:92px" aria-label="Dhan export commands">python -m straddle_lab.dhan sample   --from 2025-10-06 --to 2025-10-17
python -m straddle_lab.dhan download --from 2021-12-01 --to 2026-10-31 --strikes ATM+-10
python -m straddle_lab.dhan convert  --from 2025-09-01 --to 2025-10-31 --bar-minutes 5 --out data/web
python -m straddle_lab.dhan backtest --strategy straddle --from 2022-01-01 --to 2026-10-31 --lots 2 --strike-offset 0</textarea>
        <p class="note" style="margin:8px 0 0">Dhan returns candles only, no bid/ask. Every fill on this data is the bar open moved ${state.cfg.slip_pct}% and ${state.cfg.slip_ticks} tick(s) against you, with stop fills at ×${state.cfg.stop_slip_mult} slippage (Parameters → Execution). Expiry dates and lot sizes are not in Dhan's data either: the loader assigns them from a calendar and a lot-size table and its quality report checks the expiries against roll points in the data. Strikes come from Dhan's per-candle strike field, and only strikes inside the window you downloaded (up to ATM±10) exist.</p></div>
      <div class="card"><div class="card-h"><h2>File format</h2></div>
        <div class="grid2">
        <div><h3>Underlying CSV</h3><div class="tbl-wrap"><table><tbody>
          <tr><td>timestamp</td><td style="white-space:normal">Bar start in IST, <code>YYYY-MM-DD HH:MM</code>. A trailing offset (<code>+05:30</code>, <code>Z</code>) is converted to IST.</td></tr>
          <tr><td>open, high, low, close</td><td>Index levels</td></tr><tr><td>symbol</td><td>optional</td></tr></tbody></table></div>
          <textarea class="out" readonly style="height:70px;margin-top:6px" aria-label="Underlying example">timestamp,open,high,low,close
2025-03-04 09:15,22100.5,22130.2,22088.0,22121.4</textarea></div>
        <div><h3>Options CSV</h3><div class="tbl-wrap"><table><tbody>
          <tr><td>timestamp</td><td>Bar start in IST</td></tr><tr><td>expiry</td><td><code>YYYY-MM-DD</code></td></tr><tr><td>strike</td><td>number</td></tr>
          <tr><td>option_type</td><td>CE / PE (CALL / PUT accepted)</td></tr><tr><td>open, high, low, close</td><td>premium</td></tr>
          <tr><td>lot_size</td><td style="white-space:normal">required, the lot size valid on that date</td></tr><tr><td>bid, ask</td><td style="white-space:normal">optional snapshot at bar start; used for fills when present</td></tr></tbody></table></div>
          <textarea class="out" readonly style="height:70px;margin-top:6px" aria-label="Options example">timestamp,expiry,strike,option_type,open,high,low,close,lot_size,bid,ask
2025-03-04 09:15,2025-03-06,22100,CE,142.0,150.5,139.1,147.3,75,141.9,142.2</textarea>
          <p class="note">The example rows only show the layout. They are not real quotes.</p></div></div></div>
      <div class="card"><div class="card-h"><h2>Validation performed on import</h2></div><ul class="prose" style="margin:0;padding-left:18px">
        <li>Required columns, parseable timestamps, timezone conversion to IST.</li><li>Inconsistent OHLC (high below open/close, low above, non-positive) dropped.</li>
        <li>Duplicate bars dropped (first kept), crossed quotes blanked, unknown option types and bad strike/expiry/lot rows dropped.</li>
        <li>Rows outside 09:15–15:30 and option rows quoted after their expiry dropped.</li><li>Bar interval inferred; off-grid bars ignored; missing bars per day counted.</li>
        <li>In simulation: incomplete opening ranges and missing entry prices exclude the day, missing bars during a trade are flagged, and stale prices are never used for re-entry.</li></ul></div>
    </div>`;
    $('#fLoad', pane).addEventListener('click', () => {
      const fu = $('#fU').files[0], fo = $('#fO').files[0];
      if (!fu || !fo) { $('#impOut').innerHTML = '<div class="errbox">Choose both files: the underlying candles and the option candles.</div>'; return; }
      $('#impOut').innerHTML = '<span class="spin">Reading and validating…</span>';
      Promise.all([fu.text(), fo.text()]).then(([a, b]) => importCSV(a, b, $('#fSym').value)).catch(e => { $('#impOut').innerHTML = `<div class="errbox">Could not read the files: ${esc(e.message)}</div>`; });
    });
    $('#fSample', pane).addEventListener('click', () => {
      const ss = E.syntheticCalendar(5, {}, 9);
      importCSV(toUnderCSV(ss), toOptCSV(ss), 'NIFTY', true);
    });
  }
  function importCSV(a, b, sym, sample) {
    const { sessions, report } = E.loadCSV(a, b, sym);
    const head = (b.slice(0, b.indexOf('\n')) || '').toLowerCase().split(',').map(x => x.trim());
    if (!(head.includes('bid') && head.includes('ask'))) report.warnings.push(`No bid/ask columns: fills use the bar open moved ${state.cfg.slip_pct}% and ${state.cfg.slip_ticks} tick(s) against you (stop fills ×${state.cfg.stop_slip_mult}). Set these under Parameters → Execution.`);
    if (sample) report.warnings.unshift('SAMPLE: these rows are synthetic sessions written out as CSV to exercise the importer. They are not market data.');
    if (sessions.length) {
      state.csv = { sessions: sample ? sessions.map(s => Object.assign(s, { source: 'synthetic' })) : sessions, report, sample: !!sample };
      state.source = 'csv';
      state.csvDate = sessions[0].date; state.override = null; state.bt.result = null; state.exp.compare = state.exp.sens = state.exp.wf = null;
    }
    $('#impOut').innerHTML = reportHtml(report);
    updateDataTag();
  }
  function reportHtml(rep) {
    const days = Object.entries(rep.days || {});
    return `${rep.errors.map(e => `<div class="errbox" style="margin-bottom:6px">${esc(e)}</div>`).join('')}
      ${rep.warnings.length ? `<div class="warnbox" style="margin-bottom:6px">${rep.warnings.map(esc).join('<br>')}</div>` : ''}
      ${rep.n_sessions ? `<p class="note">${rep.n_sessions} sessions, ${rep.bar_minutes}-minute bars. The Session, Backtest and Experiments tabs now use this data.</p>
      <div class="tbl-wrap" style="max-height:260px;overflow-y:auto"><table><thead><tr><th>Date</th><th class="r">Underlying bars</th><th class="r">Missing</th><th class="r">Expiries</th><th class="r">Contracts</th><th>Note</th></tr></thead><tbody>
      ${days.map(([d, x]) => `<tr><td>${d}</td><td class="r">${x.underlying_bars}/${x.expected_bars}</td><td class="r">${x.missing_underlying_bars}</td><td class="r">${x.expiries || 0}</td><td class="r">${x.contracts || 0}</td><td>${esc(x.note || '')}</td></tr>`).join('')}</tbody></table></div>` : ''}`;
  }
  function toUnderCSV(ss) {
    const L = ['timestamp,open,high,low,close'];
    ss.forEach(s => s.times.forEach((t, i) => { if (s.und.o[i] != null) L.push(`${s.date} ${T(t)},${s.und.o[i]},${s.und.h[i]},${s.und.l[i]},${s.und.c[i]}`); }));
    return L.join('\n');
  }
  function toOptCSV(ss) {
    const L = ['timestamp,expiry,strike,option_type,open,high,low,close,lot_size,bid,ask'];
    ss.forEach(s => s.expiries.forEach(e => Object.entries(e.contracts).forEach(([k, c]) => {
      const [cp, K] = k.split(':');
      s.times.forEach((t, i) => { if (c.o[i] != null) L.push(`${s.date} ${T(t)},${e.expiry},${K},${cp},${c.o[i]},${c.h[i]},${c.l[i]},${c.c[i]},${e.lot_size},${c.bid[i]},${c.ask[i]}`); });
    })));
    return L.join('\n');
  }

  // ------------------------------------------------------------------ RULES pane
  function renderRules() {
    if (isOrb()) { O().rules($('#pane-rules')); return; }
    $('#pane-rules').innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">
    <div class="card"><div class="card-h"><h2>Risk disclosures</h2></div><ul class="prose" style="margin:0;padding-left:18px">
      <li>An ATM short straddle can lose heavily in a sharp directional move or a volatility expansion.</li>
      <li>Its maximum profit is the premium collected, before costs. The ₹1,000 target is a target, not a cap on loss and not a promised profit.</li>
      <li>A 36% premium stop can be overshot by gaps, illiquidity or fast markets. The default fill model fills at the bar open when price opens beyond the stop.</li>
      <li>Re-entry sells a fresh option after a loss and can compound losses.</li>
      <li>Margin requirements change and margin is not the maximum amount at risk. The maximum loss of these rules is not bounded.</li>
      <li>Fees and slippage can turn a gross profit into a net loss. Synthetic results reflect the model's assumptions, not the market.</li>
      <li>Nothing here shows the strategy is profitable or suitable for live trading. Only robust out-of-sample results on real data could support that.</li></ul></div>
    <div class="card"><div class="card-h"><h2>Formal rules</h2><span class="note">full text in docs/RULES.md</span></div><div class="prose">
      <h3>Opening range and entry candle</h3><p>Bars are labelled by start time. The OR is the candles starting 09:15–09:40 (default 30 min). The default entry candle is 09:45–09:50, known only at 09:50, which is when the trade is placed. The alternative "entry at 09:45" mode checks the 09:40–09:45 candle against the range of the five candles before it, because a candle is always inside a range it belongs to.</p>
      <h3>Entry condition</h3><p><b>Entire candle</b>: high ≤ OR high and low ≥ OR low. <b>Body</b>: open and close inside. <b>Close</b>: close inside. <b>Overlap</b>: any part of the candle touches the range. Each is looser than the one before, so they trade nested sets of days.</p>
      <h3>Position and stop</h3><p>Sell one call and one put at the listed strike nearest spot (ties go to the lower strike), on the nearest expiry with prices for both legs, at the open of the 09:50 bar. Each leg's stop = fill × 1.36, rounded up to the 0.05 tick. A stop triggers when a bar's high reaches it and fills at max(stop, bar open) plus adverse slippage. The combined-premium stop is a separate strategy.</p>
      <h3>Re-entry (candidate interpretation)</h3><p>After a leg is stopped, at each bar close: threshold = opposite leg's price × multiplier × (1 + tolerance). Sell the same-type option on the same expiry whose premium is at or below the threshold and whose strike is nearest spot, at the next bar's open, with a fresh 36% stop. Defaults: one re-entry per side, opposite leg must be open, none after a second stop, no new positions from 14:30. The alternative trigger waits until the opposite leg has decayed to 66% of its entry, the literal "put comes down to 66".</p>
      <h3>Target and exit</h3><p>Strategy mode: realised net + unrealised − estimated exit costs, across all legs. Initial mode: the same for the two original legs only, with replacements reported separately. Both are checked at bar closes and exit at the next bar's open. Otherwise everything is bought back at the 15:15 bar's open.</p>
      <h3>Same-bar double stop</h3><p>If both legs' highs cross their stops in one bar, the order is unknown, so both are filled at their conservative prices and no re-entry is considered until that bar has closed.</p></div></div>
    <div class="card"><div class="card-h"><h2>Execution and cost assumptions</h2></div><div class="prose"><ul style="padding-left:18px;margin:0">
      <li>Fills: sell at bid / buy at ask when quotes exist, otherwise the bar open ± ${state.cfg.slip_pct}% ± ${state.cfg.slip_ticks} tick. Stop slippage is ×${state.cfg.stop_slip_mult}.</li>
      <li>Charges per fill: brokerage ₹${state.cfg.brokerage_per_order}, STT ${state.cfg.stt_sell_pct}% on sells, exchange ${state.cfg.exch_pct}%, SEBI ${state.cfg.sebi_pct}%, stamp ${state.cfg.stamp_buy_pct}% on buys, GST ${state.cfg.gst_pct}% on brokerage, exchange and SEBI. These are editable assumptions, not authoritative rates; older dates had different STT and exchange charges.</li>
      <li>Targets and the loss limit are never credited on intrabar touches.</li>
      <li>Lot sizes, strikes and expiries come only from the imported data. Synthetic lot sizes are placeholders.</li>
      <li>Synthetic prices: Black-Scholes, zero rates, an ATM implied vol path plus a simple smile, on a simulated 1-minute path with sub-steps. Dates are in 2099 so they cannot be mistaken for real sessions.</li></ul></div></div>
    <div class="card"><div class="card-h"><h2>What is verified and what is not</h2></div><div class="prose"><ul style="padding-left:18px;margin:0">
      <li><b>Verified:</b> straddle rule mechanics by 42 unit tests on hand-built sessions (entry-candle timing, all four conditions, look-ahead, stop at trigger, gap fills, same-bar double stops, missing bars, the spec's ₹100/₹136/₹66/₹64/₹87.05 example, re-entry caps and triggers, targets, loss limit, combined stop, EOD with missing bars, expiry choice, costs, CSV validation and round-trip).</li>
      <li><b>Verified:</b> this browser engine reproduces the Python engine exactly: 480 session × configuration runs, 1,778 fills, zero mismatches; generator and metrics identical.</li>
      <li><b>Not verified:</b> any result on real NSE data, because none was available. Margin, historical lot-size tables and historical cost schedules are not modelled from data.</li></ul></div></div>
    </div>`;
  }

  // ------------------------------------------------------------------ boot
  renderHeader();
  renderRail();
  const h0 = (location.hash || '').slice(1);
  showTab(['session', 'backtest', 'experiments', 'data', 'rules'].includes(h0) ? h0 : 'session');
})();
