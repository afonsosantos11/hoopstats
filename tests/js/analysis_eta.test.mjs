// Frontend unit tests for analysis ETA rendering.
// Run with: node --test tests/js/
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const web = (name) => fileURLToPath(new URL(`../../src/hoopstats/web/${name}`, import.meta.url));

function loadApp() {
  const ctx = { console };
  ctx.window = ctx;
  ctx.globalThis = ctx.window;
  vm.createContext(ctx);
  for (const file of ['lib.js', 'app-state.js', 'app-views.js']) {
    vm.runInContext(readFileSync(web(file), 'utf8'), ctx);
  }
  const app = ctx.HSApp;
  app.state.game = {
    id: 1, title: 'G', home_team_id: 1, away_team_id: 1, court_standard: 'FIBA',
    camera_preset_id: null, calibration: null, capabilities: {}, periods: [], video_path: 'games/1/source.mp4',
  };
  app.state.gameId = 1;
  app.state.view = 'setup';
  app.state.analysis = null;
  return app;
}

test('active analysis views append a formatted ETA', () => {
  const app = loadApp();
  app.state.analysis = {
    game_id: 1, kind: 'full', stage: 'tracking', status: 'running', progress: 0.4, eta_s: 135,
    error: null, updated_at: null,
  };
  assert.match(app.analysisCard(), /data-analysis-stage>tracking · 40% · ~2m 15s left</);
  app.state.summaries[1] = {
    pending: 0, status: 'running', stage: 'tracking', progress: 0.4, eta_s: 135, kind: 'full', error: null,
  };
  const badge = app.gameBadge(app.state.game);
  assert.equal(badge[0], 'processing');
  assert.equal(badge[1], 'Analyzing · 40% · ~2m 15s left');
  app.state.queue = [];
  app.state.events = [];
  app.state.stats = { pending_count: 0, teams: { home: { pts: 0 }, away: { pts: 0 } }, players: [], shots: [] };
  assert.match(app.reviewView(), /Analyzing · tracking · 40% · ~2m 15s left/);
});

test('active analysis views omit the ETA when it is missing or invalid', () => {
  const app = loadApp();
  for (const eta of [null, undefined, 0, -5, NaN, Infinity]) {
    app.state.analysis = {
      game_id: 1, kind: 'full', stage: 'tracking', status: 'running', progress: 0.4, eta_s: eta,
      error: null, updated_at: null,
    };
    assert.doesNotMatch(app.analysisCard(), /left/);
    app.state.summaries[1] = {
      pending: 0, status: 'running', stage: 'tracking', progress: 0.4, eta_s: eta, kind: 'full', error: null,
    };
    const badge = app.gameBadge(app.state.game);
    assert.equal(badge[0], 'processing');
    assert.equal(badge[1], 'Analyzing · 40%');
  }
});
