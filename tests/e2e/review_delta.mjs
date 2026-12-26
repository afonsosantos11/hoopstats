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
await ev(`window.__raceState.release(); await window.__staleRefresh.catch(() => {}); return true;`);
await waitFor(`HSApp.state.queue.length === 4 && HSApp.runtime.reviewRefreshPending === false && window.__hsNet().active === 0 && !HSApp.state.busy`);
s = await ev(`window.fetch = window.__raceOrig; return { len: HSApp.state.queue.length, status: (HSApp.state.events.find(e => e.id === 13) || {}).status, badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent };`);
check(s.len === 4 && s.status === 'rejected' && s.badge === '4', 'An older review-state refresh does not overwrite a newer write delta and retries automatically', s);
await ev(`document.querySelector('.dd-decided [data-act="undo-event"][data-id="13"]').click(); return true;`);
await waitFor(`HSApp.state.queue.length === 6 && document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent === '6' && window.__hsNet().active === 0 && !HSApp.state.busy`);
s = await ev(`return { status: (HSApp.state.events.find(e => e.id === 13) || {}).status, pending: HSApp.state.stats.pending_count };`);
check(s.status === 'pending' && s.pending === 6, 'Cleanup undo restores the seeded pending calls', s);
p = await parity();
check(p.stateOk && p.domOk, 'Final state after races matches a full review-state refresh', p);


console.log('=== Analysis-completion refresh + concurrent write retry ===');
await goReview();
await ev(`
  window.__pollOrig = window.fetch;
  window.__pollHeld = { started: false, release: null };
  window.__pollCalls = [];
  window.fetch = function (url, opts) {
    const path = String(url).replace(location.origin, '');
    const method = (opts && opts.method) || 'GET';
    window.__pollCalls.push({ path, method });
    if (method === 'GET' && path === '/api/games/1/review-state' && !window.__pollHeld.started) {
      window.__pollHeld.started = true;
      const self = this, args = arguments, orig = window.__pollOrig;
      return orig.apply(self, args).then((res) => new Promise((resolve) => {
        window.__pollHeld.release = () => resolve(res);
      }));
    }
    return window.__pollOrig.apply(this, arguments);
  };
  window.__pollRefresh = HSApp.refreshGame();
  return true;
`);
await waitFor(`window.__pollHeld.started && !!window.__pollHeld.release`);
await ev(`document.querySelector('[data-act="decide"][data-decision="confirm"]').click(); return true;`);
await waitFor(`HSApp.state.queue.length === 5 && window.__hsNet().active === 0 && !HSApp.state.busy`);
// Simulate the just-finished analysis creating/changing another call on the server.
const extra = await fetch(BASE + '/api/events/14', {
  method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: 'confirmed' }),
});
check(extra.status === 200, 'Server-side analysis-like change applied while poll refresh is in flight', extra.status);
await ev(`window.__pollHeld.release(); return true;`);
// No further client write: the discarded poll refresh must retry by itself and load event 14.
await waitFor(`HSApp.state.queue.length === 4 && HSApp.state.events.some((e) => e.id === 14 && e.status === 'confirmed') && HSApp.runtime.reviewRefreshPending === false && window.__hsNet().active === 0 && !HSApp.state.busy`, 10000);
s = await ev(`
  const retryGets = window.__pollCalls.filter((c) => c.path === '/api/games/1/review-state' && c.method === 'GET').length;
  const fresh = await (await fetch('/api/games/1/review-state')).json();
  return {
    queue: HSApp.state.queue.length,
    eventsOk: JSON.stringify(HSApp.state.events) === JSON.stringify(fresh.events),
    statsOk: JSON.stringify(HSApp.state.stats) === JSON.stringify(fresh.stats),
    retryGets,
    flag: HSApp.runtime.reviewRefreshPending,
  };
`);
check(s.queue === 4 && s.eventsOk && s.statsOk && s.retryGets === 2 && s.flag === false,
  'Stale analysis refresh is retried automatically after the write settles without another action', s);
await ev(`window.fetch = window.__pollOrig; return true;`);
await fetch(BASE + '/api/events/13', { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: 'pending' }) });
await fetch(BASE + '/api/events/14', { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: 'pending' }) });
await goReview();

