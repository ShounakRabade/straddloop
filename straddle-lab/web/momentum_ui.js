/* Strategy 4 UI: previous-day gainers/losers momentum. While selected it owns the parameter rail and the five panes;
   it borrows the shell's charts, formatting and tabs through the context app.js passes in. Every number comes from
   momentum_engine.js at run time. The browser never validates data: it shows the report the Python validator wrote
   into the dataset export, and refuses to run when that report says FAIL (unless you override, which labels the run). */
(function () {
  'use strict';
  window.LabMomentum = function (L) {
    const { $, $$, esc, inr, sgn, f2, f1, pct, store, chart, niceTicks, kv, copyText, showTab } = L;
    const M = window.MomentumEngine;
    const app = L.state;
    const active = () => app.strategy === 'momentum';
    const ORIGINAL = M.makeConfig({});
    const opt = (v, l) => ({ v, l: l == null ? String(v) : l });
    const timeList = (from, to) => { const a = []; for (let m = from; m <= to; m += 5) a.push(opt(M.fmtM(m))); return a; };
    const MODE_OPTS = [opt('momentum', 'Momentum'), opt('reversal', 'Reversal'), opt('skip', 'Skip')];
    const DAYNAME = { Mon: 'Monday', Tue: 'Tuesday', Wed: 'Wednesday', Thu: 'Thursday', Fri: 'Friday' };
    const REASON = {
      insufficient_history: 'fewer than two earlier trading days in the data', weekday_skip: 'weekday set to skip', weekend: 'weekend',
      universe_too_small: 'too few ranked stocks for k gainers and k losers', missing_exit_bar: 'a position had no price at the exit time',
      no_stock_bar_at_entry: 'a stock had no bar at the entry time', no_options_listed: 'no options listed for a chosen stock that day',
      no_expiry_listed: 'no usable expiry listed', no_atm_bar_at_entry: 'the ATM option had no bar at the entry time', unaffordable: 'capital too small for one share or lot',
    };
    const rs = k => REASON[k] || String(k || '').replace(/_/g, ' ');
    const kfmt = v => (Math.abs(v) >= 100000 ? (v / 100000).toFixed(1) + 'L' : Math.abs(v) >= 1000 ? (v / 1000).toFixed(1) + 'k' : v.toFixed(0));

    // ---------------------------------------------------------------- state
    let cfg;
    try { cfg = M.makeConfig(Object.assign({}, ORIGINAL, store.get('cfg_momentum', {}))); } catch (e) { cfg = M.makeConfig({}); }
    const st = { cfgError: null, source: 'synthetic', imported: null, syn: { n_symbols: 12, n_days: 30, seed: 3 }, synDs: null, synKey: null,
      bt: null, busy: false, day: null, force: false, exp: { name: 'weekday', res: null, busy: false }, importMsg: null };
    const open = new Set(store.get('mo_open', ['Universe & ranking', 'Weekday modes', 'Instruments', 'Timing']));
    function diff(c) { const d = {}; for (const k of Object.keys(c)) if (JSON.stringify(c[k]) !== JSON.stringify(ORIGINAL[k])) d[k] = c[k]; return d; }
    function persist() { store.set('cfg_momentum', diff(cfg)); }

    // ---------------------------------------------------------------- data
    function dataset() {
      if (st.source === 'imported' && st.imported) return st.imported.ds;
      const key = JSON.stringify(st.syn);
      if (st.synKey !== key) { st.synDs = M.generate({ n_symbols: st.syn.n_symbols, n_days: st.syn.n_days, seed: st.syn.seed, n_strikes: 1 }); st.synKey = key; }
      return st.synDs;
    }
    const report = () => (st.source === 'imported' && st.imported ? st.imported.report : null);
    const refused = () => { const r = report(); return !!(r && r.verdict === 'FAIL' && !st.force); };
    function dataTag() {
      const t = $('#datatag');
      if (st.source === 'imported' && st.imported) {
        const v = st.imported.report.verdict;
        t.textContent = `Imported dataset · data check ${v}` + (v === 'FAIL' && st.force ? ' · DATA FLAGGED' : '');
        t.className = 'datatag' + (v === 'PASS' ? ' csv' : '');
      } else { t.textContent = 'Illustrative synthetic data, not market history'; t.className = 'datatag'; }
    }
    const verdictColor = v => (v === 'PASS' ? 'var(--good)' : v === 'WARN' ? 'var(--warn)' : v === 'FAIL' ? 'var(--bad)' : 'var(--muted)');
    const badge = v => `<span class="mono" style="border:1px solid ${verdictColor(v)};color:${verdictColor(v)};padding:1px 7px;border-radius:2px;font-size:11px;font-weight:600">${esc(v)}</span>`;

    // ---------------------------------------------------------------- rail
    const GROUPS = [
      ['Universe & ranking', [
        { k: 'universe_n', t: 'number', label: 'Universe: top N stocks by turnover', step: 1, unit: 'stocks', hint: 'Ranked on the previous trading day\'s turnover. Default 50.' },
        { k: 'k', t: 'number', label: 'Top K gainers and K losers', step: 1, unit: 'stocks', hint: 'Default 5 each. N must be at least 2K.' },
        { k: 'exclude_circuit', t: 'toggle', label: 'Drop circuit-limited stocks', hint: 'A stock that closed at its price band has an artificially capped move.' },
        { k: 'circuit_tol_pct', t: 'range', label: 'Circuit tolerance', min: 0, max: 2, step: 0.05, unit: '% pts' },
      ]],
      ['Weekday modes', [{ t: 'weekdays' }]],
      ['Instruments', [
        { k: 'instrument', t: 'select', label: 'Trade', opts: [opt('options', 'F&O options (ATM)'), opt('stock', 'The stock itself (long / short)')], hint: 'Stock mode never touches option data.' },
        { k: 'bullish_instrument', t: 'select', label: 'Bullish leg', opts: [opt('call', 'Buy ATM call'), opt('long_stock', 'Buy the stock')], show: c => c.instrument === 'options' },
        { k: 'bearish_instrument', t: 'select', label: 'Bearish leg', opts: [opt('put', 'Buy ATM put'), opt('short_stock', 'Short the stock')], show: c => c.instrument === 'options' },
      ]],
      ['Timing', [
        { k: 'entry_time', t: 'select', label: 'Entry time', opts: timeList(9 * 60 + 15, 15 * 60 + 25), hint: 'Fills at the open of this bar.' },
        { k: 'exit_time', t: 'select', label: 'Exit time', opts: timeList(9 * 60 + 20, 15 * 60 + 30), hint: 'Fills at the open of this bar.' },
      ]],
      ['Expiry & sizing', [
        { k: 'expiry_choice', t: 'select', label: 'Option expiry', opts: [opt('nearest'), opt('next')], show: c => c.instrument === 'options' },
        { k: 'skip_expiry_day', t: 'toggle', label: 'Use next expiry on expiry day', show: c => c.instrument === 'options' },
        { k: 'lots_per_leg', t: 'number', label: 'Lots per leg', step: 1, unit: 'lots', hint: 'Options legs, and stock legs in options mode.' },
        { k: 'capital_per_leg', t: 'number', label: 'Capital per leg (stock mode)', step: 5000, unit: '₹', show: c => c.instrument === 'stock' },
        { k: 'leverage', t: 'range', label: 'Leverage (stock legs)', min: 1, max: 10, step: 0.5, unit: '×', hint: '1 = fully funded. Above 1 borrows the rest and pays interest.' },
        { k: 'margin_interest_pct_pa', t: 'number', label: 'Margin interest', step: 0.5, unit: '% a year', hint: 'On borrowed money. An assumption: set your broker\'s rate.' },
        { k: 'interest_days', t: 'number', label: 'Days of interest charged', step: 1, unit: 'days' },
        { k: 'short_borrow_pct_pa', t: 'number', label: 'Short-stock borrow fee', step: 0.5, unit: '% a year' },
      ]],
      ['Execution', [
        { k: 'opt_slip_pct', t: 'number', label: 'Option slippage', step: 0.1, unit: '%' }, { k: 'opt_slip_ticks', t: 'number', label: 'Option slippage ticks', step: 1, unit: 'ticks' },
        { k: 'eq_slip_pct', t: 'number', label: 'Stock slippage', step: 0.01, unit: '%' }, { k: 'eq_slip_ticks', t: 'number', label: 'Stock slippage ticks', step: 1, unit: 'ticks' },
        { k: 'tick', t: 'number', label: 'Tick size', step: 0.05, unit: '₹' },
      ]],
      ['Costs', [
        { k: 'brokerage_per_order', t: 'number', label: 'Brokerage per order', step: 1, unit: '₹' },
        { k: 'stt_sell_pct', t: 'number', label: 'Option STT (sell)', step: 0.005, unit: '%' }, { k: 'exch_pct', t: 'number', label: 'Option exchange charge', step: 0.0001, unit: '%' },
        { k: 'sebi_pct', t: 'number', label: 'SEBI charge', step: 0.0001, unit: '%' }, { k: 'stamp_buy_pct', t: 'number', label: 'Option stamp duty (buy)', step: 0.001, unit: '%' },
        { k: 'gst_pct', t: 'number', label: 'GST on fees', step: 1, unit: '%' },
        { k: 'eq_stt_sell_pct', t: 'number', label: 'Equity intraday STT (sell)', step: 0.005, unit: '%' }, { k: 'eq_exch_pct', t: 'number', label: 'Equity exchange charge', step: 0.0001, unit: '%' },
        { k: 'eq_stamp_buy_pct', t: 'number', label: 'Equity stamp duty (buy)', step: 0.001, unit: '%' },
      ]],
    ];
    function renderRail(rail) {
      const c = cfg;
      const ctl = d => {
        if (d.t === 'weekdays') return `<div class="ctl" style="grid-template-columns:minmax(0,1fr)">${M.WEEKDAYS.map(w => {
          const ch = c.weekday_modes[w] !== ORIGINAL.weekday_modes[w] ? ' changed' : '';
          return `<div class="ctl sel${ch}"><label for="mo_wd_${w}">${DAYNAME[w]}</label><select id="mo_wd_${w}" data-mwd="${w}">${MODE_OPTS.map(o => `<option value="${o.v}" ${c.weekday_modes[w] === o.v ? 'selected' : ''}>${esc(o.l)}</option>`).join('')}</select></div>`;
        }).join('')}<span class="hint">Mode of the day you trade. Momentum: gainers bullish, losers bearish. Reversal: the opposite. Skip: no trades. Defaults: Mon, Wed, Fri momentum; Tue, Thu reversal.</span></div>`;
        if (d.show && !d.show(c)) return '';
        const v = c[d.k], ch = JSON.stringify(v) !== JSON.stringify(ORIGINAL[d.k]) ? ' changed' : '', id = 'mo_' + d.k;
        const hint = d.hint ? `<span class="hint">${esc(d.hint)}</span>` : '';
        if (d.t === 'range') return `<div class="ctl${ch}"><label for="${id}">${d.label}</label>
          <input type="number" id="${id}n" data-mk="${d.k}" value="${v}" min="${d.min}" max="${d.max}" step="${d.step}" aria-label="${esc(d.label)} value">
          <input type="range" id="${id}" data-mk="${d.k}" value="${v}" min="${d.min}" max="${d.max}" step="${d.step}"><span class="hint">${esc(v + ' ' + d.unit)}</span>${hint}</div>`;
        if (d.t === 'select') return `<div class="ctl sel${ch}"><label for="${id}">${d.label}</label><select id="${id}" data-mk="${d.k}" data-str="1">
          ${d.opts.map(o => `<option value="${o.v}" ${String(o.v) === String(v) ? 'selected' : ''}>${esc(o.l)}</option>`).join('')}</select>${hint}</div>`;
        if (d.t === 'toggle') return `<div class="ctl tog${ch}"><label for="${id}">${d.label}</label><input type="checkbox" id="${id}" data-mk="${d.k}" data-bool="1" ${v ? 'checked' : ''}>${hint}</div>`;
        return `<div class="ctl${ch}"><label for="${id}">${d.label} <span class="hint" style="display:inline">(${d.unit})</span></label><input type="number" id="${id}" data-mk="${d.k}" value="${v}" step="${d.step}">${hint}</div>`;
      };
      rail.innerHTML = `
        <div class="rail-actions"><button class="btn" id="moReset" title="Restore every parameter to the framework defaults">Reset to defaults</button><button class="btn" id="moExport">Export JSON</button></div>
        <div class="note" style="margin-bottom:8px">Strategy 4 parameters. Every one is editable; ● marks a change from the defaults. Backtests re-run when you press Run.</div>
        ${st.cfgError ? `<div class="errbox" style="margin-bottom:8px">${esc(st.cfgError)}</div>` : ''}
        ${GROUPS.map(([g, list]) => `<details class="grp" data-mog="${esc(g)}" ${open.has(g) ? 'open' : ''}><summary><h3>${g}</h3></summary>${list.map(ctl).join('')}</details>`).join('')}
        <textarea id="moJson" class="out" style="height:90px;margin-top:6px" hidden aria-label="Configuration JSON"></textarea>`;
    }
    function setCfg(next, rerender) {
      try { cfg = M.makeConfig(next); st.cfgError = null; } catch (e) { st.cfgError = e.message; }
      st.bt = null; st.exp.res = null; persist();
      clearTimeout(setCfg.t);
      setCfg.t = setTimeout(() => { renderRail($('#rail')); if (rerender !== false) render(app.tab); }, 60);
    }
    const rail = $('#rail');
    rail.addEventListener('input', ev => {
      if (!active()) return;
      const el = ev.target;
      if (el.dataset.mk) {
        const v = el.dataset.str ? el.value : el.dataset.bool ? el.checked : parseFloat(el.value);
        if (typeof v === 'number' && !isFinite(v)) return;
        if (el.type === 'range') { const n = $('#mo_' + el.dataset.mk + 'n'); if (n) n.value = v; }
        setCfg(Object.assign({}, cfg, { [el.dataset.mk]: v }));
      } else if (el.dataset.mwd) {
        setCfg(Object.assign({}, cfg, { weekday_modes: Object.assign({}, cfg.weekday_modes, { [el.dataset.mwd]: el.value }) }));
      }
    });
    rail.addEventListener('toggle', ev => {
      if (!active()) return;
      const d = ev.target.closest && ev.target.closest('details[data-mog]');
      if (!d) return;
      if (d.open) open.add(d.dataset.mog); else open.delete(d.dataset.mog);
      store.set('mo_open', [...open]);
    }, true);
    rail.addEventListener('click', ev => {
      if (!active()) return;
      const b = ev.target.closest('button');
      if (!b) return;
      if (b.id === 'moReset') setCfg({});
      if (b.id === 'moExport') { const ta = $('#moJson'); ta.hidden = false; ta.value = JSON.stringify(cfg, null, 1); copyText(ta.value, b); }
    });

    // ---------------------------------------------------------------- running
    function runNow(c) { return M.run(dataset(), c || cfg); }
    function ensureRun() {
      if (st.bt || refused()) return st.bt;
      const t0 = performance.now();
      try { st.bt = runNow(); st.bt.ms = performance.now() - t0; st.bt.source = st.source; st.bt.flagged = !!(report() && report().verdict === 'FAIL'); st.bt.at = new Date().toISOString();
        app.runLog.unshift({ at: new Date().toLocaleTimeString(), strategy: 'Momentum', label: 'Backtest', hash: st.bt.config_hash, source: st.source === 'imported' ? 'csv' : 'synthetic', sessions: st.bt.metrics.sessions_traded || 0, changes: Object.keys(diff(cfg)).join(', ') || '(framework defaults)' });
      } catch (e) { st.bt = { error: e.message }; }
      return st.bt;
    }
    function refusalCard() {
      const r = report();
      return `<div class="card"><div class="errbox"><b>Not run: the data check failed.</b> The Python validator found ${r.checks.filter(c => c.level === 'FAIL').length} FAIL check${r.checks.filter(c => c.level === 'FAIL').length === 1 ? '' : 's'} in this dataset,
        so a result from it would not mean anything. Fix the data and export again, or run anyway; the run is then labelled DATA FLAGGED everywhere.</div>
        <ul class="prose" style="margin:8px 0 0;padding-left:18px">${r.checks.filter(c => c.level === 'FAIL').map(c => `<li><b>${esc(c.check)}</b>: ${esc(c.detail)}</li>`).join('')}</ul>
        <div class="row" style="margin-top:10px"><button class="btn" id="moForce">Run anyway (label DATA FLAGGED)</button><button class="btn" id="moGoData">Open the Data tab</button></div></div>`;
    }
    function bindRefusal(pane) {
      const f = $('#moForce', pane); if (f) f.addEventListener('click', () => { st.force = true; st.bt = null; dataTag(); render(app.tab); });
      const g = $('#moGoData', pane); if (g) g.addEventListener('click', () => showTab('data'));
    }
    const flagBanner = () => (report() && report().verdict === 'FAIL' && st.force ? '<div class="errbox" style="margin-bottom:10px"><b>DATA FLAGGED.</b> This run uses data that failed the Python validator. Do not rely on these numbers.</div>' : '');

    // ---------------------------------------------------------------- DAY
    function renderDay() {
      const pane = $('#pane-session');
      if (refused()) { pane.innerHTML = refusalCard(); bindRefusal(pane); return; }
      const out = ensureRun();
      if (out.error) { pane.innerHTML = `<div class="errbox">${esc(out.error)}</div>`; return; }
      const days = out.results.filter(r => r.status !== 'excluded' || r.reason !== 'weekend');
      if (!st.day || !days.some(r => r.date === st.day)) { const t = days.filter(r => r.status === 'traded'); st.day = (t.length ? t[t.length - 1] : days[days.length - 1] || {}).date; }
      const r = days.find(x => x.date === st.day);
      if (!r) { pane.innerHTML = '<div class="empty">No days in this dataset.</div>'; return; }
      const wd = M.WEEKDAYS[(new Date(r.date + 'T00:00:00Z').getUTCDay() + 6) % 7] || '';
      const legsTbl = r.legs ? `<div class="tbl-wrap"><table><thead><tr><th>Stock</th><th>From the ranking</th><th>Prev-day move</th><th>View</th><th>Instrument</th><th>Contract</th><th class="r">Qty</th><th class="r">Entry ${esc(r.legs[0].entry_t)}</th><th class="r">Exit ${esc(r.legs[0].exit_t)}</th><th class="r">Gross</th><th class="r">Costs</th><th class="r">Net</th></tr></thead><tbody>
        ${r.legs.map(l => `<tr><td>${esc(l.symbol)}</td><td>${l.side === 'gainer' ? 'top gainer' : 'top loser'}</td><td class="r">${(l.pct >= 0 ? '+' : '') + f2(l.pct)}%</td><td>${l.bias}</td><td>${l.instrument.replace('_', ' ')}</td>
          <td>${l.kind === 'opt' ? `${l.strike} ${l.cp} · ${esc(l.expiry)}` : (l.expiry ? 'expiry ' + esc(l.expiry) + ' (lot size only)' : 'cash equity')}</td><td class="r">${l.qty.toLocaleString('en-IN')}</td>
          <td class="r">${f2(l.entry_px)}</td><td class="r">${f2(l.exit_px)}</td><td class="r ${sgn(l.gross)}">${inr(l.gross)}</td><td class="r">${inr(l.costs)}</td><td class="r ${sgn(l.net)}"><b>${inr(l.net)}</b></td></tr>`).join('')}</tbody></table></div>` : '';
      pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">${flagBanner()}
        <div class="card"><div class="card-h"><h2>Day · ${esc(r.date)} ${wd ? '(' + DAYNAME[wd] + ')' : ''}</h2><span class="sp"></span>
          <label class="field" style="margin:0"><span>Day</span><select id="moDay">${days.map(x => `<option value="${x.date}" ${x.date === st.day ? 'selected' : ''}>${x.date} · ${x.status === 'traded' ? (x.mode + ' · ' + inr(x.net)) : x.status.replace('_', ' ')}</option>`).join('')}</select></label></div>
          <dl class="kv">${kv('Mode', r.mode || '—')}${kv('Status', r.status === 'traded' ? 'traded' : `${r.status.replace('_', ' ')}: ${rs(r.reason)}`)}${r.status === 'traded' ? kv('Net P&L', `<span class="${sgn(r.net)}">${inr(r.net)}</span>`) + kv('Gross / costs', `${inr(r.gross)} / ${inr(r.costs)}`) + kv('Worst / best path', `${inr(r.mae)} / ${inr(r.mfe)}`) : ''}${r.ranked != null ? kv('Stocks ranked', String(r.ranked)) : ''}${r.circuit_excluded && r.circuit_excluded.length ? kv('Circuit-limited, dropped', esc(r.circuit_excluded.join(', '))) : ''}${r.flags && r.flags.length ? kv('Flags', esc(r.flags.join(', '))) : ''}</dl>
          ${r.detail ? `<p class="note" style="margin:8px 0 0">Detail: ${esc(r.detail.join('; '))}. Nothing is estimated: a missing price stops the leg or the day.</p>` : ''}</div>
        ${r.gainers ? `<div class="card"><div class="card-h"><h2>Previous-day ranking used</h2></div><div class="grid2">
          <div><h3>Top ${cfg.k} gainers</h3><div class="tbl-wrap"><table><tbody>${r.gainers.map(([s, p]) => `<tr><td>${esc(s)}</td><td class="r pos">+${f2(p)}%</td></tr>`).join('')}</tbody></table></div></div>
          <div><h3>Bottom ${cfg.k} losers</h3><div class="tbl-wrap"><table><tbody>${r.losers.map(([s, p]) => `<tr><td>${esc(s)}</td><td class="r neg">${f2(p)}%</td></tr>`).join('')}</tbody></table></div></div></div>
          <p class="note" style="margin:8px 0 0">Ranked from the previous trading day's close versus the close before it, among the top ${cfg.universe_n} stocks by that day's turnover. Nothing from the trading day itself is used to choose the stocks.</p></div>` : ''}
        ${r.legs ? `<div class="card"><div class="card-h"><h2>Positions</h2></div>${legsTbl}</div>` : ''}</div>`;
      $('#moDay', pane).addEventListener('change', e => { st.day = e.target.value; renderDay(); });
    }

    // ---------------------------------------------------------------- BACKTEST
    const METRICS = [
      ['net_pnl', 'Net P&L', 'inr'], ['gross_pnl', 'Gross P&L', 'inr'], ['costs', 'Costs and financing', 'rs'], ['sessions_traded', 'Days traded', 'n'], ['sessions_eligible', 'Days eligible', 'n'],
      ['avg_daily_pnl', 'Average per day', 'inr'], ['win_rate', 'Winning days', 'pct'], ['profit_factor', 'Profit factor', 'f'], ['t_stat_mean', 't-statistic of the daily mean', 'f'],
      ['max_drawdown', 'Max drawdown', 'inr'], ['es5', 'Average of worst 5% days', 'inr'], ['largest_loss', 'Largest losing day', 'inr'],
      ['legs_traded', 'Legs traded', 'n'], ['leg_win_rate', 'Winning legs', 'pct'], ['costs_pct_of_gross_profit', 'Costs as % of gross profit', 'pct'],
    ];
    function fm(v, t) {
      if (v == null || (typeof v === 'number' && !isFinite(v))) return '—';
      if (t === 'inr') return `<span class="${sgn(v)}">${inr(v)}</span>`;
      if (t === 'rs') return inr(v);
      if (t === 'pct') return pct(v);
      if (t === 'n') return String(v);
      return f2(v);
    }
    function renderBacktest() {
      const pane = $('#pane-backtest');
      if (refused()) { pane.innerHTML = refusalCard(); bindRefusal(pane); return; }
      const out = ensureRun();
      if (out.error) { pane.innerHTML = `<div class="errbox">${esc(out.error)}</div>`; return; }
      const m = out.metrics;
      const reasons = Object.entries(Object.assign({}, m.exclusion_reasons, m.no_entry_reasons));
      pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">${flagBanner()}
        <div class="card"><div class="card-h"><h2>Backtest · ${st.source === 'imported' ? esc(st.imported.label || 'imported dataset') : 'illustrative synthetic data'}</h2><span class="sp"></span>
          <span class="note">${out.config_hash} · ${out.ms.toFixed(0)} ms</span><button class="btn" id="moRerun">Run again</button></div>
          ${m.sessions_traded ? '' : `<div class="warnbox">No traded days. ${reasons.map(([k, n]) => `${n} × ${esc(rs(k))}`).join('; ')}</div>`}
          <dl class="kv">${METRICS.map(([k, l, t]) => kv(l, fm(m[k], t))).join('')}</dl>
          ${m.tail_sample_note && m.tail_sample_note !== 'adequate' ? `<p class="note" style="margin:8px 0 0">${esc(m.tail_sample_note)}.</p>` : ''}</div>
        ${m.sessions_traded ? `<div class="card"><div class="card-h"><h2>Equity and drawdown</h2></div><div id="moEq" style="height:220px"></div><div id="moDD" style="height:150px;margin-top:8px"></div></div>
        <div class="card"><div class="card-h"><h2>Where the P&amp;L came from</h2></div><div class="grid2">
          <div><h3>By weekday mode</h3><dl class="kv">${Object.entries(m.net_by_mode).map(([k, v]) => kv(`${k} (${m.days_by_mode[k] || 0} days)`, fm(v, 'inr'))).join('')}</dl></div>
          <div><h3>By leg source</h3><dl class="kv">${Object.entries(m.net_by_side).map(([k, v]) => kv(k === 'gainer' ? 'Legs on top gainers' : 'Legs on top losers', fm(v, 'inr'))).join('')}</dl></div>
          <div><h3>By instrument</h3><dl class="kv">${Object.entries(m.net_by_instrument).map(([k, v]) => kv(k.replace('_', ' '), fm(v, 'inr'))).join('')}</dl></div>
          <div><h3>Costs by kind</h3><dl class="kv">${kv('Options', inr(m.costs_by_kind.opt))}${kv('Stock and financing', inr(m.costs_by_kind.eq))}</dl></div></div></div>` : ''}
        <div class="card"><div class="card-h"><h2>Days not traded</h2></div>
          ${reasons.length ? `<dl class="kv">${reasons.map(([k, n]) => kv(esc(rs(k)), String(n))).join('')}</dl>` : '<p class="note" style="margin:0">Every eligible day traded.</p>'}
          <p class="note" style="margin:8px 0 0">Flags on traded days: ${Object.keys(m.data_flags || {}).length ? esc(JSON.stringify(m.data_flags)) : 'none'}.</p></div>
        <div class="card"><div class="card-h"><h2>Export</h2><span class="sp"></span><button class="btn" id="moCsv">Copy trades CSV</button><button class="btn" id="moRun">Copy run record JSON</button></div>
          <textarea id="moOut" class="out" hidden aria-label="Export"></textarea></div></div>`;
      $('#moRerun', pane).addEventListener('click', () => { st.bt = null; renderBacktest(); });
      if (m.sessions_traded) drawEquity(m);
      $('#moCsv', pane).addEventListener('click', e => { const ta = $('#moOut'); ta.hidden = false; ta.value = tradesCSV(out); copyText(ta.value, e.target); });
      $('#moRun', pane).addEventListener('click', e => {
        const ta = $('#moOut'); ta.hidden = false;
        ta.value = JSON.stringify({ generated: out.at, data: st.source === 'imported' ? (st.imported.label || 'imported dataset') : 'synthetic (illustrative)', data_verdict: report() ? report().verdict : 'n/a (synthetic)',
          data_flagged: out.flagged, config_hash: out.config_hash, config: out.config, metrics: Object.fromEntries(Object.entries(m).filter(([k]) => k !== 'equity_curve')) }, null, 1);
        copyText(ta.value, e.target);
      });
    }
    function drawEquity(m) {
      const cur = m.equity_curve, dates = cur.map(c => c.date);
      const xt = niceTicks(0, Math.max(1, dates.length - 1), 6).filter(Number.isInteger);
      const spec = (k, aria, h) => ({ h, x0: 0, x1: Math.max(1, dates.length - 1), xTicks: xt, xfmt: i => (dates[Math.round(i)] || '').slice(5), yfmt: kfmt, zero: true, yInclude: [0], aria,
        series: [{ pts: cur.map((c, i) => [i, c[k]]), color: 'var(--call)', w: 1.8 }], snap: dates.map((_, i) => i), tip: i => `<b>${dates[i]}</b><br>${inr(cur[i][k])}` });
      chart($('#moEq'), spec('cum', 'Cumulative net P&L', 220));
      chart($('#moDD'), spec('dd', 'Drawdown', 150));
    }
    function tradesCSV(out) {
      const rows = ['date,mode,symbol,from_ranking,prev_day_pct,view,instrument,expiry,strike,qty,entry_t,entry_px,exit_t,exit_px,gross,costs,net'];
      for (const r of out.results) for (const l of (r.legs || [])) rows.push([r.date, r.mode, l.symbol, l.side, l.pct.toFixed(3), l.bias, l.instrument, l.expiry || '', l.strike == null ? '' : l.strike, l.qty, l.entry_t, l.entry_px, l.exit_t, l.exit_px, l.gross.toFixed(2), l.costs.toFixed(2), l.net.toFixed(2)].join(','));
      return rows.join('\n');
    }

    // ---------------------------------------------------------------- EXPERIMENTS
    const SWEEPS = {
      weekday: { title: 'Which weekday scheme', rows: () => {
        const all = v => Object.fromEntries(M.WEEKDAYS.map(w => [w, v]));
        return [['Your weekday settings', {}], ['Framework default (Mon/Wed/Fri momentum, Tue/Thu reversal)', { weekday_modes: ORIGINAL.weekday_modes }], ['Momentum every day', { weekday_modes: all('momentum') }],
          ['Reversal every day', { weekday_modes: all('reversal') }], ['Momentum Mon/Wed/Fri only', { weekday_modes: { Mon: 'momentum', Tue: 'skip', Wed: 'momentum', Thu: 'skip', Fri: 'momentum' } }],
          ['Reversal Tue/Thu only', { weekday_modes: { Mon: 'skip', Tue: 'reversal', Wed: 'skip', Thu: 'reversal', Fri: 'skip' } }]];
      } },
      k: { title: 'How many gainers and losers (K)', rows: () => [1, 2, 3, 5, 8].map(k => [`K = ${k}`, { k, universe_n: Math.max(cfg.universe_n, 2 * k) }]) },
      instrument: { title: 'Which instrument', rows: () => [['Options: call and put', { instrument: 'options', bullish_instrument: 'call', bearish_instrument: 'put' }],
        ['Options: call, short the stock for losers', { instrument: 'options', bullish_instrument: 'call', bearish_instrument: 'short_stock' }], ['Stock: long and short', { instrument: 'stock' }],
        ['Stock, 5× leverage', { instrument: 'stock', leverage: 5 }]] },
      timing: { title: 'Entry and exit time', rows: () => [['09:30 → 14:30', { entry_time: '09:30', exit_time: '14:30' }], ['09:30 → 15:15', { entry_time: '09:30', exit_time: '15:15' }], ['09:30 → 12:30', { entry_time: '09:30', exit_time: '12:30' }],
        ['10:00 → 14:30', { entry_time: '10:00', exit_time: '14:30' }], ['09:45 → 14:00', { entry_time: '09:45', exit_time: '14:00' }]] },
    };
    function renderExperiments() {
      const pane = $('#pane-experiments'), x = st.exp;
      if (refused()) { pane.innerHTML = refusalCard(); bindRefusal(pane); return; }
      const res = x.res;
      pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">${flagBanner()}<div class="card"><div class="card-h"><h2>Experiments · ${esc(SWEEPS[x.name].title)}</h2><span class="sp"></span>
        <div class="seg" role="group" aria-label="Experiment">${Object.entries(SWEEPS).map(([k, s]) => `<button data-msw="${k}" aria-pressed="${k === x.name}">${esc(s.title)}</button>`).join('')}</div>
        <button class="btn primary" id="moSwRun">Run sweep</button></div>
        <p class="note" style="margin:0 0 8px">Each row is a full backtest on the same data with your other settings. The more rows you compare, the more likely the best one is luck: treat the best row as in-sample, not as a finding.</p>
        ${res ? `<div class="tbl-wrap"><table><thead><tr><th>Variant</th><th class="r">Days</th><th class="r">Net P&amp;L</th><th class="r">Avg / day</th><th class="r">Win days</th><th class="r">Max drawdown</th><th class="r">Costs</th></tr></thead><tbody>
          ${res.rows.map(r => `<tr><td style="white-space:normal">${esc(r.label)}</td>${r.error ? `<td colspan="6" class="neg">${esc(r.error)}</td>` : `<td class="r">${r.m.sessions_traded}</td><td class="r">${fm(r.m.net_pnl, 'inr')}</td><td class="r">${fm(r.m.avg_daily_pnl, 'inr')}</td><td class="r">${fm(r.m.win_rate, 'pct')}</td><td class="r">${fm(r.m.max_drawdown, 'inr')}</td><td class="r">${fm(r.m.costs, 'rs')}</td>`}</tr>`).join('')}</tbody></table></div>
          <p class="note" style="margin:8px 0 0">${res.rows.length} configurations tested on the same data.</p>` : '<div class="empty">Press Run sweep.</div>'}</div></div>`;
      $$('[data-msw]', pane).forEach(b => b.addEventListener('click', () => { x.name = b.dataset.msw; x.res = null; renderExperiments(); }));
      $('#moSwRun', pane).addEventListener('click', () => {
        const rows = SWEEPS[x.name].rows().map(([label, ov]) => {
          try { const c = M.makeConfig(Object.assign({}, cfg, ov)); const o = M.run(dataset(), c); return { label, m: o.metrics }; } catch (e) { return { label, error: e.message }; }
        });
        x.res = { rows }; renderExperiments();
      });
    }

    // ---------------------------------------------------------------- DATA
    function renderData() {
      const pane = $('#pane-data'), rep = report();
      pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">
        <div class="card"><div class="card-h"><h2>Data status · Strategy 4</h2></div>
          <dl class="kv">${kv('Active source', st.source === 'imported' ? esc(st.imported.label || 'imported dataset') : 'Illustrative synthetic model')}${kv('Real NSE history', 'Not available here')}${rep ? kv('Python data check', badge(rep.verdict)) : kv('Python data check', 'n/a for synthetic data')}</dl>
          <p class="note" style="margin:8px 0 0">The lab ships with no market data. Real data is checked by the Python validator (<code class="mono">straddle_lab/momentum_data.py</code>), never by this page: it exports the dataset together with the report it produced, and this page shows that report and refuses to run on a FAIL.</p>
          <div class="row" style="margin-top:8px">${st.source === 'imported' ? '<button class="btn" id="moUseSyn">Switch back to synthetic data</button>' : ''}</div></div>
        <div class="card"><div class="card-h"><h2>Synthetic data (illustrative)</h2></div><div class="row">
          <label class="field"><span>Stocks</span><input type="number" id="moSynN" value="${st.syn.n_symbols}" min="4" max="30" step="1" style="width:80px"></label>
          <label class="field"><span>Trading days</span><input type="number" id="moSynD" value="${st.syn.n_days}" min="5" max="80" step="1" style="width:80px"></label>
          <label class="field"><span>Seed</span><input type="number" id="moSynS" value="${st.syn.seed}" step="1" style="width:80px"></label>
          <button class="btn" id="moSynGo">Regenerate</button></div>
          <p class="note" style="margin:8px 0 0">Random-walk stocks with Black-Scholes options at their bar closes, dates in 2099. It exercises the rules; it carries no information about real markets.</p></div>
        <div class="card"><div class="card-h"><h2>Import a validated dataset</h2></div>
          <div class="row"><label class="field"><span>Dataset JSON from the Python CLI</span><input type="file" id="moFile" accept=".json,application/json"></label><button class="btn primary" id="moLoad">Load</button></div>
          <textarea class="out" readonly style="height:78px;margin-top:8px" aria-label="Export command">python -m straddle_lab.cli validate --strategy momentum --daily d.csv --stock-bars s.csv --option-bars o.csv \\
  --from 2025-09-01 --to 2025-10-31 --export-dataset momentum_dataset.json</textarea>
          <p class="note" style="margin:8px 0 0">Use a month or two: the file holds every bar the engine reads, so a full multi-year history is for the Python backtest. The file is read in your browser and never uploaded.</p>
          ${st.importMsg ? `<div class="${st.importMsg.err ? 'errbox' : 'note'}" style="margin-top:8px">${esc(st.importMsg.text)}</div>` : ''}</div>
        ${rep ? `<div class="card"><div class="card-h"><h2>Data-quality report</h2><span class="sp"></span>${badge(rep.verdict)}</div>
          <div class="tbl-wrap"><table><thead><tr><th>Level</th><th>Check</th><th>Result</th></tr></thead><tbody>${rep.checks.map(c => `<tr><td>${badge(c.level === 'INFO' ? 'INFO' : c.level)}</td><td style="white-space:normal">${esc(c.check)}</td><td style="white-space:normal">${esc(c.detail)}</td></tr>`).join('')}</tbody></table></div>
          ${rep.verdict === 'FAIL' ? `<p class="note" style="margin:8px 0 0">Backtests on this dataset are refused until it passes${st.force ? ' (overridden: runs are labelled DATA FLAGGED)' : ''}.</p>` : ''}</div>` : ''}
        <div class="card"><div class="card-h"><h2>What the validator checks</h2></div><ul class="prose" style="margin:0;padding-left:18px">
          <li>Schema, duplicates, missing or non-positive prices and inconsistent OHLC (rows dropped and counted, never repaired); missing days per symbol; calendar gaps; stale closes.</li>
          <li><b>Unadjusted splits and bonuses</b>: a day-on-day ratio near ½, ⅓, ¼, ⅕, 1/10 or 2-10× fails the whole dataset, because it corrupts the gainer and loser ranking.</li>
          <li>Circuit-limited days counted; the band column is needed to exclude them from the ranking.</li>
          <li>Stock bars against the daily close; the daily close against an NSE bhavcopy when you pass one (<code>--bhavcopy</code>).</li>
          <li>Option expiry on or after the trade date, a positive lot size for every contract, constant lots and a regular strike grid, and that the ATM strike has both legs priced at entry and exit on the share of days you rely on.</li>
          <li>Entry and exit times on the bar grid; enough ranked stocks each day.</li></ul></div></div>`;
      $('#moSynGo', pane).addEventListener('click', () => {
        st.syn = { n_symbols: Math.max(4, Math.min(30, +$('#moSynN').value || 12)), n_days: Math.max(5, Math.min(80, +$('#moSynD').value || 30)), seed: +$('#moSynS').value || 3 };
        st.source = 'synthetic'; st.bt = null; st.exp.res = null; st.day = null; dataTag(); renderData();
      });
      $('#moLoad', pane).addEventListener('click', () => {
        const f = $('#moFile').files[0];
        if (!f) { st.importMsg = { err: true, text: 'Choose the JSON file the CLI wrote.' }; renderData(); return; }
        f.text().then(t => {
          try {
            const o = M.loadExport(t);
            st.imported = o; st.source = 'imported'; st.force = false; st.bt = null; st.exp.res = null; st.day = null;
            st.importMsg = { text: `Loaded ${o.ds.calendar.length} days and ${Object.keys(o.ds.daily).length} stocks. Data check: ${o.report.verdict}.` };
          } catch (e) { st.importMsg = { err: true, text: 'Could not load: ' + e.message }; }
          dataTag(); renderData();
        });
      });
      const u = $('#moUseSyn', pane); if (u) u.addEventListener('click', () => { st.source = 'synthetic'; st.bt = null; st.exp.res = null; st.day = null; dataTag(); renderData(); });
    }

    // ---------------------------------------------------------------- RULES
    function renderRules() {
      const c = cfg, modes = M.WEEKDAYS.map(w => `${w} ${c.weekday_modes[w]}`).join(', ');
      const bull = c.instrument === 'stock' ? 'buy the stock' : c.bullish_instrument === 'call' ? 'buy the ATM call' : 'buy the stock';
      const bear = c.instrument === 'stock' ? 'short the stock' : c.bearish_instrument === 'put' ? 'buy the ATM put' : 'short the stock';
      $('#pane-rules').innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">
        <div class="card"><div class="card-h"><h2>Risk disclosures: previous-day gainers/losers momentum</h2></div><ul class="prose" style="margin:0;padding-left:18px">
          <li>This is a rule to test, not an edge. Yesterday's winners can continue or reverse; the weekday split (momentum Mon/Wed/Fri, reversal Tue/Thu) is a hypothesis and a backtest of it on a few months proves nothing.</li>
          <li>Bought options lose their whole premium if the stock does not move enough in five hours. Several legs can lose together on a market-wide day, because gainers and losers are often one sector.</li>
          <li>Shorting stock has no upper loss bound. Leverage multiplies both outcomes, adds interest, and brokers can square positions off. Margin interest and borrow fees here are assumptions you must set.</li>
          <li>The ranking is only as good as the data: an unadjusted split makes a stock look like a 50% loser. The validator fails such data, and the browser refuses to run it.</li>
          <li>Fills use bar opens with fixed slippage. ATM options on mid-cap F&amp;O stocks can have wide spreads, so run the slippage sensitivity before reading any number.</li>
          <li>Synthetic results reflect the model, not the market. Nothing here shows the strategy is profitable or suitable for live trading.</li></ul></div>
        <div class="card"><div class="card-h"><h2>Formal rules (current settings)</h2><span class="note">full text in docs/MOMENTUM_RULES.md</span></div><div class="prose">
          <h3>Universe and ranking</h3><p>On each trading day D, take the top <b>${c.universe_n}</b> F&amp;O stocks by turnover on the previous trading day P. Rank them by the % change of the close on P versus the close before it. ${c.exclude_circuit ? `Stocks that closed within ${c.circuit_tol_pct} points of their circuit band are dropped from the ranking.` : 'Circuit-limited stocks are kept.'} Take the top <b>${c.k}</b> gainers and bottom <b>${c.k}</b> losers. With fewer than ${2 * c.k} ranked stocks the day is excluded.</p>
          <h3>Direction</h3><p>By the weekday of D: ${modes}. Momentum: gainers bullish, losers bearish. Reversal: the opposite. Skip: no trades. Bullish legs ${bull}; bearish legs ${bear}${c.instrument === 'stock' ? '' : ' (both choices are settings)'}.</p>
          <h3>Contracts and size</h3><p>${c.instrument === 'stock' ? `Each leg buys or shorts ₹${c.capital_per_leg.toLocaleString('en-IN')} × ${c.leverage}× of stock, rounded down to whole shares${c.leverage > 1 ? `; borrowed money pays ${c.margin_interest_pct_pa}% a year for ${c.interest_days} day(s)` : ''}.` : `The ${c.expiry_choice} expiry${c.skip_expiry_day ? ' (the following one on expiry day itself)' : ''}; the listed strike nearest the stock's price at the entry bar (ties to the lower strike); ${c.lots_per_leg} lot(s) per leg at the lot size in the data. Options are only ever bought.`}</p>
          <h3>Timing and fills</h3><p>Entry at the open of the ${c.entry_time} bar and exit at the open of the ${c.exit_time} bar, each moved against you by slippage (${c.instrument === 'stock' ? `${c.eq_slip_pct}% for stock` : `${c.opt_slip_pct}% + ${c.opt_slip_ticks} tick for options`}) and rounded to the tick. Costs use the shared schedule; equity uses its own intraday rates. A missing entry bar cancels that day; a missing exit bar excludes it. No price is estimated.</p>
          <h3>Defaults chosen where the idea was silent</h3><p>Entry-day weekday sets the mode; ranking on the previous <i>trading</i> day (Monday ranks on Friday); losers are the lowest % change, not only negative ones; one position per ranked stock; all legs equal-sized; intraday only, no stops or targets.</p></div></div>
        <div class="card"><div class="card-h"><h2>What is verified and what is not</h2></div><div class="prose"><ul style="padding-left:18px;margin:0">
          <li><b>Verified:</b> rule-level Python tests on hand-built data with known prices (ranking, weekday modes, instruments, strikes, expiries, sizing, costs, missing data) and validator tests on deliberately corrupted data.</li>
          <li><b>Verified:</b> this browser engine reproduces the Python engine exactly on 280 sessions over 14 configurations, and the browser generator matches Python's to the cent.</li>
          <li><b>Not verified:</b> any result on real data. None was available here, and the Dhan stock-candle download is not built.</li></ul></div></div></div>`;
    }

    function render(tab) {
      dataTag();
      if (tab === 'session') renderDay();
      else if (tab === 'backtest') renderBacktest();
      else if (tab === 'experiments') renderExperiments();
      else if (tab === 'data') renderData();
      else renderRules();
    }
    return { renderRail, render, ORIGINAL };
  };
})();
