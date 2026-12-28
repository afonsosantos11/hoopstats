// Browser checks for incremental Games view roster/list updates on a large account.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, DB_PATH, PYTHON_JSON, SHOTS_DIR).
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown, DB_PATH, PYTHON } from './harness.mjs';

const SEED_BIG = fileURLToPath(new URL('./seed_big.py', import.meta.url));
const existingTeams = await (await fetch(BASE + '/api/teams')).json();
if (!existingTeams.some((t) => t.name === 'Big Team 01')) execFileSync(PYTHON[0], [...PYTHON.slice(1), SEED_BIG, DB_PATH]);

await go(BASE + '/#/games');
await waitFor(`location.hash === '#/games' && document.getElementById('app').dataset.paintedView === 'games' && document.querySelectorAll('.dd-grow').length === 50 && document.querySelectorAll('.dd-teamblock').length >= 30 && document.querySelectorAll('.dd-rostercollapsed').length >= 30 && document.querySelectorAll('[data-act="roster-toggle"]').length >= 30`, 30000);
await ev(`
  window.__rosterOrigFetch = window.fetch;
  window.__rosterUrls = [];
  window.fetch = function (url, opts) {
    window.__rosterUrls.push({ path: String(url).replace(location.origin, ''), method: (opts && opts.method) || 'GET' });
    return window.__rosterOrigFetch.apply(this, arguments);
  };
  window.confirm = () => true;
  window.__rosterRefs = function () {
    return {
      shell: document.querySelector('.dd'),
      glist: document.querySelector('.dd-glist'),
      rosterCard: document.querySelector('.dd-gamesside .dd-card[aria-label="Teams and rosters"]'),
      addTeam: document.querySelector('form[data-form="add-team"]'),
      gamesCard: document.querySelector('.dd-games .dd-card[aria-label="Your games"]'),
    };
  };
  window.__sameRefs = function (refs) {
    return document.querySelector('.dd') === refs.shell &&
      document.querySelector('.dd-glist') === refs.glist &&
      document.querySelector('.dd-gamesside .dd-card[aria-label="Teams and rosters"]') === refs.rosterCard &&
      document.querySelector('form[data-form="add-team"]') === refs.addTeam &&
      document.querySelector('.dd-games .dd-card[aria-label="Your games"]') === refs.gamesCard;
  };
  window.__rosterParity = function () {
    const inc = document.getElementById('app').innerHTML;
    HSApp.paint();
    const full = document.getElementById('app').innerHTML;
    let diff = -1;
    if (inc !== full) {
      for (let i = 0; i < Math.min(inc.length, full.length); i++) { if (inc[i] !== full[i]) { diff = i; break; } }
      if (diff < 0) diff = Math.min(inc.length, full.length);
    }
    window.__refs = window.__rosterRefs();
    return {
      equal: inc === full, diff,
      incSnippet: diff >= 0 ? inc.slice(Math.max(0, diff - 80), diff + 160) : '',
      fullSnippet: diff >= 0 ? full.slice(Math.max(0, diff - 80), diff + 160) : '',
    };
  };
  return true;
`);

async function takeUrls() {
  return await ev(`const u = window.__rosterUrls.slice(); window.__rosterUrls = []; return u;`);
}

// ---------- local toggles: no requests, no full rebuild, exact parity ----------
console.log('=== Local toggles ===');
const bigTeamId = await ev(`return HSApp.state.teams.find((t) => t.name === 'Big Team 01').id;`);
await ev(`window.__rosterUrls = []; const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeamId}"]'); const btn = block.querySelector('[data-act="roster-toggle"]'); if (btn && btn.getAttribute('aria-expanded') === 'false') btn.click(); return true;`);
let s = await ev(`
  const block = document.querySelector('.dd-teamblock[data-team-id="${bigTeamId}"]');
  const btn = block.querySelector('[data-act="roster-toggle"]');
  const expected = HSApp.state.teams.find((t) => t.id === ${bigTeamId}).players.length;
  const out = {
    expected,
    chips: block.querySelectorAll('.dd-rosterc [data-player-id]').length,
    expanded: !!btn && btn.getAttribute('aria-expanded') === 'true' && btn.textContent === 'Hide roster',
    focus: document.activeElement === btn,
  };
  Object.assign(out, window.__rosterParity());
  return out;
`);
let urls = await takeUrls();
check(s.chips === s.expected && s.expanded && s.focus && s.equal && urls.length === 0, 'Show roster expands a collapsed large roster locally with focus and exact parity', { ...s, urls });