console.log('=== Lost-response reconcile retry ===');
await goReview();
await ev(`
  window.__lostOrig = window.fetch;
  window.__lost = { offline: true, patched: false };
  window.fetch = function (url, opts) {
    const path = String(url).replace(location.origin, '');
    const method = (opts && opts.method) || 'GET';
    if (!window.__lost.patched && method === 'PATCH' && path === '/api/events/13') {
      window.__lost.patched = true;
      const self = this, args = arguments, orig = window.__lostOrig;
      return orig.apply(self, args).then(() => { throw new TypeError('simulated lost response'); });
    }
    if (window.__lost.offline && method === 'GET' && path === '/api/games/1/review-state') {
      return Promise.reject(new TypeError('simulated offline'));
    }
    return window.__lostOrig.apply(this, arguments);
  };
  return true;
`);
await ev(`document.querySelector('[data-act="decide"][data-decision="confirm"]').click(); return true;`);
await waitFor(`[...document.querySelectorAll('.toast')].some(t => /Cannot reach the HoopStats server/.test(t.textContent)) && !HSApp.state.busy && HSApp.runtime.reviewRefreshPending === true && HSApp.runtime.reviewRefreshPendingGame === 1 && HSApp.runtime.reviewWrites === 0 && HSApp.runtime.reviewRefreshInFlight === false`);
s = await ev(`const byId = Object.fromEntries(HSApp.state.events.map(e => [e.id, e])); return { q: HSApp.state.queue.length, pending: HSApp.state.stats.pending_count, status: byId[13].status, flag: HSApp.runtime.reviewRefreshPending, pendingGame: HSApp.runtime.reviewRefreshPendingGame };`);
check(s.q === 6 && s.pending === 6 && s.status === 'pending' && s.flag === true && s.pendingGame === 1,
  'Committed-but-lost write keeps reconcile pending after the offline retry fails', s);
await ev(`window.__lost.offline = false; document.querySelector('[data-act="decide"][data-decision="confirm"]').click(); return true;`);
await waitFor(`HSApp.state.queue.length === 5 && document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent === '5' && HSApp.runtime.reviewRefreshPending === false && window.__hsNet().active === 0 && !HSApp.state.busy`);
s = await ev(`
  const fresh = await (await fetch('/api/games/1/review-state')).json();
  return {
    eventsOk: JSON.stringify(HSApp.state.events) === JSON.stringify(fresh.events),
    statsOk: JSON.stringify(HSApp.state.stats) === JSON.stringify(fresh.stats),
    status: (HSApp.state.events.find((e) => e.id === 13) || {}).status,
    flag: HSApp.runtime.reviewRefreshPending,
  };
`);
check(s.eventsOk && s.statsOk && s.status === 'confirmed' && s.flag === false,
  'Next write after reconnect reconciles from the server instead of applying a zero-delta to stale stats', s);
await ev(`window.fetch = window.__lostOrig; const b = document.querySelector('.dd-decided [data-act="undo-event"][data-id="13"]'); if (b) b.click(); return true;`);
await waitFor(`HSApp.state.queue.length === 6 && document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent === '6' && window.__hsNet().active === 0 && !HSApp.state.busy`);

