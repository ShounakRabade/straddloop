/* Strategy 3 UI: monthly four-leg stock-options structure with ₹50 protective wings. When this strategy is active it owns
   the parameter rail and the five panes; it borrows the shell's charts, formatting and tabs through the context app.js
   passes in. Every number comes from fourleg_engine.js at run time. */
(function () {
  'use strict';
  window.LabFourLeg = function (L) {
    const { $, $$, esc, inr, sgn, f2, f1, pct, store, chart, niceTicks, kv, copyText, showTab } = L;
    const F = window.FourLegEngine;
    const app = L.state;
    const active = () => app.strategy === 'fourleg';
    const ORIGINAL = F.makeConfig({});
    const SYMS = Object.keys(F.SYMBOLS);
    const kf = k => (k == null ? '—' : Number.isInteger(k) ? k.toLocaleString('en-IN') : (+k).toFixed(2));
    const kfmt = v => (Math.abs(v) >= 100000 ? (v / 100000).toFixed(1) + 'L' : Math.abs(v) >= 1000 ? (v / 1000).toFixed(1) + 'k' : v.toFixed(0));
    const LEGNAME = { SC: 'Short call', LC: 'Long call', SP: 'Short put', LP: 'Long put' };
    const REASON = {
      no_prior_expiry_in_data: 'no previous expiry in the data (first cycle)', entry_day_not_in_data: 'entry day not in the data',
      cycle_starts_before_data: 'cycle starts before the data', entry_too_close_to_expiry: 'entry day too close to expiry',
      no_underlying_price: 'no underlying price on the entry day', expiry_not_listed: 'expiry not listed on the entry day',
      no_otm_short_strike: 'no out-of-the-money short strike listed', wing_unavailable: '₹50 wing strike not listed',
      illiquid: 'a leg failed the liquidity filter', no_margin_input: 'no margin entered for this stock',
      no_margin_data: 'no margin row for this stock and entry date', data_ends_before_exit: 'data ends before the exit',
      target: 'target', scheduled: 'scheduled exit', max_loss: 'max loss', expiry_settlement: 'expiry settlement',
    };
    const rs = k => REASON[k] || String(k || '').replace(/_/g, ' ');

    // ---------------------------------------------------------------- state (per viewer)
    let cfg;
    try { cfg = F.makeConfig(Object.assign({}, ORIGINAL, store.get('cfg_fourleg', {}))); } catch (e) { cfg = F.makeConfig({}); }
    const st = {
      cfgError: null, source: 'synthetic', csv: null,
      months: 24, uniCache: null, uniKey: null,
      month: { mode: 'scenario', scenario: 'quiet_decay', symbol: 'RELIANCE', sel: null, day: null },
      bt: null, busy: false, exp: { name: 'ratio', res: null, busy: false }, decided: {},
    };
    const open = new Set(store.get('fl_open', ['Strikes', 'Quantities', 'Target & exits']));
    function diff(c) { const d = {}; for (const k of Object.keys(c)) if (JSON.stringify(c[k]) !== JSON.stringify(ORIGINAL[k])) d[k] = c[k]; return d; }
    function persist() { store.set('cfg_fourleg', diff(cfg)); }

    // ---------------------------------------------------------------- data
    function universe() {
      if (st.source === 'csv' && st.csv) return st.csv.datasets;
      const key = st.months;
      if (st.uniKey !== key) { st.uniCache = F.syntheticUniverse(SYMS, st.months); st.uniKey = key; }
      return st.uniCache;
    }
    const scenCache = new Map();
    function scenarioDs() {
      const key = st.month.scenario + '|' + st.month.symbol;
      if (!scenCache.has(key)) { if (scenCache.size > 20) scenCache.clear(); scenCache.set(key, F.scenarioDataset(st.month.scenario, st.month.symbol)); }
      return scenCache.get(key);
    }
    function dataTag() {
      const t = $('#datatag');
      if (st.source === 'csv' && st.csv && st.csv.sample) { t.textContent = 'Synthetic sample via CSV importer, not market data'; t.className = 'datatag'; }
      else if (st.source === 'csv') { t.textContent = 'User CSV data'; t.className = 'datatag csv'; }
      else { t.textContent = 'Illustrative synthetic data, not market history'; t.className = 'datatag'; }
    }

    // ---------------------------------------------------------------- rail
    const opt = (v, l) => ({ v, l: l || String(v) });
    const GROUPS = [
      ['Universe & calendar', [
        { k: 'symbols', t: 'symbols', label: 'Stocks' },
        { k: 'entry_rule', t: 'select', label: 'Entry day', opts: [opt('after_expiry', 'After the previous monthly expiry'), opt('dte', 'First day with ≤ N days to expiry')] },
        { k: 'entry_delay', t: 'range', label: 'Trading days after previous expiry', min: 0, max: 10, step: 1, unit: 'days', show: c => c.entry_rule === 'after_expiry' },
        { k: 'entry_dte', t: 'range', label: 'Enter at or below', min: 15, max: 45, step: 1, unit: 'calendar days to expiry', show: c => c.entry_rule === 'dte' },
        { k: 'min_dte', t: 'range', label: 'Skip month if fewer than', min: 8, max: 30, step: 1, unit: 'days to expiry at entry' },
      ]],
      ['Strikes', [
        { k: 'short_call_pct', t: 'range', label: 'Short call above entry price', min: 1, max: 15, step: 0.5, unit: '%' },
        { k: 'short_put_pct', t: 'range', label: 'Short put below entry price', min: 1, max: 15, step: 0.5, unit: '%' },
        { k: 'strike_round', t: 'select', label: 'Short strike rounding', opts: [opt('nearest', 'Nearest listed (ties outward)'), opt('outward', 'Next listed further out'), opt('inward', 'Next listed closer in')] },
        { k: 'wing_width', t: 'number', label: 'Wing distance (strike to strike)', step: 5, unit: '₹', hint: 'The specification fixes ₹50. Measured from the actual short strike.' },
        { k: 'missing_wing', t: 'select', label: 'If the exact wing is not listed', opts: [opt('skip', 'Skip that stock for the month'), opt('nearest', 'Authorize nearest for all months')], hint: 'Months can also be authorized one by one from the Month and Backtest views.' },
      ]],
      ['Quantities', [
        { k: 'ratio', t: 'ratio', label: 'Long-to-short presets' },
        { k: 'short_call_lots', t: 'range', label: 'Short calls', min: 1, max: 20, step: 1, unit: 'lots' },
        { k: 'long_call_lots', t: 'range', label: 'Long calls', min: 1, max: 40, step: 1, unit: 'lots' },
        { k: 'short_put_lots', t: 'range', label: 'Short puts', min: 1, max: 20, step: 1, unit: 'lots' },
        { k: 'long_put_lots', t: 'range', label: 'Long puts', min: 1, max: 40, step: 1, unit: 'lots' },
      ]],
      ['Target & exits', [
        { k: 'target_pct_margin', t: 'range', label: 'Net target (0 = none)', min: 0, max: 30, step: 0.5, unit: '% of initial margin' },
        { k: 'target_exec', t: 'select', label: 'Target exit', opts: [opt('same_close', 'At the close it is reached'), opt('next_close', 'Next day’s close')] },
        { k: 'a_exit_dte', t: 'range', label: 'Policy A: exit when fewer than', min: 1, max: 20, step: 1, unit: 'days to expiry would remain' },
        { k: 'a_max_loss_pct', t: 'range', label: 'Policy A max loss (0 = off)', min: 0, max: 100, step: 5, unit: '% of initial margin' },
        { k: 'b_mode', t: 'select', label: 'Policy B', opts: [opt('exit_before', 'Hold closer, exit before expiry'), opt('physical', 'EXPERIMENTAL: hold through expiry, physical settlement')] },
        { k: 'b_exit_dte', t: 'range', label: 'Policy B: exit when fewer than', min: 1, max: 10, step: 1, unit: 'days to expiry would remain', show: c => c.b_mode === 'exit_before' },
        { k: 'b_max_loss_pct', t: 'range', label: 'Policy B max loss (0 = off)', min: 0, max: 100, step: 5, unit: '% of initial margin' },
      ]],
      ['Margin & capital', [
        { k: 'margin_mode', t: 'select', label: 'Initial margin from', opts: [opt('model', 'Approximate SPAN-style model'), opt('fixed', 'Fixed ₹ per stock (you enter)'), opt('csv', 'Margin CSV (you import)')] },
        { k: 'scan_pct', t: 'range', label: 'Price scan range', min: 3, max: 25, step: 0.5, unit: '%', show: c => c.margin_mode === 'model' },
        { k: 'vol_scan_pct', t: 'range', label: 'Vol scan range', min: 0, max: 60, step: 5, unit: '% of IV', show: c => c.margin_mode === 'model' },
        { k: 'exposure_pct', t: 'range', label: 'Exposure margin on short notional', min: 0, max: 10, step: 0.5, unit: '%', show: c => c.margin_mode === 'model' },
        { k: 'delivery_margin', t: 'toggle', label: 'Delivery margin in expiry week', show: c => c.margin_mode === 'model' },
        { k: 'fixed_margin', t: 'fixed', label: 'Margin per stock', show: c => c.margin_mode === 'fixed' },
        { k: 'capital_buffer_pct', t: 'range', label: 'Allocated capital buffer over margin', min: 0, max: 200, step: 5, unit: '%' },
        { k: 'capital_cost_pct', t: 'range', label: 'Cost of capital', min: 0, max: 15, step: 0.5, unit: '% a year' },
      ]],
      ['Liquidity & execution', [
        { k: 'min_volume', t: 'number', label: 'Min contracts traded on entry day', step: 1, unit: 'contracts' },
        { k: 'min_oi', t: 'number', label: 'Min open interest at entry', step: 100, unit: 'contracts' },
        { k: 'max_spread_pct', t: 'range', label: 'Max bid/ask spread at entry', min: 1, max: 100, step: 1, unit: '% of mid' },
        { k: 'price_field', t: 'select', label: 'Daily price', opts: [opt('close', 'Close'), opt('settle', 'Settlement price')] },
        { k: 'use_quotes', t: 'toggle', label: 'Fill at bid/ask when quotes exist' },
        { k: 'slip_pct', t: 'range', label: 'Slippage without quotes', min: 0, max: 10, step: 0.25, unit: '% of price' },
        { k: 'slip_ticks', t: 'range', label: 'Plus ticks', min: 0, max: 10, step: 1, unit: 'ticks' },
      ]],
      ['Costs', [
        { k: 'brokerage_per_order', t: 'number', label: 'Brokerage per order', step: 1, unit: '₹' },
        { k: 'stt_sell_pct', t: 'number', label: 'STT on option sells', step: 0.005, unit: '% premium' },
        { k: 'exch_pct', t: 'number', label: 'Exchange charge', step: 0.001, unit: '% premium' },
        { k: 'sebi_pct', t: 'number', label: 'SEBI fee', step: 0.0001, unit: '%' },
        { k: 'stamp_buy_pct', t: 'number', label: 'Stamp duty on buys', step: 0.001, unit: '%' },
        { k: 'gst_pct', t: 'number', label: 'GST', step: 1, unit: '%' },
      ]],
      ['Physical settlement (experimental)', [
        { k: 'delivery_stt_pct', t: 'number', label: 'STT on delivery value', step: 0.01, unit: '%' },
        { k: 'delivery_other_pct', t: 'number', label: 'Other delivery charges', step: 0.01, unit: '%' },
        { k: 'delivery_slip_pct', t: 'number', label: 'Slippage closing delivered shares', step: 0.05, unit: '%' },
        { k: 'funding_rate_pct', t: 'number', label: 'Funding rate on a buy obligation', step: 0.5, unit: '% a year' },
        { k: 'funding_days', t: 'number', label: 'Funding days', step: 1, unit: 'days' },
      ]],
    ];

    function renderRail(rail) {
      const c = cfg;
      const ctl = d => {
        if (d.show && !d.show(c)) return '';
        const v = c[d.k], ch = d.k in ORIGINAL && JSON.stringify(v) !== JSON.stringify(ORIGINAL[d.k]) ? ' changed' : '';
        const id = 'fl_' + d.k;
        const hint = d.hint ? `<span class="hint">${esc(d.hint)}</span>` : '';
        if (d.t === 'symbols') return `<div class="ctl tog${ch}" style="grid-template-columns:minmax(0,1fr)"><label>${d.label}</label>
          <div class="row" style="gap:4px 12px">${SYMS.concat((st.csv ? st.csv.datasets.map(x => x.symbol) : []).filter(s => !SYMS.includes(s))).map(s => `<label style="display:flex;gap:5px;align-items:center;font-size:12px;color:var(--ink-2)"><input type="checkbox" data-fsym="${esc(s)}" ${c.symbols.includes(s) ? 'checked' : ''}>${esc(s)}</label>`).join('')}</div></div>`;
        if (d.t === 'ratio') {
          const rc = c.long_call_lots / c.short_call_lots, rp = c.long_put_lots / c.short_put_lots;
          return `<div class="ctl" style="grid-template-columns:minmax(0,1fr)"><label>${d.label}</label>
            <div class="seg" role="group" aria-label="Long-to-short ratio">${F.RATIOS.map(r => `<button data-fratio="${r}" aria-pressed="${Math.abs(rc - r) < 1e-9 && Math.abs(rp - r) < 1e-9}">${r.toFixed(2).replace(/0$/, '')}×</button>`).join('')}</div>
            <span class="hint">Now: calls ${c.short_call_lots}:${c.long_call_lots} (${rc.toFixed(2)}×), puts ${c.short_put_lots}:${c.long_put_lots} (${rp.toFixed(2)}×). A preset keeps the short lots and rounds the long lots to a whole lot, so 3 short at 1.25× becomes 4 long (1.33×). Four short lots give exact ratios.</span></div>`;
        }
        if (d.t === 'fixed') return `<div class="ctl" style="grid-template-columns:minmax(0,1fr)"><label>${d.label} <span class="hint" style="display:inline">(₹ for the complete four-leg position at your quantities)</span></label>
          ${c.symbols.map(s => `<div class="ctl" style="margin-top:4px"><label for="fl_fm_${esc(s)}">${esc(s)}</label><input type="number" id="fl_fm_${esc(s)}" data-ffix="${esc(s)}" value="${(c.fixed_margin || {})[s] || ''}" step="1000" placeholder="₹"></div>`).join('')}
          <span class="hint">Take it from your broker's margin calculator for the actual strikes and lots. Months without a figure are skipped.</span></div>`;
        if (d.t === 'range') return `<div class="ctl${ch}"><label for="${id}">${d.label}</label>
          <input type="number" id="${id}n" data-fk="${d.k}" value="${v}" min="${d.min}" max="${d.max}" step="${d.step}" aria-label="${esc(d.label)} value">
          <input type="range" id="${id}" data-fk="${d.k}" value="${v}" min="${d.min}" max="${d.max}" step="${d.step}">
          <span class="hint">${esc(v + (d.unit === '%' ? '%' : ' ' + d.unit))}</span>${hint}</div>`;
        if (d.t === 'select') return `<div class="ctl sel${ch}"><label for="${id}">${d.label}</label><select id="${id}" data-fk="${d.k}" data-str="1">
          ${d.opts.map(o => `<option value="${o.v}" ${String(o.v) === String(v) ? 'selected' : ''}>${esc(o.l)}</option>`).join('')}</select>${hint}</div>`;
        if (d.t === 'toggle') return `<div class="ctl tog${ch}"><label for="${id}">${d.label}</label><input type="checkbox" id="${id}" data-fk="${d.k}" data-bool="1" ${v ? 'checked' : ''}></div>`;
        return `<div class="ctl${ch}"><label for="${id}">${d.label} <span class="hint" style="display:inline">(${d.unit})</span></label><input type="number" id="${id}" data-fk="${d.k}" value="${v}" step="${d.step}">${hint}</div>`;
      };
      const auth = c.wing_authorized;
      rail.innerHTML = `
        <div class="rail-actions"><button class="btn" id="flReset" title="Restore every parameter to the baseline rules">Reset to baseline rules</button>
          <button class="btn" id="flExport">Export JSON</button></div>
        <div class="note" style="margin-bottom:8px">Strategy 3 parameters. Changes re-run the Month view; press Run on the Backtest and Experiments tabs. ● marks a parameter that differs from the baseline.</div>
        ${st.cfgError ? `<div class="errbox" style="margin-bottom:8px">${esc(st.cfgError)}</div>` : ''}
        ${GROUPS.map(([g, list]) => `<details class="grp" data-flg="${esc(g)}" ${open.has(g) ? 'open' : ''}><summary><h3>${g}</h3></summary>${list.map(ctl).join('')}</details>`).join('')}
        <details class="grp" data-flg="Authorized wings" ${open.has('Authorized wings') ? 'open' : ''}><summary><h3>Authorized wing substitutes (${auth.length})</h3></summary>
          ${auth.length ? auth.map(a => `<div class="row" style="justify-content:space-between;margin-top:6px"><span class="mono" style="font-size:12px">${esc(a)}</span><button class="btn small" data-funauth="${esc(a)}" aria-label="Revoke ${esc(a)}">Revoke</button></div>`).join('')
            : '<p class="note" style="margin:6px 0 0">None. Months whose exact ₹50 wing is not listed are skipped.</p>'}</details>
        <textarea id="flJson" class="out" style="height:90px;margin-top:6px" hidden aria-label="Configuration JSON"></textarea>`;
    }

    function setCfg(next, rerender) {
      try { cfg = F.makeConfig(next); st.cfgError = null; } catch (e) { st.cfgError = e.message; }
      persist();
      clearTimeout(setCfg.t);
      setCfg.t = setTimeout(() => { renderRail($('#rail')); if (rerender !== false) render(app.tab); }, 60);
    }
    function numOrStr(el) { return el.dataset.str ? el.value : el.dataset.bool ? el.checked : parseFloat(el.value); }
    const rail = $('#rail');
    rail.addEventListener('input', ev => {
      if (!active()) return;
      const el = ev.target;
      if (el.dataset.fk) {
        const v = numOrStr(el);
        if (typeof v === 'number' && !isFinite(v)) return;
        if (el.type === 'range') { const n = $('#fl_' + el.dataset.fk + 'n'); if (n) n.value = v; }
        setCfg(Object.assign({}, cfg, { [el.dataset.fk]: v }));
      } else if (el.dataset.fsym) {
        const s = el.dataset.fsym, set = new Set(cfg.symbols);
        if (el.checked) set.add(s); else set.delete(s);
        setCfg(Object.assign({}, cfg, { symbols: [...set] }));
      } else if (el.dataset.ffix) {
        const fm = Object.assign({}, cfg.fixed_margin), v = parseFloat(el.value);
        if (isFinite(v) && v > 0) fm[el.dataset.ffix] = v; else delete fm[el.dataset.ffix];
        setCfg(Object.assign({}, cfg, { fixed_margin: fm }), true);
      }
    });
    rail.addEventListener('toggle', ev => {
      if (!active()) return;
      const d = ev.target.closest && ev.target.closest('details[data-flg]');
      if (!d) return;
      if (d.open) open.add(d.dataset.flg); else open.delete(d.dataset.flg);
      store.set('fl_open', [...open]);
    }, true);
    rail.addEventListener('click', ev => {
      if (!active()) return;
      const b = ev.target.closest('button');
      if (!b) return;
      if (b.id === 'flReset') setCfg({});
      if (b.id === 'flExport') { const ta = $('#flJson'); ta.hidden = false; ta.value = JSON.stringify(cfg, null, 1); copyText(ta.value, b); }
      if (b.dataset.fratio) {
        const r = +b.dataset.fratio;
        setCfg(Object.assign({}, cfg, { long_call_lots: F.ratioLots(cfg.short_call_lots, r), long_put_lots: F.ratioLots(cfg.short_put_lots, r) }));
      }
      if (b.dataset.funauth) setCfg(Object.assign({}, cfg, { wing_authorized: cfg.wing_authorized.filter(x => x !== b.dataset.funauth) }));
    });
    function authorize(key) {
      if (!cfg.wing_authorized.includes(key)) setCfg(Object.assign({}, cfg, { wing_authorized: cfg.wing_authorized.concat([key]) }));
    }
    function skipMonth(key) { st.decided[key] = 'skip'; render(app.tab); }

    // ---------------------------------------------------------------- shared bits
    const legPill = lg => `<span class="pill ${lg.side < 0 ? 'stop' : 'tgt'}">${lg.side < 0 ? 'sell' : 'buy'}</span>`;
    function wingCard(ent) {
      const key = ent.month_key, w = ent.wings || {};
      const rows = ['LC', 'LP'].map(id => {
        const x = w[id];
        if (!x) return '';
        return `<tr><td>${LEGNAME[id]}</td><td class="r">${kf(x.want)}</td><td>${x.note === 'exact' ? 'listed' : '<span class="neg">not listed</span>'}</td><td class="r">${kf(x.nearest)}</td><td class="r">${x.nearest != null ? kf(Math.abs(x.nearest - (x.want + (id === 'LC' ? -cfg.wing_width : cfg.wing_width)))) : '—'}</td></tr>`;
      }).join('');
      const decided = st.decided[key] === 'skip';
      const near = ['LC', 'LP'].map(id => w[id]).filter(x => x && x.note !== 'exact').map(x => kf(x.nearest)).join(' and ');
      return `<div class="card" style="border-color:var(--warn)"><div class="card-h"><h2>Wing strike not listed · ${esc(key)}</h2><span class="note">${decided ? 'you chose to skip this month' : 'needs your decision'}</span></div>
        <div class="tbl-wrap"><table><thead><tr><th>Leg</th><th class="r">Wanted strike</th><th>Status</th><th class="r">Nearest listed beyond the short</th><th class="r">Its wing distance ₹</th></tr></thead><tbody>${rows}</tbody></table></div>
        <p class="note">The engine never substitutes a different distance on its own. Skip the stock for this month (the default), or authorize the nearest listed strike for this month only.</p>
        <div class="row"><button class="btn" data-fskip="${esc(key)}" ${decided ? 'disabled' : ''}>Skip ${esc(key)}</button>
          ${near ? `<button class="btn primary" data-fauth="${esc(key)}">Authorize nearest (${near}) for ${esc(key)}</button>` : '<span class="note">No listed strike beyond the short strike to substitute.</span>'}</div></div>`;
    }
    function bindWing(el) {
      $$('[data-fauth]', el).forEach(b => b.addEventListener('click', () => authorize(b.dataset.fauth)));
      $$('[data-fskip]', el).forEach(b => b.addEventListener('click', () => skipMonth(b.dataset.fskip)));
    }

    // ---------------------------------------------------------------- MONTH view
    function monthData() {
      if (st.month.mode === 'scenario') {
        const ds = scenarioDs(), cs = F.cycles(ds, cfg);
        const cyc = cs.filter(c => c.entry_i != null).pop() || cs[cs.length - 1];
        return { ds, cyc };
      }
      const uni = universe(), sel = st.month.sel;
      const ds = (sel && uni.find(d => d.symbol === sel.symbol)) || uni.find(d => cfg.symbols.includes(d.symbol)) || uni[0];
      if (!ds) return null;
      const cs = F.cycles(ds, cfg);
      const cyc = (sel && cs.find(c => c.expiry === sel.expiry)) || cs.find(c => c.entry_i != null) || cs[0];
      return { ds, cyc };
    }

    function renderMonth() {
      const pane = $('#pane-session');
      const md = monthData();
      const uni = st.month.mode === 'data' ? universe() : null;
      const head = `<div class="card"><div class="card-h"><h2>Month</h2>
          <div class="seg" role="group" aria-label="Month source"><button data-fmode="scenario" aria-pressed="${st.month.mode === 'scenario'}">Scenario</button><button data-fmode="data" aria-pressed="${st.month.mode === 'data'}">${st.source === 'csv' ? 'Your CSV data' : 'Synthetic history'}</button></div><span class="sp"></span>
          ${st.month.mode === 'scenario' ? `<label class="field"><span>Scenario</span><select id="flScen">${Object.entries(F.SCENARIOS).map(([k, s]) => `<option value="${k}" ${k === st.month.scenario ? 'selected' : ''}>${esc(s.label)}</option>`).join('')}</select></label>
          <label class="field"><span>Placeholder stock</span><select id="flScenSym">${SYMS.map(s => `<option ${s === st.month.symbol ? 'selected' : ''}>${s}</option>`).join('')}</select></label>`
          : md ? `<label class="field"><span>Stock</span><select id="flSelSym">${uni.map(d => `<option ${d.symbol === md.ds.symbol ? 'selected' : ''}>${esc(d.symbol)}</option>`).join('')}</select></label>
          <label class="field"><span>Expiry</span><select id="flSelEx">${F.cycles(md.ds, cfg).map(c => `<option value="${c.expiry}" ${c.expiry === md.cyc.expiry ? 'selected' : ''}>${c.expiry}${c.entry_i == null ? ' (skipped)' : ''}</option>`).join('')}</select></label>` : ''}
        </div><p class="note" style="margin:0">${st.month.mode === 'scenario' ? 'A single illustrative month from the synthetic model. Spots, strike steps and lot sizes are placeholders, not current contract specifications.' : st.source === 'csv' ? 'Months from your imported data.' : `Months from the ${st.months}-month synthetic history used by the Backtest tab.`}</p></div>`;
      if (!md || !md.cyc) { pane.innerHTML = head + '<div class="empty">No monthly cycle in this data.</div>'; bindMonthHead(pane); return; }
      const { ds, cyc } = md;
      let ent, A, B;
      try { ent = F.buildEntry(ds, cyc, cfg); A = F.simulateCycle(ds, ent, cfg, 'A'); B = F.simulateCycle(ds, ent, cfg, 'B'); }
      catch (e) { pane.innerHTML = head + `<div class="errbox">Simulation error: ${esc(e.message)}</div>`; bindMonthHead(pane); return; }
      if (ent.status !== 'ready') {
        const reason = ent.reason === 'wing_unavailable' ? wingCard(ent)
          : `<div class="card"><div class="card-h"><h2>No position this month</h2><span class="pill">skipped</span></div><p class="note" style="margin:0">${esc(ds.symbol)} · expiry ${cyc.expiry}: ${esc(rs(ent.reason))}${ent.detail ? ` (${esc(JSON.stringify(ent.detail))})` : ''}.${ent.reason === 'no_prior_expiry_in_data' ? ' Pick a later expiry.' : ''}</p></div>`;
        pane.innerHTML = head + reason;
        bindMonthHead(pane); bindWing(pane);
        return;
      }
      const legs = A.legs, Bl = B.legs, lot = ent.lot_size;
      const credit = ent.entry_cash, ss = F.structureSummary(legs, credit, ent.entry_costs);
      const path = B.path;
      if (st.month.day == null || st.month.day >= path.length || st.month.dayKey !== ds.symbol + cyc.expiry) { st.month.day = 0; st.month.dayKey = ds.symbol + cyc.expiry; }
      const md0 = ent.margin_detail;
      const strikeRows = legs.map((lg, n) => `<tr><td>${LEGNAME[lg.id]}</td><td>${legPill(lg)}</td><td class="r">${kf(Math.round(lg.theo * 100) / 100)}</td><td class="r"><b>${kf(lg.strike)}</b></td>
        <td class="r">${lg.side > 0 ? `${kf(lg.wing_dist)}${lg.wing_dist !== cfg.wing_width ? ' <span class="pill stop">authorized</span>' : ''}` : '—'}</td><td class="r">${lg.lots}</td><td class="r">${lg.qty.toLocaleString('en-IN')}</td>
        <td class="r">${f2(lg.entry_px)}</td><td class="r">${lg.entry_iv != null ? f1(lg.entry_iv * 100) + '%' : '—'}</td><td class="r">${A.exit_reason ? f2(lg.exit_px) : '—'}</td><td class="r">${B.exit_reason ? f2(Bl[n].exit_px) : '—'}</td></tr>`).join('');
      const pol = (r, name) => `<div class="card"><div class="card-h"><h2>${name}</h2>${r.status === 'traded' ? `<span class="pill ${r.exit_reason === 'target' ? 'tgt' : r.exit_reason === 'max_loss' ? 'stop' : 'eod'}">${esc(rs(r.exit_reason))}</span>` : `<span class="pill">${esc(r.status)}</span>`}</div>
        ${r.status === 'traded' ? `<dl class="kv">${kv('Exit', `${r.exit_date} · ${r.days_held} days held`)}${kv('Net P&L', `<span class="${sgn(r.net)}">${inr(r.net)}</span>`)}${kv('Gross / costs', `${inr(r.gross)} / ${inr(r.costs)}`)}
          ${kv('Return on initial margin', pct(r.roim))}${kv('Return on allocated capital', pct(r.roac))}${kv('Max adverse MTM', `<span class="neg">${inr(r.mae)}</span>`)}
          ${kv('Peak margin', `${inr(r.margin_max)} (${r.margin_change_pct >= 0 ? '+' : ''}${f1(r.margin_change_pct)}%)`)}${kv('ITM legs at exit', `${r.phys.itm_legs} · net ${r.phys.net_shares.toLocaleString('en-IN')} sh (${inr(r.phys.notional)})`)}</dl>
          ${r.settlement ? `<p class="note" style="margin:8px 0 0"><b>Physical settlement at ${f2(r.settlement.price)}:</b> net ${r.settlement.net_shares.toLocaleString('en-IN')} shares, delivery value ${inr(r.settlement.gross_delivery_value)}, closed at ${f2(r.settlement.liquidation_px)} on ${r.settlement.liquidation_date}; delivery charges ${inr(r.settlement.delivery_charges)}, funding ${inr(r.settlement.funding)}.${r.flags.includes('short_delivery_risk') ? ' <span class="neg">Short delivery: shares you do not hold would have to be delivered (auction risk not modelled).</span>' : ''}</p>` : ''}
          ${r.flags.length ? `<p class="note" style="margin:6px 0 0">Flags: ${r.flags.map(esc).join(', ')}</p>` : ''}` : `<p class="note">${esc(rs(r.reason))}</p>`}</div>`;
      const day = path[st.month.day];
      pane.innerHTML = head + `
        <div class="card"><div class="card-h"><h2>Entry · ${esc(ds.symbol)} · expiry ${cyc.expiry}</h2><span class="note">${ds.source === 'csv' ? 'user CSV' : 'synthetic'} · daily closes</span></div>
          <dl class="kv">${kv('Entry date', `${ent.entry_date} (${ent.dte_entry} days to expiry)`)}${kv('Underlying at entry', f2(ent.entry_spot))}${kv('Lot size', lot.toLocaleString('en-IN'))}
            ${kv('Opening cash flow', `<span class="${sgn(credit)}">${credit >= 0 ? 'credit ' : 'debit '}${inr(Math.abs(credit))}</span>`)}${kv('Entry costs', inr(ent.entry_costs, 0))}
            ${kv('Initial margin', `${inr(ent.margin0)}${md0.mode === 'model' ? ` <span class="note">(scan ${inr(md0.scan)} + exposure ${inr(md0.exposure)})</span>` : ` <span class="note">(${md0.mode})</span>`}`)}
            ${kv('Target (fixed at entry)', cfg.target_pct_margin > 0 ? `${inr(ent.target)} = ${cfg.target_pct_margin}% of margin` : 'none')}${kv('Allocated capital', inr(ent.allocated))}</dl>
          ${md0.mode === 'model' ? '<p class="note" style="margin:8px 0 0">Margin is an approximation (price/vol scenarios plus exposure margin), not NSE SPAN. Use a fixed figure or a margin CSV from your broker for real decisions.</p>' : ''}</div>
        <div class="card"><div class="card-h"><h2>Strikes and legs</h2><span class="note">theoretical = entry × (1 ± ${cfg.short_call_pct}% / ${cfg.short_put_pct}%); wings = actual short ± ₹${cfg.wing_width}</span></div>
          <div class="tbl-wrap"><table><thead><tr><th>Leg</th><th></th><th class="r">Theoretical</th><th class="r">Actual</th><th class="r">Wing distance ₹</th><th class="r">Lots</th><th class="r">Qty</th><th class="r">Entry</th><th class="r">IV</th><th class="r">Exit A</th><th class="r">Exit B</th></tr></thead><tbody>${strikeRows}</tbody></table></div></div>
        <div class="card"><div class="card-h"><h2>Payoff of the complete position</h2>
          <div class="legend"><span><i style="background:var(--comb)"></i>at expiry</span><span><i class="d" style="border-color:var(--accent)"></i>mark-to-market on ${day.date}</span><span><i class="m" style="background:var(--ink)"></i>spot that day</span></div></div>
          <div class="chart" id="flPay"></div>
          <div class="row" style="margin-top:8px"><label class="field" style="flex:1;min-width:200px"><span>Mark-to-market date: ${day.date} · ${day.dte} days left</span><input type="range" id="flDay" min="0" max="${path.length - 1}" value="${st.month.day}" style="accent-color:var(--accent)"></label></div>
          <dl class="kv" style="margin-top:8px">${kv('Breakevens at expiry', ss.breakevens.length ? ss.breakevens.map(x => f2(x)).join(' · ') : 'none')}${kv('Worst expiry payoff at a strike', `<span class="${sgn(ss.max_loss_at_strikes)}">${inr(ss.max_loss_at_strikes)}</span>`)}
            ${kv('Beyond the long call', `${ss.upside_slope >= 0 ? '+' : ''}${inr(ss.upside_slope)} per ₹1 rise`)}${kv('Beyond the long put', `${ss.downside_slope >= 0 ? '+' : ''}${inr(ss.downside_slope)} per ₹1 fall`)}</dl>
          <p class="note" style="margin:8px 0 0">With ${legs[1].lots} long against ${legs[0].lots} short lots the payoff is not an iron condor's: the deepest loss sits at the long strikes, and beyond them the extra long lots gain. The solid line is the payoff at expiry net of entry costs (settlement or closing costs are extra). The dashed line revalues each leg with Black-Scholes at that day's implied vol, before exit costs. Hover for values.</p></div>
        <div class="grid2">${pol(A, `Policy A · target or exit ${cfg.a_exit_dte}+ days before expiry`)}${pol(B, cfg.b_mode === 'physical' ? 'Policy B · EXPERIMENTAL hold through expiry' : `Policy B · target or hold to ${cfg.b_exit_dte} day${cfg.b_exit_dte === 1 ? '' : 's'} before expiry`)}</div>
        <div class="card"><div class="card-h"><h2>Net P&amp;L path (executable, after all costs)</h2>
          <div class="legend"><span><i style="background:var(--comb)"></i>close-out value</span><span><i class="d" style="border-color:var(--ink-2)"></i>mid MTM, before exit costs</span><span><i class="d" style="border-color:var(--good)"></i>target</span><span><i class="m" style="background:var(--call)"></i>A exit</span><span><i class="m" style="background:var(--put)"></i>B exit</span></div></div>
          <div class="chart" id="flPath"></div></div>
        <div class="grid2"><div class="card"><div class="card-h"><h2>Underlying and strikes</h2></div><div class="chart" id="flSpot"></div></div>
          <div class="card"><div class="card-h"><h2>Margin</h2><span class="note">${cfg.margin_mode === 'model' ? 'model, recomputed daily' : cfg.margin_mode}</span></div><div class="chart" id="flMargin"></div></div></div>
        <div class="card"><div class="card-h"><h2>Daily log</h2><span class="note">Policy B path; A stops at its exit</span></div><div class="tbl-wrap" style="max-height:300px;overflow-y:auto"><table><thead><tr><th>Date</th><th class="r">DTE</th><th class="r">Spot</th><th class="r">Close-out net</th><th class="r">Mid MTM</th><th class="r">Margin</th><th>Event</th></tr></thead><tbody>
          ${path.map(p => `<tr class="${p.date === A.exit_date || p.date === B.exit_date ? 'ev-exit' : p.date === ent.entry_date ? 'ev-entry' : ''}"><td>${p.date}</td><td class="r">${p.dte}</td><td class="r">${f2(p.spot)}</td><td class="r ${sgn(p.net)}">${p.net == null ? 'no price' : inr(p.net)}</td><td class="r">${p.mid == null ? '—' : inr(p.mid)}</td><td class="r">${p.margin == null ? '—' : inr(p.margin)}</td>
            <td>${[p.date === ent.entry_date ? 'entry' : '', p.date === A.exit_date ? 'A ' + rs(A.exit_reason) : '', p.date === B.exit_date ? 'B ' + rs(B.exit_reason) : ''].filter(Boolean).join(' · ')}</td></tr>`).join('')}</tbody></table></div></div>`;
      bindMonthHead(pane);
      drawMonth(ds, ent, A, B, ss);
      $('#flDay').addEventListener('input', e => { st.month.day = +e.target.value; renderMonth(); });
    }

    function drawMonth(ds, ent, A, B, ss) {
      const legs = A.legs, path = B.path, day = path[st.month.day];
      const ks = legs.map(l => l.strike), lo = Math.min(...ks, ...path.map(p => p.spot || Infinity)) * 0.9, hi = Math.max(...ks, ...path.map(p => p.spot || 0)) * 1.1;
      const N = 160, xs = Array.from({ length: N + 1 }, (_, i) => lo + (hi - lo) * i / N);
      const exp = F.payoff(legs, ent.entry_cash, ent.entry_costs, xs);
      // MTM: per-leg IV implied from that day's prices
      const ch = ds.chains[ent.expiry], j = ds.dates.indexOf(day.date), t = day.dte / 365;
      const ivs = legs.map(lg => {
        const v = F.impliedVol(lg.cp, day.spot, lg.strike, t, F.legPrice(ch.con[lg.key], j, cfg));
        return v != null ? v : (lg.entry_iv || cfg.iv_fallback / 100);
      });
      const mtm = t > 0 ? F.payoffMtm(legs, ent.entry_cash, ent.entry_costs, xs, t, ivs) : F.payoff(legs, ent.entry_cash, ent.entry_costs, xs);
      chart($('#flPay'), { h: 260, x0: lo, x1: hi, xTicks: niceTicks(lo, hi, 7), xfmt: v => v.toFixed(0), yfmt: kfmt, zero: true, aria: 'Payoff chart',
        series: [{ pts: xs.map((x, i) => [x, exp[i]]), color: 'var(--comb)' }, { pts: xs.map((x, i) => [x, mtm[i]]), color: 'var(--accent)', dash: '5 4', w: 1.6 }],
        vbands: ks.map(k => ({ x0: k - (hi - lo) / 900, x1: k + (hi - lo) / 900, fill: 'var(--line-2)' })),
        markers: day.mid != null ? [{ shape: 'dot', x: day.spot, y: day.mid, color: 'var(--ink)' }] : [],
        tip: x => { const i = Math.round((x - lo) / (hi - lo) * N); if (i < 0 || i > N) return null; return `<b>underlying ${xs[i].toFixed(1)}</b><br>expiry ${inr(exp[i])}<br>MTM ${day.date} ${inr(mtm[i])}`; } });
      const n = path.length, idx = path.map((_, i) => i), dl = i => (path[Math.round(i)] ? path[Math.round(i)].date.slice(5) : '');
      const xt = niceTicks(0, Math.max(1, n - 1), 6).filter(Number.isInteger);
      const segs = [];
      if (ent.target > 0) segs.push({ x0: 0, x1: n - 1, y: ent.target, color: 'var(--good)', dash: '4 3', label: 'target', noScale: false });
      if (cfg.a_max_loss_pct > 0) segs.push({ x0: 0, x1: n - 1, y: -cfg.a_max_loss_pct / 100 * ent.margin0, color: 'var(--call)', dash: '2 3', label: 'A max loss' });
      if (cfg.b_max_loss_pct > 0 && cfg.b_max_loss_pct !== cfg.a_max_loss_pct) segs.push({ x0: 0, x1: n - 1, y: -cfg.b_max_loss_pct / 100 * ent.margin0, color: 'var(--put)', dash: '2 3', label: 'B max loss' });
      const ai = path.findIndex(p => p.date === A.exit_date), bi = path.findIndex(p => p.date === B.exit_date);
      const mk = [];
      if (ai >= 0 && path[ai].net != null) mk.push({ shape: 'square', x: ai, y: A.status === 'traded' && A.exit_reason !== 'expiry_settlement' ? path[ai].net : A.net, color: 'var(--call)' });
      if (bi >= 0) mk.push({ shape: 'diamond', x: bi, y: B.net, color: 'var(--put)' });
      chart($('#flPath'), { h: 240, x0: 0, x1: Math.max(1, n - 1), xTicks: xt, xfmt: dl, yfmt: kfmt, zero: true, yInclude: [0], aria: 'Net P&L path', segs, markers: mk,
        series: [{ pts: path.map((p, i) => [i, p.net]), color: 'var(--comb)' }, { pts: path.map((p, i) => [i, p.mid]), color: 'var(--ink-2)', dash: '4 3', w: 1.4 }], snap: idx,
        tip: i => { const p = path[i]; return p ? `<b>${p.date}</b> · ${p.dte}d left<br>spot ${f2(p.spot)}<br>close-out ${p.net == null ? 'no price' : inr(p.net)}<br>mid ${p.mid == null ? '—' : inr(p.mid)}` : null; } });
      chart($('#flSpot'), { h: 200, x0: 0, x1: Math.max(1, n - 1), xTicks: xt, xfmt: dl, yfmt: v => v.toFixed(0), aria: 'Underlying',
        segs: legs.map(l => ({ x0: 0, x1: n - 1, y: l.strike, color: l.side < 0 ? 'var(--bad)' : 'var(--good)', dash: '3 3', label: `${l.id} ${kf(l.strike)}` })),
        series: [{ pts: path.map((p, i) => [i, p.spot]), color: 'var(--ink)' }], snap: idx,
        tip: i => { const p = path[i]; return p ? `<b>${p.date}</b><br>${f2(p.spot)}` : null; } });
      chart($('#flMargin'), { h: 200, x0: 0, x1: Math.max(1, n - 1), xTicks: xt, xfmt: dl, yfmt: kfmt, aria: 'Margin', yInclude: [0],
        series: [{ pts: path.map((p, i) => [i, p.margin]), color: 'var(--reentry)' }], snap: idx,
        tip: i => { const p = path[i]; return p ? `<b>${p.date}</b><br>margin ${p.margin == null ? '—' : inr(p.margin)}` : null; } });
    }

    function bindMonthHead(pane) {
      $$('[data-fmode]', pane).forEach(b => b.addEventListener('click', () => { st.month.mode = b.dataset.fmode; st.month.day = null; renderMonth(); }));
      const sc = $('#flScen', pane); if (sc) sc.addEventListener('change', () => { st.month.scenario = sc.value; st.month.day = null; renderMonth(); });
      const ss = $('#flScenSym', pane); if (ss) ss.addEventListener('change', () => { st.month.symbol = ss.value; st.month.day = null; renderMonth(); });
      const sy = $('#flSelSym', pane); if (sy) sy.addEventListener('change', () => { st.month.sel = { symbol: sy.value, expiry: null }; st.month.day = null; renderMonth(); });
      const se = $('#flSelEx', pane); if (se) se.addEventListener('change', () => { st.month.sel = { symbol: $('#flSelSym').value, expiry: se.value }; st.month.day = null; renderMonth(); });
    }

    // ---------------------------------------------------------------- BACKTEST
    const MROWS = [
      ['Months', null],
      ['traded', 'Months traded', 'n', 'Stock-months with a position. Both policies trade identical entries.'],
      ['pct_target', 'Months reaching the target', 'pct', 'Share of traded months closed at the net target.'],
      ['avg_days_to_target', 'Average days to target', 'd', 'Calendar days from entry to the target exit.'],
      ['avg_days_held', 'Average days held', 'd', ''],
      ['P&L after all costs', null],
      ['net_pnl', 'Total net P&L', 'inr', 'Sum over all traded stock-months.'],
      ['avg_net', 'Average net per stock-month', 'inr', ''],
      ['ci95', '95% interval of that average', 'ci', 'Wide intervals mean the sample cannot tell the result from zero.'],
      ['avg_month_net', 'Average net per calendar month', 'inr', 'All selected stocks combined.'],
      ['pct_positive_months', 'Positive calendar months', 'pct', ''],
      ['win_rate', 'Winning stock-months', 'pct', ''],
      ['largest_loss', 'Worst stock-month', 'inr', ''],
      ['costs', 'Costs paid', 'rs', 'Brokerage, STT, exchange, SEBI, stamp and GST on every fill; slippage is in the prices.'],
      ['Return', null],
      ['total_roim_pct', 'Return on initial margin', 'pct', 'Total net ÷ total initial margin of the traded months.'],
      ['avg_roim_pct', 'Average monthly return on margin', 'pct', ''],
      ['total_roac_pct', 'Return on allocated capital', 'pct', 'Allocated = margin × (1 + buffer) + any net debit.'],
      ['Risk', null],
      ['max_adverse_mtm', 'Maximum adverse MTM', 'inr', 'Worst close-out value of any position while open.'],
      ['avg_adverse_mtm', 'Average adverse MTM', 'inr', ''],
      ['max_drawdown', 'Maximum drawdown', 'inr', 'Daily portfolio equity: realised plus open positions at close-out value.'],
      ['avg_margin_change_pct', 'Average peak margin vs entry', 'pctc', 'How much margin rose while positions were open.'],
      ['max_margin_change_pct', 'Largest peak margin vs entry', 'pctc', ''],
      ['pct_itm_at_exit', 'Months with an ITM leg at exit', 'pct', 'Physically settled if held to expiry.'],
      ['max_deliverable_notional', 'Largest net deliverable notional', 'rs', 'Net shares × spot at the exit day, had the position been held to expiry.'],
      ['settled_physically', 'Months settled by delivery', 'n', 'Only in the experimental hold-through-expiry mode.'],
    ];
    function fm(v, t) {
      if (v == null || (typeof v === 'number' && !isFinite(v))) return '—';
      if (t === 'inr') return `<span class="${sgn(v)}">${inr(v)}</span>`;
      if (t === 'rs') return inr(v);
      if (t === 'pct') return pct(v);
      if (t === 'pctc') return (v >= 0 ? '+' : '') + f1(v) + '%';
      if (t === 'd') return f1(v) + ' d';
      if (t === 'ci') return `${inr(v[0])} … ${inr(v[1])}`;
      return String(v);
    }
    function runBacktest() {
      if (st.busy) return;
      st.busy = true; renderBacktest();
      setTimeout(() => {
        const t0 = performance.now();
        try {
          const uni = universe();
          const out = F.run(uni, cfg);
          out.split = { A: F.splitMetrics(out.A), B: F.splitMetrics(out.B) };
          out.ms = performance.now() - t0; out.source = st.source; out.at = new Date().toISOString(); out.months = st.months;
          st.bt = out;
          app.runLog.unshift({ at: new Date().toLocaleTimeString(), strategy: 'Four-leg', label: 'Backtest', hash: L.E.hashConfig(cfg), source: st.source, sessions: out.A.length, changes: Object.keys(diff(cfg)).join(', ') || '(baseline rules)' });
        } catch (e) { st.bt = { error: e.message }; }
        st.busy = false; renderBacktest();
      }, 30);
    }
    function renderBacktest() {
      const pane = $('#pane-backtest');
      const res = st.bt;
      const head = `<div class="card"><div class="card-h"><h2>Backtest · both exit policies on identical entries</h2><span class="sp"></span>
          ${st.source === 'csv' ? '<span class="note">your CSV data</span>' : `<label class="field"><span>Synthetic history</span><select id="flMonths">${[12, 24, 36].map(m => `<option value="${m}" ${m === st.months ? 'selected' : ''}>${m} months × ${SYMS.length} stocks</option>`).join('')}</select></label>`}
          <button class="btn primary" id="flRun" ${st.busy ? 'disabled' : ''}>${st.busy ? 'Running…' : 'Run backtest'}</button></div>
        <p class="note" style="margin:0">${st.source === 'csv' ? 'Runs every selected stock and monthly expiry in the imported files.' : '<b>Synthetic model, not market history.</b> Results describe the model’s assumptions (implied versus realised vol, skew, spreads), not RELIANCE, HDFCBANK, ICICIBANK or SBIN. Import real daily option data on the Data tab for a genuine test.'}</p></div>`;
      if (!res) { pane.innerHTML = head + `<div class="empty">${st.busy ? '<span class="spin">Generating data and running…</span>' : 'Press Run backtest.'}</div>`; bindBt(pane); return; }
      if (res.error) { pane.innerHTML = head + `<div class="errbox">${esc(res.error)}</div>`; bindBt(pane); return; }
      const mA = res.metrics.A, mB = res.metrics.B, cmp = res.comparison;
      if (!mA.traded) {
        pane.innerHTML = head + `<div class="empty">No month was traded. Skipped: ${esc(Object.entries(mA.skipped).map(([k, v]) => `${rs(k)} (${v})`).join(', ') || 'none')}</div>` + skippedHtml(res);
        bindBt(pane); bindWing(pane); return;
      }
      const table = `<div class="card"><div class="card-h"><h2>Policy comparison</h2><span class="note">${res.source === 'csv' ? 'user CSV' : `SYNTHETIC ${res.months} months`} · ${res.ms.toFixed(0)} ms · ${mA.tail_note}</span></div>
        <div class="tbl-wrap"><table><thead><tr><th>Metric</th><th class="r">A · exit ${cfg.a_exit_dte}+ days before expiry</th><th class="r">B · ${cfg.b_mode === 'physical' ? 'through expiry (experimental)' : `exit ${cfg.b_exit_dte}+ day${cfg.b_exit_dte === 1 ? '' : 's'} before`}</th><th></th></tr></thead><tbody>
        ${MROWS.map(r => r[1] == null ? `<tr><td colspan="4" style="color:var(--muted);font-family:var(--font-sans);text-transform:uppercase;font-size:11px;letter-spacing:.05em;background:var(--panel-2)">${r[0]}</td></tr>`
          : `<tr><td style="font-family:var(--font-sans)">${r[1]}</td><td class="r">${fm(mA[r[0]], r[2])}</td><td class="r">${fm(mB[r[0]], r[2])}</td><td style="white-space:normal;color:var(--muted);font-family:var(--font-sans);font-size:11px;min-width:180px">${r[3] || ''}</td></tr>`).join('')}
        <tr><td style="font-family:var(--font-sans)">Exit reasons</td><td class="r">${esc(Object.entries(mA.exit_reasons).map(([k, v]) => `${rs(k)} ${v}`).join(' · '))}</td><td class="r">${esc(Object.entries(mB.exit_reasons).map(([k, v]) => `${rs(k)} ${v}`).join(' · '))}</td><td></td></tr>
        </tbody></table></div></div>`;
      const held = cmp.held_beyond_schedule ? `<dl class="kv">${kv('Months A exited on schedule', cmp.held_beyond_schedule)}${kv('Extra days B held (avg)', f1(cmp.held_extra_days_avg))}
          ${kv('Incremental P&L in those months (avg)', fm(cmp.held_incremental_mean, 'inr'))}${kv('Median', fm(cmp.held_incremental_median, 'inr'))}${kv('Holding helped', pct(cmp.held_pct_helped))}
          ${kv('Worst / best month', `${fm(cmp.held_worst, 'inr')} / ${fm(cmp.held_best, 'inr')}`)}${kv('Cost of capital for the extra days', inr(cmp.held_capital_cost))}
          ${kv('Incremental after capital cost (total)', fm(cmp.held_incremental_after_capital, 'inr'))}${kv('Worst MTM after A had exited', fm(cmp.held_worst_mtm_after_a_exit, 'inr'))}</dl>` : '<p class="note">Policy A never reached its scheduled exit, so there is no holding period to compare.</p>';
      const cmpCard = `<div class="card"><div class="card-h"><h2>Does holding closer to expiry pay for the extra risk?</h2><span class="note">B minus A, same entries</span></div>
        <dl class="kv">${kv('Months compared', cmp.pairs)}${kv('Incremental P&L, total', fm(cmp.incremental_total, 'inr'))}${kv('Per month', fm(cmp.incremental_mean, 'inr'))}${kv('95% interval per month', fm(cmp.incremental_ci95, 'ci'))}${kv('B better', pct(cmp.pct_b_better))}</dl>
        <h3 style="margin-top:12px">Months where A took its scheduled exit and B kept holding</h3>${held}
        <p class="note" style="margin:8px 0 0">Theta favours the short legs only while the underlying stays between the strikes. The extra long lots, a move toward the short strikes and changes in implied vol can outweigh it, so the answer depends on the data; the interval shows whether the sample can tell.</p></div>`;
      const sym = pol => `<table><thead><tr><th>Stock</th><th class="r">Months</th><th class="r">Net</th><th class="r">Target hit</th><th class="r">ROIM</th><th class="r">Worst</th></tr></thead><tbody>
        ${Object.entries(res.metrics[pol].by_symbol).map(([s, b]) => `<tr><td>${esc(s)}</td><td class="r">${b.traded}</td><td class="r ${sgn(b.net)}">${inr(b.net)}</td><td class="r">${pct(b.pct_target)}</td><td class="r">${pct(b.roim_pct)}</td><td class="r neg">${inr(b.worst)}</td></tr>`).join('')}</tbody></table>`;
      const months = [...new Set(Object.keys(mA.monthly).concat(Object.keys(mB.monthly)))].sort();
      const sp = res.split;
      const splitRow = (lab, a, b) => a && b ? `<tr><td>${lab}</td><td class="r">${a.traded || 0}</td><td class="r">${fm(a.net_pnl, 'inr')}</td><td class="r">${fm(a.total_roim_pct, 'pct')}</td><td class="r">${fm(b.net_pnl, 'inr')}</td><td class="r">${fm(b.total_roim_pct, 'pct')}</td></tr>` : '';
      pane.innerHTML = head + table + cmpCard + `
        <div class="grid2"><div class="card"><div class="card-h"><h2>Portfolio equity</h2><div class="legend"><span><i style="background:var(--call)"></i>A</span><span><i style="background:var(--put)"></i>B</span></div></div><div class="chart" id="flEq"></div></div>
          <div class="card"><div class="card-h"><h2>Drawdown</h2><div class="legend"><span><i style="background:var(--call)"></i>A</span><span><i style="background:var(--put)"></i>B</span></div></div><div class="chart" id="flDD"></div></div></div>
        <div class="grid2"><div class="card"><div class="card-h"><h2>By stock · A</h2></div><div class="tbl-wrap">${sym('A')}</div></div><div class="card"><div class="card-h"><h2>By stock · B</h2></div><div class="tbl-wrap">${sym('B')}</div></div></div>
        <div class="grid2"><div class="card"><div class="card-h"><h2>Calendar months</h2></div><div class="tbl-wrap" style="max-height:280px;overflow-y:auto"><table><thead><tr><th>Month</th><th class="r">A net</th><th class="r">B net</th></tr></thead><tbody>
          ${months.map(k => `<tr><td>${k}</td><td class="r ${sgn(mA.monthly[k])}">${mA.monthly[k] != null ? inr(mA.monthly[k]) : '—'}</td><td class="r ${sgn(mB.monthly[k])}">${mB.monthly[k] != null ? inr(mB.monthly[k]) : '—'}</td></tr>`).join('')}</tbody></table></div></div>
          <div class="card"><div class="card-h"><h2>Earlier vs later part of the sample</h2>${sp.A ? `<span class="note">split at ${sp.A.split_date}</span>` : ''}</div>
          ${sp.A && sp.B ? `<div class="tbl-wrap"><table><thead><tr><th>Part</th><th class="r">Months</th><th class="r">A net</th><th class="r">A ROIM</th><th class="r">B net</th><th class="r">B ROIM</th></tr></thead><tbody>${splitRow('First 60%', sp.A.early, sp.B.early)}${splitRow('Last 40%', sp.A.late, sp.B.late)}</tbody></table></div>
          <p class="note">No parameter was fitted here, so this is a stability check. It becomes an out-of-sample test only if you choose settings using the first part alone and then judge them on the second.</p>` : '<p class="note">Too few months to split.</p>'}</div></div>
        ${skippedHtml(res)}
        <div class="card"><div class="card-h"><h2>Months</h2><span class="note">click a row to open it in the Month view</span><span class="sp"></span><button class="btn small" id="flCsv">Copy trades CSV</button><button class="btn small" id="flJsonRun">Copy run record</button></div>
          <textarea id="flOut" class="out" hidden aria-label="Export"></textarea>
          <div class="tbl-wrap" style="max-height:420px;overflow-y:auto"><table><thead><tr><th>Stock</th><th>Expiry</th><th>Entry</th><th class="r">Short C / P</th><th class="r">Long C / P</th><th class="r">Margin</th><th>A exit</th><th class="r">A net</th><th>B exit</th><th class="r">B net</th></tr></thead><tbody>
          ${res.A.map((a, k) => { const b = res.B[k]; if (a.status !== 'traded') return ''; const L4 = a.legs; return `<tr class="clickable" data-fopen="${esc(a.symbol)}|${a.expiry}"><td>${esc(a.symbol)}</td><td>${a.expiry}</td><td>${a.entry_date}</td><td class="r">${kf(L4[0].strike)} / ${kf(L4[2].strike)}</td><td class="r">${kf(L4[1].strike)} / ${kf(L4[3].strike)}</td><td class="r">${inr(a.margin0)}</td>
            <td>${a.exit_date} · ${esc(rs(a.exit_reason))}</td><td class="r ${sgn(a.net)}">${inr(a.net)}</td><td>${b.status === 'traded' ? `${b.exit_date} · ${esc(rs(b.exit_reason))}` : esc(b.status)}</td><td class="r ${sgn(b.net)}">${b.status === 'traded' ? inr(b.net) : '—'}</td></tr>`; }).join('')}</tbody></table></div></div>`;
      bindBt(pane); bindWing(pane);
      drawEquity(mA, mB);
      $$('[data-fopen]', pane).forEach(tr => tr.addEventListener('click', () => { const [s, e] = tr.dataset.fopen.split('|'); st.month.mode = 'data'; st.month.sel = { symbol: s, expiry: e }; st.month.day = null; showTab('session'); }));
      $('#flCsv').addEventListener('click', e => { const ta = $('#flOut'); ta.hidden = false; ta.value = tradesCSV(res); copyText(ta.value, e.target); });
      $('#flJsonRun').addEventListener('click', e => {
        const strip = m => { const o = Object.assign({}, m); delete o.equity_curve; return o; };
        const ta = $('#flOut'); ta.hidden = false;
        ta.value = JSON.stringify({ generated: res.at, data_source: res.source === 'csv' ? 'user CSV' : 'synthetic (illustrative)', config_hash: L.E.hashConfig(cfg), config: res.config, metrics: { A: strip(res.metrics.A), B: strip(res.metrics.B) }, comparison: Object.assign({}, res.comparison, { held_rows: undefined }) }, null, 1);
        copyText(ta.value, e.target);
      });
    }
    function skippedHtml(res) {
      const sk = res.A.filter(r => r.status !== 'traded' && r.reason !== 'no_prior_expiry_in_data');
      if (!sk.length) return '';
      const wings = sk.filter(r => r.reason === 'wing_unavailable');
      return `<div class="card"><div class="card-h"><h2>Skipped or excluded months (${sk.length})</h2><span class="note">the first cycle of each stock has no previous expiry and is not listed</span></div>
        <div class="tbl-wrap" style="max-height:260px;overflow-y:auto"><table><thead><tr><th>Stock</th><th>Expiry</th><th>Reason</th><th>Detail</th><th></th></tr></thead><tbody>
        ${sk.map(r => `<tr><td>${esc(r.symbol)}</td><td>${r.expiry}</td><td>${esc(rs(r.reason))}</td><td style="white-space:normal">${r.reason === 'wing_unavailable' ? ['LC', 'LP'].filter(id => r.wings[id].note !== 'exact').map(id => `${id} wanted ${kf(r.wings[id].want)}, nearest ${kf(r.wings[id].nearest)}`).join('; ') : r.detail ? esc(JSON.stringify(r.detail)) : ''}</td>
          <td>${r.reason === 'wing_unavailable' && wings.length ? `<button class="btn small" data-fauth="${esc(r.month_key)}">Authorize nearest</button>` : ''}</td></tr>`).join('')}</tbody></table></div>
        ${wings.length ? '<p class="note">Authorizing re-runs with the nearest listed strike for that stock-month only; the wing distance is then shown as authorized. Press Run again to refresh.</p>' : ''}</div>`;
    }
    function drawEquity(mA, mB) {
      const dates = [...new Set(mA.equity_curve.map(c => c.date).concat(mB.equity_curve.map(c => c.date)))].sort();
      const pos = new Map(dates.map((d, i) => [d, i]));
      const ser = (m, k) => m.equity_curve.map(c => [pos.get(c.date), c[k]]);
      const xt = niceTicks(0, Math.max(1, dates.length - 1), 6).filter(Number.isInteger);
      const dl = i => (dates[Math.round(i)] || '').slice(2, 7);
      const look = (m, i) => { const c = m.equity_curve.filter(x => pos.get(x.date) <= i).pop(); return c || null; };
      const spec = (k, aria) => ({ h: 220, x0: 0, x1: Math.max(1, dates.length - 1), xTicks: xt, xfmt: dl, yfmt: kfmt, zero: true, yInclude: [0], aria,
        series: [{ pts: ser(mA, k), color: 'var(--call)', w: 1.8 }, { pts: ser(mB, k), color: 'var(--put)', w: 1.8 }], snap: dates.map((_, i) => i),
        tip: i => { const a = look(mA, i), b = look(mB, i); return `<b>${dates[i]}</b><br>A ${a ? inr(a[k]) : '—'}<br>B ${b ? inr(b[k]) : '—'}`; } });
      chart($('#flEq'), spec('equity', 'Portfolio equity'));
      chart($('#flDD'), spec('dd', 'Drawdown'));
    }
    function tradesCSV(res) {
      const rows = [['policy', 'symbol', 'expiry', 'entry_date', 'spot', 'sc_theo', 'sc', 'lc', 'sp_theo', 'sp', 'lp', 'lc_wing', 'lp_wing', 'lots_sc_lc_sp_lp', 'lot_size', 'entry_cash', 'entry_costs', 'margin0', 'target', 'allocated', 'exit_date', 'exit_reason', 'gross', 'costs', 'net', 'roim_pct', 'roac_pct', 'mae', 'margin_change_pct', 'flags'].join(',')];
      for (const r of res.A.concat(res.B)) {
        if (r.status !== 'traded') continue;
        const l = r.legs;
        rows.push([r.policy, r.symbol, r.expiry, r.entry_date, r.entry_spot, l[0].theo.toFixed(2), l[0].strike, l[1].strike, l[2].theo.toFixed(2), l[2].strike, l[3].strike, l[1].wing_dist, l[3].wing_dist,
          l.map(x => x.lots).join('/'), r.lot_size, r.entry_cash.toFixed(2), r.entry_costs.toFixed(2), r.margin0.toFixed(2), r.target.toFixed(2), r.allocated.toFixed(2), r.exit_date, r.exit_reason,
          r.gross.toFixed(2), r.costs.toFixed(2), r.net.toFixed(2), r.roim.toFixed(3), r.roac.toFixed(3), r.mae.toFixed(2), r.margin_change_pct.toFixed(2), r.flags.join(';')].join(','));
      }
      return rows.join('\n');
    }
    function bindBt(pane) {
      const b = $('#flRun', pane); if (b) b.addEventListener('click', runBacktest);
      const m = $('#flMonths', pane); if (m) m.addEventListener('change', () => { st.months = +m.value; st.bt = null; renderBacktest(); });
    }

    // ---------------------------------------------------------------- EXPERIMENTS
    function renderExperiments() {
      const pane = $('#pane-experiments'), x = st.exp;
      const res = x.res && x.res.name === x.name ? x.res : null;
      pane.innerHTML = `<div class="card"><div class="card-h"><h2>Parameter sweeps</h2><span class="note">both policies, same data as the Backtest tab</span></div>
        <div class="seg" role="group" aria-label="Sweep">${Object.entries(F.SWEEPS).map(([k, s]) => `<button data-fsw="${k}" aria-pressed="${k === x.name}">${esc(s[0].replace(/ \(.*\)$/, ''))}</button>`).join('')}</div>
        <div class="row" style="margin-top:10px"><button class="btn primary" id="flSwRun" ${x.busy ? 'disabled' : ''}>${x.busy ? 'Running…' : 'Run sweep'}</button><span class="note">${esc(F.SWEEPS[x.name][0])} · ${F.SWEEPS[x.name][1].length} configurations · other settings as in the rail</span></div></div>
        ${res ? `<div class="card"><div class="card-h"><h2>${esc(res.title)}</h2><span class="note">${res.configs_tested} configurations on the same data: the best row is in-sample and flattered by selection</span></div>
        <div class="tbl-wrap"><table><thead><tr><th>Variant</th><th class="r">Months</th><th class="r">A net</th><th class="r">A target</th><th class="r">A ROIM</th><th class="r">A max DD</th><th class="r">B net</th><th class="r">B target</th><th class="r">B ROIM</th><th class="r">B max DD</th><th class="r">B worst MTM</th></tr></thead><tbody>
        ${res.rows.map(r => `<tr><td style="font-family:var(--font-sans)">${esc(r.label)}</td><td class="r">${r.A.traded || 0}</td><td class="r">${fm(r.A.net_pnl, 'inr')}</td><td class="r">${fm(r.A.pct_target, 'pct')}</td><td class="r">${fm(r.A.total_roim_pct, 'pct')}</td><td class="r">${fm(r.A.max_drawdown, 'inr')}</td>
          <td class="r">${fm(r.B.net_pnl, 'inr')}</td><td class="r">${fm(r.B.pct_target, 'pct')}</td><td class="r">${fm(r.B.total_roim_pct, 'pct')}</td><td class="r">${fm(r.B.max_drawdown, 'inr')}</td><td class="r">${fm(r.B.max_adverse_mtm, 'inr')}</td></tr>`).join('')}</tbody></table></div>
        ${res.name === 'ratio' ? '<p class="note">Ratios use 4 short lots per side so 1.25× and 1.75× are whole lots (5 and 7 long). The last row is the baseline 3 short / 5 long, which is 1.67×, not one of the five listed ratios.</p>' : ''}
        ${res.name === 'wing' ? '<p class="note">The specification fixes the wing at ₹50. Other widths are shown only to show how sensitive the result is to it.</p>' : ''}</div>`
        : `<div class="empty">${x.busy ? '<span class="spin">Running…</span>' : 'Pick a sweep and press Run.'}</div>`}
        <div class="card"><div class="card-h"><h2>Reading these results</h2></div><ul class="prose" style="margin:0;padding-left:18px">
          <li>Every row is tested on the same months. Choosing the best row and reporting its figure overstates what to expect.</li>
          <li>A setting worth trusting stays reasonable across its neighbours and across both halves of the sample (Backtest tab).</li>
          <li>On synthetic data the sweep shows how the model responds, not how the stocks behave.</li></ul></div>`;
      $$('[data-fsw]', pane).forEach(b => b.addEventListener('click', () => { x.name = b.dataset.fsw; renderExperiments(); }));
      $('#flSwRun', pane).addEventListener('click', () => {
        x.busy = true; renderExperiments();
        setTimeout(() => {
          try { x.res = F.sweep(universe(), x.name, diff(cfg)); app.runLog.unshift({ at: new Date().toLocaleTimeString(), strategy: 'Four-leg', label: 'Sweep ' + x.name, hash: L.E.hashConfig(cfg), source: st.source, sessions: x.res.rows.length, changes: Object.keys(diff(cfg)).join(', ') || '(baseline rules)' }); }
          catch (e) { x.res = null; alert('Sweep failed: ' + e.message); }
          x.busy = false; renderExperiments();
        }, 30);
      });
    }

    // ---------------------------------------------------------------- DATA
    function renderData() {
      const pane = $('#pane-data'), rep = st.csv && st.csv.report;
      pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">
      <div class="card"><div class="card-h"><h2>Data status · Strategy 3</h2></div>
        <dl class="kv">${kv('Active source', st.source === 'csv' ? (st.csv.sample ? 'Synthetic sample via importer' : 'User CSV') : 'Illustrative synthetic model')}${kv('Real NSE history', 'Not available here')}${kv('Stocks loaded from CSV', st.csv ? st.csv.datasets.length : 0)}</dl>
        <p class="note" style="margin:8px 0 0">NSE's data hosts were blocked from the environment this lab was built in, so it ships with no market data and no historical result. Daily data is enough for this strategy: NSE F&amp;O bhavcopy files (stock options: instrument OPTSTK, or STO in the newer layout) carry each contract's close, settlement price, contracts traded, open interest and, in the newer layout, lot size and the underlying price. Download them for your test period, concatenate, and import here, or use the Python engine for large files.</p>
        ${st.source === 'csv' ? '<div class="row" style="margin-top:8px"><button class="btn" id="flUseSyn">Switch back to synthetic data</button></div>' : ''}</div>
      <div class="card"><div class="card-h"><h2>Import CSV</h2></div>
        <div class="row">
          <label class="field"><span>Options CSV (required)</span><input type="file" id="flFO" accept=".csv,text/csv"></label>
          <label class="field"><span>Underlying CSV (optional)</span><input type="file" id="flFU" accept=".csv,text/csv"></label>
          <label class="field"><span>Margin CSV (optional)</span><input type="file" id="flFM" accept=".csv,text/csv"></label>
          <label class="field"><span>Symbol if the file has none</span><input id="flFS" placeholder="e.g. SBIN" style="width:120px"></label>
          <button class="btn primary" id="flLoad">Validate and load</button><button class="btn" id="flSample">Load a synthetic sample through the importer</button></div>
        <p class="note" style="margin:8px 0 0">Files are read in your browser and never uploaded. Python: <code class="mono">python -m straddle_lab.cli backtest --strategy fourleg --options o.csv [--underlying u.csv] [--margin-csv m.csv]</code></p>
        <div id="flImp" style="margin-top:10px">${rep ? reportHtml(rep) : ''}</div></div>
      <div class="card"><div class="card-h"><h2>File format (daily)</h2></div><div class="grid2">
        <div><h3>Options CSV</h3><div class="tbl-wrap"><table><tbody>
          <tr><td>date</td><td style="white-space:normal">trade date, <code>YYYY-MM-DD</code> or <code>DD-MMM-YYYY</code></td></tr><tr><td>symbol</td><td>e.g. RELIANCE</td></tr><tr><td>expiry</td><td>contract expiry</td></tr>
          <tr><td>strike, option_type</td><td>CE / PE</td></tr><tr><td>close</td><td>required; open/high/low optional</td></tr><tr><td>lot_size</td><td style="white-space:normal">required, valid on that date (never assumed)</td></tr>
          <tr><td>settle, bid, ask, volume, oi, underlying</td><td style="white-space:normal">optional. Bid/ask are used for fills; volume and OI for the liquidity filter; underlying replaces the underlying file.</td></tr></tbody></table></div>
          <p class="note">Bhavcopy headers are mapped automatically where recognised (e.g. TckrSymb, XpryDt, StrkPric, OptnTp, ClsPric, SttlmPric, NewBrdLotQty, TtlTradgVol, OpnIntrst, UndrlygPric; or the older SYMBOL, EXPIRY_DT, STRIKE_PR, OPTION_TYP, CLOSE, SETTLE_PR, CONTRACTS, OPEN_INT). Check the import report.</p></div>
        <div><h3>Underlying CSV</h3><p class="note" style="margin-top:4px"><code>date, symbol, close</code> and optionally open, high, low. Physical settlement uses the next day's open.</p>
          <h3 style="margin-top:12px">Margin CSV</h3><p class="note" style="margin-top:4px"><code>date, symbol, margin</code>: the initial margin of the complete four-leg position entered that day, for example from your broker's margin calculator for the strikes and lots the Month view shows. Extra dates give the margin path while the position is open. Select <b>Margin CSV</b> in the rail.</p>
          <textarea class="out" readonly style="height:64px" aria-label="Example">date,symbol,expiry,strike,option_type,close,settle,lot_size,volume,oi
2099-02-02,SBIN,2099-02-24,840,CE,9.85,9.80,750,412,51000</textarea><p class="note">The example row only shows the layout. It is not a real quote.</p></div></div></div>
      <div class="card"><div class="card-h"><h2>Validation performed</h2></div><ul class="prose" style="margin:0;padding-left:18px">
        <li>Required columns; non-stock-option rows dropped when an instrument column is present; dates parsed; bad strike, type, lot size or close dropped; inconsistent OHLC dropped; rows after their expiry and duplicates dropped; crossed quotes blanked.</li>
        <li>Lot size taken per date and expiry. A lot-size change within an expiry is reported, since it usually means a corporate action that also adjusts strikes.</li>
        <li>In simulation: strikes must have a price on the entry day; the exact ₹50 wing must be listed; a leg with no trades that day fails the liquidity filter; a missing price postpones a scheduled exit and is flagged.</li>
        <li>Not checked automatically: corporate actions (bonus, split, special dividend) that change strikes and lot sizes mid-contract. Check them for each stock in your period.</li></ul></div></div>`;
      $('#flLoad', pane).addEventListener('click', () => {
        const fo = $('#flFO').files[0], fu = $('#flFU').files[0], fmg = $('#flFM').files[0];
        if (!fo) { $('#flImp').innerHTML = '<div class="errbox">Choose the options file.</div>'; return; }
        $('#flImp').innerHTML = '<span class="spin">Reading and validating…</span>';
        Promise.all([fo.text(), fu ? fu.text() : null, fmg ? fmg.text() : null]).then(([a, b, c]) => importCSV(a, b, c, ($('#flFS').value || '').trim().toUpperCase() || null, false))
          .catch(e => { $('#flImp').innerHTML = `<div class="errbox">Could not read the files: ${esc(e.message)}</div>`; });
      });
      $('#flSample', pane).addEventListener('click', () => { const t = F.toCSV(F.syntheticUniverse(['RELIANCE', 'SBIN'], 4)); importCSV(t.options, t.underlying, null, null, true); });
      const back = $('#flUseSyn', pane); if (back) back.addEventListener('click', () => { st.source = 'synthetic'; st.bt = null; st.exp.res = null; st.month.sel = null; dataTag(); renderData(); renderRail($('#rail')); });
    }
    function importCSV(a, b, c, sym, sample) {
      let out;
      try { out = F.loadCSV(a, b, c, sym); } catch (e) { $('#flImp').innerHTML = `<div class="errbox">Import failed: ${esc(e.message)}</div>`; return; }
      const { datasets, report } = out;
      if (sample) report.warnings.unshift('SAMPLE: synthetic data written out as CSV to exercise the importer. Not market data.');
      if (datasets.length) {
        if (sample) datasets.forEach(d => { d.source = 'synthetic'; });
        st.csv = { datasets, report, sample }; st.source = 'csv'; st.bt = null; st.exp.res = null; st.month.sel = null; st.month.mode = 'data';
        const syms = datasets.map(d => d.symbol);
        if (!cfg.symbols.some(s => syms.includes(s))) setCfg(Object.assign({}, cfg, { symbols: syms }), false);
        renderRail($('#rail'));
      }
      $('#flImp').innerHTML = reportHtml(report);
      dataTag();
    }
    function reportHtml(rep) {
      const s = Object.entries(rep.symbols || {});
      return `${rep.errors.map(e => `<div class="errbox" style="margin-bottom:6px">${esc(e)}</div>`).join('')}
        ${rep.warnings.length ? `<div class="warnbox" style="margin-bottom:6px">${rep.warnings.map(esc).join('<br>')}</div>` : ''}
        ${s.length ? `<p class="note">${rep.n_symbols} stock${rep.n_symbols === 1 ? '' : 's'} loaded (${rep.option_rows_kept} of ${rep.option_rows_read} option rows kept). The Month, Backtest and Experiments tabs now use this data.</p>
        <div class="tbl-wrap"><table><thead><tr><th>Stock</th><th>From</th><th>To</th><th class="r">Days</th><th class="r">Expiries</th><th class="r">Contracts</th><th>Lot sizes</th><th class="r">Days w/o options</th><th>Quotes</th><th>Volume</th><th class="r">Margin rows</th><th>Notes</th></tr></thead><tbody>
        ${s.map(([k, x]) => `<tr><td>${esc(k)}</td><td>${x.first}</td><td>${x.last}</td><td class="r">${x.dates}</td><td class="r">${x.expiries}</td><td class="r">${x.contracts}</td><td>${x.lot_sizes.join(', ')}</td><td class="r">${x.dates_without_options}</td><td>${x.has_quotes ? 'yes' : 'no'}</td><td>${x.has_volume ? 'yes' : 'no'}</td><td class="r">${x.margin_rows}</td><td style="white-space:normal">${esc(x.lot_notes.join('; '))}</td></tr>`).join('')}</tbody></table></div>` : ''}`;
    }

    // ---------------------------------------------------------------- RULES
    function renderRules() {
      const c = cfg;
      $('#pane-rules').innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">
      <div class="card"><div class="card-h"><h2>Risk disclosures: four-leg stock-options structure</h2></div><ul class="prose" style="margin:0;padding-left:18px">
        <li>This is not an iron condor. With ${c.long_call_lots} long against ${c.short_call_lots} short calls (and ${c.long_put_lots} against ${c.short_put_lots} puts), the worst expiry outcome is at the long strikes: the ${c.short_call_lots} short lots lose ₹${c.wing_width} × lot size each while the extra long lots have not yet paid. Beyond the wings the position gains. The opening cash flow can be a debit.</li>
        <li>Stock options in India are physically settled. A leg in the money at expiry becomes a delivery obligation in shares, with delivery margins rising through expiry week. Policy B exits before expiry by default; the hold-through-expiry mode is experimental and its costs are configurable assumptions.</li>
        <li>The profit target is 10% of the initial margin, fixed at entry, net of all costs and executable prices. It is not assumed to be reachable; the backtest counts how often it was.</li>
        <li>Theta helps the short legs only while the stock stays between the strikes. A move toward a short strike, a rise in implied vol or earnings can dominate it. Holding longer adds that exposure.</li>
        <li>The margin model is an approximation, not NSE SPAN. Use your broker's figures (fixed or CSV mode) before relying on return-on-margin numbers.</li>
        <li>Out-of-the-money stock options can be illiquid: wide spreads, stale closes and missing strikes. Fill assumptions matter, and the slippage sweep shows how much.</li>
        <li>Synthetic results reflect the model, not the market. Nothing here shows the strategy is profitable or suitable for live trading.</li></ul></div>
      <div class="card"><div class="card-h"><h2>Formal rules (current settings)</h2><span class="note">full text in docs/FOURLEG_RULES.md</span></div><div class="prose">
        <h3>Calendar</h3><p>One position per stock per monthly expiry. ${c.entry_rule === 'after_expiry' ? `Entry at the close of the ${c.entry_delay === 0 ? 'first trading day' : `${c.entry_delay + 1}th trading day`} after the previous monthly expiry, in the next monthly contract.` : `Entry at the close of the first trading day with ${c.entry_dte} or fewer calendar days to expiry.`} The month is skipped if fewer than ${c.min_dte} days remain. <b>[Default chosen; the specification did not define the entry day.]</b></p>
        <h3>Strikes</h3><p>Entry price = the underlying close on the entry day. Short call theoretical strike = entry × ${(1 + c.short_call_pct / 100).toFixed(3)}, short put = entry × ${(1 - c.short_put_pct / 100).toFixed(3)}. Each is matched to a listed strike with a price that day using the <b>${c.strike_round}</b> rule (${c.strike_round === 'nearest' ? 'nearest; ties go further out of the money' : c.strike_round === 'outward' ? 'the first listed strike at or beyond the theoretical one' : 'the first listed strike at or inside the theoretical one, still out of the money'}). Long call = actual short call + ₹${c.wing_width}; long put = actual short put − ₹${c.wing_width}. If that exact strike is not listed the month is skipped unless you authorize the nearest listed strike beyond the short strike for that stock-month (ties go further out). The interface shows theoretical strike, actual strike and actual wing distance.</p>
        <h3>Quantities</h3><p>Independent lot counts per leg (now ${c.short_call_lots} / ${c.long_call_lots} / ${c.short_put_lots} / ${c.long_put_lots}), times the lot size valid on the entry date. Ratio presets keep the short lots and round long lots half up to whole lots.</p>
        <h3>Target</h3><p>Net P&amp;L target = ${c.target_pct_margin}% × initial margin recorded at entry, never recomputed. Net P&amp;L on each close = entry cash flow + the cash from closing all four legs at executable prices (buy shorts at the ask, sell longs at the bid, or close ± ${c.slip_pct}% ± ${c.slip_ticks} tick) − entry costs − the costs of those closing orders. When it reaches the target all four legs are closed ${c.target_exec === 'same_close' ? 'at that close' : 'at the next close'}.</p>
        <h3>Policy A</h3><p>Target, else exit at the close of the last trading day with at least ${c.a_exit_dte} calendar days to expiry. Max loss ${c.a_max_loss_pct > 0 ? c.a_max_loss_pct + '% of initial margin, checked on closes' : 'off'}.</p>
        <h3>Policy B</h3><p>${c.b_mode === 'exit_before' ? `Target, else hold to the close of the last trading day with at least ${c.b_exit_dte} day${c.b_exit_dte === 1 ? '' : 's'} to expiry.` : 'EXPERIMENTAL: target, else hold through expiry. In-the-money legs settle by delivery at the expiry close; net shares are closed at the next open with configurable slippage, delivery STT and charges, and funding on a net buy obligation. Short delivery is flagged; auction penalties are not modelled.'} Max loss ${c.b_max_loss_pct > 0 ? c.b_max_loss_pct + '% of initial margin' : 'off'}.</p>
        <h3>Margin</h3><p>${c.margin_mode === 'model' ? `Approximate SPAN-style: worst loss over ±${c.scan_pct}% price moves at 0, ⅓, ⅔ and 1 of the range with implied vol ±${c.vol_scan_pct}%, plus ±2× moves at 35% weight, each leg revalued by Black-Scholes at its own implied vol (r = 0); plus ${c.exposure_pct}% exposure margin on the short legs' notional${c.delivery_margin ? `; plus a delivery margin of ${c.delivery_margin_sched.join('/')}% of (scan + exposure)% × net in-the-money deliverable notional over the last ${c.delivery_margin_sched.length} trading days` : ''}. Recomputed daily for the margin path.` : c.margin_mode === 'fixed' ? 'A fixed rupee figure per stock that you enter.' : 'From your margin CSV, per stock and date.'} Allocated capital = margin × ${(1 + c.capital_buffer_pct / 100).toFixed(2)} + any net debit.</p></div></div>
      <div class="card"><div class="card-h"><h2>What is verified and what is not</h2></div><div class="prose"><ul style="padding-left:18px;margin:0">
        <li><b>Verified:</b> 22 unit tests on hand-built daily data: the spec's 1,000 → 1,050/1,100/950/900 example with 3/5 lots, wings measured from the actual short strike, the unlisted-wing skip and per-month authorization, rounding rules, ratio rounding, expiry payoff with unequal quantities, the target fixed at entry margin and net of costs, Policy A and B exits on identical entries, max loss, next-close execution, missing prices, physical settlement arithmetic, entry calendar rules, liquidity filter, cost reconciliation, no look-ahead, delivery margin, CSV round trip and bhavcopy column mapping.</li>
        <li><b>Verified:</b> this browser engine reproduces the Python engine exactly on 960 month × policy results over 12 configurations, with metrics and the A-vs-B comparison identical.</li>
        <li><b>Verified:</b> the straddle and ORB modules and their 68 tests are unchanged.</li>
        <li><b>Not verified:</b> any result on real RELIANCE, HDFCBANK, ICICIBANK or SBIN option data, because none was available here; the margin model against NSE SPAN files; current lot sizes and strike intervals.</li></ul></div></div></div>`;
    }

    // ---------------------------------------------------------------- entry points
    function render(tab) {
      dataTag();
      if (tab === 'session') renderMonth();
      else if (tab === 'backtest') { renderBacktest(); if (!st.bt && !st.busy && st.source === 'synthetic' && !render.autorun) { render.autorun = true; runBacktest(); } }
      else if (tab === 'experiments') renderExperiments();
      else if (tab === 'data') renderData();
      else renderRules();
    }
    return { renderRail, render, ORIGINAL };
  };
})();
