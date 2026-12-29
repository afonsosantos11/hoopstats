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

function makeServer(initial) {
  const server = {
    events: initial.map((e) => ({ ...e })),
    attempts: [],
    pending: () => server.events.filter((e) => e.status === 'pending').length,
  };
  const respond = (data, status = 200) => ({
    ok: status >= 200 && status < 300, status, statusText: '',
    text: async () => JSON.stringify(data),
  });
  server.fetch = async (url, opts = {}) => {
    const u = String(url);
    const method = String(opts.method || 'GET').toUpperCase();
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
    return respond({ detail: 'unexpected request ' + method + ' ' + u }, 404);
  };
  return server;
}

function makeContext(server, withKeyboard = false) {
  const listeners = {};
  const document = {
    addEventListener(type, fn) { (listeners[type] || (listeners[type] = [])).push(fn); },
    getElementById() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    createElement() { return {}; },
  };
  const ctx = {
    console, document, setTimeout, clearTimeout,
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
  return { app, server, dispatchKey, dispatchClick };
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
    { kind: 'single', entries: [{ id: 1, label: '2PT made', to: 'confirmed' }] },
    { kind: 'batch', entries: [{ id: 2, label: '2PT made', to: 'confirmed' }, { id: 3, label: '2PT made', to: 'rejected' }] },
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
