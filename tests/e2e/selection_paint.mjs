// Browser regression checks for incremental review selection paint parity.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, PYTHON, DB_PATH, SHOTS_DIR).
import { spawn } from 'node:child_process';

const CHROME = process.env.CHROME_BIN || 'chrome';
const BASE = process.env.BASE_URL || 'http://127.0.0.1:8137';
const PORT = Number(process.env.CDP_PORT || 20000 + Math.floor(Math.random() * 20000));
const chrome = spawn(CHROME, ['--headless=new', '--no-sandbox', '--disable-gpu', '--autoplay-policy=no-user-gesture-required', `--remote-debugging-port=${PORT}`, '--window-size=1440,987', 'about:blank'], { stdio: 'ignore' });
const cleanup = () => { try { chrome.kill(); } catch {} };
process.on('exit', cleanup);
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => { cleanup(); process.exit(130); });
process.on('uncaughtException', (err) => { cleanup(); console.error(err); process.exit(1); });
process.on('unhandledRejection', (err) => { cleanup(); console.error(err); process.exit(1); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function targets() { for (let i = 0; i < 60; i++) { try { return await (await fetch(`http://127.0.0.1:${PORT}/json`)).json(); } catch { await sleep(150); } } throw new Error('chrome did not start'); }
const list = await targets();
const ws = new WebSocket(list.find((t) => t.type === 'page').webSocketDebuggerUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
let seq = 0; const pending = new Map(); const errors = [];
ws.onmessage = (m) => {
  const msg = JSON.parse(m.data);
  if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); return; }
  if (msg.method === 'Runtime.exceptionThrown') errors.push('EXCEPTION: ' + (msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text));
  if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') errors.push('CONSOLE: ' + msg.params.args.map((a) => a.value || a.description).join(' '));
  if (msg.method === 'Log.entryAdded' && msg.params.entry.level === 'error') errors.push('LOG: ' + msg.params.entry.text + ' ' + (msg.params.entry.url || ''));
};
function send(method, params = {}) { return new Promise((res) => { const id = ++seq; pending.set(id, res); ws.send(JSON.stringify({ id, method, params })); }); }
async function ev(expr) {
  const r = await send('Runtime.evaluate', { expression: `(async () => { ${expr} })()`, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) throw new Error('eval failed: ' + JSON.stringify(r.result.exceptionDetails).slice(0, 700) + ' :: ' + expr.slice(0, 160));
  return r.result?.result?.value;
}
await send('Runtime.enable'); await send('Page.enable'); await send('Log.enable');
await send('Page.addScriptToEvaluateOnNewDocument', { source: `
(() => {
  let active = 0;
  const realFetch = window.fetch.bind(window);
  window.fetch = function (...args) {
    active += 1;
    let result;
    try { result = realFetch(...args); } catch (err) { active -= 1; throw err; }
    return Promise.resolve(result).finally(() => { active -= 1; });
  };
  window.__hsNet = () => ({ active });
})();
` });
let fails = 0;
function check(cond, label, extra) { if (!cond) { fails++; console.log('  FAIL', label, extra !== undefined ? JSON.stringify(extra) : ''); } else console.log('  ok  ', label); }
async function waitFor(expr, timeout = 15000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    try { if (await ev(`return Boolean(await (async () => (${expr}))());`)) return true; } catch { /* page may be re-rendering */ }
    await sleep(25);
  }
  return false;
}
async function go(url) {
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url: 'about:blank' });
  await waitFor(`location.href === 'about:blank'`);
  await send('Page.navigate', { url });
  await waitFor(`location.href === ${JSON.stringify(url)} && document.readyState === 'complete' && !!document.querySelector('#app .dd') && window.__hsNet && window.__hsNet().active === 0 && document.querySelectorAll('.dd-qcard').length === 6`);
}
async function installCompare() {
  await ev(`
    window.__compareSelection = function (fromId, toId) {
      HSApp.state.selectedId = fromId;
      HSApp.paint();
      const beforeAside = document.querySelector('.dd-evidence');
      const beforeSvg = beforeAside ? beforeAside.querySelector('.court-svg') : null;
      const beforeVideo = document.querySelector('video.dd-video');
      const beforeQueue = document.querySelector('.dd-queue');
      HSApp.state.selectedId = toId;
      HSApp.paintSelection();
      const inc = document.getElementById('app').innerHTML;
      const focusHalo = document.querySelector('.dd-evidence .focus-halo');
      const stateAfter = {
        on: document.querySelectorAll('.dd-qcard.on').length,
        aria: document.querySelectorAll('.dd-qcard[aria-current="true"]').length,
        curId: document.querySelector('.dd-qcard.on') ? document.querySelector('.dd-qcard.on').dataset.id : null,
        selectedId: HSApp.state.selectedId,
        jumpVal: document.querySelector('[data-change="jump-call"]') ? document.querySelector('[data-change="jump-call"]').value : null,
        h1: document.querySelector('h1') ? document.querySelector('h1').textContent : null,
        meta: document.querySelector('.dd-meta') ? document.querySelector('.dd-meta').textContent : null,
        gauge: !!document.querySelector('.dd-gaugebox'),
        assign: !!document.querySelector('[data-change="assign-player"]'),
        logged: document.querySelectorAll('.dd-manualtag').length,
        linked: !!document.querySelector('.dd-linked'),
        adjust: !!document.querySelector('.dd-evidence .dd-formrow'),
        focus: !!focusHalo,
        focusNamespace: focusHalo ? focusHalo instanceof SVGElement : null,
        decided: document.querySelectorAll('.dd-decided[aria-label="Decided calls"] .dd-decideditem').length,
        manualRows: document.querySelectorAll('.dd-manuallist .dd-decideditem').length,
      };
      const identity = {
        sameAside: document.querySelector('.dd-evidence') === beforeAside,
        sameSvg: document.querySelector('.dd-evidence .court-svg') === beforeSvg,
        sameVideo: document.querySelector('video.dd-video') === beforeVideo,
        sameQueue: document.querySelector('.dd-queue') === beforeQueue,
      };
      HSApp.state.selectedId = toId;
      HSApp.paint();
      const full = document.getElementById('app').innerHTML;
      let diff = -1;
      if (inc !== full) {
        for (let i = 0; i < Math.min(inc.length, full.length); i++) { if (inc[i] !== full[i]) { diff = i; break; } }
        if (diff < 0) diff = Math.min(inc.length, full.length);
      }
      return {
        equal: inc === full, diff, ...identity, stateAfter,
        incSnippet: diff >= 0 ? inc.slice(Math.max(0, diff - 80), diff + 160) : '',
        fullSnippet: diff >= 0 ? full.slice(Math.max(0, diff - 80), diff + 160) : '',
      };
    };
    return true;
  `);
}

