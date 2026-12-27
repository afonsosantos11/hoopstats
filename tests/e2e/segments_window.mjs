// Browser checks for Setup identity segment windowing: large segment lists start collapsed and expand in place.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, DB_PATH, PYTHON_JSON, SHOTS_DIR).
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown } from './harness.mjs';

try {
  console.log('=== Identity segment windowing ===');
  await go(BASE + '/#/g/1/setup');
  await waitFor(`location.hash === '#/g/1/setup' && document.getElementById('app')?.dataset.paintedView === 'setup' && window.__hsNet && window.__hsNet().active === 0 && HSApp.state.tracks.length > 0`);
  const originalSegs = await ev(`return { total: HSApp.state.identityTotal, rows: document.querySelectorAll('.dd-segrow').length, segs: HSApp.state.tracks.reduce((n, t) => n + (t.segments || []).length, 0), hasMore: !!document.querySelector('.dd-segmore') };`);
  check(originalSegs.rows === originalSegs.segs && originalSegs.segs > 0 && !originalSegs.hasMore, 'Small fixture renders every segment unchanged with no collapse control', originalSegs);

  const out = await ev(`
    const originalTracks = HSApp.state.tracks;
    const originalTotal = HSApp.state.identityTotal;
    const makeTrack = (id, count) => ({
      id, game_id: 1, kind: 'player', team_id: 1,
      segments: Array.from({ length: count }, (_, i) => ({
        id: id * 1000 + i, track_id: id, start_s: i * 2, end_s: i * 2 + 1.5,
        player_id: i % 3 === 0 ? 1 : null,
      })),
    });
    HSApp.state.tracks = [makeTrack(9100, 20), makeTrack(9200, 21), makeTrack(9300, 300)];
    HSApp.state.identityTotal = 3;
    HSApp.state.segmentsExpanded = {};
    HSApp.paint();
    const collapsed = {
      rows: document.querySelectorAll('.dd-segrow').length,
      toggles: document.querySelectorAll('[data-act="segments-toggle"]').length,
      note21: [...document.querySelectorAll('.dd-segmore .dd-formnote')].map((el) => el.textContent),
      button21: document.querySelector('[data-act="segments-toggle"][data-track="9200"]')?.textContent,
      button300: document.querySelector('[data-act="segments-toggle"][data-track="9300"]')?.textContent,
      hiddenForm: !!document.querySelector('form[data-form="split-segment"][data-id="9200020"]'),
      visibleLast300: !!document.querySelector('form[data-form="split-segment"][data-id="9300019"]'),
      absentLast300: !!document.querySelector('form[data-form="split-segment"][data-id="9300299"]'),
      track20Toggle: !!document.querySelector('[data-act="segments-toggle"][data-track="9100"]'),
    };
    document.querySelector('[data-act="segments-toggle"][data-track="9200"]').click();
    const expanded21 = {
      rows: document.querySelectorAll('.dd-segrow').length,
      form21: !!document.querySelector('form[data-form="split-segment"][data-id="9200020"]'),
      button21: document.querySelector('[data-act="segments-toggle"][data-track="9200"]')?.textContent,
      expanded21: document.querySelector('[data-act="segments-toggle"][data-track="9200"]')?.getAttribute('aria-expanded'),
      note21: document.querySelector('[data-act="segments-toggle"][data-track="9200"]')?.closest('.dd-segmore')?.querySelector('.dd-formnote')?.textContent,
    };
    document.querySelector('[data-act="segments-toggle"][data-track="9300"]').click();
    const expanded300 = {
      rows: document.querySelectorAll('.dd-segrow').length,
      form300: !!document.querySelector('form[data-form="split-segment"][data-id="9300299"]'),
      button21: document.querySelector('[data-act="segments-toggle"][data-track="9200"]')?.textContent,
      button300: document.querySelector('[data-act="segments-toggle"][data-track="9300"]')?.textContent,
    };
    document.querySelector('[data-act="segments-toggle"][data-track="9300"]').click();
    const collapsed300 = {
      rows: document.querySelectorAll('.dd-segrow').length,
      form300: !!document.querySelector('form[data-form="split-segment"][data-id="9300299"]'),
      button300: document.querySelector('[data-act="segments-toggle"][data-track="9300"]')?.textContent,
    };
    HSApp.state.tracks = originalTracks;
    HSApp.state.identityTotal = originalTotal;
    HSApp.state.segmentsExpanded = {};
    HSApp.paint();
    return {
      collapsed, expanded21, expanded300, collapsed300,
      restored: {
        rows: document.querySelectorAll('.dd-segrow').length,
        toggles: document.querySelectorAll('[data-act="segments-toggle"]').length,
        note: !!document.querySelector('.dd-segmore'),
      },
    };
  `);
  check(out.collapsed.rows === 60 && out.collapsed.toggles === 2 && out.collapsed.note21.includes('Showing 20 of 21 segments') && out.collapsed.note21.includes('Showing 20 of 300 segments') &&
    out.collapsed.button21 === 'Show all 21' && out.collapsed.button300 === 'Show all 300' && !out.collapsed.hiddenForm && out.collapsed.visibleLast300 &&
    !out.collapsed.absentLast300 && !out.collapsed.track20Toggle, 'Large tracks start with first 20 segments plus accessible show-all control', out.collapsed);
  check(out.expanded21.rows === 61 && out.expanded21.form21 && out.expanded21.button21 === 'Show first 20' && out.expanded21.expanded21 === 'true' && out.expanded21.note21 === 'Showing 21 of 21 segments', 'Expanding a 21-segment track shows every segment and updates its count/button', out.expanded21);
  check(out.expanded300.rows === 341 && out.expanded300.form300 && out.expanded300.button21 === 'Show first 20' && out.expanded300.button300 === 'Show first 20', 'Expanding a 300-segment track reveals all segments without affecting the other track', out.expanded300);
  check(out.collapsed300.rows === 61 && !out.collapsed300.form300 && out.collapsed300.button300 === 'Show all 300', 'Collapsing the 300-segment track returns it to the first 20 rows', out.collapsed300);
  check(out.restored.rows === originalSegs.rows && out.restored.toggles === 0 && !out.restored.note, 'Restoring the fixture returns the original Setup identities unchanged', out.restored);
} catch (err) {
  console.error(err);
  process.exitCode = 1;
}

console.log('\nSegment window errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails() + (process.exitCode ? 1 : 0);
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL SEGMENT WINDOW CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
