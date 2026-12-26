// Browser regression checks for the Review write delta fast path.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, PYTHON, DB_PATH, SHOTS_DIR).
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown, apiGet } from './harness.mjs';

async function goReview(count = 6) {
  await go(BASE + '/#/g/1/review');
  await waitFor(`document.querySelectorAll('.dd-qcard').length === ${count} && window.__hsNet().active === 0`);
}
async function startCalls() {
  await ev(`
    if (!window.__origFetchCalls) {
      window.__origFetchCalls = window.fetch;
    }
    window.fetch = function (url, opts) {
      const path = String(url).replace(location.origin, '');
      window.__deltaCalls.push({ path, method: (opts && opts.method) || 'GET' });
      return window.__origFetchCalls.apply(this, arguments);
    };
    window.__deltaCalls = [];
    return true;
  `);
}
async function stopCalls() {
  const raw = await ev(`window.fetch = window.__origFetchCalls; return JSON.stringify(window.__deltaCalls || []);`);
  return JSON.parse(raw || '[]');
}
async function parity() {
  return ev(`
    const fresh = await (await fetch('/api/games/1/review-state')).json();
    const stateOk = JSON.stringify(HSApp.state.events) === JSON.stringify(fresh.events) &&
      JSON.stringify(HSApp.state.stats) === JSON.stringify(fresh.stats);
    const inc = document.getElementById('app').innerHTML;
    await HSApp.refreshEventState();
    HSApp.paint();
    const full = document.getElementById('app').innerHTML;
    let diff = -1;
    if (inc !== full) {
      for (let i = 0; i < Math.min(inc.length, full.length); i++) { if (inc[i] !== full[i]) { diff = i; break; } }
      if (diff < 0) diff = Math.min(inc.length, full.length);
    }
    return { stateOk, domOk: inc === full, diff, inc: diff >= 0 ? inc.slice(Math.max(0, diff - 70), diff + 140) : '', full: diff >= 0 ? full.slice(Math.max(0, diff - 70), diff + 140) : '' };
  `);
}

console.log('=== Confirm / undo linked shot via authoritative delta ===');
await goReview();
await startCalls();
await ev(`document.querySelector('[data-act="decide"][data-decision="confirm"]').click(); return true;`);
await waitFor(`HSApp.state.queue.length === 5 && document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent === '5' && window.__hsNet().active === 0 && !HSApp.state.busy`);
let calls = await stopCalls();
check(calls.filter((c) => c.method === 'PATCH' && c.path === '/api/events/13').length === 1 &&
  !calls.some((c) => c.path === '/api/games/1/review-state' || c.method === 'GET'),
  'Confirm uses one PATCH and no full review-state GET', calls);
let s = await ev(`const byId = Object.fromEntries(HSApp.state.events.map(e => [e.id, e])); return { shot: byId[13].status, assist: byId[18].status, pending: HSApp.state.stats.pending_count, decided: document.querySelectorAll('.dd-decideditem').length };`);
check(s.shot === 'confirmed' && s.assist === 'pending' && s.pending === 5 && s.decided === 1,
  'Confirming the shot updates pending count/list and leaves the below-threshold assist pending', s);
let p = await parity();
check(p.stateOk && p.domOk, 'Confirm delta state and DOM match a full review-state refresh', p);

await startCalls();
await ev(`document.querySelector('.dd-decided [data-act="undo-event"][data-id="13"]').click(); return true;`);
await waitFor(`HSApp.state.queue.length === 6 && document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent === '6' && window.__hsNet().active === 0 && !HSApp.state.busy`);
calls = await stopCalls();
check(calls.filter((c) => c.method === 'PATCH' && c.path === '/api/events/13').length === 1 &&
  !calls.some((c) => c.path === '/api/games/1/review-state' || c.method === 'GET'),
  'Undo uses one PATCH and no full review-state GET', calls);
s = await ev(`const byId = Object.fromEntries(HSApp.state.events.map(e => [e.id, e])); return { shot: byId[13].status, assist: byId[18].status, pending: HSApp.state.stats.pending_count, toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ') };`);
check(s.shot === 'pending' && s.assist === 'pending' && s.pending === 6 && /Restored/.test(s.toast),
  'Undo restores the shot to pending', s);
p = await parity();
check(p.stateOk && p.domOk, 'Undo delta state and DOM match a full review-state refresh', p);

console.log('=== Manual add / edit / delete via delta ===');
await goReview();
await startCalls();
const beforeManual = await ev(`return HSApp.state.events.filter(e => e.source === 'manual').length`);
await ev(`document.querySelector('.dd-evidence .dd-tags [data-act="manual"][data-kind="ft_made"]').click(); return true;`);
await waitFor(`HSApp.state.events.filter(e => e.source === 'manual').length === ${beforeManual + 1} && window.__hsNet().active === 0 && !HSApp.state.busy`);
calls = await stopCalls();
check(calls.filter((c) => c.method === 'POST' && c.path === '/api/games/1/events').length === 1 &&
  !calls.some((c) => c.path === '/api/games/1/review-state' || c.method === 'GET'),
  'Manual add uses one POST and no full review-state GET', calls);
p = await parity();
check(p.stateOk && p.domOk, 'Manual add delta state and DOM match a full review-state refresh', p);
const addedId = await ev(`const m = HSApp.state.events.filter(e => e.source === 'manual'); return m[m.length - 1].id;`);