// ---------- real decide/undo path + decided list parity ----------
console.log('=== Selection parity after decide/undo ===');
await go(BASE + '/#/g/1/review');
await installCompare();
await ev(`document.querySelector('[data-act="decide"][data-decision="confirm"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-qcard').length === 5 && document.querySelectorAll('.dd-snavbadge').length === 1 && document.querySelector('.dd-snavbadge').textContent === '5'`);
await waitFor(`window.__hsNet && window.__hsNet().active === 0`);
let p = await ev(`return window.__compareSelection(14, 17);`);
check(p.equal && p.sameAside && p.sameSvg && p.sameVideo && p.sameQueue && p.stateAfter.on === 1 && p.stateAfter.aria === 1 && p.stateAfter.selectedId === 17 && p.stateAfter.curId === '17' && p.stateAfter.jumpVal === '17' && p.stateAfter.decided === 1 && /Rebound/.test(p.stateAfter.h1 || ''), 'Incremental selection matches full repaint with a newly decided call listed', p);
await ev(`const b = [...document.querySelectorAll('.toast .toast-act[data-act="undo-event"]')].pop(); if (b) b.click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-qcard').length === 6 && document.querySelectorAll('.dd-snavbadge').length === 1 && document.querySelector('.dd-snavbadge').textContent === '6'`);
await waitFor(`window.__hsNet && window.__hsNet().active === 0`);
p = await ev(`return window.__compareSelection(13, 16);`);
check(p.equal && p.sameAside && p.sameSvg && p.sameVideo && p.sameQueue && p.stateAfter.on === 1 && p.stateAfter.aria === 1 && p.stateAfter.selectedId === 16 && p.stateAfter.curId === '16' && p.stateAfter.jumpVal === '16' && p.stateAfter.decided === 0, 'Incremental selection matches full repaint after undoing a decision', p);
const queueAfterUndo = await (await fetch(BASE + '/api/games/1/review')).json();
check(queueAfterUndo.length === 6, 'Decide/undo leaves all 6 seeded calls pending for the main e2e suite', queueAfterUndo.map((e) => e.id));

