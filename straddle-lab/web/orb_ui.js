/* Strategy 2 UI: opening range breakout with long options. Uses the shared lab shell (rail, charts, data, run log)
   through the context object app.js passes in; every number comes from engine.js (ORB section) at run time. */
(function () {
  'use strict';
  window.LabORB = function (L) {
    const { E, $, esc, inr, sgn, f2, f1, pct, T, state, chart, kv, step, segBtn, copyText, fmtMetric, niceTicks } = L;
    const O = E.ORB;
    const r2 = f2;

    // ---------------------------------------------------------------- parameter rail
    const TIMES = [];
    for (let m = 9 * 60 + 30; m <= 15 * 60 + 25; m += 5) TIMES.push(T(m));
    const opt = (v, l) => ({ v, l: l || String(v) });
    const GROUPS = [
      ['Universe & session', [
        { k: 'symbol', t: 'select', label: 'Index', opts: [opt('NIFTY', 'NIFTY 50'), opt('BANKNIFTY', 'BANK NIFTY')], hint: 'Synthetic mode uses an illustrative spot, strike step and lot size. CSV mode takes contracts and lot sizes from the file.' },
        { k: 'lots', t: 'range', label: 'Lots per trade', min: 1, max: 20, step: 1, unit: 'lot' },
        { k: 'exit_time', t: 'select', label: 'End-of-day exit', opts: TIMES.map(x => opt(x)) },
        { k: 'expiry_choice', t: 'select', label: 'Expiry', opts: [opt('nearest'), opt('next')] },
      ]],
      ['Opening range & breakout', [
        { k: 'or_minutes', t: 'range', label: 'Opening-range length', min: 15, max: 60, step: 5, unit: 'min' },
        { k: 'candle_minutes', t: 'select', label: 'Candle interval', opts: [1, 3, 5, 10, 15].map(x => opt(x, x + ' min')), num: true },
        { k: 'breakout_def', t: 'select', label: 'Breakout means', opts: [opt('wick', 'Wick beyond OR'), opt('close', 'Close beyond OR'), opt('close_buffer', 'Close beyond OR + buffer'), opt('body_strength', 'Strong body closing beyond')] },
        { k: 'breakout_buffer', t: 'range', label: 'Breakout buffer', min: 0, max: 50, step: 1, unit: 'index pts' },
        { k: 'min_body_ratio', t: 'range', label: 'Minimum body / range', min: 0.1, max: 1, step: 0.05, unit: '' },
        { k: 'both_sides_rule', t: 'select', label: 'Candle breaks both sides', opts: [opt('ignore_candle', 'Ignore that candle'), opt('skip_day', 'No trade today'), opt('close_direction', 'Use its close direction')] },
      ]],
      ['Confirmation & entry', [
        { k: 'confirm_window', t: 'range', label: 'Candles allowed to confirm', min: 1, max: 6, step: 1, unit: 'candles' },
        { k: 'confirm_buffer', t: 'range', label: 'Confirmation buffer', min: 0, max: 30, step: 1, unit: 'index pts' },
        { k: 'setup_refresh', t: 'select', label: 'Later breakout candles', opts: [opt('rolling', 'Replace the pending setup'), opt('first_only', 'First per direction only')] },
        { k: 'cancel_inside_range', t: 'toggle', label: 'Cancel if a candle closes back inside' },
        { k: 'cancel_on_opposite', t: 'toggle', label: 'Cancel day if the other side breaks' },
        { k: 'min_break_dist', t: 'range', label: 'Min close beyond OR (0 = off)', min: 0, max: 50, step: 1, unit: 'index pts' },
        { k: 'max_chase', t: 'range', label: 'Max chase past breakout (0 = off)', min: 0, max: 80, step: 1, unit: 'index pts' },
        { k: 'latest_entry', t: 'select', label: 'Latest entry signal', opts: TIMES.map(x => opt(x)) },
        { k: 'entry_exec', t: 'select', label: 'Entry execution', opts: [opt('candle_close', 'After confirming candle closes'), opt('fine_break', 'First data bar that breaks')] },
      ]],
      ['Option selection', [
        { k: 'strike_mode', t: 'select', label: 'Strike selection', opts: [opt('offset', 'ATM ± strikes'), opt('delta', 'Nearest computed delta')] },
        { k: 'strike_offset', t: 'range', label: 'Strike offset (+ ITM, − OTM)', min: -4, max: 4, step: 1, unit: 'strikes' },
        { k: 'target_delta', t: 'range', label: 'Target |delta|', min: 0.1, max: 0.9, step: 0.05, unit: '' },
      ]],
      ['Profit target', [
        { k: 'target_basis', t: 'select', label: 'Target measured in', opts: [opt('premium', 'Option premium points'), opt('index', 'Index points'), opt('none', 'No target')] },
        { k: 'target_points', t: 'range', label: 'Target points', min: 5, max: 100, step: 1, unit: 'pts' },
        { k: 'target_exec', t: 'select', label: 'Target execution', opts: [opt('limit', 'Resting limit (trade-through)'), opt('trigger_next_open', 'Touch, then next open'), opt('close_next_open', 'Bar close, then next open')] },
      ]],
      ['Structural exit', [
        { k: 'reversal_def', t: 'select', label: 'Reversal candle', opts: [opt('opposite_color', 'Opposite colour'), opt('close_below_prev', 'Closes beyond previous candle'), opt('close_inside_range', 'Closes back inside OR'), opt('body_threshold', 'Opposite with strong body')] },
        { k: 'rev_min_body_ratio', t: 'range', label: 'Reversal body / range', min: 0.1, max: 1, step: 0.05, unit: '' },
        { k: 'stop_buffer', t: 'range', label: 'Buffer beyond reversal candle', min: 0, max: 50, step: 1, unit: 'index pts' },
        { k: 'rev_update', t: 'select', label: 'Level update', opts: [opt('latest', 'Move to each new reversal'), opt('first', 'Keep the first')] },
        { k: 'stop_trigger', t: 'select', label: 'Exit when the index', opts: [opt('wick', 'Trades through the level'), opt('close', 'Closes through the level')] },
        { k: 'emergency_stop_pct', t: 'range', label: 'Emergency premium stop (0 = off)', min: 0, max: 90, step: 5, unit: '%' },
        { k: 'max_hold_minutes', t: 'range', label: 'Max holding (0 = off)', min: 0, max: 360, step: 5, unit: 'min' },
        { k: 'same_bar_rule', t: 'select', label: 'Target and exit in one bar', opts: [opt('stop_first', 'Assume exit first'), opt('target_first', 'Assume target first')] },
      ]],
      ['Session limits', [
        { k: 'max_trades', t: 'range', label: 'Max trades per day', min: 1, max: 5, step: 1, unit: '' },
        { k: 'allow_same_dir', t: 'toggle', label: 'Allow another trade, same direction' },
        { k: 'allow_opposite_dir', t: 'toggle', label: 'Allow a trade in the other direction' },
        { k: 'max_consecutive_losses', t: 'range', label: 'Stop after N losses (0 = off)', min: 0, max: 5, step: 1, unit: '' },
        { k: 'max_loss_per_lot', t: 'range', label: 'Daily loss limit per lot (0 = off)', min: 0, max: 10000, step: 250, unit: '₹' },
      ]],
      ['Execution & costs', [
        { k: 'use_quotes', t: 'toggle', label: 'Fill at bid/ask when present' },
        { k: 'slip_pct', t: 'range', label: 'Slippage (no quotes)', min: 0, max: 5, step: 0.1, unit: '%' },
        { k: 'slip_ticks', t: 'range', label: 'Extra slippage', min: 0, max: 10, step: 1, unit: 'ticks' },
        { k: 'stop_slip_mult', t: 'range', label: 'Exit-on-signal slippage ×', min: 1, max: 5, step: 0.5, unit: '×' },
        { k: 'brokerage_per_order', t: 'number', label: 'Brokerage per order', step: 1, unit: '₹' },
        { k: 'stt_sell_pct', t: 'number', label: 'STT, sell side', step: 0.0001, unit: '%' },
        { k: 'exch_pct', t: 'number', label: 'Exchange charge', step: 0.00001, unit: '%' },
        { k: 'sebi_pct', t: 'number', label: 'SEBI fee', step: 0.00001, unit: '%' },
        { k: 'stamp_buy_pct', t: 'number', label: 'Stamp duty, buy side', step: 0.0001, unit: '%' },
        { k: 'gst_pct', t: 'number', label: 'GST on fees', step: 1, unit: '%' },
      ]],
      ['Filters (ex-ante)', [
        { k: 'skip_expiry_day', t: 'toggle', label: 'Skip expiry day' },
        { k: 'min_or_width_pct', t: 'number', label: 'Min OR width', step: 0.05, unit: '% spot' },
        { k: 'max_or_width_pct', t: 'number', label: 'Max OR width', step: 0.05, unit: '% spot' },
        { k: 'max_or_width_rel', t: 'number', label: 'Max OR width vs recent avg (0 = off)', step: 0.1, unit: '×' },
        { k: 'min_gap_pct', t: 'number', label: 'Min overnight gap', step: 0.1, unit: '%' },
        { k: 'max_gap_pct', t: 'number', label: 'Max overnight gap', step: 0.1, unit: '%' },
      ]],
    ];
    const DEFAULT_OPEN = ['Opening range & breakout', 'Confirmation & entry', 'Profit target', 'Structural exit'];

    // ---------------------------------------------------------------- session
    function sessionBody(pane, s, head) {
      const cfg = state.cfg;
      let r;
      try { r = O.simulate(s, cfg, state.orbCtx && state.orbCtx[s.date]); } catch (e) { pane.innerHTML = head + `<div class="errbox">Simulation error: ${esc(e.message)}</div>`; return false; }
      state.lastResult = r;
      const traded = r.status === 'traded', tr = r.trades || [], t1 = tr[0];
      const setups = r.setups || [], cm = cfg.candle_minutes, open = E.hm(cfg.session_open);
      const conf = setups.filter(x => x.status === 'confirmed');
      const pill = traded ? '<span class="pill tgt">traded</span>' : r.status === 'no_entry' ? '<span class="pill">no entry</span>' : r.status === 'filtered' ? '<span class="pill">filtered</span>' : '<span class="pill stop">excluded</span>';
      const tgtTxt = cfg.target_basis === 'none' ? 'none' : cfg.target_basis === 'premium' ? `+${cfg.target_points} premium pts (${cfg.target_exec.replace(/_/g, ' ')})` : `${cfg.target_points} index pts (${cfg.target_exec === 'limit' ? 'touch, next open' : cfg.target_exec.replace(/_/g, ' ')})`;
      const lastLevel = t1 && t1.level != null ? t1.level : null;
      const overview = `<div class="card"><div class="card-h"><h2>Strategy overview</h2>${pill}<span class="note">${esc(s.date)} · ${esc(s.symbol)} · ${s.source === 'synthetic' ? 'synthetic' : 'user CSV'} · ${s.bar_minutes}-min data</span></div>
        <dl class="kv">
          ${kv('Opening range', r.or_high != null ? `${f2(r.or_low)} – ${f2(r.or_high)}` : '—')}
          ${kv('OR width / midpoint', r.or_high != null ? `${f2(r.or_width)} pts (${f2(r.or_width_pct)}%) / ${f2(r.or_mid)}` : '—')}
          ${kv('Overnight gap', r.gap_pct != null ? f2(r.gap_pct) + '%' : 'no previous session')}
          ${kv('Breakout rule', `${cfg.breakout_def.replace('_', ' ')}${cfg.breakout_def === 'close_buffer' ? ' +' + cfg.breakout_buffer : ''}`)}
          ${kv('Breakout candles', setups.length ? setups.map(x => `${T(x.t)} ${x.dir === 1 ? '▲' : '▼'} ${x.status}`).join(', ') : 'none')}
          ${kv('Confirmation', conf.length ? conf.map(x => T(x.confirm_t)).join(', ') : setups.length ? 'not confirmed' : '—')}
          ${kv('Direction', t1 ? (t1.dir === 1 ? 'Bullish → long call' : 'Bearish → long put') : '—')}
          ${kv('Option bought', t1 ? `${t1.cp} ${t1.strike} · ${t1.expiry}` : '—')}
          ${kv('Entry', t1 ? `${T(t1.entry_t)} @ ${f2(t1.entry_px)} (spot ${f2(t1.spot_ref)})` : '—')}
          ${kv('Quantity', t1 ? `${t1.qty} (${cfg.lots} × ${t1.lot_size})` : '—')}
          ${kv('Premium paid', t1 ? inr(t1.entry_px * t1.qty) : '—')}
          ${kv('Target', t1 && t1.target != null ? `premium ${f2(t1.target)}` : t1 && t1.index_target != null ? `index ${f2(t1.index_target)}` : tgtTxt)}
          ${kv('Structural level', lastLevel != null ? `index ${f2(lastLevel)}` : t1 ? 'none formed' : '—')}
          ${kv('Emergency stop', t1 && t1.estop != null ? `premium ${f2(t1.estop)}` : 'off')}
          ${kv('Exit', t1 ? `${T(t1.exit_t)} @ ${f2(t1.exit_px)} · ${t1.exit_reason.replace('_', ' ')}` : '—')}
          ${kv('Trades today', tr.length)}
        </dl>${!traded ? `<p class="note" style="margin:8px 0 0"><b>${r.status === 'no_entry' ? 'No trade today' : 'Not simulated'}:</b> ${esc(r.reason || '')}</p>` : ''}</div>`;

      const nRev = (r.reversals || []).length;
      const flow = `<div class="card"><div class="card-h"><h2>Trade lifecycle</h2><span class="note">highlighted steps happened in this session</span></div><div class="flow">
        ${step('1 · OR formed', r.or_high != null ? `${T(open)}–${T(open + cfg.or_minutes)}, ${f2(r.or_width)} pts` : 'incomplete', r.or_high != null)}
        ${step('2 · Breakout', setups.length ? `${setups.length} candle${setups.length === 1 ? '' : 's'}, first ${T(setups[0].t)}` : 'none', setups.length > 0, r.status === 'filtered')}
        ${step('3 · Confirmation', conf.length ? `${conf.length} confirmed` : setups.length ? `${setups.filter(x => x.status === 'failed').length} failed` : '—', conf.length > 0, setups.length > 0 && !conf.length)}
        ${step('4 · Entry', t1 ? `${t1.cp} ${t1.strike} @ ${f2(t1.entry_px)}` : 'none', traded)}
        ${step('5 · Monitoring', traded ? `${nRev} reversal candle${nRev === 1 ? '' : 's'}` : '—', traded && nRev > 0)}
        ${step('6 · Exit', t1 ? tr.map(x => x.exit_reason.replace('_', ' ')).join(', ') : '—', traded, traded && tr.some(x => x.net < 0))}
        </div></div>`;

      const legendUnd = `<div class="legend"><span><i style="background:var(--ink-2)"></i>index</span><span><i class="d" style="color:var(--accent)"></i>OR high / low</span><span><i class="d" style="color:var(--muted)"></i>OR midpoint</span>
        <span><i class="m" style="background:var(--panel);border:2px solid var(--accent)"></i>breakout candle</span><span><i class="m" style="background:var(--accent)"></i>confirmation / entry</span>
        <span><i class="d" style="color:var(--bad)"></i>structural level</span><span><i class="m" style="background:rgba(224,82,82,0.5)"></i>reversal candle</span>${cfg.target_basis === 'index' ? '<span><i class="d" style="color:var(--good)"></i>index target</span>' : ''}<span><i class="m" style="background:var(--ink)"></i>exit</span></div>`;
      const undCard = `<div class="card"><div class="card-h"><h2>Underlying index</h2><span class="note">${cm}-min candles</span><span class="sp"></span>
        <div class="seg" role="group" aria-label="Chart type">${segBtn('und', 'candle', 'Candles')}${segBtn('und', 'line', 'Line')}</div>
        <div class="seg" role="group" aria-label="Range">${segBtn('range', 'full', 'Full session')}${segBtn('range', 'or', 'Opening hour')}</div></div>
        ${legendUnd}<div class="chart" id="chUnd"></div></div>`;
      const sideCol = t1 && t1.cp === 'CE' ? 'var(--call)' : 'var(--put)';
      const pair = `<div class="grid2">
        <div class="card"><div class="card-h"><h2>Index around the trade</h2><span class="note">index points</span></div><div class="legend"><span><i style="background:var(--ink-2)"></i>index</span><span><i class="d" style="color:var(--bad)"></i>structural level</span><span><i class="m" style="background:var(--accent)"></i>entry</span><span><i class="m" style="background:var(--ink)"></i>exit</span></div><div class="chart" id="chUndZ"></div></div>
        <div class="card"><div class="card-h"><h2>${t1 ? `${t1.cp} ${t1.strike} premium` : 'Option premium'}</h2><span class="note">premium points, same time axis</span></div><div class="legend"><span><i style="background:${sideCol}"></i>premium (bar close)</span><span><i class="d" style="color:var(--ink-2)"></i>entry price</span>${cfg.target_basis === 'premium' ? '<span><i class="d" style="color:var(--good)"></i>premium target</span>' : ''}${cfg.emergency_stop_pct ? '<span><i class="d" style="color:var(--bad)"></i>emergency stop</span>' : ''}</div><div class="chart" id="chPrem"></div></div></div>
        <div class="card"><div class="card-h"><h2>Strategy P&amp;L</h2><span class="note">net of costs, marked at bar close</span></div><div class="legend"><span><i style="background:var(--comb)"></i>net</span>${cfg.max_loss_per_lot ? '<span><i class="d" style="color:var(--bad)"></i>loss limit</span>' : ''}</div><div class="chart" id="chPnl"></div></div>`;

      const risk = traded ? `<div class="card"><div class="card-h"><h2>P&amp;L and risk</h2></div><dl class="kv">
        ${kv('Premium paid (all trades)', inr(tr.reduce((a, x) => a + x.entry_px * x.qty, 0)))}
        ${kv('Gross P&L', `<span class="${sgn(r.gross)}">${inr(r.gross)}</span>`)}
        ${kv('Transaction costs', inr(r.costs))}
        ${kv('Net P&L', `<span class="${sgn(r.net)}">${inr(r.net)}</span>`)}
        ${kv('Worst open loss in a trade', `<span class="neg">${inr(Math.min(...tr.map(x => x.mae)))}</span>`)}
        ${kv('Best open gain in a trade', inr(Math.max(...tr.map(x => x.mfe))))}
        ${kv('Premium move vs index move', tr.map(x => `${f2(x.exit_px - x.entry_px)} prem / ${f2(x.dir * ((uClose(s, x.exit_t) || x.spot_ref) - x.spot_ref))} idx`).join('; '))}
        ${kv('Maximum loss, first trade', `<span class="neg">${inr(-(t1.entry_px * t1.qty + t1.cost))}</span> (premium + costs)`)}
        </dl><p class="note" style="margin:8px 0 0">A long option cannot lose more than the premium paid plus costs. The structural exit is a price rule, not a loss limit: before a reversal candle forms there is no exit at all, and the premium can fall through time decay or lower implied volatility while the index holds above the level.</p></div>` : '';

      const timeline = `<div class="card"><div class="card-h"><h2>Trade timeline</h2><span class="sp"></span>${traded ? '<button class="btn small" id="copyFills">Copy trade log CSV</button>' : ''}</div>
        ${r.events && r.events.length ? `<div class="tbl-wrap"><table id="tl"><thead><tr><th>Time</th><th>Event</th><th>Detail</th><th class="r">Price</th><th class="r">Gross</th><th class="r">Costs</th><th class="r">Net</th></tr></thead><tbody>${timelineRows(r)}</tbody></table></div>
        <p class="note" style="margin:6px 0 0">Times are when each event became known. An order decided at a bar close fills at the next bar's open. Click a fill for its cost breakdown.</p>` : `<div class="empty">No events. ${esc(r.reason || '')}</div>`}</div>`;
      const comm = `<div class="card"><div class="card-h"><h2>Research commentary</h2><span class="note">generated from this run</span></div><div class="comm">${O.commentary(r, cfg).map(([a, b]) => `<div>${esc(a)}</div><div>${esc(b)}</div>`).join('')}</div></div>`;

      pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">${head}${overview}${flow}${undCard}${pair}${risk}${timeline}${comm}</div>`;

      // full-session index chart
      const candles = E.resample(s, cm, open);
      const xr = state.view.range === 'or' ? [open, Math.max(open + cfg.or_minutes + cm * 8, t1 ? Math.min(930, t1.exit_t + cm * 2) : 0)] : [open, 930];
      if (state.view.range === 'or') xr[1] = Math.min(930, open + Math.max(cfg.or_minutes + cm * 8, 75));
      indexChart($('#chUnd'), s, r, candles, xr, state.view.range === 'or' ? 270 : 320, state.view.und === 'line');
      if (traded) {
        const z0 = Math.max(open, t1.entry_t - 30), z1 = Math.min(930, tr[tr.length - 1].exit_t + 30);
        indexChart($('#chUndZ'), s, r, candles, [z0, z1], 240, true);
        premChart($('#chPrem'), s, r, [z0, z1]);
        const mt = r.mtm.filter(m => m.t >= z0);
        const yInc = [0]; if (cfg.max_loss_per_lot) yInc.push(-cfg.max_loss_per_lot * cfg.lots);
        chart($('#chPnl'), {
          h: 200, x0: z0, x1: z1, aria: 'Strategy P&L', zero: true, yInclude: yInc, yfmt: v => (Math.abs(v) >= 1000 ? (v / 1000).toFixed(1) + 'k' : v.toFixed(0)),
          series: [{ pts: mt.map(m => [m.t, m.net]), color: 'var(--comb)', area: true }],
          segs: cfg.max_loss_per_lot ? [{ x0: z0, x1: z1, y: -cfg.max_loss_per_lot * cfg.lots, color: 'var(--bad)', dash: '4 3', label: 'loss limit' }] : [],
          snap: mt.map(m => m.t), tip: x => { const m = mt.find(q => q.t === x); return m ? `<b>${T(x)}</b><br>net ${inr(m.net)}${m.pos ? `<br>option ${f2(m.px)}` : '<br>flat'}` : null; },
        });
        $('#copyFills').addEventListener('click', ev => copyText(tradesCSV([r]), ev.target));
      } else {
        $('#chUndZ').innerHTML = '<div class="empty">No trade, so there is nothing to zoom into.</div>';
        $('#chPrem').innerHTML = '<div class="empty">No option was bought.</div>';
        $('#chPnl').innerHTML = '<div class="empty">No position, P&amp;L is zero.</div>';
      }
      const tl = $('#tl');
      if (tl) tl.addEventListener('click', ev => { const row = ev.target.closest('tr.clickable'); if (!row) return; const nx = row.nextElementSibling; if (nx && nx.classList.contains('detail')) nx.hidden = !nx.hidden; });
      return true;
    }

    function uClose(s, t) { let v = null; s.times.forEach((x, i) => { if (x + s.bar_minutes <= t + 1e-9 && s.und.c[i] != null) v = s.und.c[i]; }); return v; }

    function indexChart(el, s, r, candles, xr, h, line) {
      const cfg = state.cfg, cm = cfg.candle_minutes, open = E.hm(cfg.session_open);
      const vis = candles.filter(c => c.t >= xr[0] && c.t < xr[1]);
      const setups = r.setups || [], trades = r.trades || [];
      const bands = [], segs = [], mk = [];
      if (r.or_high != null) {
        bands.push({ x0: open, x1: open + cfg.or_minutes, y0: r.or_low, y1: r.or_high, fill: 'rgba(212,165,72,0.08)' });
        segs.push({ x0: open, x1: xr[1], y: r.or_high, color: 'var(--accent)', dash: '4 3', label: 'ORH ' + f2(r.or_high) },
          { x0: open, x1: xr[1], y: r.or_low, color: 'var(--accent)', dash: '4 3', label: 'ORL ' + f2(r.or_low) },
          { x0: open, x1: xr[1], y: r.or_mid, color: 'var(--muted)', dash: '1 3', w: 1 });
      }
      (r.reversals || []).forEach(v => bands.push({ x0: v.t, x1: v.t + cm, fill: 'rgba(224,82,82,0.10)' }));
      setups.forEach(su => {
        bands.push({ x0: su.t, x1: su.t + cm, fill: su.status === 'confirmed' ? 'rgba(212,165,72,0.16)' : 'rgba(138,138,132,0.10)' });
        mk.push({ x: su.t + cm / 2, y: su.dir === 1 ? su.h : su.l, shape: 'ring', color: su.status === 'confirmed' ? 'var(--accent)' : 'var(--muted)' });
        if (su.confirm_t != null) mk.push({ x: su.confirm_t, y: uClose(s, su.confirm_t), shape: 'diamond', color: 'var(--accent)' });
      });
      trades.forEach(t => {
        mk.push({ x: t.entry_t, y: t.spot_ref, shape: t.dir === 1 ? 'down' : 'down', color: 'var(--accent)' });
        // structural level history: each reversal level is live from its candle's close until the next one or the exit
        const lv = (r.reversals || []).filter(v => v.trade === t.id);
        lv.forEach((v, j) => {
          const from = v.t + cm, to = Math.min(t.exit_t, j + 1 < lv.length && cfg.rev_update === 'latest' ? lv[j + 1].t + cm : t.exit_t);
          if (cfg.rev_update === 'first' && j > 0) return;
          if (to > from) segs.push({ x0: from, x1: to, y: v.level, color: 'var(--bad)', dash: '4 3', w: 1.5, label: j === lv.length - 1 || cfg.rev_update === 'first' ? 'exit level ' + f2(v.level) : '' });
        });
        if (t.index_target != null) segs.push({ x0: t.entry_t, x1: t.exit_t, y: t.index_target, color: 'var(--good)', dash: '4 3', label: 'index target ' + f2(t.index_target) });
        const ey = uClose(s, t.exit_t + (t.exit_reason === 'target' && t.target != null ? s.bar_minutes : 0)) || t.spot_ref;
        mk.push({ x: t.exit_t, y: ey, shape: t.net < 0 ? 'x' : 'square', color: t.net < 0 ? 'var(--bad)' : 'var(--ink)' });
      });
      const snapC = vis.map(c => c.t + cm / 2);
      const uAt = t => { const i = s.times.indexOf(t); return i >= 0 ? s.und.c[i] : null; };
      chart(el, {
        h, x0: xr[0], x1: xr[1], aria: 'Underlying index with opening range, breakout and exit markers',
        candles: line ? null : vis.map(c => Object.assign({ w: cm, hl: setups.some(su => su.t === c.t && su.status === 'confirmed') }, c)),
        series: line ? [{ pts: s.times.filter(t => t >= xr[0] && t < xr[1]).map(t => [t + s.bar_minutes, uAt(t)]), color: 'var(--ink-2)', w: 1.5 }] : [],
        vbands: bands, segs: segs.filter(g => g.x1 > xr[0]), markers: mk.filter(k => k.x >= xr[0] && k.x <= xr[1] && k.y != null),
        snap: line ? s.times.filter(t => t >= xr[0] && t < xr[1]).map(t => t + s.bar_minutes) : snapC,
        tip: x => {
          if (line) {
            const v = uAt(x - s.bar_minutes); if (v == null) return null;
            const evs = (r.events || []).filter(e => e.t === x).map(e => '· ' + esc(e.text));
            return `<b>${T(x)}</b><br>index ${f2(v)}${evs.length ? '<br>' + evs.join('<br>') : ''}`;
          }
          const c = vis.find(cc => Math.abs(cc.t + cm / 2 - x) < 1e-6);
          if (!c) return null;
          const su = setups.find(q => q.t === c.t);
          const evs = (r.events || []).filter(e => e.t > c.t && e.t <= c.t + cm).map(e => '· ' + esc(e.text));
          return `<b>${T(c.t)}–${T(c.t + cm)}</b><br>O ${f2(c.o)}  H ${f2(c.h)}<br>L ${f2(c.l)}  C ${f2(c.c)}${su ? `<br><span style="color:var(--accent)">breakout candle (${su.kind}) → ${su.status}</span>` : ''}${evs.length ? '<br>' + evs.join('<br>') : ''}`;
        },
      });
    }

    function premChart(el, s, r, xr) {
      const cfg = state.cfg, series = [], segs = [], mk = [];
      const conOf = t => { const ex = s.expiries.find(e => e.expiry === t.expiry); return ex && ex.contracts[t.cp + ':' + t.strike]; };
      const keys = [];
      r.trades.forEach(t => {
        const con = conOf(t); if (!con) return;
        const col = t.cp === 'CE' ? 'var(--call)' : 'var(--put)';
        const pts = s.times.map((x, i) => [x + s.bar_minutes, con.c[i]]).filter(p => p[0] >= xr[0] && p[0] <= xr[1]);
        if (!keys.includes(t.cp + t.strike)) { series.push({ pts, color: col, w: 1, op: 0.35 }); keys.push(t.cp + t.strike); }
        series.push({ pts: pts.filter(p => p[0] >= t.entry_t && p[0] <= t.exit_t + s.bar_minutes), color: col, w: 2 });
        segs.push({ x0: t.entry_t, x1: t.exit_t, y: t.entry_px, color: 'var(--ink-2)', dash: '4 3', w: 1, label: 'paid ' + f2(t.entry_px) });
        if (t.target != null) segs.push({ x0: t.entry_t, x1: t.exit_t, y: t.target, color: 'var(--good)', dash: '4 3', label: 'target ' + f2(t.target) });
        if (t.estop != null) segs.push({ x0: t.entry_t, x1: t.exit_t, y: t.estop, color: 'var(--bad)', dash: '4 3', label: 'emergency ' + f2(t.estop) });
        mk.push({ x: t.entry_t, y: t.entry_px, shape: 'down', color: 'var(--accent)' });
        mk.push({ x: t.exit_t, y: t.exit_px, shape: t.net < 0 ? 'x' : 'square', color: t.net < 0 ? 'var(--bad)' : 'var(--ink)' });
      });
      const t1 = r.trades[0], con1 = conOf(t1);
      chart(el, {
        h: 240, x0: xr[0], x1: xr[1], series, segs, markers: mk, aria: 'Option premium chart', snap: s.times.map(t => t + s.bar_minutes).filter(t => t >= xr[0] && t <= xr[1]),
        tip: x => {
          const i = s.times.indexOf(x - s.bar_minutes);
          if (i < 0 || !con1) return null;
          const fl = r.fills.filter(f => f.t === x - s.bar_minutes).map(f => `· ${f.action} ${f.side} ${f.strike} @ ${f2(f.px)} (${f.reason})`);
          return `<b>bar ${T(x - s.bar_minutes)}–${T(x)}</b><br>${t1.cp} ${t1.strike} ${con1.c[i] == null ? 'no data' : `O ${f2(con1.o[i])} H ${f2(con1.h[i])} L ${f2(con1.l[i])} C ${f2(con1.c[i])}`}<br>index ${f2(s.und.c[i])}${fl.length ? '<br>' + fl.join('<br>') : ''}`;
        },
      });
    }

    const EV_CLS = { breakout: ['', 'breakout'], confirm: ['tgt', 'confirmed'], entry: ['', 'entry'], reversal: ['stop', 'reversal'], structural: ['stop', 'structural'], target: ['tgt', 'target'],
      emergency_stop: ['stop', 'emergency'], exit: ['eod', 'exit'], max_loss: ['stop', 'loss limit'], time: ['eod', 'time'], outside: ['', 'outside'], cancel: ['stop', 'cancel'] };
    function timelineRows(r) {
      const rows = [], tradeById = Object.fromEntries((r.trades || []).map(t => [t.id, t]));
      const items = r.events.map(e => ({ t: e.t, e })).concat(r.fills.map(f => ({ t: f.t, f })));
      items.sort((a, b) => a.t - b.t || (a.e ? 0 : 1) - (b.e ? 0 : 1));
      for (const it of items) {
        if (it.e) {
          if (it.e.kind === 'entry' || it.e.kind === 'exit') continue; // shown as fills
          const k = EV_CLS[it.e.kind] || (it.e.kind.startsWith('setup_') ? ['stop', it.e.kind.slice(6)] : ['', it.e.kind]);
          const cls = ['structural', 'reversal', 'emergency_stop', 'max_loss'].includes(it.e.kind) || it.e.kind.startsWith('setup_') ? 'ev-stop' : it.e.kind === 'breakout' || it.e.kind === 'confirm' ? 'ev-entry' : 'ev-exit';
          rows.push(`<tr class="${cls}"><td>${T(it.t)}</td><td><span class="pill ${k[0]}">${esc(k[1])}</span></td><td colspan="5" style="white-space:normal;color:var(--ink-2)">${esc(it.e.text)}</td></tr>`);
          continue;
        }
        const f = it.f, t = tradeById[f.trade], sell = f.action === 'SELL';
        rows.push(`<tr class="clickable ${sell ? 'ev-exit' : 'ev-entry'}"><td>${T(f.t)}${f.intrabar ? '<span style="color:var(--muted)">*</span>' : ''}</td><td><span class="pill ${sell ? (f.reason === 'target' ? 'tgt' : f.reason === 'eod' ? 'eod' : 'stop') : ''}">${sell ? 'sell · ' + esc(f.reason.replace('_', ' ')) : 'buy'}</span></td>
          <td>${f.side} ${f.strike} · ${f.expiry} · qty ${f.qty}</td><td class="r">${f2(f.px)}</td><td class="r ${sell ? sgn(t.gross) : ''}">${sell ? inr(t.gross) : ''}</td><td class="r">${inr(f.cost, 2)}</td><td class="r ${sell ? sgn(t.net) : ''}">${sell ? inr(t.net) : ''}</td></tr>
          <tr class="detail" hidden><td colspan="7">Brokerage ${inr(f.costs.brokerage, 2)} · STT ${inr(f.costs.stt, 2)} · exchange ${inr(f.costs.exchange, 2)} · SEBI ${inr(f.costs.sebi, 2)} · stamp ${inr(f.costs.stamp, 2)} · GST ${inr(f.costs.gst, 2)}${sell ? ` · held ${t.hold_min} min, bought ${f2(t.entry_px)} → sold ${f2(t.exit_px)}, trade costs ${inr(t.cost, 2)}, worst open ${inr(t.mae)}, best open ${inr(t.mfe)}` : ''}${f.intrabar ? ' · filled inside the bar (resting order)' : ''}</td></tr>`);
      }
      return rows.join('');
    }

    function tradesCSV(results) {
      const L2 = ['date,trade,direction,option,strike,expiry,entry_time,entry_px,spot_ref,exit_time,exit_px,exit_reason,hold_min,gross,costs,net,mae,mfe'];
      for (const r of results) for (const t of r.trades || []) L2.push([r.date, t.id, t.dir === 1 ? 'bull' : 'bear', t.cp, t.strike, t.expiry, T(t.entry_t), t.entry_px, t.spot_ref.toFixed(2), T(t.exit_t), t.exit_px, t.exit_reason, t.hold_min, t.gross.toFixed(2), t.cost.toFixed(2), t.net.toFixed(2), t.mae.toFixed(2), t.mfe.toFixed(2)].join(','));
      return L2.join('\n');
    }
    function dailyCSV(results) {
      const L2 = ['date,status,reason,or_high,or_low,or_width_pct,gap_pct,expiry_day,breakouts,trades,gross,costs,net,flags'];
      for (const r of results) {
        const t = r.status === 'traded';
        L2.push([r.date, r.status, '"' + (r.reason || '') + '"', r.or_high != null ? r.or_high : '', r.or_low != null ? r.or_low : '', r.or_width_pct != null ? r.or_width_pct.toFixed(3) : '', r.gap_pct != null ? r.gap_pct.toFixed(3) : '', r.is_expiry_day ? 1 : 0,
          (r.setups || []).length, (r.trades || []).length, t ? r.gross.toFixed(2) : '', t ? r.costs.toFixed(2) : '', t ? r.net.toFixed(2) : '', (r.flags || []).join(';')].join(','));
      }
      return L2.join('\n');
    }

    // ---------------------------------------------------------------- backtest output
    const DOCS = [
      ['Trade level'],
      ['trades', 'Trades', 'n', 'Every completed long-option trade.'],
      ['expectancy', 'Expectancy per trade', 'inr', 'Mean net P&L per trade, after costs.'],
      ['trade_win_rate', 'Trade win rate', 'pct', 'Share of trades with positive net. Breakout systems often win less than half the time and rely on larger winners.'],
      ['trade_avg_win', 'Average winning trade', 'inr', ''],
      ['trade_avg_loss', 'Average losing trade', 'inr', ''],
      ['trade_profit_factor', 'Profit factor (trades)', 'x', 'Gross winning trades ÷ gross losing trades. Below 1 loses money.'],
      ['trade_t_stat', 't-stat of mean trade', 'x', 'About |2| or more before the mean trade is distinguishable from zero, before allowing for the number of variants tried.'],
      ['avg_premium_paid', 'Average premium paid', 'x', 'Premium points per unit at entry.'],
      ['avg_hold_min', 'Average holding time', 'min', ''],
      ['avg_mae', 'Average worst open loss', 'inr', 'Adverse excursion inside each trade, from option bar lows.'],
      ['avg_mfe', 'Average best open gain', 'inr', 'Favourable excursion inside each trade, from option bar highs. Large MFE with small realised gains means the exit gives back moves.'],
      ['target_rate', 'Exits at target', 'pct', ''],
      ['structural_rate', 'Exits on reversal level', 'pct', ''],
      ['eod_rate', 'Exits at end of day', 'pct', ''],
      ['other_exit_rate', 'Other exits', 'pct', 'Emergency stop, loss limit, time exit, data end.'],
      ['Daily'],
      ['net_pnl', 'Net P&L', 'inr', 'Gross minus every modelled charge. Slippage is already inside gross.'],
      ['costs', 'Transaction costs', 'inr', ''],
      ['avg_daily_pnl', 'Average traded day', 'inr', ''],
      ['median_daily_pnl', 'Median traded day', 'inr', ''],
      ['ci95_mean', '95% CI, mean day', 'ci', 'If this range includes zero, the sample does not show an edge.'],
      ['win_rate', 'Winning days', 'pct', ''],
      ['max_drawdown', 'Maximum drawdown', 'inr', 'Largest peak-to-trough fall of cumulative net P&L.'],
      ['max_consecutive_losing_days', 'Longest losing streak', 'n', 'Consecutive traded days with net ≤ 0.'],
      ['var5', '5th percentile day', 'inr', ''],
      ['es5', 'Expected shortfall (5%)', 'inr', 'Average of the worst 5% of traded days.'],
      ['largest_loss', 'Largest losing day', 'inr', ''],
      ['pct_no_entry', 'Eligible days with no trade', 'pct', 'No breakout, breakout not confirmed, or filtered out.'],
      ['costs_pct_of_gross_profit', 'Costs ÷ gross profit', 'pct', ''],
    ];

    function btOut(res, out, sharedCharts) {
      const m = res.metrics;
      const src = res.source === 'csv' ? 'user CSV' : 'SYNTHETIC calendar';
      const bo = m.breakout_outcomes || {};
      const sumHtml = `<div class="card"><div class="card-h"><h2>Sessions and signals</h2><span class="note">${src} · config ${E.hashConfig(res.config)} · ${res.ms.toFixed(0)} ms</span></div><dl class="kv">
        ${kv('Total', m.sessions_total)}${kv('Excluded (data)', m.sessions_excluded)}${kv('Eligible', m.sessions_eligible)}${kv('Days traded', m.sessions_traded)}${kv('Trades', m.trades || 0)}
        ${kv('Breakout candles', m.breakouts || 0)}${kv('Confirmed', bo.confirmed || 0)}${kv('Failed (not confirmed)', bo.failed || 0)}${kv('Replaced by a later breakout', bo.replaced || 0)}${kv('Cancelled / rejected / expired', (bo.cancelled || 0) + (bo.rejected || 0) + (bo.expired || 0))}
        ${kv('Long calls / long puts', m.trades ? `${m.long_call_trades} / ${m.long_put_trades}` : '—')}</dl>
        ${Object.keys(m.exclusion_reasons).length ? `<p class="note" style="margin:8px 0 0">Excluded: ${Object.entries(m.exclusion_reasons).map(([k, v]) => `${esc(k)} (${v})`).join(' · ')}</p>` : ''}
        ${Object.keys(m.no_entry_reasons).length ? `<p class="note" style="margin:4px 0 0">Not traded: ${Object.entries(m.no_entry_reasons).map(([k, v]) => `${esc(k)} (${v})`).join(' · ')}</p>` : ''}
        ${m.data_flags && Object.keys(m.data_flags).length ? `<p class="note" style="margin:4px 0 0">Flags on traded days: ${Object.entries(m.data_flags).map(([k, v]) => `${esc(k)} (${v})`).join(' · ')}</p>` : ''}</div>`;
      if (!m.sessions_traded) { out.innerHTML = sumHtml + '<div class="empty" style="margin-top:14px">No session was traded with these parameters, so there are no performance figures.</div>'; return; }
      const verdict = m.trade_t_stat != null && m.trade_t_stat >= 2 ? `The mean trade is about ${f2(m.trade_t_stat)} standard errors above zero on this sample. Check it out of sample and across nearby parameters before reading anything into it.`
        : m.trade_t_stat != null && m.trade_t_stat <= -2 ? `The mean trade is ${f2(m.trade_t_stat)} standard errors below zero: on this sample the rules lose money after costs.`
          : `The mean trade is not distinguishable from zero (t = ${f2(m.trade_t_stat)}), so this sample does not show a measurable edge.`;
      const metricsHtml = `<div class="card"><div class="card-h"><h2>Performance &amp; risk</h2><span class="note">trade-level and daily metrics are reported separately</span></div>
        <div class="${res.source === 'csv' ? 'note' : 'warnbox'}" style="margin-bottom:10px">${res.source === 'csv' ? '' : '<b>Synthetic.</b> '}${verdict} ${esc(m.tail_sample_note === 'adequate' ? '' : 'Tail figures: ' + m.tail_sample_note + '.')}</div>
        <dl class="metrics">${DOCS.map(d => d.length === 1 ? `<div class="sec"><h3>${d[0]}</h3></div>` : (d[0] === 'return_on_margin_pct' && m[d[0]] == null) ? '' : `<div><dt>${d[1]}</dt><dd>${fmtMetric(m[d[0]], d[2])}</dd>${d[3] ? `<p>${d[3]}</p>` : ''}</div>`).join('')}</dl>
        <p class="note" style="margin:8px 0 0">Trade exits: ${Object.entries(m.trade_exit_reasons || {}).map(([k, v]) => `${esc(k.replace('_', ' '))} ${v}`).join(' · ')}</p></div>`;
      const regimes = `<div class="card"><div class="card-h"><h2>Regime breakdown</h2><span class="note">gap, expiry and OR width are known before entry; direction and volatility are labelled after the fact</span></div><div class="tbl-wrap">${regimeTable(res)}</div>
        <p class="note" style="margin:8px 0 0">Small groups are noise. A segment needs dozens of trades before its average says anything, and choosing a filter after seeing this table is itself a form of fitting.</p></div>`;
      const daily = `<div class="card"><div class="card-h"><h2>Sessions</h2><span class="note">click a row to open it in the Session tab</span><span class="sp"></span><button class="btn small" id="cpTrades">Copy trade log CSV</button><button class="btn small" id="cpDaily">Copy daily CSV</button><button class="btn small" id="cpRun">Copy run record JSON</button></div>
        <textarea id="btText" class="out" hidden aria-label="Export text"></textarea>
        <div class="tbl-wrap" style="max-height:420px;overflow-y:auto"><table id="btTbl"><thead><tr><th>Date</th><th>Status</th><th class="r">OR width</th><th class="r">Gap</th><th class="r">Breakouts</th><th>Trades</th><th>Exit</th><th class="r">Gross</th><th class="r">Costs</th><th class="r">Net</th><th>Note</th></tr></thead><tbody>
        ${res.results.map((r, i) => { const t = r.status === 'traded'; return `<tr class="clickable" data-i="${i}"><td>${r.date}</td><td>${r.status.replace('_', ' ')}</td><td class="r">${r.or_width != null ? f1(r.or_width) : ''}</td><td class="r">${r.gap_pct != null ? f2(r.gap_pct) + '%' : ''}</td><td class="r">${(r.setups || []).length}</td><td>${t ? r.trades.map(x => `${x.cp} ${x.strike}`).join(', ') : ''}</td><td>${t ? esc(r.trades.map(x => x.exit_reason.replace('_', ' ')).join(', ')) : ''}</td><td class="r ${sgn(r.gross)}">${t ? inr(r.gross) : ''}</td><td class="r">${t ? inr(r.costs) : ''}</td><td class="r ${sgn(r.net)}">${t ? inr(r.net) : ''}</td><td style="color:var(--muted)">${esc(r.reason || (r.flags || []).join(', '))}</td></tr>`; }).join('')}</tbody></table></div></div>`;
      out.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">${sumHtml}${metricsHtml}${sharedCharts.html(m, 'trade')}${regimes}${daily}</div>`;
      sharedCharts.draw(res);
      const ta = $('#btText');
      const exp = (txt, btn) => { ta.hidden = false; ta.value = txt; copyText(txt, btn); };
      $('#cpTrades').addEventListener('click', e => exp(tradesCSV(res.results), e.target));
      $('#cpDaily').addEventListener('click', e => exp(dailyCSV(res.results), e.target));
      $('#cpRun').addEventListener('click', e => exp(JSON.stringify({ strategy: 'orb', generated: res.at, data_source: res.source === 'csv' ? 'user CSV' : 'synthetic (illustrative)', config_hash: E.hashConfig(res.config), config: res.config,
        sessions: res.sessions.length, metrics: Object.fromEntries(Object.entries(m).filter(([k]) => k !== 'equity_curve')) }, null, 1), e.target));
      $('#btTbl').addEventListener('click', ev => {
        const row = ev.target.closest('tr[data-i]');
        if (!row) return;
        state.override = res.sessions[+row.dataset.i];
        L.showTab('session');
        window.scrollTo(0, 0);
      });
    }

    function regimeTable(res) {
      const groups = {};
      const add = (seg, label, r) => { const k = seg + '|' + label; (groups[k] = groups[k] || { seg, label, days: 0, trades: [], nets: [] }); groups[k].days++; if (r.status === 'traded') { groups[k].trades.push(...r.trades); groups[k].nets.push(r.net); } };
      const elig = res.results.map((r, i) => [r, res.sessions[i]]).filter(([r]) => r.status !== 'excluded');
      const widths = elig.map(([r]) => r.or_width_pct).filter(x => x != null).sort((a, b) => a - b);
      const q1 = widths[Math.floor(widths.length / 3)], q2 = widths[Math.floor(2 * widths.length / 3)];
      const vols = elig.map(([, s]) => E.regimeTags(s).realised_vol_pct || 0).sort((a, b) => a - b), vmed = vols[Math.floor(vols.length / 2)] || 0;
      for (const [r, s] of elig) {
        add('All eligible days', 'all', r);
        add('Gap (ex-ante)', r.gap_pct == null ? 'unknown (first day)' : r.gap_pct > 0.3 ? 'gap up > 0.3%' : r.gap_pct < -0.3 ? 'gap down < −0.3%' : 'flat open', r);
        add('Expiry (ex-ante)', r.is_expiry_day ? 'expiry day' : 'not expiry', r);
        if (r.or_width_pct != null) add('OR width (ex-ante)', r.or_width_pct <= q1 ? 'narrowest third' : r.or_width_pct <= q2 ? 'middle third' : 'widest third', r);
        const tg = E.regimeTags(s);
        add('Direction (ex-post)', tg.direction || 'unknown', r);
        add('Volatility (ex-post)', (tg.realised_vol_pct || 0) >= vmed ? 'above median' : 'below median', r);
      }
      for (const [r] of elig) for (const t of r.trades || []) { const k = 'Trade direction|' + (t.dir === 1 ? 'long call' : 'long put'); (groups[k] = groups[k] || { seg: 'Trade direction', label: t.dir === 1 ? 'long call' : 'long put', days: 0, trades: [], nets: [] }).trades.push(t); }
      const ORDER = ['All eligible days', 'Gap (ex-ante)', 'Expiry (ex-ante)', 'OR width (ex-ante)', 'Trade direction', 'Direction (ex-post)', 'Volatility (ex-post)'];
      const rows = Object.values(groups).sort((a, b) => ORDER.indexOf(a.seg) - ORDER.indexOf(b.seg) || (a.label < b.label ? -1 : 1)).map(g => {
        const n = g.trades.length, net = g.trades.reduce((a, t) => a + t.net, 0), wins = g.trades.filter(t => t.net > 0).length;
        return `<tr><td style="font-family:var(--font-sans)">${esc(g.seg)}</td><td style="font-family:var(--font-sans)">${esc(g.label)}</td><td class="r">${g.days || ''}</td><td class="r">${n}</td><td class="r">${fmtMetric(n ? net : null, 'inr')}</td><td class="r">${fmtMetric(n ? net / n : null, 'inr')}</td><td class="r">${n ? pct(100 * wins / n) : '—'}</td><td class="r">${n ? pct(100 * g.trades.filter(t => t.exit_reason === 'target').length / n) : '—'}</td></tr>`;
      });
      return `<table><thead><tr><th>Segment</th><th>Group</th><th class="r">Days</th><th class="r">Trades</th><th class="r">Net</th><th class="r">Per trade</th><th class="r">Win %</th><th class="r">Target %</th></tr></thead><tbody>${rows.join('')}</tbody></table>`;
    }

    // ---------------------------------------------------------------- experiments
    const SENS = {
      target_points: { label: 'Target points', values: [10, 15, 20, 25, 30, 35, 40, 50, 60] },
      stop_buffer: { label: 'Buffer beyond reversal candle', values: [0, 2, 5, 10, 15, 20, 30] },
      or_minutes: { label: 'Opening-range minutes', values: [15, 30, 45, 60] },
      strike_offset: { label: 'Strike offset (+ ITM)', values: [-3, -2, -1, 0, 1, 2, 3] },
      confirm_window: { label: 'Confirmation window (candles)', values: [1, 2, 3, 4, 5] },
      latest_entry: { label: 'Latest entry signal', values: ['10:30', '11:00', '11:30', '12:00', '13:00', '14:00', '14:30', '15:00'] },
      slip_pct: { label: 'Slippage % (no quotes)', values: [0, 0.25, 0.5, 1, 1.5, 2, 3], extra: { use_quotes: false } },
    };
    const ORIGINAL = O.makeConfig({});
    const EXEC_KEYS = ['lots', 'use_quotes', 'slip_pct', 'slip_ticks', 'stop_slip_mult', 'brokerage_per_order', 'stt_sell_pct', 'exch_pct', 'sebi_pct', 'stamp_buy_pct', 'gst_pct', 'symbol'];
    function expBase() {
      if (state.exp.base === 'current') return Object.assign({}, state.cfg);
      const b = Object.assign({}, ORIGINAL);
      EXEC_KEYS.forEach(k => { b[k] = state.cfg[k]; });
      return b;
    }

    function experiments(pane, logRun, runBacktest, runLogHtml) {
      const x = state.exp;
      if (!SENS[x.sensParam]) x.sensParam = 'target_points';
      const hasData = !!state.bt.result;
      pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">
        <div class="card"><div class="card-h"><h2>Experiment setup</h2><span class="sp"></span>
          <label class="field"><span>Base configuration</span><select id="expBase"><option value="original" ${x.base === 'original' ? 'selected' : ''}>Baseline ORB rules + current costs and execution</option><option value="current" ${x.base === 'current' ? 'selected' : ''}>Current rail settings</option></select></label></div>
          <p class="note" style="margin:0">Experiments run on the backtest dataset (${hasData ? `${state.bt.result.sessions.length} ${state.bt.result.source === 'csv' ? 'CSV' : '<b>synthetic</b>'} sessions` : 'not built yet, it is built when you run an experiment'}). Every configuration evaluated in this browser session is recorded below: <b>${state.runLog.length}</b> so far. The more variants you try on the same data, the more the best one is likely to be luck.</p></div>
        <div class="card"><div class="card-h"><h2>Baseline vs variants (Experiments A–F)</h2><span class="sp"></span><button class="btn primary" id="runCmp">Run ${O.VARIANTS.length} variants</button></div>
          <p class="note" style="margin:0 0 8px">A breakout quality · B confirmation · C option selection · D target design · E structural exit · F session and regime filters (ex-ante only).</p>
          <div id="cmpOut">${x.compare ? '' : '<div class="empty">Compares breakout, confirmation, strike, target, exit and filter variants side by side.</div>'}</div></div>
        <div class="card"><div class="card-h"><h2>Sensitivity sweep</h2><span class="sp"></span>
          <select id="sensParam" class="mono" aria-label="Parameter to sweep" style="background:var(--bg);border:1px solid var(--line-2);padding:4px;border-radius:2px">${Object.entries(SENS).map(([k, v]) => `<option value="${k}" ${k === x.sensParam ? 'selected' : ''}>${v.label}</option>`).join('')}</select>
          <button class="btn primary" id="runSens">Run sweep</button></div><div id="sensOut">${x.sens ? '' : '<div class="empty">A result that only works at one setting is fragile. The sweep shows net P&amp;L across neighbouring values.</div>'}</div></div>
        <div class="card"><div class="card-h"><h2>Walk-forward validation</h2><span class="sp"></span>
          <label class="field"><span>Folds</span><select id="wfFolds">${[3, 4, 5, 6].map(v => `<option ${x.folds === v ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
          <button class="btn primary" id="runWf">Run walk-forward</button></div>
          <p class="note" style="margin:0 0 8px">Splits sessions chronologically. For each fold it picks the best of 12 configurations (target 20/30/40 premium pts × confirmation window 1/2 × wick/close breakout) on all earlier sessions by expectancy per trade, then reports the next fold untouched. Only the out-of-sample folds count.</p>
          <div id="wfOut">${x.wf ? '' : '<div class="empty">Needs enough sessions for every fold to contain trades.</div>'}</div></div>
        ${state.source !== 'csv' ? `<div class="card"><div class="card-h"><h2>Scenario matrix (illustrative)</h2><span class="sp"></span><button class="btn primary" id="runScen">Run ${Object.keys(O.SCENARIOS).length} scenarios</button></div>
          <p class="note" style="margin:0 0 8px">Each synthetic ORB scenario under the current rail settings, then the current scenario's net P&amp;L as slippage and brokerage rise.</p><div id="scenOut">${x.scen ? '' : '<div class="empty">Shows which market shapes the rules handle and which they do not.</div>'}</div></div>` : ''}
        ${runLogHtml()}
      </div>`;
      $('#expBase', pane).addEventListener('change', e => { x.base = e.target.value; x.compare = x.sens = x.wf = null; L.renderActive(); });
      $('#sensParam', pane).addEventListener('change', e => { x.sensParam = e.target.value; });
      $('#wfFolds', pane).addEventListener('change', e => { x.folds = +e.target.value; });
      const withData = (btnId, fn) => { const b = $('#' + btnId, pane); if (!b) return; b.addEventListener('click', () => {
        if (state.cfgError) return;
        b.textContent = 'Running…'; b.disabled = true;
        const go = () => setTimeout(() => { let err = null; try { fn(); } catch (e) { err = e.message; } L.renderActive(); if (err) { const box = document.createElement('div'); box.className = 'errbox'; box.textContent = 'Experiment failed: ' + err; $('#pane-experiments').prepend(box); } }, 20);
        if (!state.bt.result) runBacktest(go); else go();
      }); };
      withData('runCmp', () => {
        const ss = state.bt.result.sessions, base = expBase();
        x.compare = O.VARIANTS.map(([ex, name, ov]) => { const cfg = O.makeConfig(Object.assign({}, base, ov)); logRun('ORB variant: ' + name, cfg, ss.length); return { ex, name, m: O.run(ss, cfg).metrics }; });
      });
      withData('runSens', () => {
        const ss = state.bt.result.sessions, sp = SENS[x.sensParam], base = Object.assign({}, expBase(), sp.extra || {});
        if (x.sensParam === 'or_minutes') base.candle_minutes = 5;
        const res = E.sensitivity(ss, x.sensParam, sp.values, base, 'orb');
        sp.values.forEach(v => logRun(`ORB sweep ${x.sensParam}=${v}`, O.makeConfig(Object.assign({}, base, { [x.sensParam]: v })), ss.length));
        x.sens = { param: x.sensParam, res };
      });
      withData('runWf', () => {
        const ss = state.bt.result.sessions, base = expBase(), grid = [];
        for (const tp of [20, 30, 40]) for (const w of [1, 2]) for (const bd of ['wick', 'close']) grid.push({ target_points: tp, confirm_window: w, breakout_def: bd });
        const res = E.walkForward(ss, grid, x.folds, 'expectancy', base, 'orb');
        grid.forEach(g => logRun('ORB walk-forward grid ' + JSON.stringify(g), O.makeConfig(Object.assign({}, base, g)), ss.length));
        x.wf = { res, full: O.run(ss, O.makeConfig(base)).metrics };
      });
      const sb = $('#runScen', pane);
      if (sb) sb.addEventListener('click', () => {
        sb.textContent = 'Running…'; sb.disabled = true;
        setTimeout(() => {
          const sym = L.SYMBOLS[state.cfg.symbol] || L.SYMBOLS.NIFTY;
          x.scen = Object.entries(O.SCENARIOS).map(([k, sc]) => ({ k, label: sc.label, r: O.simulate(E.generate(Object.assign({}, E.SYN_BASE, sym, sc), '2099-01-06'), state.cfg) }));
          const s = L.synSession();
          x.slipSweep = [0, 0.5, 1, 2, 3, 5].map(sl => [0, 20, 40].map(br => ({ sl, br, r: O.simulate(s, O.makeConfig(Object.assign({}, state.cfg, { use_quotes: false, slip_pct: sl, brokerage_per_order: br }))) })));
          logRun('ORB scenario matrix', state.cfg, Object.keys(O.SCENARIOS).length);
          L.renderActive();
        }, 20);
      });
      if (x.compare) $('#cmpOut').innerHTML = cmpTable(x.compare) + `<p class="note" style="margin:8px 0 0">${x.compare.length} configurations evaluated on the same ${state.bt.result ? state.bt.result.sessions.length : ''} sessions. The best row was selected in-sample, so its figures overstate what to expect. With ${x.compare.length} tries, one of them reaching |t| ≈ 2 by chance is likely.</p>`;
      if (x.sens) renderSens();
      if (x.wf) renderWf();
      if (x.scen) renderScen();
    }

    function cmpTable(rows) {
      const base = rows[0].m, c = fmtMetric;
      return `<div class="tbl-wrap"><table><thead><tr><th>Exp</th><th>Variant</th><th class="r">Days</th><th class="r">Trades</th><th class="r">Net</th><th class="r">Δ vs base</th><th class="r">Per trade</th><th class="r">Win %</th><th class="r">PF</th><th class="r">Max DD</th><th class="r">ES 5%</th><th class="r">Target %</th><th class="r">Reversal %</th><th class="r">Avg MFE</th><th class="r">Costs</th><th class="r">t (trade)</th></tr></thead><tbody>
        ${rows.map((r, i) => { const m = r.m, d = m.net_pnl != null && base.net_pnl != null ? m.net_pnl - base.net_pnl : null; return `<tr ${i === 0 ? 'style="background:var(--panel-2)"' : ''}><td>${r.ex}</td><td style="font-family:var(--font-sans)">${esc(r.name)}</td><td class="r">${m.sessions_traded}</td><td class="r">${m.trades || 0}</td><td class="r">${c(m.net_pnl, 'inr')}</td><td class="r">${i === 0 ? '' : c(d, 'inr')}</td><td class="r">${c(m.expectancy, 'inr')}</td><td class="r">${c(m.trade_win_rate, 'pct')}</td><td class="r">${c(m.trade_profit_factor, 'x')}</td><td class="r">${c(m.max_drawdown, 'inr')}</td><td class="r">${c(m.es5, 'inr')}</td><td class="r">${c(m.target_rate, 'pct')}</td><td class="r">${c(m.structural_rate, 'pct')}</td><td class="r">${c(m.avg_mfe, 'inr')}</td><td class="r">${c(m.costs, 'inr')}</td><td class="r">${c(m.trade_t_stat, 'x')}</td></tr>`; }).join('')}</tbody></table></div>`;
    }

    function renderSens() {
      const { param, res } = state.exp.sens, rows = res.rows;
      const isTime = typeof rows[0].value === 'string';
      const xv = r => (isTime ? E.hm(r.value) : r.value);
      $('#sensOut').innerHTML = `<div class="${res.fragile ? 'warnbox' : 'note'}" style="margin-bottom:8px">${esc(res.note)}. Best value on this sample: ${esc(res.best_value)} (in-sample).</div>
        <div class="legend"><span><i style="background:var(--comb)"></i>net P&amp;L</span><span><i class="d" style="color:var(--bad)"></i>max drawdown</span></div><div class="chart" id="chSens"></div>
        <div class="tbl-wrap"><table><thead><tr><th>${esc(SENS[param].label)}</th><th class="r">Trades</th><th class="r">Net</th><th class="r">Per trade</th><th class="r">Win %</th><th class="r">Max DD</th><th class="r">ES 5%</th></tr></thead><tbody>${rows.map(r => `<tr><td>${r.value}</td><td class="r">${r.trades || 0}</td><td class="r">${fmtMetric(r.net_pnl, 'inr')}</td><td class="r">${fmtMetric(r.expectancy, 'inr')}</td><td class="r">${fmtMetric(r.win_rate, 'pct')}</td><td class="r">${fmtMetric(r.max_drawdown, 'inr')}</td><td class="r">${fmtMetric(r.es5, 'inr')}</td></tr>`).join('')}</tbody></table></div>`;
      const xs = rows.map(xv), lo = Math.min(...xs), hi = Math.max(...xs), padX = (hi - lo) * 0.04 || 1;
      chart($('#chSens'), { h: 220, x0: lo - padX, x1: hi + padX, xTicks: xs, xfmt: v => (isTime ? T(v) : String(v)), zero: true, yInclude: [0], aria: 'Sensitivity chart',
        yfmt: v => (Math.abs(v) >= 1000 ? (v / 1000).toFixed(1) + 'k' : v.toFixed(0)),
        series: [{ pts: rows.map(r => [xv(r), r.net_pnl]), color: 'var(--comb)' }, { pts: rows.map(r => [xv(r), r.max_drawdown]), color: 'var(--bad)', dash: '4 3', w: 1.5 }],
        markers: rows.map(r => ({ x: xv(r), y: r.net_pnl || 0, shape: 'dot', color: 'var(--comb)' })), snap: xs,
        tip: x => { const r = rows.find(q => xv(q) === x); return r ? `<b>${esc(SENS[param].label)} ${r.value}</b><br>trades ${r.trades || 0}<br>net ${inr(r.net_pnl)}<br>per trade ${inr(r.expectancy)}<br>max DD ${inr(r.max_drawdown)}` : null; } });
    }

    function renderWf() {
      const { res, full } = state.exp.wf, o = res.oos_metrics;
      $('#wfOut').innerHTML = res.folds.length ? `<div class="tbl-wrap"><table><thead><tr><th>Fold</th><th>Train</th><th>Test</th><th>Chosen on train</th><th class="r">In-sample per trade</th><th class="r">Out-of-sample per trade</th></tr></thead><tbody>
        ${res.folds.map(f => `<tr><td>${f.fold}</td><td>${f.train[0]} → ${f.train[1]}</td><td>${f.test[0]} → ${f.test[1]}</td><td>target ${f.chosen.target_points} · window ${f.chosen.confirm_window} · ${f.chosen.breakout_def}</td><td class="r">${fmtMetric(f.in_sample_score, 'inr')}</td><td class="r">${fmtMetric(f.oos_score, 'inr')}</td></tr>`).join('')}</tbody></table></div>
        <dl class="kv" style="margin-top:10px">${kv('OOS trades', o.trades || 0)}${kv('OOS net', fmtMetric(o.net_pnl, 'inr'))}${kv('OOS per trade', fmtMetric(o.expectancy, 'inr'))}${kv('OOS t-stat (trades)', fmtMetric(o.trade_t_stat, 'x'))}${kv('OOS max DD', fmtMetric(o.max_drawdown, 'inr'))}${kv('Base config, full sample per trade', fmtMetric(full.expectancy, 'inr'))}${kv('Configs tested per fold', res.configs_tested_per_fold)}</dl>
        <p class="note" style="margin:8px 0 0">If in-sample figures are consistently better than out-of-sample, parameter choice is fitting noise. If the chosen configuration changes from fold to fold, no setting is stable.</p>` : '<div class="empty">Not enough sessions to form folds.</div>';
    }

    function renderScen() {
      const x = state.exp;
      const rows = x.scen.map(({ label, r }) => { const t = r.status === 'traded'; return `<tr><td style="font-family:var(--font-sans)">${esc(label)}</td><td>${r.status.replace('_', ' ')}</td><td>${t ? r.trades.map(q => `${q.cp} ${q.strike}`).join(', ') : ''}</td><td>${t ? esc(r.trades.map(q => q.exit_reason.replace('_', ' ')).join(', ')) : esc(r.reason || '')}</td><td class="r">${t ? fmtMetric(r.gross, 'inr') : ''}</td><td class="r">${t ? fmtMetric(r.net, 'inr') : ''}</td><td class="r">${t ? fmtMetric(Math.min(...r.trades.map(q => q.mae)), 'inr') : ''}</td><td class="r">${t ? fmtMetric(Math.max(...r.trades.map(q => q.mfe)), 'inr') : ''}</td></tr>`; }).join('');
      const sw = x.slipSweep;
      $('#scenOut').innerHTML = `<div class="tbl-wrap"><table><thead><tr><th>Scenario (synthetic)</th><th>Status</th><th>Option</th><th>Exit</th><th class="r">Gross</th><th class="r">Net</th><th class="r">Worst open</th><th class="r">Best open</th></tr></thead><tbody>${rows}</tbody></table></div>
        <h3 style="margin-top:12px">Current scenario: net P&amp;L as execution costs rise</h3>
        ${sw[0][0].r.status === 'traded' ? `<div class="tbl-wrap"><table><thead><tr><th>Slippage</th>${sw[0].map(c => `<th class="r">Gross @ ₹${c.br}/order</th><th class="r">Net @ ₹${c.br}/order</th>`).join('')}</tr></thead><tbody>
        ${sw.map(row => `<tr><td>${row[0].sl}%</td>${row.map(c => `<td class="r">${fmtMetric(c.r.gross, 'inr')}</td><td class="r">${fmtMetric(c.r.net, 'inr')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
        <p class="note" style="margin:6px 0 0">Rows use percentage slippage with quotes switched off. A long option pays the spread twice, on entry and exit, so slippage weighs more on cheap OTM options.</p>` : '<div class="empty">The current scenario has no trade, so there is nothing to cost.</div>'}`;
    }

    // ---------------------------------------------------------------- rules
    function rules(pane) {
      const c = state.cfg;
      pane.innerHTML = `<div style="display:flex;flex-direction:column;gap:14px">
      <div class="card"><div class="card-h"><h2>Risk disclosures: opening range breakout with long options</h2></div><ul class="prose" style="margin:0;padding-left:18px">
        <li>The most a long option trade can lose is the premium paid plus costs. With more than one trade a day, that applies to each trade.</li>
        <li>The structural exit is a price rule, not a stop-loss and not a loss limit. Until a reversal candle forms there is no exit, and a gap can carry the index well past the level before the sell order fills.</li>
        <li>Index points are not premium points. A 30-point index move changes an ATM option's premium by roughly its delta (about half), less time decay and any fall in implied volatility. A breakout can work on the index and still lose on the option.</li>
        <li>Premiums lose value through the day (theta), fastest on expiry day. Implied volatility often falls after the open, so a long option can lose even when the index moves the right way.</li>
        <li>Breakouts often fail. Strict next-candle confirmation reduces trades but enters later and at a worse price.</li>
        <li>Fees and the bid/ask spread are paid on both legs of every trade and weigh most on cheap, out-of-the-money options.</li>
        <li>Synthetic results reflect the model's assumptions, not the market. Nothing here shows the strategy is profitable or suitable for live trading.</li></ul></div>
      <div class="card"><div class="card-h"><h2>Formal rules</h2><span class="note">full text in docs/ORB_RULES.md</span></div><div class="prose">
        <h3>Opening range</h3><p>The 5-minute candles starting 09:15–09:40 (default 30 minutes). ORH = highest high, ORL = lowest low. The range is known when the 09:40 candle closes at 09:45. An incomplete range excludes the day.</p>
        <h3>Breakout candle</h3><p>The first completed candle after the range whose high is above ORH (bullish) or low below ORL (bearish), under the default <b>wick</b> rule. Alternatives: close beyond, close beyond plus a buffer, or a strong body closing beyond. A candle that breaks both sides is ignored by default, never resolved by hindsight.</p>
        <h3>Confirmation</h3><p>The next candle must trade above the breakout candle's high (bearish: below its low). By default only the next candle may confirm; if it does not, the breakout is recorded as failed, and a later breakout candle starts a new setup. Confirmation is known when the confirming candle closes, so the option is bought at the next bar's open. The engine never assumes a fill at the instant the level was crossed.</p>
        <h3>Option</h3><p>Bullish buys a call, bearish a put, on the nearest expiry. Default strike: listed strike nearest spot. Alternatives: ±N strikes (positive = in the money) or the strike nearest a computed Black-Scholes delta, with implied vol solved from the option's own price. These deltas are computed, not vendor Greeks.</p>
        <h3>Target</h3><p>Default: entry premium + 30 <b>premium</b> points, as a resting limit that fills only when the price trades through it. Alternative: 30 <b>index</b> points from the spot at entry, then sell at the next open. They are different targets.</p>
        <h3>Structural exit</h3><p>After entry, each candle of the opposite colour (red for a call, green for a put) sets the exit level at its low (put: its high), plus an optional buffer, default 0. The level moves to each newer reversal candle. When a later bar's index low trades below the level (put: high above), the option is sold at the next bar's open with extra slippage. If the target and the exit trigger in the same bar, the exit is assumed first.</p>
        <h3>Session</h3><p>One trade per day by default, one position at a time, no automatic reversal. Everything is sold at the ${c.exit_time} bar's open. No new entry signal after ${c.latest_entry}.</p></div></div>
      <div class="card"><div class="card-h"><h2>Execution and cost assumptions</h2></div><div class="prose"><ul style="padding-left:18px;margin:0">
        <li>Buy at the ask and sell at the bid when quotes exist, otherwise the bar open ± ${c.slip_pct}% ± ${c.slip_ticks} tick. Exits on a signal use ×${c.stop_slip_mult} slippage. Prices are rounded to the 0.05 tick against the strategy.</li>
        <li>The same cost schedule as the straddle module: brokerage ₹${c.brokerage_per_order} per order, STT ${c.stt_sell_pct}% on sells, exchange ${c.exch_pct}%, SEBI ${c.sebi_pct}%, stamp ${c.stamp_buy_pct}% on buys, GST ${c.gst_pct}%. Editable assumptions, not authoritative rates.</li>
        <li>Missing option bars: a target or emergency stop cannot fill on a bar with no price. Exits use the next bar that has one, and the day is flagged.</li>
        <li>Filters use only what is known before entry: OR width, overnight gap, expiry day, OR width relative to the previous ${c.or_avg_lookback} sessions. Trend and volatility labels are after the fact and only slice results.</li></ul></div></div>
      <div class="card"><div class="card-h"><h2>What is verified and what is not</h2></div><div class="prose"><ul style="padding-left:18px;margin:0">
        <li><b>Verified:</b> ORB mechanics by 26 unit tests on hand-built sessions: OR values, bullish and bearish entries, the strict one-candle window and failed breakouts, rolling and first-only setups, close breakouts, outside candles, cancellation rules, chase and latest-entry limits, premium-target trade-through and gaps, the index target, reversal levels with buffer, close triggers, IV crush with the emergency stop, same-bar conflicts, end of day with a missing bar, missing entry prices, second trades, strike offsets, delta selection, no look-ahead, cost reconciliation, gap filter and isolation from the straddle module.</li>
        <li><b>Verified:</b> this browser engine reproduces the Python ORB engine exactly: 492 session × configuration runs over 12 configurations, 956 fills, zero mismatches, and 312 metric values identical.</li>
        <li><b>Verified:</b> the straddle module's rules and its 42 tests are unchanged.</li>
        <li><b>Not verified:</b> any result on real NSE data, because none was available here.</li></ul></div></div>
      </div>`;
    }

    return { GROUPS, DEFAULT_OPEN, ORIGINAL, sessionBody, btOut, experiments, rules, tradesCSV };
  };
})();