console.log('=== Navigation-in-flight write ===');
const { game: navGame, event: navEvent } = await ev(`
  const teams = await (await fetch('/api/teams')).json();
  const game = await (await fetch('/api/games', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title: 'Navigation Race Game', home_team_id: teams[0].id, away_team_id: teams[1].id, court_standard: 'FIBA' }),
  })).json();
  const event = await (await fetch('/api/games/' + game.id + '/events', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type: 'rebound', start_s: 5, player_id: teams[0].players[0].id, payload: {} }),
  })).json();
  return { game, event };
`);
await goReview();
await ev(`
  window.__navOrig = window.fetch;
  window.__navHeld = { patchStarted: false, patchRelease: null, reviewStarted: false, reviewRelease: null };
  window.fetch = function (url, opts) {
    const path = String(url).replace(location.origin, '');
    const method = (opts && opts.method) || 'GET';
    if (method === 'PATCH' && path === '/api/events/13' && !window.__navHeld.patchStarted) {
      window.__navHeld.patchStarted = true;
      const self = this, args = arguments, orig = window.__navOrig;
      return orig.apply(self, args).then((res) => new Promise((resolve) => {
        window.__navHeld.patchRelease = () => resolve(res);
      }));
    }
    if (method === 'GET' && path === '/api/games/${navGame.id}/review-state' && !window.__navHeld.reviewStarted) {
      window.__navHeld.reviewStarted = true;
      const self = this, args = arguments, orig = window.__navOrig;
      return orig.apply(self, args).then((res) => new Promise((resolve) => {
        window.__navHeld.reviewRelease = () => resolve(res);
      }));
    }
    return window.__navOrig.apply(this, arguments);
  };
  return true;
`);
await ev(`document.querySelector('[data-act="decide"][data-decision="confirm"]').click(); return true;`);
await waitFor(`window.__navHeld.patchStarted && !!window.__navHeld.patchRelease`);
await ev(`location.hash = '#/g/${navGame.id}/review'; return true;`);
await waitFor(`location.hash === '#/g/${navGame.id}/review' && window.__navHeld.reviewStarted && !!window.__navHeld.reviewRelease`);
await ev(`window.__navHeld.patchRelease(); return true;`);
await waitFor(`!HSApp.state.busy`);
await ev(`window.__navHeld.reviewRelease(); return true;`);
await waitFor(`location.hash === '#/g/${navGame.id}/review' && HSApp.state.gameId === ${navGame.id} && !!document.querySelector('.dd-empty h1') && /All caught up/.test(document.querySelector('.dd-empty h1').textContent || '') && window.__hsNet().active === 0`);
s = await ev(`
  return {
    gameId: HSApp.state.gameId,
    eventCount: HSApp.state.events.length,
    events: HSApp.state.events.map((e) => ({ id: e.id, game: e.game_id })),
    pending: HSApp.state.stats.pending_count,
    pendingFlag: HSApp.runtime.reviewRefreshPending,
    pendingGame: HSApp.runtime.reviewRefreshPendingGame,
    emptyTitle: document.querySelector('.dd-empty h1') && document.querySelector('.dd-empty h1').textContent,
    expectedEvent: ${navEvent.id},
  };
`);
check(s.gameId === navGame.id && s.eventCount === 1 && s.events[0].id === navEvent.id && s.events[0].game === navGame.id &&
  s.pending === 0 && s.pendingFlag === false && s.pendingGame === null && /All caught up/.test(s.emptyTitle || ''),
  'Stale game A write response during game B load never bumps the new fetch or overwrites B state', s);
await ev(`window.fetch = window.__navOrig; return true;`);
await fetch(BASE + '/api/events/13', { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: 'pending' }) });
await goReview();
await ev(`
  window.__oldRefOrig = window.fetch;
  window.__oldRefHeld = { started: false, release: null };
  window.fetch = function (url, opts) {
    const path = String(url).replace(location.origin, '');
    const method = (opts && opts.method) || 'GET';
    if (method === 'GET' && path === '/api/games/1/review-state' && !window.__oldRefHeld.started) {
      window.__oldRefHeld.started = true;
      const self = this, args = arguments, orig = window.__oldRefOrig;
      return new Promise((resolve, reject) => {
        window.__oldRefHeld.release = () => orig.apply(self, args).then(resolve, reject);
      });
    }
    return window.__oldRefOrig.apply(this, arguments);
  };
  window.__oldRef = HSApp.refreshEventState();
  return true;
`);
await waitFor(`window.__oldRefHeld.started && !!window.__oldRefHeld.release`);
await ev(`location.hash = '#/g/${navGame.id}/review'; return true;`);
await waitFor(`location.hash === '#/g/${navGame.id}/review' && HSApp.state.gameId === ${navGame.id} && !!document.querySelector('.dd-empty h1') && /All caught up/.test(document.querySelector('.dd-empty h1').textContent || '') && window.__hsNet().active === 0`);
await ev(`window.__oldRefHeld.release(); await window.__oldRef.catch(() => {}); return true;`);
await waitFor(`window.__hsNet().active === 0`);
s = await ev(`return { gameId: HSApp.state.gameId, count: HSApp.state.events.length, eventGame: HSApp.state.events[0] && HSApp.state.events[0].game_id, pending: HSApp.state.stats.pending_count, flag: HSApp.runtime.reviewRefreshPending, pendingGame: HSApp.runtime.reviewRefreshPendingGame };`);
check(s.gameId === navGame.id && s.count === 1 && s.eventGame === navGame.id && s.pending === 0 && s.flag === false && s.pendingGame === null,
  'Old game A full refresh resolving during game B does not overwrite B or leave a pending marker', s);
await ev(`window.fetch = window.__oldRefOrig; return true;`);
await ev(`await fetch('/api/games/' + ${navGame.id}, { method: 'DELETE' }); return true;`);
await goReview();