// ---------- all event types and evidence-panel variants ----------
console.log('=== All event types and evidence panel variants ===');
await go(BASE + '/#/g/1/review');
await installCompare();
const syntheticCount = await ev(`
  const base = HSApp.state.queue[0];
  const mk = (id, type, overrides) => Object.assign({}, base, {
    id, game_id: base.game_id, type, status: 'pending', source: 'auto',
    confidence: 0.72, detector: 'test-detector', detector_version: '1',
    track_id: 2, player_id: 3, team_id: 1, start_s: 100 + id, end_s: null,
    payload: {}, related_event_id: null, period: 'Q1', decided_at: null, reopened_at: null,
  }, overrides);
  const linkedShot = mk(901, 'shot', { player_id: 3, track_id: 2, confidence: 0.80, payload: { made: true, points: 3, x: 23.6, y: 11.8 }, start_s: 462 });
  const queue = [
    linkedShot,
    mk(902, 'shot', { player_id: null, team_id: 2, track_id: 3, confidence: 0.72, payload: { made: false, points: 2 }, start_s: 505 }),
    mk(903, 'free_throw', { player_id: 1, team_id: 1, track_id: null, confidence: 0.70, payload: { made: true }, start_s: 40, detector: null, detector_version: null }),
    mk(904, 'rebound', { player_id: 4, team_id: 1, track_id: 1, confidence: 0.60, payload: {}, start_s: 520 }),
    mk(905, 'assist', { player_id: 3, team_id: 1, track_id: 2, confidence: 0.70, payload: {}, related_event_id: 901, start_s: 465 }),
    mk(906, 'steal', { player_id: null, team_id: null, track_id: null, confidence: null, payload: {}, start_s: 300, detector: null, detector_version: null }),
    mk(907, 'block', { player_id: 7, team_id: 2, track_id: null, confidence: 0.95, payload: {}, start_s: 320 }),
    mk(908, 'turnover', { player_id: 4, team_id: 1, track_id: null, confidence: 0.55, payload: {}, start_s: 380 }),
    mk(909, 'foul', { player_id: 9, team_id: 2, track_id: null, confidence: 0.85, payload: {}, start_s: 340 }),
  ];
  HSApp.state.events = HSApp.state.events.concat([linkedShot]);
  HSApp.state.queue = queue;
  HSApp.state.filters = { period: '', group: 'all', team: '' };
  HSApp.state.selectedId = queue[0].id;
  HSApp.paint();
  return queue.length;
`);
check(syntheticCount === 9, 'Synthetic queue covers shot/free_throw/rebound/assist/steal/block/turnover/foul', syntheticCount);
const expectedByTarget = {
  902: { assign: true, gauge: true, focus: false, adjust: true, linked: false, logged: 0 },
  903: { assign: false, gauge: true, focus: false, adjust: true, linked: false, logged: 1 },
  905: { assign: false, gauge: true, focus: true, adjust: true, linked: true, logged: 0 },
  906: { assign: true, gauge: false, focus: false, adjust: true, linked: false, logged: 0 },
  907: { assign: false, gauge: true, focus: false, adjust: true, linked: false, logged: 0, above: true },
};
const syntheticIds = [901, 902, 903, 904, 905, 906, 907, 908, 909];
for (let i = 0; i < syntheticIds.length; i++) {
  const from = syntheticIds[i], to = syntheticIds[(i + 1) % syntheticIds.length];
  p = await ev(`return window.__compareSelection(${from}, ${to});`);
  let tailored = true;
  if (expectedByTarget[to]) {
    const e = expectedByTarget[to];
    tailored = p.stateAfter.assign === e.assign && p.stateAfter.gauge === e.gauge && p.stateAfter.focus === e.focus &&
      p.stateAfter.adjust === e.adjust && p.stateAfter.linked === e.linked && p.stateAfter.logged === e.logged &&
      (p.stateAfter.focusNamespace === null || p.stateAfter.focusNamespace === true);
  }
  check(p.equal && p.sameAside && p.sameSvg && p.sameVideo && p.sameQueue && tailored && p.stateAfter.on === 1 && p.stateAfter.aria === 1 && p.stateAfter.selectedId === to && p.stateAfter.curId === String(to) && p.stateAfter.jumpVal === String(to), `Incremental parity ${from} -> ${to} (${p.stateAfter.h1})`, p);
}

