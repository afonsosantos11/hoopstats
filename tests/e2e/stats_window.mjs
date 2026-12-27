// Browser checks for box-score player row windowing on large rosters.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, DB_PATH, PYTHON_JSON, SHOTS_DIR).
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown } from './harness.mjs';

try {
  console.log('=== Stats player row windowing ===');
  await go(BASE + '/#/g/1/stats');
  await waitFor(`location.hash === '#/g/1/stats' && document.getElementById('app')?.dataset.paintedView === 'stats' && window.__hsNet && window.__hsNet().active === 0 && !!document.querySelector('.dd-bs')`);
  const original = await ev(`return { rows: document.querySelectorAll('.dd-bs tbody tr:not(.dd-teamrow):not(.dd-statsmore)').length, more: document.querySelectorAll('.dd-statsmore').length };`);
  check(original.rows > 0 && original.more === 0, 'Small fixture renders all box-score rows with no collapse control', original);

  const out = await ev(`
    const st = HSApp.state.stats;
    const g = HSApp.state.game;
    const originalStats = st;
    const originalExpanded = HSApp.state.statsExpanded;
    const mkRow = (teamId, index, pts) => ({
      player_id: teamId * 1000 + index, name: 'Stats ' + teamId + ' Player ' + index, number: String(index + 1), team_id: teamId,
      minutes: 1, pts, fgm: 1, fga: 2, tpm: 0, tpa: 0, ftm: 0, fta: 0, reb: 1, ast: 0, stl: 0, blk: 0, tov: 0, pf: 0,
    });
    const homeRows = Array.from({ length: 50 }, (_, i) => mkRow(g.home_team_id, i, i === 49 ? 99 : 2));
    const awayRows = Array.from({ length: 51 }, (_, i) => mkRow(g.away_team_id, i, i === 50 ? 77 : 1));
    HSApp.state.stats = {
      ...st,
      players: homeRows.concat(awayRows),
      shots: [],
      teams: {
        home: { ...st.teams.home, pts: 99, players: undefined },
        away: { ...st.teams.away, pts: 77, players: undefined },
      },
    };
    HSApp.state.statsExpanded = {};
    HSApp.paint();
    const snap = () => ({
      rows: document.querySelectorAll('.dd-bs tbody tr:not(.dd-teamrow):not(.dd-statsmore)').length,
      more: document.querySelectorAll('.dd-statsmore').length,
      button: document.querySelector('.dd-statsmore [data-act="stats-toggle"]')?.textContent,
      aria: document.querySelector('.dd-statsmore [data-act="stats-toggle"]')?.getAttribute('aria-expanded'),
      note: document.querySelector('.dd-statsmore .dd-formnote')?.textContent,
      homeMore: !!document.querySelector('.dd-statsmore [data-team="' + g.home_team_id + '"]'),
      awayMore: !!document.querySelector('.dd-statsmore [data-team="' + g.away_team_id + '"]'),
      hidden51: document.querySelector('.dd-bs').textContent.includes('Stats ' + g.away_team_id + ' Player 50'),
      lead: document.querySelector('.dd-bs td.lead')?.textContent,
    });
    const collapsed = snap();
    const btn = document.querySelector('.dd-statsmore [data-act="stats-toggle"]');
    btn.focus();
    btn.click();
    const expanded = snap();
    const focusKey = document.activeElement?.dataset?.focusKey || null;
    const btn2 = document.querySelector('.dd-statsmore [data-act="stats-toggle"]');
    btn2.focus();
    btn2.click();
    const recollapsed = snap();
    HSApp.state.stats = originalStats;
    HSApp.state.statsExpanded = originalExpanded;
    HSApp.paint();
    return { collapsed, expanded, recollapsed, focusKey, restored: { rows: document.querySelectorAll('.dd-bs tbody tr:not(.dd-teamrow):not(.dd-statsmore)').length, more: document.querySelectorAll('.dd-statsmore').length } };
  `);
  check(out.collapsed.rows === 100 && out.collapsed.more === 1 && out.collapsed.homeMore === false && out.collapsed.awayMore === true &&
    out.collapsed.button === 'Show all 51 players' && out.collapsed.aria === 'false' && out.collapsed.note === 'Showing 50 of 51 players' &&
    out.collapsed.hidden51 === false && out.collapsed.lead === '99',
    'Team with up to 50 players stays unwindowed; 51-player team starts with a show-all control', out.collapsed);
  check(out.expanded.rows === 101 && out.expanded.more === 1 && out.expanded.button === 'Show first 50' && out.expanded.aria === 'true' &&
    out.expanded.note === 'Showing 51 of 51 players' && out.expanded.hidden51 === true && out.expanded.lead === '99',
    'Expanding a 51-player team reveals every player and keeps the scoring lead', out.expanded);
  check(out.recollapsed.rows === 100 && out.recollapsed.button === 'Show all 51 players' && out.recollapsed.aria === 'false' &&
    out.recollapsed.hidden51 === false, 'Collapsing the team restores the first 50 players', out.recollapsed);
  check(out.focusKey && out.focusKey.startsWith('stats-toggle-'), 'Stats toggle keeps focus through the repaint', out.focusKey);
  check(out.restored.rows === original.rows && out.restored.more === 0, 'Restoring the fixture returns the original box score', out.restored);
} catch (err) {
  console.error(err);
  process.exitCode = 1;
}

console.log('\nStats window errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails() + (process.exitCode ? 1 : 0);
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL STATS WINDOW CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
