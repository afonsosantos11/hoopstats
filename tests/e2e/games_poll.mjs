// Browser checks for incremental Games summary polling on the large account fixture.
// Driven by tests/e2e/run.sh after roster_incremental.mjs (env: CHROME_BIN, BASE_URL, DB_PATH, PYTHON_JSON, SHOTS_DIR).
import { execFileSync } from 'node:child_process';
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown, dbState, DB_PATH, PYTHON } from './harness.mjs';

function setProgress(progress) {
  execFileSync(
    PYTHON[0],
    [
      ...PYTHON.slice(1),
      '-c',
      'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute("UPDATE processing SET progress = ? WHERE game_id = 1", (float(sys.argv[2]),)); c.commit(); c.close()',
      DB_PATH,
      String(progress),
    ],
    { stdio: 'ignore' },
  );
}

console.log('=== Incremental Games summary polling ===');
dbState('running');
setProgress(0.42);
await go(BASE + '/#/games');
for (let page = 0; page < 20; page++) {
  const more = await ev(`return !!document.querySelector('[data-act="games-show-more"]')`);
  if (!more) break;
  const before = await ev(`return document.querySelectorAll('.dd-grow').length`);
  await ev(`document.querySelector('[data-act="games-show-more"]').click(); return true;`);
  await waitFor(`document.querySelectorAll('.dd-grow').length > ${before}`);
}
await waitFor(`location.hash === '#/games' && document.getElementById('app').dataset.paintedView === 'games' && document.querySelectorAll('.dd-grow').length >= 500 && (document.querySelector('.dd-glist li.dd-growwrap[data-game-id="1"] .dd-badge')?.textContent || '') === 'Analyzing · 42%'`, 30000);

await ev(`
  window.__pollOrigFetch = window.fetch;
  window.__pollUrls = [];
  window.fetch = function (url, opts) {
    const path = String(url).replace(location.origin, '');
    window.__pollUrls.push({ path, method: (opts && opts.method) || 'GET' });
    return window.__pollOrigFetch.apply(this, arguments);
  };
  const row = document.querySelector('.dd-glist li.dd-growwrap[data-game-id="1"]');
  const link = row.querySelector('a.dd-grow');
  const badge = link.querySelector('.dd-badge');
  window.__pollRefs = {
    app: document.getElementById('app'), shell: document.querySelector('.dd'), page: document.querySelector('.dd-page'),
    gamesCard: document.querySelector('.dd-games .dd-card[aria-label="Your games"]'),
    glist: document.querySelector('.dd-glist'), rosterCard: document.querySelector('.dd-gamesside .dd-card[aria-label="Teams and rosters"]'),
    addTeam: document.querySelector('form[data-form="add-team"]'),
    player: document.querySelector('.dd-rosterc [data-player-id]'),
    row, link, badge, badgeIcon: badge.querySelector('i'),
  };
  window.__pollSameRefs = function () {
    const r = window.__pollRefs;
    return document.getElementById('app') === r.app && document.querySelector('.dd') === r.shell &&
      document.querySelector('.dd-page') === r.page &&
      document.querySelector('.dd-games .dd-card[aria-label="Your games"]') === r.gamesCard &&
      document.querySelector('.dd-glist') === r.glist &&
      document.querySelector('.dd-gamesside .dd-card[aria-label="Teams and rosters"]') === r.rosterCard &&
      document.querySelector('form[data-form="add-team"]') === r.addTeam &&
      document.querySelector('.dd-rosterc [data-player-id]') === r.player &&
      document.querySelector('.dd-glist li.dd-growwrap[data-game-id="1"]') === r.row &&
      r.row.querySelector('a.dd-grow') === r.link && r.link.querySelector('.dd-badge') === r.badge &&
      r.badge.querySelector('i') === r.badgeIcon;
  };
  return true;
`);

setProgress(0.55);
const updated = await waitFor(`(document.querySelector('.dd-glist li.dd-growwrap[data-game-id="1"] .dd-badge')?.textContent || '') === 'Analyzing · 55%' && window.__hsNet().active === 0`, 10000);
let s = await ev(`
  const row = document.querySelector('.dd-glist li.dd-growwrap[data-game-id="1"]');
  const link = row.querySelector('a.dd-grow');
  const badge = link.querySelector('.dd-badge');
  const out = {
    same: window.__pollSameRefs(),
    cls: badge.className,
    text: badge.textContent,
    href: link.getAttribute('href'),
    timers: window.__hsGamesPollTimers(),
    rows: document.querySelectorAll('.dd-grow').length,
    urls: window.__pollUrls.slice(),
  };
  const inc = document.getElementById('app').innerHTML;
  HSApp.paint();
  const full = document.getElementById('app').innerHTML;
  out.equal = inc === full;
  if (inc !== full) {
    for (let i = 0; i < Math.min(inc.length, full.length); i++) { if (inc[i] !== full[i]) { out.diff = i; break; } }
  }
  return out;
`);
let urls = s.urls;
check(updated && s.same && s.cls === 'dd-badge processing' && s.text === 'Analyzing · 55%' && s.href === '#/g/1/review' && s.timers === 1 && s.rows >= 500, 'Running progress poll updates the badge in place and preserves shell/roster/player/row nodes', s);
check(s.equal, 'Incremental Games badge and href match a full paint exactly', s);
check(urls.length >= 1 && urls.every((u) => u.method === 'GET' && u.path === '/api/games/1/analysis'), 'Poll requests only the running game analysis endpoint', urls);