// ---------- active filters + focus/nodes preserved ----------
console.log('=== Active filters ===');
await go(BASE + '/#/g/1/review');
await ev(`
  const fg = document.querySelector('[data-change="filter-group"]');
  fg.value = 'shots'; fg.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
`);
await waitFor(`document.querySelectorAll('.dd-qcard').length === 3`);
await ev(`
  const ft = document.querySelector('[data-change="filter-team"]');
  ft.focus(); ft.value = '1'; ft.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
`);
await waitFor(`document.querySelectorAll('.dd-qcard').length === 2 && document.querySelectorAll('.dd-snavbadge').length === 1 && document.querySelector('.dd-snavbadge').textContent === '6'`);
const filtered = await ev(`
  HSApp.state.selectedId = 13; HSApp.paint();
  const ft = document.querySelector('[data-change="filter-team"]');
  ft.focus();
  const refs = {
    shell: document.querySelector('.dd'), queue: document.querySelector('.dd-queue'),
    filters: document.querySelector('.dd-filters'), jump: document.querySelector('[data-change="jump-call"]'),
    aside: document.querySelector('.dd-evidence'), svg: document.querySelector('.dd-evidence .court-svg'),
    video: document.querySelector('video.dd-video'), ft,
  };
  document.querySelector('.dd-qcard[data-id="14"]').click();
  const inc = document.getElementById('app').innerHTML;
  const result = {
    sameShell: document.querySelector('.dd') === refs.shell,
    sameQueue: document.querySelector('.dd-queue') === refs.queue,
    sameFilters: document.querySelector('.dd-filters') === refs.filters,
    sameJump: document.querySelector('[data-change="jump-call"]') === refs.jump,
    sameAside: document.querySelector('.dd-evidence') === refs.aside,
    sameSvg: document.querySelector('.dd-evidence .court-svg') === refs.svg,
    sameVideo: document.querySelector('video.dd-video') === refs.video,
    focusSame: document.activeElement === refs.ft && document.activeElement.dataset.change === 'filter-team',
    period: document.querySelector('[data-change="filter-period"]').value,
    group: document.querySelector('[data-change="filter-group"]').value,
    team: document.querySelector('[data-change="filter-team"]').value,
    on: document.querySelectorAll('.dd-qcard.on').length,
    aria: document.querySelectorAll('.dd-qcard[aria-current="true"]').length,
    curId: document.querySelector('.dd-qcard.on') && document.querySelector('.dd-qcard.on').dataset.id,
    jumpVal: document.querySelector('[data-change="jump-call"]').value,
    h1: document.querySelector('h1').textContent,
    meta: document.querySelector('.dd-meta').textContent,
  };
  HSApp.state.selectedId = 14; HSApp.paint();
  const full = document.getElementById('app').innerHTML;
  result.equal = inc === full;
  return result;
`);
check(filtered.equal && filtered.sameShell && filtered.sameQueue && filtered.sameFilters && filtered.sameJump && filtered.sameAside && filtered.sameSvg && filtered.sameVideo && filtered.focusSame && filtered.period === '' && filtered.group === 'shots' && filtered.team === '1' && filtered.on === 1 && filtered.aria === 1 && filtered.curId === '14' && filtered.jumpVal === '14' && /3PT missed/.test(filtered.h1) && /Call 2 of 2/.test(filtered.meta), 'Incremental selection matches full repaint with active filters and keeps focus/nodes', filtered);

