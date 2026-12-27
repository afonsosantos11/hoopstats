// Browser regression checks for cached roster lookups and invalidation.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, DB_PATH, PYTHON, SHOTS_DIR).
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown } from './harness.mjs';

const TEMP_TEAM = 'Lookup Cache Temp';
const TEMP_RENAMED = 'Lookup Cache Renamed';

async function cleanupTempTeam() {
  try {
    const teams = await (await fetch(BASE + '/api/teams')).json();
    for (const t of teams) {
      if (t.name === TEMP_TEAM || t.name === TEMP_RENAMED) {
        await fetch(BASE + '/api/teams/' + t.id, { method: 'DELETE' });
      }
    }
  } catch (err) { /* best effort cleanup */ }
}

console.log('=== Roster lookup cache semantics ===');
await go(BASE + '/#/games');
let res = await ev(`
  const savedTeams = HSApp.state.teams;
  const t1 = { id: 901, name: 'Lookup One', players: [{ id: 9001, team_id: 901, name: 'Alpha', number: '1', extra: 'x' }] };
  const t2 = { id: 902, name: 'Lookup Two', players: [{ id: 9002, team_id: 902, name: 'Beta', number: '2' }] };
  const t1dup = { id: 901, name: 'Dup One', players: [{ id: 9001, team_id: 901, name: 'Dup Alpha', number: '9' }] };
  const empty = { id: 903, name: 'Empty', players: [] };
  HSApp.state.teams = [t1, t2, t1dup, empty];
  const first = HSApp.playerInfo(9001);
  const out = {
    teamFirst: HSApp.teamOf(901) === t1,
    teamSecond: HSApp.teamOf(902) === t2,
    teamMissing: HSApp.teamOf(9999) === null,
    teamNull: HSApp.teamOf(null) === null && HSApp.teamOf(undefined) === null && HSApp.teamOf(NaN) === null,
    playerFirst: !!first && first.name === 'Alpha' && first.number === '1' && first.extra === 'x' && first.team === t1 && first !== t1.players[0],
    playerSecond: !!(HSApp.playerInfo(9002) && HSApp.playerInfo(9002).team === t2),
    playerMissing: HSApp.playerInfo(9999) === null && HSApp.playerInfo(null) === null && HSApp.playerInfo(undefined) === null && HSApp.playerInfo(NaN) === null,
    missingPlayers: HSApp.playerInfo([{ id: 903, name: 'Empty' }], 9001) === null,
  };
  HSApp.state.teams = [t1dup, t1, t2];
  out.reordered = HSApp.playerInfo(9001).name === 'Dup Alpha' && HSApp.playerInfo(9001).team === t1dup && HSApp.teamOf(901) === t1dup;
  HSApp.state.teams = [t1, t2, t1dup, { id: 904, name: 'Replacement', players: [{ id: 9004, team_id: 904, name: 'Gamma', number: '4' }] }];
  out.replaced = HSApp.teamOf(904).name === 'Replacement' && HSApp.playerInfo(9004).name === 'Gamma';
  HSApp.state.teams.push({ id: 905, name: 'Pushed', players: [{ id: 9005, team_id: 905, name: 'Delta', number: '5' }] });
  out.pushedTeam = HSApp.teamOf(905).name === 'Pushed' && HSApp.playerInfo(9005).name === 'Delta';
  HSApp.state.teams[0].players.push({ id: 9006, team_id: 901, name: 'Pushed Player', number: '6' });
  out.pushedPlayer = HSApp.playerInfo(9006).name === 'Pushed Player' && HSApp.playerInfo(9006).team === HSApp.state.teams[0];
  HSApp.state.teams[1].players = [{ id: 9002, team_id: 902, name: 'Beta Renamed', number: '22' }, { id: 9007, team_id: 902, name: 'New On Two', number: '7' }];
  out.playersArrayReplaced = HSApp.playerInfo(9002).name === 'Beta Renamed' && HSApp.playerInfo(9002).number === '22' && HSApp.playerInfo(9007).name === 'New On Two';
  HSApp.state.teams[0] = { id: 906, name: 'Slot Six', players: [{ id: 9008, team_id: 906, name: 'Epsilon', number: '8' }] };
  out.teamSlotReplaced = HSApp.teamOf(906).name === 'Slot Six' && HSApp.teamOf(901) === t1dup && HSApp.playerInfo(9008).name === 'Epsilon' && HSApp.playerInfo(9001).name === 'Dup Alpha' && HSApp.playerInfo(9006) === null;
  HSApp.state.teams[1].players[0].name = 'Beta Bumped';
  HSApp.invalidateRosterLookups();
  out.explicitBump = HSApp.playerInfo(9002).name === 'Beta Bumped';
  const t7 = { id: 907, name: 'Seven', players: [{ id: 9009, team_id: 907, name: 'Zeta', number: '9' }] };
  HSApp.setTeams([t7]);
  out.setTeams = HSApp.teamOf(907) === t7 && HSApp.teamOf(901) === null && HSApp.playerInfo(9009).name === 'Zeta' && HSApp.playerInfo(9001) === null;
  HSApp.setTeams(savedTeams);
  return out;
`);
check(res.teamFirst && res.teamSecond && res.teamMissing && res.teamNull, 'teamOf returns first duplicate, existing, missing and null ids correctly', res);
check(res.playerFirst && res.playerSecond && res.playerMissing && res.missingPlayers, 'playerInfo preserves fields/team shape, first duplicate, missing/null and missing rosters', res);
check(res.reordered && res.replaced && res.pushedTeam && res.pushedPlayer && res.playersArrayReplaced && res.teamSlotReplaced && res.explicitBump && res.setTeams, 'Lookup cache invalidates on array/team/players replacement, in-place pushes and explicit bump', res);

