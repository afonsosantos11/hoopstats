// Frontend unit tests for review batch decisions and multi-step undo.
// Run with: node --test tests/js/
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const web = (name) => fileURLToPath(new URL(`../../src/hoopstats/web/${name}`, import.meta.url));
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const plain = (value) => JSON.parse(JSON.stringify(value));
const eq = (actual, expected) => assert.deepEqual(plain(actual), expected);

function event(id, extra = {}) {
  return {
    id, game_id: 1, type: 'shot', status: 'pending', source: 'auto',
    confidence: 0.72, detector: 'test', detector_version: '1', track_id: null,
    player_id: 1, team_id: 1, start_s: id * 10, end_s: null,
    payload: { made: true, points: 2 }, related_event_id: null, period: 'Q1',
    decided_at: null, reopened_at: null, ...extra,
  };
}

function makeServer(initial, supportsBatch = false) {
  const server = {
    events: initial.map((e) => ({ ...e })),
    tracks: [],
    attempts: [],
    batchCalls: [],
    batchFailureStatus: 0,
    supportsBatch,
    pending: () => server.events.filter((e) => e.status === 'pending').length,
  };
  const respond = (data, status = 200) => ({
    ok: status >= 200 && status < 300, status, statusText: '',
    text: async () => JSON.stringify(data),
  });
  server.fetch = async (url, opts = {}) => {
    const u = String(url);
    const method = String(opts.method || 'GET').toUpperCase();
    const batch = /^\/api\/games\/(\d+)\/events\/batch$/.exec(u);
    if (method === 'PATCH' && batch && server.supportsBatch) {
      if (server.batchFailureStatus) {
        return respond({ detail: 'server boom' }, server.batchFailureStatus);
      }
      const body = JSON.parse(opts.body || '{}');
      const updates = Array.isArray(body.updates) ? body.updates : [];
      server.batchCalls.push(updates);
      const updatedIds = [];
      const failed = [];
      const changed = [];
      for (const update of updates) {
        const ev = server.events.find((e) => e.id === update.id);
        const changes = update.changes || {};
        if (!ev) { failed.push({ id: update.id, detail: 'event ' + update.id + ' not found' }); continue; }
        if (changes.status === 'confirmed' && ev.player_id == null && ev.team_id == null) {
          failed.push({ id: update.id, detail: 'assign a player or team before confirming' });
          continue;
        }
        if ('status' in changes) {
          ev.status = changes.status;
          ev.decided_at = changes.status === 'pending' ? null : '2026-01-01T00:00:00Z';
        }
        updatedIds.push(update.id);
        changed.push({ ...ev });
      }
      return respond({
        delta: 1, game_id: Number(batch[1]), event: null, events: changed, deleted: [],
        updated_ids: updatedIds, failed,
        stats: {
          pending_count: server.pending(), players: [],
          teams: { home: {}, away: {} }, shots: { remove: [], add: [] },
        },
      });
    }
    const m = /^\/api\/events\/(\d+)$/.exec(u);
    if (method === 'PATCH' && m) {
      const id = Number(m[1]);
      const body = JSON.parse(opts.body || '{}');
      const ev = server.events.find((e) => e.id === id);
      server.attempts.push({ id, status: body.status });
      if (!ev) return respond({ detail: 'event not found' }, 404);
      if (body.status === 'confirmed' && ev.player_id == null && ev.team_id == null) {
        return respond({ detail: 'assign a player or team before confirming' }, 422);
      }
      ev.status = body.status;
      ev.decided_at = body.status === 'pending' ? null : '2026-01-01T00:00:00Z';
      return respond({
        delta: 1, game_id: 1, event: { ...ev }, events: [{ ...ev }], deleted: [],
        stats: {
          pending_count: server.pending(), players: [],
          teams: { home: {}, away: {} }, shots: { remove: [], add: [] },
        },
      });
    }
    const trackPlayer = /^\/api\/tracks\/(\d+)\/player$/.exec(u);
    if (method === 'PUT' && trackPlayer) {
      const tr = server.tracks.find((t) => t.id === Number(trackPlayer[1]));
      if (!tr) return respond({ detail: 'track not found' }, 404);
      const body = JSON.parse(opts.body || '{}');
      for (const seg of tr.segments) seg.player_id = body.player_id;
      return respond({ ...tr, segments: tr.segments.map((s) => ({ ...s })) });
    }
    const track = /^\/api\/tracks\/(\d+)$/.exec(u);
    if (method === 'PUT' && track) {
      const tr = server.tracks.find((t) => t.id === Number(track[1]));
      if (!tr) return respond({ detail: 'track not found' }, 404);
      const body = JSON.parse(opts.body || '{}');
      tr.team_id = body.team_id;
      return respond({ ...tr, segments: tr.segments.map((s) => ({ ...s })) });
    }
    return respond({ detail: 'unexpected request ' + method + ' ' + u }, 404);
  };
  return server;
}

