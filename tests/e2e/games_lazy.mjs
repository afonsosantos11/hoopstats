// Browser checks for lazy Games initial render: game pagination and collapsed large rosters.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, DB_PATH, PYTHON_JSON, SHOTS_DIR).
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { BASE, ev, go, check, waitFor, idle, errors, getFails, shutdown, DB_PATH, PYTHON, dbState } from './harness.mjs';

const SEED_BIG = fileURLToPath(new URL('./seed_big.py', import.meta.url));
const API_JSON = { 'Content-Type': 'application/json' };
const PYGAME = `
import sqlite3, sys
db, gid, mode = sys.argv[1], int(sys.argv[2]), sys.argv[3]
conn = sqlite3.connect(db)
conn.execute("PRAGMA busy_timeout = 5000")
with conn:
    if mode == 'running':
        conn.execute("INSERT OR REPLACE INTO processing (game_id, kind, stage, status, progress, error, updated_at) VALUES (?, 'full', 'tracking', 'running', 0.4, NULL, datetime('now'))", (gid,))
        conn.execute("UPDATE games SET status = 'processing' WHERE id = ?", (gid,))
    elif mode == 'done':
        conn.execute("INSERT OR REPLACE INTO processing (game_id, kind, stage, status, progress, error, updated_at) VALUES (?, 'full', 'done', 'done', 1.0, NULL, datetime('now'))", (gid,))
        conn.execute("UPDATE games SET status = 'ready' WHERE id = ?", (gid,))
    else:
        conn.execute("DELETE FROM processing WHERE game_id = ?", (gid,))
        conn.execute("UPDATE games SET status = 'ready' WHERE id = ?", (gid,))
conn.close()
`;
function setProcessing(gameId, mode) {
  const id = Number(gameId);
  if (!Number.isSafeInteger(id) || id < 0) throw new Error('invalid game id');
  const safeMode = mode === 'running' || mode === 'done' ? mode : 'reset';
  execFileSync(PYTHON[0], [...PYTHON.slice(1), '-c', PYGAME, DB_PATH, String(id), safeMode]); // NOSONAR: test helper, validated integer id and fixed mode
}
async function api(path, opts) {
  const res = await fetch(BASE + '/api' + path, opts);
  if (!res.ok) throw new Error('API ' + res.status + ' ' + path);
  const text = await res.text();
  return text ? JSON.parse(text) : null;
}
async function goGames(minRows = 1) {
  await go(BASE + '/#/games');
  const ok = await waitFor(`location.hash === '#/games' && document.getElementById('app').dataset.paintedView === 'games' && document.getElementById('app').dataset.paintedGame === '' && document.querySelectorAll('.dd-grow').length >= ${minRows} && window.__hsNet().active === 0`);
  if (ok) await ev(`window.confirm = () => true; return true;`);
  return ok;
}
async function parity() {
  return await ev(`
    const inc = document.getElementById('app').innerHTML;
    HSApp.paint();
    const full = document.getElementById('app').innerHTML;
    let diff = -1;
    if (inc !== full) {
      for (let i = 0; i < Math.min(inc.length, full.length); i++) { if (inc[i] !== full[i]) { diff = i; break; } }
      if (diff < 0) diff = Math.min(inc.length, full.length);
    }
    return { equal: inc === full, diff, incSnippet: diff >= 0 ? inc.slice(Math.max(0, diff - 80), diff + 160) : '', fullSnippet: diff >= 0 ? full.slice(Math.max(0, diff - 80), diff + 160) : '' };
  `);
}
async function trackFetch() {
  await ev(`
    window.__lazyUrls = [];
    if (!window.__lazyOrigFetch) window.__lazyOrigFetch = window.fetch;
    window.fetch = function (url, opts) {
      window.__lazyUrls.push({ path: String(url).replace(location.origin, ''), method: (opts && opts.method) || 'GET' });
      return window.__lazyOrigFetch.apply(this, arguments);
    };
    return true;
  `);
}
async function takeUrls() {
  return await ev(`const u = window.__lazyUrls.slice(); window.__lazyUrls = []; return u;`);
}