await ev(`window.__refs = window.__rosterRefs(); window.__rosterUrls = []; return true;`);
await ev(`document.querySelector('[aria-label="Edit Big Player 0001"]').click(); return true;`);
s = await ev(`
  const same = window.__sameRefs(window.__refs);
  const f = document.querySelector('form[data-form="edit-player"]');
  const out = { same, open: !!f, number: f && f.querySelector('[name="number"]').value, name: f && f.querySelector('[name="name"]').value };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(s.same && s.open && s.number === '1' && s.name === 'Big Player 0001' && s.equal && urls.length === 0, 'Edit-player toggle opens inline form in place with no requests and exact parity', { ...s, urls });

// Opening edit on a second player closes the first one's form.
await ev(`document.querySelector('[aria-label="Edit Big Player 0002"]').click(); return true;`);
s = await ev(`
  const forms = [...document.querySelectorAll('form[data-form="edit-player"]')];
  const out = {
    forms: forms.map((f) => f.dataset.id),
    formName: forms[0] && forms[0].querySelector('[name="name"]').value,
    firstRestored: !!document.querySelector('[aria-label="Edit Big Player 0001"]'),
    refsPreserved: window.__sameRefs(window.__refs),
  };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(s.forms.length === 1 && s.formName === 'Big Player 0002' && s.firstRestored && s.refsPreserved && s.equal && urls.length === 0, 'Edit-player toggle moves the form to the newly chosen player and restores the previous chip', { ...s, urls });

await ev(`document.querySelector('[data-act="edit-player-cancel"]').click(); return true;`);
s = await ev(`
  const out = { form: !!document.querySelector('form[data-form="edit-player"]'), refsPreserved: window.__sameRefs(window.__refs) };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(!s.form && s.refsPreserved && s.equal && urls.length === 0, 'Edit-player cancel restores the chip in place with no requests', { ...s, urls });

await ev(`document.querySelector('[data-act="new-game-toggle"]').click(); return true;`);
s = await ev(`
  const out = { form: !!document.querySelector('form[data-form="new-game"]'), beforeList: document.querySelector('form[data-form="new-game"]') === document.querySelector('.dd-glist').previousElementSibling, refsPreserved: window.__sameRefs(window.__refs) };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(s.form && s.beforeList && s.refsPreserved && s.equal && urls.length === 0, 'New-game toggle opens the form before the list, keeping the shell and list nodes', { ...s, urls });

await ev(`document.querySelector('[data-act="new-game-toggle"]').click(); return true;`);
s = await ev(`
  const out = { form: !!document.querySelector('form[data-form="new-game"]'), refsPreserved: window.__sameRefs(window.__refs) };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(!s.form && s.refsPreserved && s.equal && urls.length === 0, 'New-game toggle closes the form in place with no requests', { ...s, urls });

// ---------- add team + focus + new-game form option sync ----------
console.log('=== Team and roster mutations ===');
await ev(`document.querySelector('[data-act="new-game-toggle"]').click(); return true;`);
await ev(`window.__refs = window.__rosterRefs(); window.__rosterUrls = []; const f = document.querySelector('form[data-form="add-team"]'); f.querySelector('[name="name"]').value = 'Incremental Team'; f.querySelector('button[type="submit"]').click(); return true;`);
await waitFor(`HSApp.state.teams.some((t) => t.name === 'Incremental Team') && document.querySelector('form[data-form="add-team"] input[name="name"]').value === '' && document.activeElement === document.querySelector('form[data-form="add-team"] input[name="name"]') && window.__hsNet().active === 0`);
s = await ev(`
  const team = HSApp.state.teams.find((t) => t.name === 'Incremental Team');
  const block = team && document.querySelector('.dd-teamblock[data-team-id="' + team.id + '"]');
  const input = document.querySelector('form[data-form="add-team"] input[name="name"]');
  const homeOpts = [...document.querySelectorAll('form[data-form="new-game"] select[name="home"] option')].map((o) => o.textContent);
  const awayOpts = [...document.querySelectorAll('form[data-form="new-game"] select[name="away"] option')].map((o) => o.textContent);
  const out = {
    teamId: team && team.id,
    block: !!block,
    emptyLabel: block && block.querySelector('.dd-rosterc .none') && block.querySelector('.dd-rosterc .none').textContent,
    header: document.querySelector('.dd-gamesside .dd-cardhead > span').textContent,
    focus: document.activeElement === input,
    inputValue: input.value,
    homeOpts: homeOpts.length,
    awayOpts: awayOpts.length,
    hasOption: homeOpts.includes('Incremental Team') && awayOpts.includes('Incremental Team'),
    refsPreserved: window.__sameRefs(window.__refs),
  };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(s.block && s.emptyLabel === 'No players yet' && /^\d+ teams$/.test(s.header) && s.focus && s.inputValue === '' && s.hasOption && s.homeOpts === s.awayOpts && s.refsPreserved && s.equal, 'Add team appends a block, updates options/count, clears and focuses the input', { ...s, urls });
check(urls.length === 1 && urls[0].method === 'POST' && urls[0].path === '/api/teams', 'Add team sends only POST /api/teams and no loadShell refetch', urls);
const newTeamId = s.teamId;

// ---------- add player to the new team + clear form ----------
await ev(`window.__rosterUrls = []; const f = document.querySelector('form[data-form="add-player"][data-team="${newTeamId}"]'); f.querySelector('[name="name"]').value = 'Roster Rookie'; f.querySelector('[name="number"]').value = '77'; f.querySelector('button[type="submit"]').click(); return true;`);
await waitFor(`(document.querySelector('.dd-teamblock[data-team-id="${newTeamId}"] .dd-rosterc [data-player-id]') || {}).textContent?.trim() === '#77 Roster Rookie' && document.querySelector('form[data-form="add-player"][data-team="${newTeamId}"] [name="name"]').value === '' && window.__hsNet().active === 0`);
s = await ev(`
  const block = document.querySelector('.dd-teamblock[data-team-id="${newTeamId}"]');
  const f = document.querySelector('form[data-form="add-player"][data-team="${newTeamId}"]');
  const chip = block && block.querySelector('.dd-rosterc [data-player-id]');
  const out = {
    chip: chip && chip.textContent.trim(),
    count: block && block.querySelector('.dd-teamname small').textContent,
    noEmpty: !block.querySelector('.dd-rosterc .none'),
    cleared: f.querySelector('[name="name"]').value === '' && f.querySelector('[name="number"]').value === '',
    refsPreserved: window.__sameRefs(window.__refs),
  };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(s.chip && /#77 Roster Rookie/.test(s.chip) && s.count === '1 player' && s.noEmpty && s.cleared && s.refsPreserved && s.equal, 'Add player appends a chip, updates the count and clears the form', s);
check(urls.length === 1 && urls[0].method === 'POST' && urls[0].path === '/api/teams/' + newTeamId + '/players', 'Add player sends only the POST request (no teams/overview/config refetch)', urls);
const rookieId = await ev(`const t = HSApp.state.teams.find((t) => t.id === ${newTeamId}); return t.players[0].id;`);

// ---------- edit player submit on the small team ----------
await ev(`window.__rosterUrls = []; document.querySelector('[aria-label="Edit Roster Rookie"]').click(); return true;`);
await ev(`const f = document.querySelector('form[data-form="edit-player"]'); f.querySelector('[name="name"]').value = 'Roster Veteran'; f.querySelector('[name="number"]').value = '7'; f.querySelector('button[type="submit"]').click(); return true;`);
await waitFor(`!document.querySelector('form[data-form="edit-player"]') && /#7 Roster Veteran/.test((document.querySelector('.dd-teamblock[data-team-id="${newTeamId}"] .dd-rosterc [data-player-id]') || {}).textContent || '') && window.__hsNet().active === 0`);
s = await ev(`
  const block = document.querySelector('.dd-teamblock[data-team-id="${newTeamId}"]');
  const out = {
    form: !!document.querySelector('form[data-form="edit-player"]'),
    chip: block.querySelector('.dd-rosterc [data-player-id]').textContent.trim(),
    count: block.querySelector('.dd-teamname small').textContent,
    refsPreserved: window.__sameRefs(window.__refs),
  };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(!s.form && /#7 Roster Veteran/.test(s.chip) && s.count === '1 player' && s.refsPreserved && s.equal, 'Edit player submit replaces only the form with the updated chip', s);
check(urls.length === 1 && urls[0].method === 'PATCH' && urls[0].path === '/api/players/' + rookieId, 'Edit player sends only PATCH /api/players/{id}', urls);

// ---------- rename team updates roster block, game rows and new-game options ----------
await ev(`window.__rosterUrls = []; const f = document.querySelector('form[data-form="rename-team"][data-id="${newTeamId}"]'); f.querySelector('input[name="name"]').value = 'Incremental Team B'; f.querySelector('button[type="submit"]').click(); return true;`);
await waitFor(`/Incremental Team B/.test((document.querySelector('.dd-teamblock[data-team-id="${newTeamId}"] .dd-teamname') || {}).textContent || '') && [...document.querySelectorAll('form[data-form="new-game"] select[name="home"] option')].some((o) => o.textContent === 'Incremental Team B') && window.__hsNet().active === 0`);
s = await ev(`
  const block = document.querySelector('.dd-teamblock[data-team-id="${newTeamId}"]');
  const out = {
    header: block.querySelector('.dd-teamname').textContent,
    input: block.querySelector('form[data-form="rename-team"] input').value,
    addAria: block.querySelector('form[data-form="add-player"] input[name="name"]').getAttribute('aria-label'),
    options: [...document.querySelectorAll('form[data-form="new-game"] select[name="home"] option')].some((o) => o.textContent === 'Incremental Team B'),
    refsPreserved: window.__sameRefs(window.__refs),
  };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(/Incremental Team B/.test(s.header) && s.input === 'Incremental Team B' && s.addAria === 'Player name for Incremental Team B' && s.options && s.refsPreserved && s.equal, 'Rename team updates its block, form labels and new-game options', s);
check(urls.length === 1 && urls[0].method === 'PATCH' && urls[0].path === '/api/teams/' + newTeamId, 'Rename team sends only PATCH /api/teams/{id}', urls);

// rename a seeded big team so game list rows update (hundreds of games reference it)
const bigTeam = await ev(`const t = HSApp.state.teams.find((x) => /^Big Team 02$/.test(x.name)); return { id: t.id, games: HSApp.state.games.filter((g) => g.home_team_id === t.id || g.away_team_id === t.id).length };`);
await ev(`window.__rosterUrls = []; const f = document.querySelector('form[data-form="rename-team"][data-id="${bigTeam.id}"]'); f.querySelector('input[name="name"]').value = 'Big Team Renamed'; f.querySelector('button[type="submit"]').click(); return true;`);
const affectedVisible = await ev(`
  const visibleIds = new Set([...document.querySelectorAll('.dd-glist li.dd-growwrap[data-game-id]')].map((li) => Number(li.dataset.gameId)));
  return HSApp.state.games.filter((g) => (g.home_team_id === ${bigTeam.id} || g.away_team_id === ${bigTeam.id}) && visibleIds.has(g.id)).length;
`);
await waitFor(`[...document.querySelectorAll('.dd-grow p')].filter((p) => /Big Team Renamed/.test(p.textContent)).length === ${affectedVisible} && window.__hsNet().active === 0`);
s = await ev(`
  const text = [...document.querySelectorAll('.dd-grow p')].filter((p) => /Big Team Renamed/.test(p.textContent)).length;
  const out = { rows: text, affectedVisible: ${affectedVisible} };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(bigTeam.games > 0 && s.affectedVisible > 0 && s.rows === s.affectedVisible && s.equal, 'Renaming a big team updates every visible game row that references it', { expected: bigTeam.games, ...s });
check(urls.length === 1 && urls[0].method === 'PATCH' && urls[0].path === '/api/teams/' + bigTeam.id, 'Big team rename sends only the PATCH request', urls);

// ---------- delete player (small team -> empty state) and delete team ----------
await ev(`window.__rosterUrls = []; document.querySelector('[aria-label="Remove Roster Veteran from Incremental Team B"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-teamblock[data-team-id="${newTeamId}"] .dd-rosterc [data-player-id]').length === 0 && !!document.querySelector('.dd-teamblock[data-team-id="${newTeamId}"] .dd-rosterc .none') && window.__hsNet().active === 0`);
s = await ev(`
  const block = document.querySelector('.dd-teamblock[data-team-id="${newTeamId}"]');
  const out = {
    empty: block.querySelector('.dd-rosterc .none') && block.querySelector('.dd-rosterc .none').textContent,
    count: block.querySelector('.dd-teamname small').textContent,
    refsPreserved: window.__sameRefs(window.__refs),
  };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(s.empty === 'No players yet' && s.count === '0 players' && s.refsPreserved && s.equal, 'Delete last player shows the empty roster state and 0 players', s);
check(urls.length === 1 && urls[0].method === 'DELETE' && urls[0].path === '/api/players/' + rookieId, 'Delete player sends only DELETE /api/players/{id}', urls);

await ev(`window.__rosterUrls = []; document.querySelector('[aria-label="Delete team Incremental Team B"]').click(); return true;`);
await waitFor(`!document.querySelector('.dd-teamblock[data-team-id="${newTeamId}"]') && window.__hsNet().active === 0`);
s = await ev(`
  const gone = !document.querySelector('.dd-teamblock[data-team-id="${newTeamId}"]');
  const opts = [...document.querySelectorAll('form[data-form="new-game"] select[name="home"] option')].map((o) => o.textContent);
  const out = { gone, optionGone: !opts.includes('Incremental Team B'), form: !!document.querySelector('form[data-form="new-game"]'), refsPreserved: window.__sameRefs(window.__refs) };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(s.gone && s.optionGone && s.form && s.refsPreserved && s.equal, 'Delete team removes its block and option, keeping the open new-game form', s);
check(urls.length === 1 && urls[0].method === 'DELETE' && urls[0].path === '/api/teams/' + newTeamId, 'Delete team sends only DELETE /api/teams/{id}', urls);
await ev(`document.querySelector('[data-act="new-game-toggle"]').click(); return true;`);

// ---------- delete big player from a big roster keeps card/shell intact ----------
const bigPlayer = await ev(`const t = HSApp.state.teams.find((x) => /^Big Team 01$/.test(x.name)); const p = t.players[t.players.length - 1]; return { id: p.id, teamId: t.id, name: p.name, count: t.players.length };`);
await ev(`const block = document.querySelector('.dd-teamblock[data-team-id="${bigPlayer.teamId}"]'); const btn = block && block.querySelector('[data-act="roster-toggle"]'); if (btn && btn.getAttribute('aria-expanded') === 'false') btn.click(); window.__rosterUrls = []; document.querySelector('[aria-label="Remove ${bigPlayer.name} from Big Team 01"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-teamblock[data-team-id="${bigPlayer.teamId}"] .dd-rosterc [data-player-id]').length === ${bigPlayer.count - 1} && window.__hsNet().active === 0`);
s = await ev(`
  const block = document.querySelector('.dd-teamblock[data-team-id="${bigPlayer.teamId}"]');
  const out = {
    count: block.querySelector('.dd-teamname small').textContent,
    players: block.querySelectorAll('.dd-rosterc [data-player-id]').length,
    refsPreserved: window.__sameRefs(window.__refs),
  };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(s.players === bigPlayer.count - 1 && s.count === (bigPlayer.count - 1) + ' players' && s.refsPreserved && s.equal, 'Delete player on a huge roster removes one chip and updates the count', { ...s, urls });
check(urls.length === 1 && urls[0].method === 'DELETE' && urls[0].path === '/api/players/' + bigPlayer.id, 'Big player delete sends only DELETE /api/players/{id}', urls);

// ---------- missing expected DOM falls back to a full paint ----------
console.log('=== Fallback ===');
await ev(`window.__rosterUrls = []; document.querySelector('.dd-games .dd-glist').remove(); document.querySelector('[data-act="new-game-toggle"]').click(); return true;`);
await waitFor(`!!document.querySelector('.dd-glist') && !!document.querySelector('form[data-form="new-game"]') && document.querySelectorAll('.dd-grow').length === 50`);
s = await ev(`
  const out = { list: document.querySelectorAll('.dd-grow').length, form: !!document.querySelector('form[data-form="new-game"]'), painted: document.getElementById('app').dataset.paintedView };
  Object.assign(out, window.__rosterParity());
  return out;
`);
urls = await takeUrls();
check(s.list === 50 && s.form && s.painted === 'games' && s.equal && urls.length === 0, 'Missing expected DOM falls back to full paint and restores the view', { ...s, urls });
await ev(`document.querySelector('[data-act="new-game-toggle"]').click(); return true;`);

console.log('\nRoster incremental errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL ROSTER INCREMENTAL CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
