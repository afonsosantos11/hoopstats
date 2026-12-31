// Frontend unit tests for large review-list paging (src/hoopstats/web/app-state.js).
// Run with: node --test tests/js/
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';
import { loadApp as loadFullApp } from './app_harness.mjs';

const web = (name) => fileURLToPath(new URL(`../../src/hoopstats/web/${name}`, import.meta.url));

function loadApp() {
  const ctx = { console };
  ctx.window = ctx;
  ctx.globalThis = ctx.window;
  vm.createContext(ctx);
  vm.runInContext(readFileSync(web('lib.js'), 'utf8'), ctx);
  vm.runInContext(readFileSync(web('app-state.js'), 'utf8'), ctx);
  const app = ctx.HSApp;
  app.state.teams = [{ id: 1, name: 'Home', players: [{ id: 1, team_id: 1, name: 'Ana', number: '23' }] }];
  app.state.game = { id: 1, home_team_id: 1, away_team_id: 1, periods: [] };
  app.state.gameId = 1;
  app.state.view = 'review';
  return app;
}

function events(count, extra = {}) {
  return Array.from({ length: count }, (_, i) => ({
    id: i + 1,
    type: 'shot',
    status: 'confirmed',
    source: 'auto',
    player_id: 1,
    team_id: 1,
    start_s: i,
    payload: { made: true, points: 2 },
    decided_at: '2026-01-01T00:00:00Z',
    ...extra,
  }));
}

test('decided list windows large Show all lists and exposes show-more', () => {
  const app = loadApp();
  app.state.events = events(2500);
  app.state.showAllDecided = true;
  app.state.decidedLimit = 1000;
  let html = app.decidedList();
  assert.equal((html.match(/class="dd-decideditem"/g) || []).length, 1000);
  assert.match(html, /data-act="show-more-decided">Show 1000 more \(1500 remaining\)/);
  assert.match(html, /All decided calls · 2500/);

  app.state.decidedLimit = 2000;
  html = app.decidedList();
  assert.equal((html.match(/class="dd-decideditem"/g) || []).length, 2000);
  assert.match(html, /\(500 remaining\)/);

  app.state.decidedLimit = 3000;
  html = app.decidedList();
  assert.equal((html.match(/class="dd-decideditem"/g) || []).length, 2500);
  assert.doesNotMatch(html, /show-more-decided/);
});

test('decided list small and recent views stay unwindowed/unchanged', () => {
  const app = loadApp();
  app.state.events = events(600);
  app.state.showAllDecided = true;
  app.state.decidedLimit = 1000;
  const all = app.decidedList();
  assert.equal((all.match(/class="dd-decideditem"/g) || []).length, 600);
  assert.doesNotMatch(all, /show-more-decided/);
  app.state.showAllDecided = false;
  const recent = app.decidedList();
  assert.equal((recent.match(/class="dd-decideditem"/g) || []).length, 4);
});

test('confidence filter narrows filteredQueue and defaults to all', () => {
  const app = loadApp();
  app.state.queue = [
    events(1, { confidence: 0.7 })[0],
    events(1, { confidence: 0.85 })[0],
    events(1, { confidence: null })[0],
  ];
  app.state.filters = { period: '', group: 'all', team: '' };
  assert.equal(app.filteredQueue().length, 3);
  app.state.filters.confidence = 'low';
  assert.deepEqual(app.filteredQueue().map((e) => e.confidence), [0.7, null]);
  app.state.filters.confidence = 'high';
  assert.deepEqual(app.filteredQueue().map((e) => e.confidence), [0.85]);
  app.state.filters.confidence = 'all';
  assert.equal(app.filteredQueue().length, 3);
});

test('player filter narrows filteredQueue to calls with or without a player', () => {
  const app = loadApp();
  app.state.queue = [
    events(1, { id: 1, player_id: 1, confidence: 0.9 })[0],
    events(1, { id: 2, player_id: null, confidence: 0.7 })[0],
    events(1, { id: 3, player_id: 7, confidence: 0.9 })[0],
  ];
  app.state.filters = { period: '', group: 'all', team: '' };
  assert.equal(app.filteredQueue().length, 3);
  app.state.filters.player = 'needs';
  assert.deepEqual(app.filteredQueue().map((e) => e.id), [2]);
  app.state.filters.player = 'has';
  assert.deepEqual(app.filteredQueue().map((e) => e.id), [1, 3]);
  app.state.filters.player = 'needs';
  app.state.filters.confidence = 'low';
  assert.deepEqual(app.filteredQueue().map((e) => e.id), [2]);
  app.state.filters.player = 'all';
  app.state.filters.confidence = 'all';
  assert.equal(app.filteredQueue().length, 3);
  app.state.filters.player = undefined;
  assert.equal(app.filteredQueue().length, 3);
});

test('roster invalidation clears the cached filtered queue', () => {
  const app = loadApp();
  app.state.queue = [{ ...events(1)[0], team_id: 2 }];
  app.state.filters = { period: '', group: 'all', team: '1', confidence: 'all', player: 'all' };
  assert.deepEqual(app.filteredQueue().map((e) => e.id), [1]);
  app.state.teams[0].players = [];
  app.invalidateRosterLookups();
  assert.deepEqual(app.filteredQueue(), []);
});

test('review filter bar exposes player status and a guarded low-confidence bulk action', () => {
  const app = loadFullApp();
  app.state.queue = [
    { ...events(1, { id: 1, player_id: 1, confidence: 0.7, status: 'pending' })[0] },
    { ...events(1, { id: 2, player_id: null, confidence: 0.9, status: 'pending' })[0] },
  ];
  app.state.filters = { period: '', group: 'all', team: '', confidence: 'all', player: 'all' };
  const html = app.filterBar(app.state.queue[0]);
  assert.match(html, /data-change="filter-player"/);
  assert.match(html, /<option value="needs">Needs player<\/option>/);
  assert.match(html, /data-act="bulk-reject"[^>]*>Scratch 1 low-conf<\/button>/);
  app.state.filters.player = 'needs';
  assert.doesNotMatch(app.filterBar(null), /data-act="bulk-reject"/);
  app.state.inflight.bulkReject = true;
  app.state.filters.player = 'all';
  assert.match(app.filterBar(null), /data-act="bulk-reject" disabled/);
});

test('manual list windows large Show all lists and exposes show-more', () => {
  const app = loadApp();
  app.state.events = events(1500, { source: 'manual' });
  app.state.manualShow = true;
  app.state.manualLimit = 1000;
  let html = app.manualList();
  assert.equal((html.match(/class="dd-decideditem"/g) || []).length, 1000);
  assert.match(html, /data-act="show-more-manual">Show 1000 more \(500 remaining\)/);
  app.state.manualLimit = 2000;
  html = app.manualList();
  assert.equal((html.match(/class="dd-decideditem"/g) || []).length, 1500);
  assert.doesNotMatch(html, /show-more-manual/);
});