try {
  // ---------- small fixture: exact unchanged markup and behavior ----------
  console.log('=== Small fixture parity ===');
  if (!(await goGames())) throw new Error('small Games view did not render');
  let s = await ev(`
    const root = document.getElementById('app');
    const state = HSApp.state;
    const rows = [...document.querySelectorAll('.dd-glist > li.dd-growwrap')];
    const expected = [...state.games].sort((a, b) => b.id - a.id).map((g) => String(g.id));
    const chips = document.querySelectorAll('.dd-rosterc [data-player-id]');
    const expectedPlayers = state.teams.reduce((n, t) => n + (t.players || []).length, 0);
    const out = {
      totalGames: state.games.length,
      rows: rows.length,
      idsMatch: rows.length === expected.length && rows.every((r, i) => r.dataset.gameId === expected[i]),
      deletes: document.querySelectorAll('.dd-glist [data-act="delete-game"]').length,
      hasMore: !!document.querySelector('[data-games-more]') || !!document.querySelector('[data-act="games-show-more"]'),
      teams: document.querySelectorAll('.dd-teamblock').length,
      expectedTeams: state.teams.length,
      chips: chips.length,
      expectedPlayers,
      collapsed: document.querySelectorAll('.dd-rostercollapsed').length,
      toggles: document.querySelectorAll('[data-act="roster-toggle"]').length,
      expandedAttrs: document.querySelectorAll('.dd-rosterc[data-roster-expanded]').length,
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  check(s.totalGames > 0 && s.totalGames <= 50 && s.rows === s.totalGames && s.idsMatch && s.deletes === s.rows && !s.hasMore, 'Small fixture: all games render in order with delete controls and no pager', s);
  check(s.teams === s.expectedTeams && s.chips === s.expectedPlayers && s.collapsed === 0 && s.toggles === 0 && s.expandedAttrs === 0 && s.parity, 'Small fixture: all players render inline with no collapse controls or markup changes', s);

  // ---------- roster collapse threshold at 20 players (incremental add at 20 -> 21) ----------
  console.log('=== Roster collapse threshold ===');
  const thresholdTeamId = await ev(`
    const existing = (await (await fetch('/api/teams')).json()).filter((t) => t.name === 'Lazy Threshold Team');
    for (const t of existing) await fetch('/api/teams/' + t.id, { method: 'DELETE' });
    const t = await (await fetch('/api/teams', { method: 'POST', headers: ${JSON.stringify(API_JSON)}, body: JSON.stringify({ name: 'Lazy Threshold Team' }) })).json();
    for (let i = 1; i <= 20; i++) {
      await fetch('/api/teams/' + t.id + '/players', { method: 'POST', headers: ${JSON.stringify(API_JSON)}, body: JSON.stringify({ name: 'Threshold Player ' + i, number: String(i) }) });
    }
    return t.id;
  `);
  if (!(await goGames())) throw new Error('Games view did not render with threshold team');
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${thresholdTeamId}"]');
    return {
      chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length,
      collapsed: !!block.querySelector('.dd-rostercollapsed'),
      toggles: block.querySelectorAll('[data-act="roster-toggle"]').length,
      count: block.querySelector('.dd-teamname small').textContent,
    };
  `);
  check(s.chips === 20 && !s.collapsed && s.toggles === 0 && s.count === '20 players', 'Team with exactly 20 players renders the normal inline roster', s);

  await trackFetch();
  await ev(`const f = document.querySelector('form[data-form="add-player"][data-team="${thresholdTeamId}"]'); f.querySelector('[name="name"]').value = 'Threshold Player 21'; f.querySelector('[name="number"]').value = '21'; f.querySelector('button[type="submit"]').click(); return true;`);
  await idle();
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${thresholdTeamId}"]');
    const btn = block.querySelector('[data-act="roster-toggle"]');
    const out = {
      chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length,
      collapsed: !!block.querySelector('.dd-rostercollapsed'),
      summary: block.querySelector('.dd-rostercollapsed .none') && block.querySelector('.dd-rostercollapsed .none').textContent,
      count: block.querySelector('.dd-teamname small').textContent,
      button: btn && btn.textContent,
      expanded: btn && btn.getAttribute('aria-expanded'),
      aria: btn && btn.getAttribute('aria-label'),
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  let urls = await takeUrls();
  check(s.chips === 0 && s.collapsed && /^21 players ·$/.test(s.summary.trim()) && s.count === '21 players' && s.button === 'Show roster' && s.expanded === 'false' && /Show roster for Lazy Threshold Team \(21 players\)/.test(s.aria || '') && s.parity, 'Adding the 21st player incrementally collapses that roster with count, aria and exact parity', s);
  check(urls.length === 1 && urls[0].method === 'POST' && urls[0].path === '/api/teams/' + thresholdTeamId + '/players', 'Add player at threshold sends only the POST request', urls);

  await ev(`window.__lazyUrls = []; const block = document.querySelector('.dd-teamblock[data-team-id="${thresholdTeamId}"]'); window.__blockRef = block; window.__otherBlock = document.querySelector('.dd-teamblock:not([data-team-id="${thresholdTeamId}"])'); window.__glistRef = document.querySelector('.dd-glist'); block.querySelector('[data-act="roster-toggle"]').click(); return true;`);
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${thresholdTeamId}"]');
    const btn = block.querySelector('[data-act="roster-toggle"]');
    const out = {
      chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length,
      expanded: block.querySelector('.dd-rosterc').hasAttribute('data-roster-expanded'),
      button: btn && btn.textContent,
      aria: btn && btn.getAttribute('aria-expanded'),
      focus: document.activeElement === btn,
      sameBlock: window.__blockRef === block,
      otherKept: window.__otherBlock === document.querySelector('.dd-teamblock:not([data-team-id="${thresholdTeamId}"])'),
      glistKept: window.__glistRef === document.querySelector('.dd-glist'),
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  urls = await takeUrls();
  check(s.chips === 21 && s.expanded && s.button === 'Hide roster' && s.aria === 'true' && s.focus && s.sameBlock && s.otherKept && s.glistKept && s.parity && urls.length === 0, 'Show roster replaces only that team roster in place, keeps focus and parity', { ...s, urls });

  await ev(`const block = document.querySelector('.dd-teamblock[data-team-id="${thresholdTeamId}"]'); block.querySelector('[data-act="roster-toggle"]').click(); return true;`);
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${thresholdTeamId}"]');
    const btn = block.querySelector('[data-act="roster-toggle"]');
    const out = { chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length, collapsed: !!block.querySelector('.dd-rostercollapsed'), button: btn && btn.textContent, aria: btn && btn.getAttribute('aria-expanded'), focus: document.activeElement === btn };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  check(s.chips === 0 && s.collapsed && s.button === 'Show roster' && s.aria === 'false' && s.focus && s.parity, 'Hide roster collapses it again in place with focus and parity', s);

  await api('/teams/' + thresholdTeamId, { method: 'DELETE' });

  // ---------- games pagination threshold at 50 games ----------
  console.log('=== Games pagination threshold ===');
  const seedTeams = await api('/teams');
  const homeId = seedTeams[0].id;
  const awayId = seedTeams[1].id;
  const existingGames = await api('/games');
  const tempGameIds = [];
  for (let i = existingGames.length; i < 50; i++) {
    const g = await api('/games', { method: 'POST', headers: API_JSON, body: JSON.stringify({ title: 'Lazy Threshold Game ' + (i + 1), home_team_id: homeId, away_team_id: awayId }) });
    tempGameIds.push(g.id);
  }
  if (!(await goGames(50))) throw new Error('50-game Games view did not render');
  s = await ev(`
    const rows = document.querySelectorAll('.dd-glist > li.dd-growwrap').length;
    return { rows, total: HSApp.state.games.length, pager: !!document.querySelector('[data-games-more]'), button: !!document.querySelector('[data-act="games-show-more"]') };
  `);
  check(s.total === 50 && s.rows === 50 && !s.pager && !s.button, '50 games render all rows with no show-more controls', s);

  const extraGame = await api('/games', { method: 'POST', headers: API_JSON, body: JSON.stringify({ title: 'Lazy Threshold Game 51', home_team_id: homeId, away_team_id: awayId }) });
  tempGameIds.push(extraGame.id);
  if (!(await goGames(50))) throw new Error('51-game Games view did not render');
  await trackFetch();
  s = await ev(`
    const rows = [...document.querySelectorAll('.dd-glist > li.dd-growwrap')];
    window.__firstRow = rows[0];
    const btn = document.querySelector('[data-act="games-show-more"]');
    const pager = document.querySelector('[data-games-more]');
    const before = { rows: rows.length, firstId: rows[0].dataset.gameId, lastId: rows[rows.length - 1].dataset.gameId, pager: pager && pager.textContent, button: btn && btn.textContent, aria: btn && btn.getAttribute('aria-label') };
    window.__lazyUrls = [];
    btn.click();
    return true;
  `);
  s = await ev(`
    const rows = [...document.querySelectorAll('.dd-glist > li.dd-growwrap')];
    const expected = [...HSApp.state.games].sort((a, b) => b.id - a.id);
    const out = {
      rows: rows.length,
      firstKept: window.__firstRow === rows[0],
      idsMatch: rows.length === expected.length && rows.every((r, i) => r.dataset.gameId === String(expected[i].id)),
      deletes: document.querySelectorAll('.dd-glist [data-act="delete-game"]').length,
      pager: document.querySelector('[data-games-more]') && document.querySelector('[data-games-more]').textContent,
      button: !!document.querySelector('[data-act="games-show-more"]'),
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  urls = await takeUrls();
  check(s.rows === 51 && s.firstKept && s.idsMatch && s.deletes === 51 && /Showing all 51 games/.test(s.pager || '') && !s.button && s.parity && urls.length === 0, 'Show 50 more appends the 51st game in order in place and shows the all-games count', { ...s, urls });

  for (const id of tempGameIds) await api('/games/' + id, { method: 'DELETE' });
  if (!(await goGames())) throw new Error('Games view did not render after threshold cleanup');
  s = await ev(`return { total: HSApp.state.games.length, rows: document.querySelectorAll('.dd-grow').length, pager: !!document.querySelector('[data-games-more]') };`);
  check(s.total === 1 && s.rows === 1 && !s.pager, 'Cleaning up threshold games restores the small unpaginated view', s);
  check(errors.length === 0, 'Small fixture and threshold checks produce no console errors', errors.slice(0, 6));

  // ---------- large fixture ----------
  console.log('=== Large fixture lazy Games ===');
  const teamsBeforeBig = await api('/teams');
  if (!teamsBeforeBig.some((t) => t.name === 'Big Team 01')) execFileSync(PYTHON[0], [...PYTHON.slice(1), SEED_BIG, DB_PATH]);
  if (!(await goGames(50))) throw new Error('big Games view did not render 50 rows');
  const readyBig = await waitFor(`document.querySelectorAll('.dd-grow').length === 50 && document.querySelectorAll('.dd-teamblock').length >= 30 && document.querySelectorAll('.dd-rostercollapsed').length >= 30 && document.querySelectorAll('[data-act="roster-toggle"]').length >= 30`);
  check(readyBig, 'Big fixture starts paginated at 50 games with all large rosters collapsed');

  s = await ev(`
    const teams = HSApp.state.teams;
    const totalPlayers = teams.reduce((n, t) => n + (t.players || []).length, 0);
    const large = teams.filter((t) => (t.players || []).length > 20);
    const small = teams.filter((t) => (t.players || []).length <= 20);
    const largeTeams = large.length;
    const smallPlayers = small.reduce((n, t) => n + (t.players || []).length, 0);
    const largePlayers = large.reduce((n, t) => n + (t.players || []).length, 0);
    return {
      totalGames: HSApp.state.games.length,
      totalPlayers,
      largeTeams,
      smallPlayers,
      largePlayers,
      rows: document.querySelectorAll('.dd-glist > li.dd-growwrap').length,
      chips: document.querySelectorAll('.dd-rosterc [data-player-id]').length,
      collapsed: document.querySelectorAll('.dd-rostercollapsed').length,
      pager: document.querySelector('[data-games-more]') && document.querySelector('[data-games-more]').textContent,
      nodes: document.querySelectorAll('*').length,
      appHtml: document.getElementById('app').innerHTML.length,
    };
  `);
  check(s.totalGames >= 500 && s.totalPlayers >= 1000 && s.rows === 50 && s.chips === s.smallPlayers && s.largePlayers >= 1000 && s.collapsed === s.largeTeams && /Showing 50 of \d+ games/.test(s.pager || ''), 'Big fixture renders 50 game rows and only small-team player chips up front', s);
  check(s.nodes < 6000 && s.appHtml < 350000, 'Big fixture DOM nodes and HTML stay within the reduced initial budget', { nodes: s.nodes, appHtml: s.appHtml });
  const totalBigGames = s.totalGames;
  const totalBigPlayers = s.totalPlayers;
  s = await ev(`
    const originalTeams = HSApp.state.teams;
    let playerReads = 0;
    const probeTeam = {
      id: 999999,
      name: 'Lazy Probe Team',
      players: Array.from({ length: 21 }, (_, i) => {
        const player = { id: 900000 + i, team_id: 999999, number: String(i + 1) };
        Object.defineProperty(player, 'name', { enumerable: true, get() { playerReads++; return 'Lazy Probe ' + i; } });
        return player;
      }),
    };
    HSApp.setTeams([probeTeam]);
    HSApp.paint();
    const collapsed = !!document.querySelector('.dd-teamblock[data-team-id="999999"] .dd-rostercollapsed');
    HSApp.setTeams(originalTeams);
    HSApp.paint();
    return { collapsed, playerReads };
  `);
  check(s.collapsed && s.playerReads === 0, 'Collapsed large roster skips rendering player rows', s);
  // all games reachable, focus kept, existing rows preserved, full render resets the window
  await trackFetch();
  await ev(`const rows = [...document.querySelectorAll('.dd-glist > li.dd-growwrap')]; window.__firstBigRow = rows[0]; window.__lazyUrls = []; document.querySelector('[data-act="games-show-more"]').click(); return true;`);
  s = await ev(`
    const rows = [...document.querySelectorAll('.dd-glist > li.dd-growwrap')];
    const btn = document.querySelector('[data-act="games-show-more"]');
    return {
      rows: rows.length,
      firstKept: window.__firstBigRow === rows[0],
      pager: document.querySelector('[data-games-more]') && document.querySelector('[data-games-more]').textContent,
      focus: !!btn && document.activeElement === btn,
      expanded: HSApp.state.gamesVisible,
    };
  `);
  urls = await takeUrls();
  check(s.rows === 100 && s.firstKept && /Showing 100 of \d+ games/.test(s.pager || '') && s.focus && s.expanded === 100 && urls.length === 0, 'First Show 50 more appends in place, keeps focus and sends no requests', { ...s, urls });
  await ev(`while (document.querySelector('[data-act="games-show-more"]')) document.querySelector('[data-act="games-show-more"]').click(); return true;`);
  s = await ev(`
    const rows = [...document.querySelectorAll('.dd-glist > li.dd-growwrap')];
    const expected = [...HSApp.state.games].sort((a, b) => b.id - a.id);
    const ids = rows.map((r) => r.dataset.gameId);
    return {
      rows: rows.length,
      idsMatch: rows.length === expected.length && ids.every((id, i) => id === String(expected[i].id)),
      unique: new Set(ids).size,
      deletes: document.querySelectorAll('.dd-glist [data-act="delete-game"]').length,
      pager: document.querySelector('[data-games-more]') && document.querySelector('[data-games-more]').textContent,
      button: !!document.querySelector('[data-act="games-show-more"]'),
    };
  `);
  check(s.rows === totalBigGames && s.idsMatch && s.unique === totalBigGames && s.deletes === totalBigGames && /Showing all \d+ games/.test(s.pager || '') && !s.button, 'Repeated Show 50 more reaches every game in order with delete controls', s);

  if (!(await goGames(50))) throw new Error('big Games view did not reset after full render');
  s = await ev(`return { rows: document.querySelectorAll('.dd-grow').length, visible: HSApp.state.gamesVisible, button: document.querySelector('[data-act="games-show-more"]') && document.querySelector('[data-act="games-show-more"]').textContent };`);
  check(s.rows === 50 && s.visible === 50 && s.button === 'Show 50 more', 'Full render resets the visible game window to 50', s);

  // all players reachable via Show roster / Hide roster
  const bigTeam1 = await ev(`const t = HSApp.state.teams.find((x) => x.name === 'Big Team 01'); return { id: t.id, count: t.players.length, first: t.players[0].name, last: t.players[t.players.length - 1].name };`);
  await trackFetch();
  await ev(`const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]'); window.__otherTeam = document.querySelector('.dd-teamblock:not([data-team-id="${bigTeam1.id}"])'); window.__glist = document.querySelector('.dd-glist'); window.__lazyUrls = []; block.querySelector('[data-act="roster-toggle"]').click(); return true;`);
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]');
    const btn = block.querySelector('[data-act="roster-toggle"]');
    const chips = [...block.querySelectorAll('.dd-rosterc [data-player-id]')];
    const out = {
      chips: chips.length,
      names: chips.map((c) => c.textContent),
      expanded: block.querySelector('.dd-rosterc').hasAttribute('data-roster-expanded'),
      button: btn && btn.textContent,
      aria: btn && btn.getAttribute('aria-expanded'),
      focus: document.activeElement === btn,
      otherKept: window.__otherTeam === document.querySelector('.dd-teamblock:not([data-team-id="${bigTeam1.id}"])'),
      glistKept: window.__glist === document.querySelector('.dd-glist'),
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  urls = await takeUrls();
  check(s.chips === bigTeam1.count && s.names.some((n) => n.includes(bigTeam1.first)) && s.names.some((n) => n.includes(bigTeam1.last)) && s.expanded && s.button === 'Hide roster' && s.aria === 'true' && s.focus && s.otherKept && s.glistKept && s.parity && urls.length === 0, 'Show roster exposes every player of a large team locally with focus and parity', { ...s, names: s.chips, urls });

  await ev(`const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]'); block.querySelector('[data-act="roster-toggle"]').click(); return true;`);
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]');
    const btn = block.querySelector('[data-act="roster-toggle"]');
    const out = { chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length, collapsed: !!block.querySelector('.dd-rostercollapsed'), button: btn && btn.textContent, aria: btn && btn.getAttribute('aria-expanded'), focus: document.activeElement === btn };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  check(s.chips === 0 && s.collapsed && s.button === 'Show roster' && s.aria === 'false' && s.focus && s.parity, 'Hide roster collapses a large team again locally with focus and parity', s);

  await ev(`for (const id of HSApp.state.teams.filter((t) => (t.players || []).length > 20).map((t) => t.id)) { const b = document.querySelector('.dd-teamblock[data-team-id="' + id + '"] [data-act="roster-toggle"]'); if (b && b.getAttribute('aria-expanded') === 'false') b.click(); } return true;`);
  s = await ev(`
    const chips = [...document.querySelectorAll('.dd-rosterc [data-player-id]')];
    const expected = new Set();
    for (const t of HSApp.state.teams) for (const p of (t.players || [])) expected.add(String(p.id));
    return { chips: chips.length, unique: new Set(chips.map((c) => c.dataset.playerId)).size, totalPlayers: HSApp.state.teams.reduce((n, t) => n + (t.players || []).length, 0), collapsed: document.querySelectorAll('.dd-rostercollapsed').length, expectedPlayers: expected.size };
  `);
  check(s.chips === totalBigPlayers && s.unique === totalBigPlayers && s.expectedPlayers === totalBigPlayers && s.collapsed === 0, 'Expanding every large roster makes all players reachable', s);
  await ev(`for (const id of HSApp.state.teams.filter((t) => (t.players || []).length > 20).map((t) => t.id)) { const b = document.querySelector('.dd-teamblock[data-team-id="' + id + '"] [data-act="roster-toggle"]'); if (b && b.getAttribute('aria-expanded') === 'true') b.click(); } return true;`);
  s = await ev(`
    const teams = HSApp.state.teams;
    return {
      chips: document.querySelectorAll('.dd-rosterc [data-player-id]').length,
      smallPlayers: teams.filter((t) => (t.players || []).length <= 20).reduce((n, t) => n + (t.players || []).length, 0),
      collapsed: document.querySelectorAll('.dd-rostercollapsed').length,
      large: teams.filter((t) => (t.players || []).length > 20).length,
    };
  `);
  check(s.chips === s.smallPlayers && s.collapsed === s.large && s.large >= 30, 'Hiding every large roster returns to the compact collapsed state', s);

  // Editing a player expands a collapsed large roster and cancellation restores the collapsed state.
  const edgePlayerId = await ev(`return HSApp.state.teams.find((t) => t.id === ${bigTeam1.id}).players[0].id;`);
  await ev(`HSApp.state.rosterEditId = ${edgePlayerId}; HSApp.paintGamesPlayerEditor(${edgePlayerId}); return true;`);
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]');
    const out = {
      expanded: block.querySelector('.dd-rosterc').hasAttribute('data-roster-expanded'),
      form: !!block.querySelector('form[data-form="edit-player"]'),
      chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length,
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  check(s.expanded && s.form && s.chips === bigTeam1.count - 1 && s.parity, 'Editing a player expands a collapsed large roster and stays expanded on repaint', s);
  await ev(`document.querySelector('[data-act="edit-player-cancel"]').click(); return true;`);
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]');
    const btn = block.querySelector('[data-act="roster-toggle"]');
    const out = { chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length, collapsed: !!block.querySelector('.dd-rostercollapsed'), form: !!document.querySelector('form[data-form="edit-player"]'), button: btn && btn.textContent, focus: document.activeElement === btn };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  check(s.chips === 0 && s.collapsed && !s.form && s.button === 'Show roster' && s.focus && s.parity, 'Cancelling an edit on a collapsed large roster restores the collapsed markup', s);

  // ---------- mutations on collapsed/expanded/large rosters and hidden game rows ----------
  console.log('=== Large fixture mutations ===');
  await trackFetch();
  await ev(`const f = document.querySelector('form[data-form="add-player"][data-team="${bigTeam1.id}"]'); f.querySelector('[name="name"]').value = 'Lazy Big Rookie'; f.querySelector('[name="number"]').value = '77'; f.querySelector('button[type="submit"]').click(); return true;`);
  await idle();
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]');
    const btn = block.querySelector('[data-act="roster-toggle"]');
    const team = HSApp.state.teams.find((t) => t.id === ${bigTeam1.id});
    const added = team.players.find((p) => p.name === 'Lazy Big Rookie');
    const out = {
      addedId: added && added.id,
      count: block.querySelector('.dd-teamname small').textContent,
      chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length,
      collapsed: !!block.querySelector('.dd-rostercollapsed'),
      summary: block.querySelector('.dd-rostercollapsed .none') && block.querySelector('.dd-rostercollapsed .none').textContent,
      button: btn && btn.textContent,
      aria: btn && btn.getAttribute('aria-label'),
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  urls = await takeUrls();
  check(s.addedId && s.count === '37 players' && s.chips === 0 && s.collapsed && /^37 players ·$/.test((s.summary || '').trim()) && s.button === 'Show roster' && /37 players/.test(s.aria || '') && s.parity, 'Adding a player to a collapsed large roster updates count/aria and keeps it collapsed', { ...s, urls });
  check(urls.length === 1 && urls[0].method === 'POST' && urls[0].path === '/api/teams/' + bigTeam1.id + '/players', 'Collapsed add-player sends only the POST request', urls);
  const rookieId = s.addedId;

  await ev(`const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]'); block.querySelector('[data-act="roster-toggle"]').click(); return true;`);
  s = await ev(`const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]'); return { chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length, hasRookie: /#77 Lazy Big Rookie/.test(block.querySelector('.dd-rosterc').textContent) };`);
  check(s.chips === 37 && s.hasRookie, 'Expanding after add shows the new player in the full roster', s);

  await ev(`document.querySelector('[aria-label="Edit Lazy Big Rookie"]').click(); return true;`);
  s = await ev(`
    const f = document.querySelector('form[data-form="edit-player"]');
    const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]');
    const out = { open: !!f, name: f && f.querySelector('[name="name"]').value, number: f && f.querySelector('[name="number"]').value };
    const inc = document.getElementById('app').innerHTML;
    HSApp.paint();
    const after = document.querySelector('form[data-form="edit-player"]');
    out.repaintKeeps = !!after && after.querySelector('[name="name"]').value === 'Lazy Big Rookie';
    out.repaintExpanded = block === document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]') ? true : !!document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"] .dd-rosterc[data-roster-expanded]');
    out.parity = inc === document.getElementById('app').innerHTML;
    return out;
  `);
  check(s.open && s.name === 'Lazy Big Rookie' && s.number === '77' && s.repaintKeeps && s.repaintExpanded && s.parity, 'Edit-player form opens on a large expanded roster and survives a full repaint in place', s);

  await trackFetch();
  await ev(`const f = document.querySelector('form[data-form="edit-player"]'); f.querySelector('[name="name"]').value = 'Lazy Big Edited'; f.querySelector('[name="number"]').value = '88'; f.querySelector('button[type="submit"]').click(); return true;`);
  await idle();
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]');
    const out = {
      form: !!document.querySelector('form[data-form="edit-player"]'),
      chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length,
      hasEdited: /#88 Lazy Big Edited/.test(block.querySelector('.dd-rosterc').textContent),
      expanded: block.querySelector('.dd-rosterc').hasAttribute('data-roster-expanded'),
      button: block.querySelector('[data-act="roster-toggle"]').textContent,
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  urls = await takeUrls();
  check(!s.form && s.chips === 37 && s.hasEdited && s.expanded && s.button === 'Hide roster' && s.parity, 'Submitting an edit on a large roster replaces the form with the updated chip', { ...s, urls });
  check(urls.length === 1 && urls[0].method === 'PATCH' && urls[0].path === '/api/players/' + rookieId, 'Large-roster edit-player sends only PATCH /api/players/{id}', urls);

  await trackFetch();
  await ev(`document.querySelector('[aria-label="Remove Lazy Big Edited from Big Team 01"]').click(); return true;`);
  await idle();
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]');
    const out = {
      count: block.querySelector('.dd-teamname small').textContent,
      chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length,
      hasEdited: /Lazy Big Edited/.test(block.textContent),
      expanded: block.querySelector('.dd-rosterc').hasAttribute('data-roster-expanded'),
      button: block.querySelector('[data-act="roster-toggle"]').textContent,
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  urls = await takeUrls();
  check(s.count === '36 players' && s.chips === 36 && !s.hasEdited && s.expanded && s.button === 'Hide roster' && s.parity, 'Deleting a player from an expanded large roster removes one chip and updates the count', { ...s, urls });
  check(urls.length === 1 && urls[0].method === 'DELETE' && urls[0].path === '/api/players/' + rookieId, 'Large-roster delete-player sends only DELETE /api/players/{id}', urls);
  await ev(`const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]'); block.querySelector('[data-act="roster-toggle"]').click(); return true;`);

  const renameTeam = await ev(`const t = HSApp.state.teams.find((x) => x.name === 'Big Team 04'); return { id: t.id, games: HSApp.state.games.filter((g) => g.home_team_id === t.id || g.away_team_id === t.id).length };`);
  await trackFetch();
  await ev(`const f = document.querySelector('form[data-form="rename-team"][data-id="${renameTeam.id}"]'); f.querySelector('input[name="name"]').value = 'Lazy Renamed Big Team'; f.querySelector('button[type="submit"]').click(); return true;`);
  await idle();
  s = await ev(`
    const rows = [...document.querySelectorAll('.dd-glist > li.dd-growwrap')];
    const visibleIds = new Set(rows.map((r) => Number(r.dataset.gameId)));
    const affectedVisible = HSApp.state.games.filter((g) => (g.home_team_id === ${renameTeam.id} || g.away_team_id === ${renameTeam.id}) && visibleIds.has(g.id)).length;
    const out = {
      rows: rows.length,
      renamedVisible: rows.filter((li) => /Lazy Renamed Big Team/.test(li.textContent)).length,
      affectedVisible,
      pager: document.querySelector('[data-games-more]') && document.querySelector('[data-games-more]').textContent,
      stateName: HSApp.teamOf(${renameTeam.id}).name,
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  urls = await takeUrls();
  check(s.rows === 50 && s.renamedVisible === s.affectedVisible && s.affectedVisible > 0 && s.stateName === 'Lazy Renamed Big Team' && /Showing 50 of \d+ games/.test(s.pager || '') && s.parity, 'Renaming a large-account team updates visible game rows and keeps the 50-game window', { ...s, urls });
  check(urls.length === 1 && urls[0].method === 'PATCH' && urls[0].path === '/api/teams/' + renameTeam.id, 'Large-team rename sends only PATCH /api/teams/{id}', urls);
  await ev(`while (document.querySelector('[data-act="games-show-more"]')) document.querySelector('[data-act="games-show-more"]').click(); return true;`);
  s = await ev(`
    const renamed = [...document.querySelectorAll('.dd-grow')].filter((a) => /Lazy Renamed Big Team/.test(a.textContent)).length;
    return { renamed, affected: ${renameTeam.games} };
  `);
  check(s.renamed === s.affected && s.affected > 0, 'Hidden game rows use the renamed team state when revealed by Show more', s);
  await ev(`const f = document.querySelector('form[data-form="rename-team"][data-id="${renameTeam.id}"]'); f.querySelector('input[name="name"]').value = 'Big Team 04'; f.querySelector('button[type="submit"]').click(); return true;`);
  await idle();
  s = await ev(`
    const out = { rows: document.querySelectorAll('.dd-grow').length, renamed: [...document.querySelectorAll('.dd-grow')].filter((a) => /Lazy Renamed Big Team/.test(a.textContent)).length, stateName: HSApp.teamOf(${renameTeam.id}).name };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  check(s.renamed === 0 && s.stateName === 'Big Team 04' && s.rows === totalBigGames && s.parity, 'Renaming the team back restores every visible game row', s);

  // ---------- deleting a game on a paginated account ----------
  console.log('=== Games delete with pagination ===');
  const deleteGame = await api('/games', { method: 'POST', headers: API_JSON, body: JSON.stringify({ title: 'Lazy Delete Game', home_team_id: bigTeam1.id, away_team_id: renameTeam.id }) });
  if (!(await goGames(50))) throw new Error('big Games view did not render before delete check');
  await ev(`window.__lazyUrls = []; document.querySelector('[aria-label="Delete game Lazy Delete Game"]').click(); return true;`);
  const deleted = await waitFor(`!document.querySelector('[aria-label="Delete game Lazy Delete Game"]') && HSApp.state.games.length === ${totalBigGames} && document.querySelectorAll('.dd-grow').length === 50 && window.__hsNet().active === 0`, 10000);
  s = await ev(`
    const apiGames = await (await fetch('/api/games')).json();
    return { rows: document.querySelectorAll('.dd-grow').length, pager: document.querySelector('[data-games-more]') && document.querySelector('[data-games-more]').textContent, apiHas: apiGames.some((g) => g.title === 'Lazy Delete Game'), stateHas: HSApp.state.games.some((g) => g.id === ${deleteGame.id}) };
  `);
  check(deleted && s.rows === 50 && s.apiHas === false && s.stateHas === false && /Showing 50 of \d+ games/.test(s.pager || ''), 'Deleting a game on a paginated account updates counts and resets to the 50-game window', s);

  // ---------- polling updates visible and hidden summaries without changing pagination ----------
  console.log('=== Games polling with pagination ===');
  if (!(await goGames(50))) throw new Error('big Games view did not render before polling checks');
  const pollGame = await api('/games', { method: 'POST', headers: API_JSON, body: JSON.stringify({ title: 'Lazy Poll Game', home_team_id: bigTeam1.id, away_team_id: renameTeam.id }) });
  setProcessing(pollGame.id, 'running');
  dbState('running');
  try {
    if (!(await goGames(50))) throw new Error('big Games view did not render with running jobs');
    const runningShown = await waitFor(`!!document.querySelector('li.dd-growwrap[data-game-id="${pollGame.id}"] .dd-badge.processing') && HSApp.state.summaries[${pollGame.id}].status === 'running' && HSApp.state.summaries[1].status === 'running'`, 10000);
    s = await ev(`
      const row = document.querySelector('li.dd-growwrap[data-game-id="${pollGame.id}"]');
      return { runningShown: ${runningShown}, rows: document.querySelectorAll('.dd-grow').length, badge: row && row.querySelector('.dd-badge') && row.querySelector('.dd-badge').textContent, hiddenGame: !document.querySelector('li.dd-growwrap[data-game-id="1"]'), hiddenSummary: HSApp.state.summaries[1] && HSApp.state.summaries[1].status };
    `);
    check(s.runningShown && s.rows === 50 && /Analyzing · 40%/.test(s.badge || '') && s.hiddenGame && s.hiddenSummary === 'running' && s.hiddenGame, 'Running summaries appear on the visible new game while the older game stays outside the window', s);

    setProcessing(pollGame.id, 'done');
    dbState('done');
    const polled = await waitFor(`HSApp.state.summaries[${pollGame.id}].status === 'done' && HSApp.state.summaries[1].status === 'done' && /Ready/.test((document.querySelector('li.dd-growwrap[data-game-id="${pollGame.id}"] .dd-badge') || {}).textContent || '')`, 12000);
    s = await ev(`
      const row = document.querySelector('li.dd-growwrap[data-game-id="${pollGame.id}"]');
      return { polled: ${polled}, rows: document.querySelectorAll('.dd-grow').length, visibleWindow: HSApp.state.gamesVisible, badge: row && row.querySelector('.dd-badge') && row.querySelector('.dd-badge').textContent };
    `);
    check(s.polled && s.rows === 50 && s.visibleWindow === 50 && /Ready/.test(s.badge || ''), 'Polling updates the visible game badge and preserves the 50-game window', s);
    await ev(`while (document.querySelector('[data-act="games-show-more"]')) document.querySelector('[data-act="games-show-more"]').click(); return true;`);
    s = await ev(`
      const row = document.querySelector('li.dd-growwrap[data-game-id="1"]');
      return { row: !!row, badge: row && row.querySelector('.dd-badge') && row.querySelector('.dd-badge').textContent };
    `);
    check(s.row && /Ready/.test(s.badge || ''), 'Hidden game reveals the refreshed summary when shown later', s);
  } finally {
    try { await api('/games/' + pollGame.id, { method: 'DELETE' }); } catch (err) { /* best effort */ }
    try { setProcessing(pollGame.id, 'reset'); } catch (err) { /* game may be gone */ }
    dbState('reset');
  }

  // ---------- missing/stale DOM fallbacks ----------
  console.log('=== Fallback and stale DOM ===');
  if (!(await goGames(50))) throw new Error('big Games view did not render before fallback checks');
  await ev(`const more = document.querySelector('[data-games-more]'); if (more) more.remove(); window.__lazyUrls = []; HSApp.showMoreGames(); return true;`);
  s = await ev(`
    const rows = [...document.querySelectorAll('.dd-glist > li.dd-growwrap')];
    const expected = [...HSApp.state.games].sort((a, b) => b.id - a.id);
    return { rows: rows.length, idsMatch: rows.length === 100 && rows.every((r, i) => r.dataset.gameId === String(expected[i].id)), pager: document.querySelector('[data-games-more]') && document.querySelector('[data-games-more]').textContent, window: HSApp.state.gamesVisible };
  `);
  check(s.rows === 100 && s.idsMatch && /Showing 100 of \d+ games/.test(s.pager || '') && s.window === 100, 'Missing pager falls back to a full paint with the next game window', s);

  if (!(await goGames(50))) throw new Error('big Games view did not render before stale-list check');
  await ev(`const glist = document.querySelector('.dd-glist'); glist.insertBefore(glist.lastElementChild, glist.firstElementChild); document.querySelector('[data-act="games-show-more"]').click(); return true;`);
  s = await ev(`
    const rows = [...document.querySelectorAll('.dd-glist > li.dd-growwrap')];
    const expected = [...HSApp.state.games].sort((a, b) => b.id - a.id);
    return { rows: rows.length, idsMatch: rows.length === 100 && rows.every((r, i) => r.dataset.gameId === String(expected[i].id)), pager: document.querySelector('[data-games-more]') && document.querySelector('[data-games-more]').textContent };
  `);
  check(s.rows === 100 && s.idsMatch && /Showing 100 of \d+ games/.test(s.pager || ''), 'Stale game list order falls back to a full paint with sorted rows', s);

  if (!(await goGames(50))) throw new Error('big Games view did not render before missing-roster fallback');
  await ev(`const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]'); const roster = block.querySelector('.dd-rosterc'); if (roster) roster.remove(); HSApp.toggleTeamRoster(${bigTeam1.id}); return true;`);
  s = await ev(`
    const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]');
    const btn = block.querySelector('[data-act="roster-toggle"]');
    const out = {
      chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length,
      expanded: block.querySelector('.dd-rosterc').hasAttribute('data-roster-expanded'),
      button: btn && btn.textContent,
      rows: document.querySelectorAll('.dd-grow').length,
    };
    Object.assign(out, await (async () => {
      const inc = document.getElementById('app').innerHTML;
      HSApp.paint();
      return { parity: inc === document.getElementById('app').innerHTML };
    })());
    return out;
  `);
  check(s.chips === bigTeam1.count && s.expanded && s.button === 'Hide roster' && s.rows === 50 && s.parity, 'Missing roster DOM falls back to full paint and restores the toggled roster', s);
  await ev(`const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeam1.id}"]'); block.querySelector('[data-act="roster-toggle"]').click(); return true;`);
} catch (err) {
  console.error(err);
  check(false, 'games_lazy script ran to completion', String(err && err.stack || err));
}

console.log('\nGames lazy errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL GAMES LAZY CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