console.log('=== Navigate away and back to same Review while write held ===');
await goReview();
await ev(`
  window.__backOrig = window.fetch;
  window.__backHeld = { patchStarted: false, patchRelease: null };
  window.__backCalls = [];
  window.fetch = function (url, opts) {
    const path = String(url).replace(location.origin, '');
    const method = (opts && opts.method) || 'GET';
    window.__backCalls.push({ path, method });
    if (method === 'PATCH' && path === '/api/events/13' && !window.__backHeld.patchStarted) {
      window.__backHeld.patchStarted = true;
      const self = this, args = arguments, orig = window.__backOrig;
      return orig.apply(self, args).then((res) => new Promise((resolve) => {
        window.__backHeld.patchRelease = () => resolve(res);
      }));
    }
    return window.__backOrig.apply(this, arguments);
  };
  return true;
`);
await ev(`document.querySelector('[data-act="decide"][data-decision="confirm"]').click(); return true;`);
await waitFor(`window.__backHeld.patchStarted && !!window.__backHeld.patchRelease`);
await ev(`location.hash = '#/g/1/setup'; return true;`);
await waitFor(`location.hash === '#/g/1/setup' && HSApp.state.view === 'setup' && !!document.querySelector('form[data-form="tracking"]') && window.__hsNet().active === 0`);
await ev(`location.hash = '#/g/1/review'; return true;`);
await waitFor(`location.hash === '#/g/1/review' && HSApp.state.view === 'review' && HSApp.state.gameId === 1 && HSApp.runtime.reviewWrites === 1 && HSApp.runtime.reviewRefreshPending === true && HSApp.runtime.reviewRefreshPendingGame === 1 && window.__hsNet().active === 0`);
await ev(`window.__backHeld.patchRelease(); return true;`);
await waitFor(`HSApp.state.queue.length === 5 && document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent === '5' && HSApp.state.events.some((e) => e.id === 13 && e.status === 'confirmed') && HSApp.runtime.reviewRefreshPending === false && HSApp.runtime.reviewWrites === 0 && window.__hsNet().active === 0 && !HSApp.state.busy`);
s = await ev(`
  const retryGets = window.__backCalls.filter((c) => c.path === '/api/games/1/review-state' && c.method === 'GET').length;
  const fresh = await (await fetch('/api/games/1/review-state')).json();
  return {
    queue: HSApp.state.queue.length,
    eventsOk: JSON.stringify(HSApp.state.events) === JSON.stringify(fresh.events),
    statsOk: JSON.stringify(HSApp.state.stats) === JSON.stringify(fresh.stats),
    status: (HSApp.state.events.find((e) => e.id === 13) || {}).status,
    flag: HSApp.runtime.reviewRefreshPending,
    pendingGame: HSApp.runtime.reviewRefreshPendingGame,
    retryGets,
  };
`);
check(s.queue === 5 && s.eventsOk && s.statsOk && s.status === 'confirmed' && s.flag === false && s.pendingGame === null && s.retryGets >= 2,
  'Write resolving after navigating away and back to the same Review triggers reconcile and updates state', s);
await ev(`window.fetch = window.__backOrig; return true;`);
await fetch(BASE + '/api/events/13', { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: 'pending' }) });
await goReview();

console.log('=== Malformed delta is transactional ===');
s = await ev(`
  const before = { events: HSApp.state.events, queue: HSApp.state.queue, pending: HSApp.state.stats.pending_count };
  let threw = false, result = null;
  try {
    result = HSApp.applyReviewDelta({
      delta: 1, game_id: 1, event: null, events: [], deleted: [13],
      stats: { pending_count: 0, players: [], shots: { remove: [13], add: [] } },
    });
  } catch (err) { threw = true; }
  return {
    threw, result,
    sameEvents: HSApp.state.events === before.events,
    sameQueue: HSApp.state.queue === before.queue,
    samePending: HSApp.state.stats.pending_count === before.pending,
  };
`);
check(s.threw === false && s.result === false && s.sameEvents && s.sameQueue && s.samePending,
  'Malformed delta missing stats.teams returns false without mutating events/queue/pending_count', s);

const apiQueue = await apiGet('/games/1/review');
const manualCount = (await apiGet('/games/1/events')).filter((e) => e.source === 'manual').length;
check(apiQueue.length === 6 && manualCount === 12, 'Seed fixture state is restored after delta checks', { queue: apiQueue.length, manualCount });

console.log('\nReview-delta errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL REVIEW-DELTA CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