// ---------- manual/edit panels: typed values preserved intentionally ----------
console.log('=== Manual/edit panels ===');
await go(BASE + '/#/g/1/review');
p = await ev(`
  document.querySelector('.dd-addcallbtn').click();
  await new Promise(r => setTimeout(r, 0));
  const form = document.querySelector('form[data-form="add-call"]');
  const input = form.querySelector('input[name="start_s"]');
  const kind = form.querySelector('select[name="kind"]');
  input.focus(); input.value = '1:23'; kind.value = 'steal';
  const refs = { shell: document.querySelector('.dd'), queue: document.querySelector('.dd-queue'), aside: document.querySelector('.dd-evidence'), svg: document.querySelector('.dd-evidence .court-svg'), video: document.querySelector('video.dd-video'), form, input };
  document.querySelector('.dd-qcard[data-id="17"]').click();
  const inc = document.getElementById('app').innerHTML;
  const result = {
    sameShell: document.querySelector('.dd') === refs.shell, sameQueue: document.querySelector('.dd-queue') === refs.queue,
    sameAside: document.querySelector('.dd-evidence') === refs.aside, sameSvg: document.querySelector('.dd-evidence .court-svg') === refs.svg,
    sameVideo: document.querySelector('video.dd-video') === refs.video, sameForm: document.querySelector('form[data-form="add-call"]') === refs.form,
    formOpen: !!document.querySelector('form[data-form="add-call"]'), typed: document.querySelector('form[data-form="add-call"] input[name="start_s"]').value,
    kind: document.querySelector('form[data-form="add-call"] select[name="kind"]').value,
    focusSame: document.activeElement === refs.input, focusValue: document.activeElement && document.activeElement.value,
    curId: document.querySelector('.dd-qcard.on') && document.querySelector('.dd-qcard.on').dataset.id,
    on: document.querySelectorAll('.dd-qcard.on').length,
  };
  HSApp.state.selectedId = 17; HSApp.paint();
  result.equal = inc === document.getElementById('app').innerHTML;
  return result;
`);
check(p.equal && p.sameShell && p.sameQueue && p.sameAside && p.sameSvg && p.sameVideo && p.sameForm && p.formOpen && p.typed === '1:23' && p.kind === 'steal' && p.focusSame && p.focusValue === '1:23' && p.curId === '17' && p.on === 1, 'Selecting a call preserves open manual form and its typed values/focus', p);
p = await ev(`
  document.querySelector('.dd-addcallbtn').click();
  document.querySelector('[data-act="toggle-manual"]').click();
  await new Promise(r => setTimeout(r, 0));
  document.querySelector('.dd-manuallist [data-act="edit-event"]').click();
  await new Promise(r => setTimeout(r, 0));
  const form = document.querySelector('form[data-form="edit-event"]');
  const input = form.querySelector('input[name="start_s"]');
  input.focus(); input.value = '2:34';
  const refs = { queue: document.querySelector('.dd-queue'), aside: document.querySelector('.dd-evidence'), svg: document.querySelector('.dd-evidence .court-svg'), video: document.querySelector('video.dd-video'), form, input };
  document.querySelector('.dd-qcard[data-id="16"]').click();
  const inc = document.getElementById('app').innerHTML;
  const result = {
    sameQueue: document.querySelector('.dd-queue') === refs.queue, sameAside: document.querySelector('.dd-evidence') === refs.aside,
    sameSvg: document.querySelector('.dd-evidence .court-svg') === refs.svg, sameVideo: document.querySelector('video.dd-video') === refs.video,
    sameForm: document.querySelector('form[data-form="edit-event"]') === refs.form, formOpen: !!document.querySelector('form[data-form="edit-event"]'),
    typed: document.querySelector('form[data-form="edit-event"] input[name="start_s"]').value,
    focusSame: document.activeElement === refs.input, focusValue: document.activeElement && document.activeElement.value,
    curId: document.querySelector('.dd-qcard.on') && document.querySelector('.dd-qcard.on').dataset.id,
  };
  HSApp.state.selectedId = 16; HSApp.paint();
  result.equal = inc === document.getElementById('app').innerHTML;
  return result;
`);
check(p.equal && p.sameQueue && p.sameAside && p.sameSvg && p.sameVideo && p.sameForm && p.formOpen && p.typed === '2:34' && p.focusSame && p.focusValue === '2:34' && p.curId === '16', 'Selecting a call preserves open edit form and its typed values/focus', p);