function makeContext(server, withKeyboard = false) {
  const listeners = {};
  const makeEl = () => ({
    className: '', dataset: {}, children: [], parentNode: null, textContent: '',
    appendChild(child) { this.children.push(child); child.parentNode = this; },
    classList: { add() {}, toggle() {}, contains() { return false; } },
  });
  const toastRoot = {
    children: [],
    get firstChild() { return this.children[0] || null; },
    appendChild(el) { this.children.push(el); el.parentNode = this; },
    removeChild(el) { const i = this.children.indexOf(el); if (i >= 0) this.children.splice(i, 1); el.parentNode = null; },
  };
  const document = {
    addEventListener(type, fn) { (listeners[type] || (listeners[type] = [])).push(fn); },
    getElementById(id) { return id === 'toast-root' ? toastRoot : null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    createElement() { return makeEl(); },
  };
  const ctx = {
    console, document, confirm: () => true,
    setTimeout: (fn, ms, ...args) => (ms >= 1000 ? 0 : setTimeout(fn, ms, ...args)),
    clearTimeout,
    FormData: class {},
    fetch: server.fetch,
    addEventListener() {},
  };
  ctx.window = ctx;
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  const files = ['lib.js', 'app-state.js', 'app-views.js', 'app-core.js', 'app-actions.js'];
  if (withKeyboard) files.push('app.js');
  for (const file of files) vm.runInContext(readFileSync(web(file), 'utf8'), ctx);
  const app = ctx.HSApp;
  app.setTeams([
    { id: 1, name: 'Home', players: [{ id: 1, team_id: 1, name: 'Ana', number: '23' }] },
    { id: 2, name: 'Away', players: [{ id: 2, team_id: 2, name: 'Bea', number: '7' }] },
  ]);
  app.state.game = { id: 1, title: 'G', home_team_id: 1, away_team_id: 2, court_standard: 'FIBA', periods: [] };
  app.state.gameId = 1;
  app.state.view = 'review';
  app.state.events = server.events.map((e) => ({ ...e }));
  app.state.queue = app.reviewQueue(app.state.events);
  app.state.stats = {
    pending_count: server.pending(), players: [],
    teams: { home: { pts: 0 }, away: { pts: 0 } }, shots: [],
  };
  app.state.selectedId = app.state.queue.length ? app.state.queue[0].id : null;
  const bodyTarget = { tagName: 'BODY', isContentEditable: false, matches: () => false, closest: () => null };
  const dispatchKey = (key) => {
    const ev = { key, metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, target: bodyTarget, preventDefault() {} };
    for (const fn of listeners.keydown || []) fn(ev);
  };
  const dispatchClick = async (dataset) => {
    const el = { dataset, closest(sel) { return sel === '[data-act]' ? el : null; } };
    for (const fn of listeners.click || []) await fn({ target: el });
  };
  const dispatchChange = async (dataset, value) => {
    const el = { dataset, value, closest(sel) { return sel === '[data-change]' ? el : null; } };
    for (const fn of listeners.change || []) await fn({ target: el });
  };
  const toasts = () => toastRoot.children.map((el) => {
    const btn = el.children.find((child) => child.className === 'toast-act');
    return { text: el.children[0] ? el.children[0].textContent : '', act: btn ? btn.dataset.act : null, id: btn ? btn.dataset.id : null };
  });
  return { app, server, dispatchKey, dispatchClick, dispatchChange, toasts };
}

test('batch bar and queue cards expose selection controls and undo state', () => {
  const server = makeServer([event(1), event(2), event(3)]);
  const { app } = makeContext(server);
  let html = app.batchBar();
  assert.match(html, /Select calls to confirm or scratch them together/);
  assert.doesNotMatch(html, /data-act="batch-confirm"/);

  app.toggleBatch(1);
  app.toggleBatch(2);
  html = app.batchBar();
  assert.match(html, /2 selected/);
  assert.match(html, /data-act="batch-confirm"/);
  assert.match(html, /data-act="batch-reject"/);
  assert.match(html, /data-act="batch-clear"/);
  assert.doesNotMatch(html, /data-act="undo-last"/);

  const parts = app.queueParts(app.state.queue, app.state.queue[0]);
  assert.equal((parts.queue.match(/class="dd-qitem/g) || []).length, 3);
  assert.equal((parts.queue.match(/class="dd-qitem picked"/g) || []).length, 2);
  assert.equal((parts.queue.match(/aria-pressed="true"/g) || []).length, 2);
  assert.equal((parts.queue.match(/data-act="toggle-batch"/g) || []).length, 3);

  app.state.undoSteps = [
    { id: 1, kind: 'single', entries: [{ id: 1, label: '2PT made', to: 'confirmed' }] },
    { id: 2, kind: 'batch', entries: [{ id: 2, label: '2PT made', to: 'confirmed' }, { id: 3, label: '2PT made', to: 'rejected' }] },
  ];
  html = app.batchBar();
  assert.match(html, /data-act="undo-last"/);
  assert.match(html, /Undo last \(2\)/);

  const view = app.reviewView();
  assert.match(view, /data-act="batch-confirm"/);
  assert.match(view, /<kbd>C<\/kbd> confirm · <kbd>R<\/kbd> reject · <kbd>N<\/kbd>\/<kbd>P<\/kbd> step · <kbd>Z<\/kbd> undo/);
});

test('batch confirm updates every selected call and records one undo step', async () => {
  const server = makeServer([event(1), event(2), event(3)]);
  const { app } = makeContext(server);
  app.toggleBatch(1);
  app.toggleBatch(2);
  await app.decideBatch('confirm');
  eq(server.attempts, [{ id: 1, status: 'confirmed' }, { id: 2, status: 'confirmed' }]);
  eq(server.events.map((e) => e.status), ['confirmed', 'confirmed', 'pending']);
  eq(app.state.queue.map((e) => e.id), [3]);
  eq(app.state.batchIds, []);
  assert.equal(app.state.undoSteps.length, 1);
  assert.equal(app.state.undoSteps[0].kind, 'batch');
  eq(app.state.undoSteps[0].entries.map((e) => e.id), [1, 2]);
});

test('batch confirm and batch undo use one batch request each when available', async () => {
  const server = makeServer([event(1), event(2), event(3)], true);
  const { app } = makeContext(server);
  app.toggleBatch(1);
  app.toggleBatch(2);
  await app.decideBatch('confirm');
  assert.equal(server.batchCalls.length, 1);
  eq(server.attempts, []);
  eq(server.events.map((e) => e.status), ['confirmed', 'confirmed', 'pending']);
  eq(app.state.queue.map((e) => e.id), [3]);
  assert.equal(app.state.undoSteps.length, 1);
  await app.undoLast();
  assert.equal(server.batchCalls.length, 2);
  eq(server.batchCalls[1].map((u) => u.id), [1, 2]);
  eq(server.events.map((e) => e.status), ['pending', 'pending', 'pending']);
  eq(app.state.queue.map((e) => e.id), [1, 2, 3]);
});

test('batch server error shows a toast and leaves local state unchanged', async () => {
  const server = makeServer([event(1), event(2)], true);
  server.batchFailureStatus = 500;
  const { app, toasts } = makeContext(server);
  app.toggleBatch(1);
  await app.decideBatch('confirm');
  eq(server.events.map((e) => e.status), ['pending', 'pending']);
  assert.equal(app.state.undoSteps.length, 0);
  assert.match(toasts().at(-1).text, /server boom/);
});

test('batch reject and multi-step undo reverse decisions in LIFO order', async () => {
  const server = makeServer([event(1), event(2), event(3)]);
  const { app } = makeContext(server);
  app.toggleBatch(1);
  app.toggleBatch(2);
  await app.decideBatch('reject');
  eq(app.state.queue.map((e) => e.id), [3]);
  app.state.selectedId = 3;
  await app.decide('confirm');
  eq(app.state.queue, []);
  assert.equal(app.state.undoSteps.length, 2);
  eq(server.events.map((e) => e.status), ['rejected', 'rejected', 'confirmed']);

  await app.undoLast();
  eq(server.attempts.slice(-1), [{ id: 3, status: 'pending' }]);
  eq(app.state.queue.map((e) => e.id), [3]);
  assert.equal(app.state.undoSteps.length, 1);

  await app.undoLast();
  eq(server.attempts.slice(-2), [{ id: 1, status: 'pending' }, { id: 2, status: 'pending' }]);
  eq(app.state.queue.map((e) => e.id), [1, 2, 3]);
  eq(server.events.map((e) => e.status), ['pending', 'pending', 'pending']);
  assert.equal(app.state.undoSteps.length, 0);

  const calls = server.attempts.length;
  await app.undoLast();
  assert.equal(server.attempts.length, calls);
});

test('single-event undo clears just that entry from a batch undo step', async () => {
  const server = makeServer([event(1), event(2)]);
  const { app } = makeContext(server);
  app.toggleBatch(1);
  app.toggleBatch(2);
  await app.decideBatch('confirm');
  await app.undoEvent(1);
  assert.equal(server.events[0].status, 'pending');
  eq(app.state.undoSteps[0].entries.map((e) => e.id), [2]);
  await app.undoLast();
  eq(server.events.map((e) => e.status), ['pending', 'pending']);
  assert.equal(app.state.undoSteps.length, 0);
});

test('partial batch confirm keeps failures selected and undo restores successes', async () => {
  const server = makeServer([event(1), event(2, { player_id: null, team_id: null }), event(3)]);
  const { app } = makeContext(server);
  app.toggleBatch(1);
  app.toggleBatch(2);
  app.toggleBatch(3);
  await app.decideBatch('confirm');
  eq(server.events.map((e) => e.status), ['confirmed', 'pending', 'confirmed']);
  eq(app.state.batchIds, [2]);
  eq(app.state.undoSteps[0].entries.map((e) => e.id), [1, 3]);
  await app.undoLast();
  eq(server.events.map((e) => e.status), ['pending', 'pending', 'pending']);
  eq(app.state.undoSteps, []);
});

test('stale batch selections are ignored without firing writes', async () => {
  const server = makeServer([event(1), event(2)]);
  const { app } = makeContext(server);
  app.toggleBatch(1);
  app.state.events = app.state.events.filter((e) => e.id !== 1);
  app.state.queue = app.reviewQueue(app.state.events);
  await app.decideBatch('confirm');
  eq(server.attempts, []);
  eq(app.state.batchIds, []);
});

test('batch toast undo targets its own step after a newer single decision', async () => {
  const server = makeServer([event(1), event(2), event(3)]);
  const { app, dispatchClick, toasts } = makeContext(server, true);
  app.toggleBatch(1);
  app.toggleBatch(2);
  await app.decideBatch('confirm');
  const batchToast = toasts().at(-1);
  assert.equal(batchToast.act, 'undo-step');
  assert.match(batchToast.id, /^\d+$/);

  app.state.selectedId = 3;
  await app.decide('confirm');
  assert.equal(app.state.undoSteps.length, 2);
  const before = server.attempts.length;
  await dispatchClick({ act: batchToast.act, id: batchToast.id });
  eq(server.attempts.slice(before), [{ id: 1, status: 'pending' }, { id: 2, status: 'pending' }]);
  eq(server.events.map((e) => e.status), ['pending', 'pending', 'confirmed']);
  assert.equal(app.state.undoSteps.length, 1);

  await app.undoLast();
  eq(server.events.map((e) => e.status), ['pending', 'pending', 'pending']);
  assert.equal(app.state.undoSteps.length, 0);
});

test('undo last stays available in empty and filtered-empty review states', async () => {
  const server = makeServer([event(1), event(2)]);
  const { app } = makeContext(server);
  assert.equal(app.batchBar([]), '');
  app.toggleBatch(1);
  app.toggleBatch(2);
  await app.decideBatch('confirm');
  let view = app.reviewView();
  assert.match(view, /All caught up/);
  assert.match(view, /data-act="undo-last"/);

  const server2 = makeServer([event(1), event(2)]);
  const { app: app2 } = makeContext(server2);
  app2.state.selectedId = 1;
  await app2.decide('confirm');
  app2.state.filters = { period: 'Q9', group: 'all', team: '' };
  view = app2.reviewView();
  assert.match(view, /No calls match these filters/);
  assert.match(view, /data-act="undo-last"/);
});

test('undo skips entries whose status changed after the decision', async () => {
  const server = makeServer([event(1), event(2)]);
  const { app } = makeContext(server);
  app.state.selectedId = 1;
  await app.decide('confirm');
  app.state.events.find((e) => e.id === 1).status = 'rejected';
  const before = server.attempts.length;
  await app.undoLast();
  assert.equal(server.attempts.length, before);
  assert.equal(app.state.events.find((e) => e.id === 1).status, 'rejected');
  assert.equal(app.state.lastDecidedId, null);
  assert.equal(app.state.undoSteps.length, 0);

  const server2 = makeServer([event(1), event(2), event(3)]);
  const { app: app2 } = makeContext(server2);
  app2.toggleBatch(1);
  app2.toggleBatch(2);
  await app2.decideBatch('confirm');
  app2.state.events.find((e) => e.id === 1).status = 'rejected';
  const before2 = server2.attempts.length;
  await app2.undoLast();
  eq(server2.attempts.slice(before2), [{ id: 2, status: 'pending' }]);
  eq(server2.events.map((e) => e.status), ['confirmed', 'pending', 'pending']);
  eq(app2.state.queue.map((e) => e.id), [2, 3]);
  assert.equal(app2.state.undoSteps.length, 0);
});

test('all-skipped steps clear undo UI and repeated undo or Z does not revert them', async () => {
  const server = makeServer([event(1), event(2)]);
  const { app, dispatchKey } = makeContext(server, true);
  app.state.selectedId = 1;
  await app.decide('confirm');
  app.state.events.find((e) => e.id === 1).status = 'rejected';
  app.state.queue = app.reviewQueue(app.state.events);
  const before = server.attempts.length;
  await app.undoLast();
  assert.equal(server.attempts.length, before);
  assert.equal(app.state.undoSteps.length, 0);
  assert.doesNotMatch(app.reviewView(), /data-act="undo-last"/);
  assert.doesNotMatch(app.batchBar(), /data-act="undo-last"/);
  await app.undoLast();
  dispatchKey('z');
  await flush();
  assert.equal(server.attempts.length, before);

  const server2 = makeServer([event(1), event(2)]);
  const ctx2 = makeContext(server2, true);
  const app2 = ctx2.app;
  app2.toggleBatch(1);
  app2.toggleBatch(2);
  await app2.decideBatch('confirm');
  for (const ev of app2.state.events) ev.status = 'rejected';
  app2.state.queue = app2.reviewQueue(app2.state.events);
  const before2 = server2.attempts.length;
  await app2.undoLast();
  assert.equal(server2.attempts.length, before2);
  assert.equal(app2.state.undoSteps.length, 0);
  assert.doesNotMatch(app2.reviewView(), /data-act="undo-last"/);
  assert.doesNotMatch(app2.batchBar(), /data-act="undo-last"/);
  await app2.undoLast();
  ctx2.dispatchKey('z');
  await flush();
  assert.equal(server2.attempts.length, before2);
});

test('changing or clearing review filters clears batch selection', async () => {
  const server = makeServer([event(1), event(2), event(3)]);
  const { app, dispatchChange, dispatchClick } = makeContext(server, true);
  app.toggleBatch(1);
  app.toggleBatch(2);
  await dispatchChange({ change: 'filter-group' }, 'shots');
  eq(app.state.batchIds, []);
  assert.equal(app.state.filters.group, 'shots');

  app.toggleBatch(1);
  app.toggleBatch(2);
  await dispatchChange({ change: 'filter-team' }, '1');
  eq(app.state.batchIds, []);

  app.toggleBatch(1);
  await dispatchClick({ act: 'clear-filters' });
  eq(app.state.batchIds, []);
  eq(app.state.filters, { period: '', group: 'all', team: '', confidence: 'all', player: 'all' });
});

test('identity track edits preserve impact metadata and clear stale suggestions', async () => {
  const server = makeServer([event(1)]);
  server.tracks = [
    {
      id: 5, game_id: 1, kind: 'player', team_id: 1, event_count: 4, duration_s: 42,
      on_court: true, on_court_ratio: 1, suggested_player_id: 1, suggested_number: '23',
      suggested_confidence: 0.8, segments: [{ id: 9, track_id: 5, start_s: 0, end_s: 4, player_id: null }],
    },
  ];
  const { app } = makeContext(server);
  app.state.tracks = plain(server.tracks);
  await app.assignTrackPlayer(5, '2');
  assert.equal(app.state.tracks[0].event_count, 4);
  assert.equal(app.state.tracks[0].duration_s, 42);
  assert.equal(app.state.tracks[0].on_court, true);
  assert.equal(app.state.tracks[0].segments[0].player_id, 2);
  assert.equal(app.state.tracks[0].suggested_player_id, null);

  app.state.tracks[0] = { ...app.state.tracks[0], suggested_player_id: 2, suggested_number: '7', suggested_confidence: 0.8 };
  await app.setTrackTeam(5, 2);
  assert.equal(app.state.tracks[0].team_id, 2);
  assert.equal(app.state.tracks[0].event_count, 4);
  assert.equal(app.state.tracks[0].suggested_player_id, null);
});

test('bulk reject records one undo step restoring all scratched calls', async () => {
  const server = makeServer([event(1, { confidence: 0.7 }), event(2, { confidence: 0.7 })]);
  const { app } = makeContext(server);
  app.state.thresholds = { shot: 0.85 };
  await app.bulkRejectLowConfidence();
  eq(server.events.map((e) => e.status), ['rejected', 'rejected']);
  assert.equal(app.state.undoSteps.length, 1);
  assert.equal(app.state.undoSteps[0].kind, 'batch');
  eq(app.state.undoSteps[0].entries.map((e) => e.id), [1, 2]);
  await app.undoLast();
  eq(server.events.map((e) => e.status), ['pending', 'pending']);
  assert.equal(app.state.queue.length, 2);
});

test('bulk-reject action scratches only filtered pending calls below their type threshold', async () => {
  const server = makeServer([
    event(1, { confidence: 0.7 }),
    event(2, { confidence: 0.9 }),
    event(3, { type: 'assist', confidence: 0.79 }),
    event(4, { type: 'assist', confidence: 0.81 }),
    event(5, { type: 'free_throw', confidence: 0.84 }),
  ]);
  const { app, dispatchClick } = makeContext(server, true);
  app.state.thresholds = { shot: 0.85, free_throw: 0.85, assist: 0.8, rebound: 0.8 };
  app.state.queue = app.reviewQueue(app.state.events);
  await dispatchClick({ act: 'bulk-reject' });
  eq(server.attempts, [{ id: 1, status: 'rejected' }, { id: 3, status: 'rejected' }]);
  eq(app.state.queue.map((e) => e.id), [2, 5, 4]);

  app.state.filters.group = 'free_throws';
  await dispatchClick({ act: 'bulk-reject' });
  eq(server.attempts.slice(-1), [{ id: 5, status: 'rejected' }]);
});

test('keyboard shortcuts C/R/N/P/Z and click batch actions stay wired', async () => {
  const server = makeServer([event(1), event(2), event(3)]);
  const { app, dispatchKey, dispatchClick } = makeContext(server, true);
  app.state.selectedId = 1;

  dispatchKey('n');
  assert.equal(app.state.selectedId, 2);
  dispatchKey('p');
  assert.equal(app.state.selectedId, 1);
  dispatchKey('n');

  dispatchKey('c');
  await flush();
  assert.equal(server.events[1].status, 'confirmed');
  eq(app.state.queue.map((e) => e.id), [1, 3]);
  dispatchKey('r');
  await flush();
  assert.equal(server.events[2].status, 'rejected');
  eq(app.state.queue.map((e) => e.id), [1]);
  assert.equal(app.state.undoSteps.length, 2);

  dispatchKey('z');
  await flush();
  assert.equal(server.events[2].status, 'pending');
  eq(app.state.queue.map((e) => e.id), [1, 3]);
  dispatchKey('z');
  await flush();
  assert.equal(server.events[1].status, 'pending');
  eq(app.state.queue.map((e) => e.id), [1, 2, 3]);
  assert.equal(app.state.undoSteps.length, 0);

  await dispatchClick({ act: 'toggle-batch', id: '1' });
  await dispatchClick({ act: 'toggle-batch', id: '2' });
  eq(app.state.batchIds, [1, 2]);
  await dispatchClick({ act: 'batch-confirm' });
  eq(server.events.map((e) => e.status), ['confirmed', 'confirmed', 'pending']);
  await dispatchClick({ act: 'undo-last' });
  eq(server.events.map((e) => e.status), ['pending', 'pending', 'pending']);
  await dispatchClick({ act: 'toggle-batch', id: '1' });
  await dispatchClick({ act: 'batch-clear' });
  eq(app.state.batchIds, []);
});