await startCalls();
await ev(`document.querySelector('[data-act="toggle-manual"]').click(); return true;`);
await waitFor(`document.querySelector('.dd-manuallist.all') && document.querySelectorAll('.dd-manuallist .dd-decideditem').length === ${beforeManual + 1}`);
await ev(`const row = document.querySelector('.dd-manuallist [data-act="edit-event"][data-id="${addedId}"]'); row.click(); return true;`);
await waitFor(`!!document.querySelector('form[data-form="edit-event"][data-id="${addedId}"]')`);
await ev(`const f = document.querySelector('form[data-form="edit-event"][data-id="${addedId}"]'); f.querySelector('[name="made"]').value = 'false'; f.querySelector('button[type="submit"]').click(); return true;`);
await waitFor(`!document.querySelector('.dd-edit') && window.__hsNet().active === 0 && !HSApp.state.busy`);
calls = await stopCalls();
check(calls.filter((c) => c.method === 'PATCH' && c.path === '/api/events/' + addedId).length === 1 &&
  !calls.some((c) => c.path === '/api/games/1/review-state' || c.method === 'GET'),
  'Edit manual call uses one PATCH and no full review-state GET', calls);
p = await parity();
check(p.stateOk && p.domOk, 'Edit manual delta state and DOM match a full review-state refresh', p);

await startCalls();
await ev(`window.confirm = () => true; const b = document.querySelector('.dd-manuallist [data-act="delete-event"][data-id="${addedId}"]'); b.click(); return true;`);
await waitFor(`HSApp.state.events.filter(e => e.source === 'manual').length === ${beforeManual} && window.__hsNet().active === 0 && !HSApp.state.busy`);
calls = await stopCalls();
check(calls.filter((c) => c.method === 'DELETE' && c.path === '/api/events/' + addedId).length === 1 &&
  !calls.some((c) => c.path === '/api/games/1/review-state' || c.method === 'GET'),
  'Manual delete uses one DELETE and no full review-state GET', calls);
p = await parity();
check(p.stateOk && p.domOk, 'Manual delete delta state and DOM match a full review-state refresh', p);

console.log('=== Error rollback and stale full-refresh race ===');
await goReview();
await ev(`
  window.__failOrig = window.fetch;
  window.__failPatch = true;
  window.fetch = function (url, opts) {
    if (window.__failPatch && String(url) === '/api/events/13' && opts && opts.method === 'PATCH') {
      window.__failPatch = false;
      return Promise.reject(new TypeError('simulated network failure'));
    }
    return window.__failOrig.apply(this, arguments);
  };
  return true;
`);
await ev(`document.querySelector('[data-act="decide"][data-decision="confirm"]').click(); return true;`);
await waitFor(`[...document.querySelectorAll('.toast')].some(t => /Cannot reach the HoopStats server/.test(t.textContent)) && window.__hsNet().active === 0 && !HSApp.state.busy`);
s = await ev(`const byId = Object.fromEntries(HSApp.state.events.map(e => [e.id, e])); return { length: HSApp.state.queue.length, shot: byId[13].status, pending: HSApp.state.stats.pending_count };`);
check(s.length === 6 && s.shot === 'pending' && s.pending === 6, 'Failed write leaves the optimistic-free state unchanged', s);
await ev(`window.fetch = window.__failOrig; return true;`);

await ev(`
  window.__raceOrig = window.fetch;
  window.__raceState = { started: false, release: null };
  window.fetch = function (url, opts) {
    if (String(url).endsWith('/api/games/1/review-state') && !window.__raceState.started) {
      window.__raceState.started = true;
      const self = this, args = arguments, orig = window.__raceOrig;
      return new Promise((resolve, reject) => {
        window.__raceState.release = () => orig.apply(self, args).then(resolve, reject);
      });
    }
    return window.__raceOrig.apply(this, arguments);
  };
  window.__staleRefresh = HSApp.refreshGame();
  return true;
`);
await waitFor(`window.__raceState.started && !!window.__raceState.release`);
await ev(`document.querySelector('[data-act="decide"][data-decision="reject"]').click(); return true;`);
await waitFor(`HSApp.state.queue.length === 4 && document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent === '4' && window.__hsNet().active === 0 && !HSApp.state.busy`);
s = await ev(`window.__raceState.release(); await window.__staleRefresh.catch(() => {}); window.fetch = window.__raceOrig; return { len: HSApp.state.queue.length, status: (HSApp.state.events.find(e => e.id === 13) || {}).status, badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent };`);
check(s.len === 4 && s.status === 'rejected' && s.badge === '4', 'An older review-state refresh does not overwrite a newer write delta', s);
await ev(`document.querySelector('.dd-decided [data-act="undo-event"][data-id="13"]').click(); return true;`);
await waitFor(`HSApp.state.queue.length === 6 && document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent === '6' && window.__hsNet().active === 0 && !HSApp.state.busy`);
s = await ev(`return { status: (HSApp.state.events.find(e => e.id === 13) || {}).status, pending: HSApp.state.stats.pending_count };`);
check(s.status === 'pending' && s.pending === 6, 'Cleanup undo restores the seeded pending calls', s);
p = await parity();
check(p.stateOk && p.domOk, 'Final state after races matches a full review-state refresh', p);

const apiQueue = await apiGet('/games/1/review');
const manualCount = (await apiGet('/games/1/events')).filter((e) => e.source === 'manual').length;
check(apiQueue.length === 6 && manualCount === 12, 'Seed fixture state is restored after delta checks', { queue: apiQueue.length, manualCount });

console.log('\nReview-delta errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL REVIEW-DELTA CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
