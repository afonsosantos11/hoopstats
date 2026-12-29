// Shared VM harness for frontend unit tests that load the browser app bundles.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const web = (name) => fileURLToPath(new URL(`../../src/hoopstats/web/${name}`, import.meta.url));

export function loadApp({ videoPath = null, analysis = null } = {}) {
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
    camera_preset_id: null, calibration: null, capabilities: {}, periods: [], video_path: videoPath,
  };
  app.state.gameId = 1;
  app.state.view = 'setup';
  app.state.analysis = analysis;
  return app;
}
