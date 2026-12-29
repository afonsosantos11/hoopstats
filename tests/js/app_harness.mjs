// Shared VM harness for frontend unit tests that load the browser app bundles.
import { readFileSync } from 'node:fs';
import { isAbsolute, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const webDir = fileURLToPath(new URL('../../src/hoopstats/web/', import.meta.url));
const web = (name) => {
  const path = resolve(webDir, name);
  const rel = relative(webDir, path);
  if (!rel || rel.startsWith('..') || isAbsolute(rel)) throw new Error(`refusing to load outside web bundle dir: ${name}`);
  return path;
};

export function loadApp({ videoPath = null, analysis = null } = {}) {
  const ctx = { console };
  ctx.window = ctx;
  ctx.globalThis = ctx.window;
  vm.createContext(ctx);
  for (const file of ['lib.js', 'app-state.js', 'app-views.js']) {
    // Only local repo-built bundles from the validated webDir are evaluated in this isolated test context.
    vm.runInContext(readFileSync(web(file), 'utf8'), ctx); // NOSONAR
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