console.log('=== Roster mutation invalidation ===');
await ev(`window.confirm = () => true; return true;`);
try {
  await ev(`document.querySelector('[data-form="add-team"] input[name="name"]').value = ${JSON.stringify(TEMP_TEAM)}; document.querySelector('[data-form="add-team"] button[type="submit"]').click(); return true;`);
  await waitFor(`HSApp.state.teams.some((t) => t.name === ${JSON.stringify(TEMP_TEAM)}) && document.querySelectorAll('.dd-teamblock').length === 3`);
  res = await ev(`const t = HSApp.state.teams.find((x) => x.name === ${JSON.stringify(TEMP_TEAM)}); return { id: t && t.id, same: !!t && HSApp.teamOf(t.id) === t, blocks: document.querySelectorAll('.dd-teamblock').length };`);
  check(res.id && res.same && res.blocks === 3, 'Adding a team invalidates teamOf and repaints', res);
  const tempId = res.id;

  await ev(`const f = document.querySelector('form[data-form="add-player"][data-team="${tempId}"]'); f.querySelector('[name="name"]').value = 'Lookup Temp Player'; f.querySelector('[name="number"]').value = '9'; f.querySelector('button[type="submit"]').click(); return true;`);
  await waitFor(`(HSApp.state.teams.find((t) => t.id === ${tempId}) || { players: [] }).players.length === 1`);
  res = await ev(`const t = HSApp.state.teams.find((x) => x.id === ${tempId}); const p = t.players[0]; const info = HSApp.playerInfo(p.id); return { pid: p.id, name: info && info.name, team: info && info.team === t && info.team.name };`);
  check(res.name === 'Lookup Temp Player' && res.team === TEMP_TEAM, 'Adding a player invalidates playerInfo', res);
  const tempPlayerId = res.pid;

  await ev(`document.querySelector('[data-act="edit-player"][data-id="${tempPlayerId}"]').click(); return true;`);
  await waitFor(`!!document.querySelector('form[data-form="edit-player"]')`);
  await ev(`const f = document.querySelector('form[data-form="edit-player"]'); f.querySelector('[name="name"]').value = 'Lookup Temp Edited'; f.querySelector('[name="number"]').value = '10'; f.querySelector('button[type="submit"]').click(); return true;`);
  await waitFor(`!document.querySelector('form[data-form="edit-player"]') && HSApp.state.teams.some((t) => t.id === ${tempId} && t.players.some((p) => p.name === 'Lookup Temp Edited'))`);
  res = await ev(`const info = HSApp.playerInfo(${tempPlayerId}); return { name: info && info.name, number: info && info.number, team: info && info.team.name };`);
  check(res.name === 'Lookup Temp Edited' && res.number === '10' && res.team === TEMP_TEAM, 'Editing a player refreshes cached playerInfo', res);

  await ev(`const f = document.querySelector('form[data-form="rename-team"][data-id="${tempId}"]'); f.querySelector('[name="name"]').value = ${JSON.stringify(TEMP_RENAMED)}; f.querySelector('button[type="submit"]').click(); return true;`);
  await waitFor(`HSApp.state.teams.some((t) => t.id === ${tempId} && t.name === ${JSON.stringify(TEMP_RENAMED)})`);
  res = await ev(`const info = HSApp.playerInfo(${tempPlayerId}); return { name: info && info.name, team: HSApp.teamOf(${tempId}) && HSApp.teamOf(${tempId}).name, infoTeam: info && info.team.name };`);
  check(res.team === TEMP_RENAMED && res.infoTeam === TEMP_RENAMED && res.name === 'Lookup Temp Edited', 'Renaming a team refreshes cached team and player team', res);

  await ev(`document.querySelector('[aria-label="Remove Lookup Temp Edited from ${TEMP_RENAMED}"]').click(); return true;`);
  await waitFor(`(HSApp.state.teams.find((t) => t.id === ${tempId}) || { players: [] }).players.length === 0`);
  res = await ev(`return { player: HSApp.playerInfo(${tempPlayerId}), team: HSApp.teamOf(${tempId}) && HSApp.teamOf(${tempId}).name };`);
  check(res.player === null && res.team === TEMP_RENAMED, 'Deleting a player removes it from the lookup cache', res);

  await ev(`document.querySelector('[aria-label="Delete team ${TEMP_RENAMED}"]').click(); return true;`);
  await waitFor(`!HSApp.state.teams.some((t) => t.id === ${tempId}) && document.querySelectorAll('.dd-teamblock').length === 2`);
  res = await ev(`return { team: HSApp.teamOf(${tempId}), player: HSApp.playerInfo(${tempPlayerId}) };`);
  check(res.team === null && res.player === null, 'Deleting a team clears cached team and player lookups', res);
} finally {
  await cleanupTempTeam();
}

