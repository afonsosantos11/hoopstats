// Frontend unit tests for large saved-preset list windowing/lazy Apply select.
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
    camera_preset_id: null, calibration: null, capabilities: {}, periods: [], video_path: null,
  };
  app.state.gameId = 1;
  app.state.view = 'setup';
  return app;
}

const presets = (count) => Array.from({ length: count }, (_, i) => ({
  id: i + 1, name: 'Preset ' + i, court_standard: 'FIBA',
}));

test('calibration card windows >20 presets with lazy Apply select and newest rows', () => {
  const app = loadApp();
  app.state.presets = presets(25);
  app.state.presetsShowAll = false;
  let html = app.calibrationCard();
  assert.equal((html.match(/class="dd-presetrow"/g) || []).length, 20);
  assert.match(html, /Showing 20 of 25 presets/);
  assert.match(html, /data-act="presets-toggle"[^>]*>Show all 25</);
  assert.match(html, /data-lazy-preset="1"/);
  assert.equal((html.match(/<option /g) || []).length, 1);
  assert.doesNotMatch(html, /data-preset-id="4"/);
  assert.match(html, /data-preset-id="25"/);

  app.state.presetsShowAll = true;
  html = app.calibrationCard();
  assert.equal((html.match(/class="dd-presetrow"/g) || []).length, 25);
  assert.match(html, /Show recent/);
  assert.match(html, /aria-expanded="true"/);
});

test('calibration card keeps <=20 presets byte-identical with full Apply options', () => {
  const app = loadApp();
  app.state.presets = presets(3);
  app.state.presetsShowAll = false;
  const html = app.calibrationCard();
  assert.equal((html.match(/class="dd-presetrow"/g) || []).length, 3);
  assert.equal((html.match(/<option /g) || []).length, 3);
  assert.doesNotMatch(html, /data-lazy-preset/);
  assert.doesNotMatch(html, /dd-presetmore/);
});

test('hydratePresetSelect expands all presets and preserves selected value', () => {
  const app = loadApp();
  app.state.presets = presets(25);
  const el = {
    attrs: new Set(['data-lazy-preset']),
    value: '7',
    innerHTML: '',
    hasAttribute(name) { return this.attrs.has(name); },
    removeAttribute(name) { this.attrs.delete(name); },
  };
  app.hydratePresetSelect(el);
  assert.equal(el.attrs.has('data-lazy-preset'), false);
  assert.equal((el.innerHTML.match(/<option /g) || []).length, 25);
  assert.match(el.innerHTML, /<option value="7" selected>Preset 6<\/option>/);
  assert.equal(el.value, '7');
});