// ---------- empty filtered result and DOM-missing/stale fallbacks ----------
console.log('=== Empty result and fallbacks ===');
await go(BASE + '/#/g/1/review');
const empty = await ev(`
  const fg = document.querySelector('[data-change="filter-group"]');
  fg.value = 'free_throws'; fg.dispatchEvent(new Event('change', { bubbles: true }));
  await Promise.resolve();
  HSApp.state.selectedId = 15;
  HSApp.paintSelection();
  const inc = document.getElementById('app').innerHTML;
  const snapshot = {
    h1: document.querySelector('.dd-empty h1') && document.querySelector('.dd-empty h1').textContent,
    clear: !!document.querySelector('[data-act="clear-filters"]'), queue: document.querySelectorAll('.dd-qcard').length,
    paintedView: document.getElementById('app').dataset.paintedView, paintedGame: document.getElementById('app').dataset.paintedGame,
  };
  HSApp.state.selectedId = 15; HSApp.paint();
  snapshot.equal = inc === document.getElementById('app').innerHTML;
  return snapshot;
`);
check(empty.equal && /No calls match these filters/.test(empty.h1 || '') && empty.clear && empty.queue === 0 && empty.paintedView === 'review' && empty.paintedGame === '1', 'paintSelection falls back when filters leave no visible calls', empty);

await go(BASE + '/#/g/1/review');
const fallbackCases = [
  ['missing .dd-evidence', `document.querySelector('.dd-evidence').remove();`],
  ['missing .dd-queue', `document.querySelector('.dd-queue').remove();`],
  ['missing target card', `document.querySelector('.dd-qcard[data-id="16"]').remove();`],
  ['missing shot chart svg', `document.querySelector('.dd-evidence .court-svg').remove();`],
  ['missing .dd-meta', `document.querySelector('.dd-meta').remove();`],
  ['stale painted marker', `delete document.getElementById('app').dataset.paintedView;`],
  ['stale painted game', `document.getElementById('app').dataset.paintedGame = '999';`],
];
for (const [label, mutate] of fallbackCases) {
  const res = await ev(`
    HSApp.state.selectedId = 13; HSApp.paint();
    ${mutate}
    HSApp.state.selectedId = 16; HSApp.paintSelection();
    const inc = document.getElementById('app').innerHTML;
    const snapshot = {
      queue: document.querySelectorAll('.dd-qcard').length,
      on: document.querySelectorAll('.dd-qcard.on').length,
      aria: document.querySelectorAll('.dd-qcard[aria-current="true"]').length,
      curId: document.querySelector('.dd-qcard.on') && document.querySelector('.dd-qcard.on').dataset.id,
      evidence: !!document.querySelector('.dd-evidence'), svg: !!document.querySelector('.dd-evidence .court-svg'),
      meta: !!document.querySelector('.dd-meta'), paintedView: document.getElementById('app').dataset.paintedView,
      paintedGame: document.getElementById('app').dataset.paintedGame, selectedId: HSApp.state.selectedId,
    };
    HSApp.state.selectedId = 16; HSApp.paint();
    snapshot.equal = inc === document.getElementById('app').innerHTML;
    return snapshot;
  `);
  check(res.equal && res.queue === 6 && res.on === 1 && res.aria === 1 && res.curId === '16' && res.evidence && res.svg && res.meta && res.paintedView === 'review' && res.paintedGame === '1' && res.selectedId === 16, 'paintSelection falls back to full paint on ' + label, res);
}

console.log('\nSelection-paint parity errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
console.log(fails ? `\nFAILURES: ${fails}` : '\nALL SELECTION PARITY CHECKS PASSED');
ws.close(); chrome.kill();
process.exit(fails || errors.length ? 1 : 0);