console.log('=== Huge roster paint/filter stress ===');
await go(BASE + '/#/games');
res = await ev(`
  function makeTeams(teamCount, totalPlayers) {
    const teams = [];
    let nextId = 1;
    let remaining = totalPlayers;
    for (let t = 1; t <= teamCount; t++) {
      const count = Math.floor(remaining / (teamCount - t + 1));
      remaining -= count;
      const players = [];
      for (let i = 0; i < count; i++) players.push({ id: nextId++, team_id: t, name: 'Player ' + (nextId - 1), number: String((nextId - 1) % 100) });
      teams.push({ id: t, name: 'Team ' + t, players });
    }
    return teams;
  }
  const teams = makeTeams(1000, 100000);
  const lastTeam = teams[999];
  const lastPlayer = lastTeam.players[99];
  const mkEvent = (id, source, status, playerId, teamId, decidedAt) => ({
    id, game_id: 1, type: source === 'manual' ? 'rebound' : (id % 3 === 0 ? 'shot' : 'rebound'),
    status, source, confidence: source === 'manual' ? null : 0.72, detector: source === 'manual' ? null : 'stress',
    detector_version: source === 'manual' ? null : '1', track_id: null, player_id: playerId, team_id: teamId,
    start_s: id, end_s: null, payload: id % 3 === 0 ? { made: true, points: 2 } : {},
    related_event_id: null, period: 'Q1', decided_at: decidedAt, reopened_at: null,
  });
  const pending = [];
  for (let i = 0; i < 300; i++) pending.push(mkEvent(i + 1, 'auto', 'pending', lastPlayer.id, lastTeam.id, null));
  pending.push(mkEvent(301, 'auto', 'pending', null, 999, null));
  const decided = [];
  for (let i = 0; i < 200; i++) decided.push(mkEvent(1001 + i, 'auto', i % 2 ? 'confirmed' : 'rejected', lastPlayer.id, lastTeam.id, '2026-01-01T00:00:' + String(i % 60).padStart(2, '0')));
  const manual = [];
  for (let i = 0; i < 50; i++) manual.push(mkEvent(2001 + i, 'manual', 'confirmed', lastPlayer.id, lastTeam.id, '2026-01-01T00:00:00'));
  const state = HSApp.state;
  state.teams = teams;
  state.view = 'review';
  state.gameId = 1;
  state.game = {
    id: 1, title: 'Huge roster stress', home_team_id: 1000, away_team_id: 999, court_standard: 'FIBA',
    video_path: null, duration_s: null, fps: null, status: 'ready', capabilities: {}, periods: [{ label: 'Q1', start_s: 0, end_s: 99999 }],
    calibration: null, camera_preset_id: null, tracking_fps: null, tracking_batch_size: null, tracking_device: null,
    tracking_model: null, tracking_imgsz: null, tracking_ball_conf: null, swap_teams: false, created_at: '2026-01-01',
  };
  state.stats = {
    pending_count: pending.length,
    players: [], shots: [],
    teams: {
      home: { team_id: 1000, name: lastTeam.name, pts: 10, fgm: 4, fga: 9, tpm: 1, tpa: 3, ftm: 1, fta: 2, reb: 5, ast: 2, stl: 1, blk: 1, tov: 2, pf: 3 },
      away: { team_id: 999, name: teams[998].name, pts: 8, fgm: 3, fga: 10, tpm: 0, tpa: 4, ftm: 2, fta: 2, reb: 4, ast: 1, stl: 0, blk: 2, tov: 1, pf: 2 },
    },
  };
  state.events = pending.concat(decided, manual);
  state.queue = pending;
  state.selectedId = pending[0].id;
  state.analysis = null;
  state.filters = { period: '', group: 'all', team: '' };
  state.showAllDecided = true;
  state.manualShow = true;
  state.editId = null;
  state.manualOpen = false;
  HSApp.paint();
  const cards = [...document.querySelectorAll('.dd-qcard')];
  const smalls = cards.map((c) => c.querySelector('small') ? c.querySelector('small').textContent : '');
  const snapshot = {
    cards: cards.length,
    playerCards: smalls.filter((s) => s === 'Player 100000').length,
    lastCardName: smalls[smalls.length - 1],
    decided: document.querySelectorAll('.dd-decided[aria-label="Decided calls"] .dd-decideditem').length,
    decidedPlayer: [...document.querySelectorAll('.dd-decided[aria-label="Decided calls"] .dd-decideditem')].every((el) => /Player 100000/.test(el.textContent)),
    manual: document.querySelectorAll('.dd-manuallist .dd-decideditem').length,
    manualPlayer: [...document.querySelectorAll('.dd-manuallist .dd-decideditem')].every((el) => /Player 100000/.test(el.textContent)),
    h1: document.querySelector('h1') ? document.querySelector('h1').textContent : null,
    sub: document.querySelector('.dd-sub') ? document.querySelector('.dd-sub').textContent : null,
    gameCard: document.querySelector('.dd-gamecard') ? document.querySelector('.dd-gamecard').textContent : null,
    teamOpts: [...document.querySelectorAll('[data-change="filter-team"] option')].map((o) => o.textContent),
    jumpOpts: document.querySelectorAll('[data-change="jump-call"] option').length,
    info: document.querySelector('.dd-queueinfo') ? document.querySelector('.dd-queueinfo').textContent : null,
  };
  const filterCheck = (team) => {
    state.filters = { period: '', group: 'all', team };
    const list = HSApp.filteredQueue();
    HSApp.paint();
    return {
      len: list.length,
      cards: document.querySelectorAll('.dd-qcard').length,
      first: document.querySelector('.dd-qcard small') ? document.querySelector('.dd-qcard small').textContent : null,
      empty: document.querySelector('.dd-empty h1') ? document.querySelector('.dd-empty h1').textContent : null,
    };
  };
  snapshot.filterHome = filterCheck('1000');
  snapshot.filterAway = filterCheck('999');
  snapshot.filterMissing = filterCheck('2');
  return snapshot;
`);
check(res.cards === 50 && res.playerCards === 50 && res.lastCardName === 'Player 100000' && /Showing calls 1–50 of 301/.test(res.info || ''), 'Huge roster renders a 50-card window of cached player names with the queue info line', res);
check(res.decided === 200 && res.decidedPlayer && res.manual === 50 && res.manualPlayer, 'Huge roster decided and manual lists resolve cached players', res);
check(res.h1 === 'Rebound by Player 100000' && res.sub === 'Team 1000 · #0' && /Team 1000 vs Team 999/.test(res.gameCard || '') && res.teamOpts.join('|') === 'All|Team 1000|Team 999' && res.jumpOpts === 1, 'Huge roster home/away/player lookups match on header, filters and lazy jump list', res);
check(res.filterHome.len === 300 && res.filterHome.cards === 50 && res.filterHome.first === 'Player 100000', 'Huge roster team filter keeps player calls for the home team', res.filterHome);
check(res.filterAway.len === 1 && res.filterAway.cards === 1 && res.filterAway.first === 'Team 999', 'Huge roster team filter resolves team-only call by fallback team_id', res.filterAway);
check(res.filterMissing.len === 0 && res.filterMissing.cards === 0 && /No calls match these filters/.test(res.filterMissing.empty || ''), 'Huge roster team filter shows the empty state for a missing team', res.filterMissing);