// Missing expected row falls back to a full paint and restores the updated row.
await waitFor(`window.__hsGamesPollTimers() === 1`);
await ev(`window.__pollOldShell = document.querySelector('.dd'); window.__pollOldRow = document.querySelector('.dd-glist li.dd-growwrap[data-game-id="1"]'); window.__pollOldRow.remove(); return true;`);
setProgress(0.65);
const fellBack = await waitFor(`document.querySelector('.dd') !== window.__pollOldShell && document.getElementById('app').dataset.paintedView === 'games' && window.__hsNet().active === 0`, 10000);
if (fellBack) await ev(`while (document.querySelector('[data-act="games-show-more"]')) document.querySelector('[data-act="games-show-more"]').click(); return true;`);
const restored = await waitFor(`(document.querySelector('.dd-glist li.dd-growwrap[data-game-id="1"] .dd-badge')?.textContent || '') === 'Analyzing · 65%' && window.__hsNet().active === 0`, 10000);
s = await ev(`
  const row = document.querySelector('.dd-glist li.dd-growwrap[data-game-id="1"]');
  return {
    row: !!row,
    badge: row && row.querySelector('.dd-badge') && row.querySelector('.dd-badge').textContent,
    cls: row && row.querySelector('.dd-badge') && row.querySelector('.dd-badge').className,
    href: row && row.querySelector('a.dd-grow') && row.querySelector('a.dd-grow').getAttribute('href'),
    rows: document.querySelectorAll('.dd-grow').length,
    roster: !!document.querySelector('.dd-gamesside .dd-card[aria-label="Teams and rosters"]'),
    player: !!document.querySelector('.dd-rosterc [data-player-id]'),
    published: document.getElementById('app').dataset.paintedView,
    timers: window.__hsGamesPollTimers(),
  };
`);
check(fellBack && restored && s.row && s.badge === 'Analyzing · 65%' && s.cls === 'dd-badge processing' && s.href === '#/g/1/review' && s.rows >= 500 && s.roster && s.player && s.published === 'games' && s.timers === 1, 'Missing expected game row falls back to a full paint and restores the Games view', s);

await ev(`window.fetch = window.__pollOrigFetch; return true;`);

console.log('=== Many active games poll overview once ===');
const multiIds = JSON.parse(execFileSync(
  PYTHON[0],
  [
    ...PYTHON.slice(1),
    '-c',
    'import json, sqlite3, sys; c = sqlite3.connect(sys.argv[1]); ids = [r[0] for r in c.execute("SELECT id FROM games ORDER BY id DESC LIMIT 8")]; '
      + '[(c.execute("INSERT OR REPLACE INTO processing (game_id, kind, stage, status, progress, error, updated_at) VALUES (?, \'full\', \'tracking\', \'running\', 0.4, NULL, datetime(\'now\'))", (gid,)), '
      + 'c.execute("UPDATE games SET status = \'processing\' WHERE id = ?", (gid,))) for gid in ids]; c.commit(); c.close(); print(json.dumps(ids))',
    DB_PATH,
  ],
  { encoding: 'utf8' },
).trim());
await go(BASE + '/#/games');
await waitFor(`document.querySelectorAll('.dd-grow').length === 50 && document.querySelector('.dd-glist li.dd-growwrap[data-game-id="${multiIds[0]}"] .dd-badge')?.textContent === 'Analyzing · 40%'`, 15000);
await ev(`
  window.__multiOrigFetch = window.fetch;
  window.__multiUrls = [];
  window.fetch = function (url, opts) {
    window.__multiUrls.push({ path: String(url).replace(location.origin, ''), method: (opts && opts.method) || 'GET' });
    return window.__multiOrigFetch.apply(this, arguments);
  };
  return true;
`);
execFileSync(
  PYTHON[0],
  [
    ...PYTHON.slice(1),
    '-c',
    'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute("UPDATE processing SET progress = 0.62 WHERE game_id = ?", (int(sys.argv[2]),)); c.commit(); c.close()',
    DB_PATH,
    String(multiIds[0]),
  ],
  { stdio: 'ignore' },
);
const multiUpdated = await waitFor(`(document.querySelector('.dd-glist li.dd-growwrap[data-game-id="${multiIds[0]}"] .dd-badge')?.textContent || '') === 'Analyzing · 62%' && window.__hsNet().active === 0`, 10000);
s = await ev(`return { urls: window.__multiUrls.slice(), timers: window.__hsGamesPollTimers(), rows: document.querySelectorAll('.dd-grow').length };`);
check(multiUpdated && s.urls.length >= 1 && s.urls.every((u) => u.method === 'GET' && u.path === '/api/games/overview') && s.timers === 1,
  'Many active games poll one overview request instead of per-game analysis fan-out', s);
await ev(`window.fetch = window.__multiOrigFetch; return true;`);
execFileSync(
  PYTHON[0],
  [
    ...PYTHON.slice(1),
    '-c',
    'import json, sqlite3, sys; c = sqlite3.connect(sys.argv[1]); ids = json.loads(sys.argv[2]); '
      + 'c.executemany("DELETE FROM processing WHERE game_id = ?", [(gid,) for gid in ids]); '
      + 'c.executemany("UPDATE games SET status = \'created\' WHERE id = ?", [(gid,) for gid in ids]); c.commit(); c.close()',
    DB_PATH,
    JSON.stringify(multiIds),
  ],
  { stdio: 'ignore' },
);

dbState('clear');

console.log('\nGames poll errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL GAMES POLL CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