console.log('=== Lazy roster selects in Review ===');
const lazy = await ev(`
  const makeTeam = (id, name, start, count) => ({
    id, name,
    players: Array.from({ length: count }, (_, i) => ({ id: start + i, team_id: id, name: 'Roster ' + (start + i), number: String((i % 99) + 1) })),
  });
  const teams = [makeTeam(1000, 'Team 1000', 1, 2000), makeTeam(999, 'Team 999', 2001, 2000)];
  HSApp.setTeams(teams);
  const state = HSApp.state;
  const pendingEv = {
    id: 301, game_id: 1, type: 'rebound', status: 'pending', source: 'auto', confidence: 0.72, detector: 'stress', detector_version: '1',
    track_id: null, player_id: null, team_id: 999, start_s: 10, end_s: null, payload: {}, related_event_id: null, period: 'Q1', decided_at: null, reopened_at: null,
  };
  const manualEv = {
    id: 302, game_id: 1, type: 'free_throw', status: 'confirmed', source: 'manual', confidence: null, detector: null, detector_version: null,
    track_id: null, player_id: 1, team_id: 1000, start_s: 20, end_s: null, payload: { made: true }, related_event_id: null, period: 'Q1', decided_at: '2026-01-01T00:00:00', reopened_at: null,
  };
  state.events = [pendingEv, manualEv];
  state.queue = [pendingEv];
  state.selectedId = pendingEv.id;
  state.filters = { period: '', group: 'all', team: '' };
  state.showAllDecided = false; state.manualShow = false; state.manualOpen = false; state.editId = null;
  state.manualOpen = false;
  HSApp.paint();
  const probe = (selector) => {
    const el = document.querySelector(selector);
    const before = { exists: !!el, options: el ? el.options.length : -1, lazy: el ? el.hasAttribute('data-lazy-roster') : false, value: el ? el.value : null, first: el && el.options[0] ? el.options[0].textContent : null };
    if (el) el.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
    const after = { options: el ? el.options.length : -1, lazy: el ? el.hasAttribute('data-lazy-roster') : true, value: el ? el.value : null, first: el && el.options[0] ? el.options[0].textContent : null };
    return { before, after };
  };
  const evidence = probe('[data-change="assign-player"]');
  state.manualOpen = true;
  HSApp.paint();
  const manualAdd = probe('form[data-form="add-call"] select[name="player_id"]');
  state.manualOpen = false;
  state.editId = pendingEv.id;
  HSApp.paint();
  const editAuto = probe('form[data-form="edit-event"] select[name="player_id"]');
  state.editId = manualEv.id;
  HSApp.paint();
  const editManual = probe('form[data-form="edit-event"] select[name="player_id"]');
  state.editId = null;
  return { evidence, manualAdd, editAuto, editManual };
`);
for (const [name, result, placeholder] of [
  ['ev', lazy.evidence, 'Assign player…'],
  ['name', lazy.manualAdd, 'Select player'],
  ['auto', lazy.editAuto, 'Track segment default'],
  ['manual', lazy.editManual, 'Select player'],
]) {
  const valid = name === 'manual'
    ? result.before.options === 2 && result.before.lazy && result.before.value === '1' && result.after.options === 4001 && result.after.value === '1'
    : result.before.options === 1 && result.before.lazy && result.before.value === '' && result.after.options === 4001 && result.after.value === '';
  check(valid && result.before.first === placeholder && result.after.first === placeholder,
    'Review ' + name + ' roster select starts lazy and hydrates every player on focus', result);
}

console.log('\nRoster-lookup errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL ROSTER LOOKUP CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
