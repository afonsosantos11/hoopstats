// Browser parity checks for the review decided/manual lists at scale.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, DB_PATH, SHOTS_DIR).
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown } from './harness.mjs';

console.log('=== Review decided/manual list stress parity ===');
await go(BASE + '/#/g/1/review');
await waitFor(`document.querySelectorAll('.dd-qcard').length === 6`);

const stress = await ev(`
  const base = HSApp.state.queue[0];
  const origEvents = HSApp.state.events.slice();
  const pending = origEvents.filter((e) => e.status === 'pending');
  const mk = (id, extra) => Object.assign({}, base, {
    id, source: 'auto', status: 'confirmed', decided_at: null, player_id: 1, start_s: 1,
    payload: {}, type: 'shot',
  }, extra);
  const stamps = [
    undefined, null, '', '2025-03-01T12:00:00Z', '2025-03-01T12:00:00Z',
    '2025-02-01T08:00:00Z', '2025-04-01T09:30:00Z', '2025-01-01T00:00:00Z',
  ];
  const auto = [];
  for (let i = 0; i < 600; i++) {
    const stamp = stamps[(i * 17) % stamps.length];
    auto.push(mk(800000 + i, {
      type: i % 3 === 0 ? 'shot' : i % 3 === 1 ? 'free_throw' : 'rebound',
      status: i % 5 === 0 ? 'rejected' : 'confirmed',
      decided_at: stamp,
      player_id: (i % 10) + 1,
      start_s: 10 + i,
      payload: i % 3 === 0 ? { made: i % 2 === 0, points: i % 7 === 0 ? 3 : 2 } : i % 3 === 1 ? { made: i % 2 === 0 } : {},
    }));
  }
  auto.push(mk(899999, { status: 'pending', decided_at: '2025-05-01T00:00:00Z' }));
  const manual = [];
  for (let i = 0; i < 200; i++) {
    manual.push(Object.assign({}, base, {
      id: 900000 + i,
      type: i % 3 === 0 ? 'shot' : i % 3 === 1 ? 'free_throw' : 'rebound',
      status: 'confirmed',
      source: 'manual',
      player_id: (i % 10) + 1,
      start_s: 5 + ((i * 11) % 23),
      payload: { made: i % 2 === 0 },
    }));
  }
  const events = pending.concat(auto, manual);
  HSApp.state.events = events;
  HSApp.state.queue = pending.slice();
  HSApp.state.filters = { period: '', group: 'all', team: '' };
  HSApp.state.selectedId = pending[0].id;
  HSApp.state.lastDecidedId = null;
  HSApp.state.showAllDecided = false;
  HSApp.state.manualShow = false;
  HSApp.paint();
  const decided = events.filter((e) => e.source === 'auto' && e.status !== 'pending')
    .sort((a, b) => String(b.decided_at || '').localeCompare(String(a.decided_at || '')) || b.id - a.id);
  const manualSorted = events.filter((e) => e.source === 'manual')
    .sort((a, b) => a.start_s - b.start_s || a.id - b.id);
  window.__reviewStress = {
    decidedIds: decided.map((e) => e.id),
    manualIds: manualSorted.map((e) => e.id),
  };
  const dl = document.querySelector('.dd-decided[aria-label="Decided calls"]');
  const ml = document.querySelector('.dd-manuallist');
  return {
    decidedIds: [...dl.querySelectorAll('.dd-decidedrows .dd-decideditem [data-act="undo-event"]')].map((x) => Number(x.dataset.id)),
    expectedTop: decided.slice(0, 4).map((e) => e.id),
    decidedCount: decided.length,
    manualCount: manualSorted.length,
    decidedLabel: dl.querySelector('.dd-decidedlbl').textContent,
    decidedToggle: dl.querySelector('[data-act="toggle-decided"]') && dl.querySelector('[data-act="toggle-decided"]').textContent,
    decidedClass: dl.className,
    manualRows: ml.querySelectorAll('.dd-decideditem').length,
    manualLabel: ml.querySelector('.dd-decidedlbl').textContent,
    manualToggle: ml.querySelector('[data-act="toggle-manual"]') && ml.querySelector('[data-act="toggle-manual"]').textContent,
    manualExpanded: ml.querySelector('[data-act="toggle-manual"]') && ml.querySelector('[data-act="toggle-manual"]').getAttribute('aria-expanded'),
  };
`);
check(stress.decidedCount === 600 && stress.manualCount === 200, 'Stress fixture has 600 decided auto calls and 200 manual calls', { decided: stress.decidedCount, manual: stress.manualCount });
check(JSON.stringify(stress.decidedIds) === JSON.stringify(stress.expectedTop) && stress.decidedIds.length === 4, 'Collapsed decided list shows the exact top 4 in full-sort order', stress);
check(stress.decidedLabel === 'Recently decided · 600' && stress.decidedToggle === 'Show all 600' && !/\ball\b/.test(stress.decidedClass), 'Collapsed decided list keeps its count, toggle and class', stress);
check(stress.manualRows === 0 && stress.manualLabel === 'Manual calls · 200' && stress.manualToggle === 'Show' && stress.manualExpanded === 'false', 'Collapsed manual list shows count only', stress);

await ev(`document.querySelector('[data-act="toggle-decided"]').click(); return true;`);
await waitFor(`document.querySelector('.dd-decided.all') && document.querySelectorAll('.dd-decided[aria-label="Decided calls"] .dd-decidedrows .dd-decideditem').length === 600`);
const all = await ev(`
  const dl = document.querySelector('.dd-decided[aria-label="Decided calls"]');
  return {
    ids: [...dl.querySelectorAll('.dd-decidedrows .dd-decideditem [data-act="undo-event"]')].map((x) => Number(x.dataset.id)),
    expected: window.__reviewStress.decidedIds,
    label: dl.querySelector('.dd-decidedlbl').textContent,
    toggle: dl.querySelector('[data-act="toggle-decided"]').textContent,
    cls: dl.className,
  };
`);
check(JSON.stringify(all.ids) === JSON.stringify(all.expected), 'Show all decided list renders every call in full-sort order including timestamp ties', { count: all.ids.length, first: all.ids.slice(0, 5) });
check(all.label === 'All decided calls · 600' && all.toggle === 'Show recent' && /\ball\b/.test(all.cls), 'Show all decided header/toggle/class', { label: all.label, toggle: all.toggle, cls: all.cls });

await ev(`document.querySelector('[data-act="toggle-decided"]').click(); return true;`);
await waitFor(`!document.querySelector('.dd-decided.all') && document.querySelectorAll('.dd-decided[aria-label="Decided calls"] .dd-decidedrows .dd-decideditem').length === 4`);
const recent = await ev(`
  const dl = document.querySelector('.dd-decided[aria-label="Decided calls"]');
  return {
    ids: [...dl.querySelectorAll('.dd-decidedrows .dd-decideditem [data-act="undo-event"]')].map((x) => Number(x.dataset.id)),
    label: dl.querySelector('.dd-decidedlbl').textContent,
    toggle: dl.querySelector('[data-act="toggle-decided"]').textContent,
  };
`);
check(JSON.stringify(recent.ids) === JSON.stringify(stress.expectedTop) && recent.label === 'Recently decided · 600' && recent.toggle === 'Show all 600', 'Show recent collapses back to the same top 4', recent);

await ev(`document.querySelector('[data-act="toggle-manual"]').click(); return true;`);
await waitFor(`document.querySelector('.dd-manuallist.all') && document.querySelectorAll('.dd-manuallist .dd-decideditem').length === 200`);
const manualAll = await ev(`
  const ml = document.querySelector('.dd-manuallist');
  return {
    ids: [...ml.querySelectorAll('.dd-decideditem [data-act="delete-event"]')].map((x) => Number(x.dataset.id)),
    expected: window.__reviewStress.manualIds,
    label: ml.querySelector('.dd-decidedlbl').textContent,
    toggle: ml.querySelector('[data-act="toggle-manual"]').textContent,
    expanded: ml.querySelector('[data-act="toggle-manual"]').getAttribute('aria-expanded'),
    cls: ml.className,
  };
`);
check(JSON.stringify(manualAll.ids) === JSON.stringify(manualAll.expected), 'Expanded manual list sorts every call by start_s then id including ties', { count: manualAll.ids.length, first: manualAll.ids.slice(0, 5) });
check(manualAll.label === 'Manual calls · 200' && manualAll.toggle === 'Hide' && manualAll.expanded === 'true' && /\ball\b/.test(manualAll.cls), 'Expanded manual header/toggle/class', { label: manualAll.label, toggle: manualAll.toggle, expanded: manualAll.expanded, cls: manualAll.cls });

await ev(`document.querySelector('[data-act="toggle-manual"]').click(); return true;`);
await waitFor(`!document.querySelector('.dd-manuallist.all') && document.querySelectorAll('.dd-manuallist .dd-decideditem').length === 0`);
const manualClosed = await ev(`
  const ml = document.querySelector('.dd-manuallist');
  return {
    label: ml.querySelector('.dd-decidedlbl').textContent,
    toggle: ml.querySelector('[data-act="toggle-manual"]').textContent,
    expanded: ml.querySelector('[data-act="toggle-manual"]').getAttribute('aria-expanded'),
    rows: ml.querySelectorAll('.dd-decideditem').length,
  };
`);
check(manualClosed.rows === 0 && manualClosed.label === 'Manual calls · 200' && manualClosed.toggle === 'Show' && manualClosed.expanded === 'false', 'Manual list collapses back to the count-only panel', manualClosed);

const target = await ev(`
  HSApp.state.lastDecidedId = 800003;
  const explicit = HSApp.lastDecidedTarget();
  HSApp.state.lastDecidedId = null;
  const fallback = HSApp.lastDecidedTarget();
  HSApp.state.lastDecidedId = 999999;
  const missing = HSApp.lastDecidedTarget();
  return {
    explicit: explicit && explicit.id,
    fallback: fallback && fallback.id,
    missing: missing && missing.id,
    expected: window.__reviewStress.decidedIds[0],
  };
`);
check(target.explicit === 800003 && target.fallback === target.expected && target.missing === target.expected, 'lastDecidedTarget keeps explicit-id and most-recent fallback behavior', target);

console.log('=== Windowed huge decided/manual lists ===');
await ev(`
  const base = HSApp.state.events.find((e) => e.source === 'auto') || HSApp.state.events[0];
  const pending = HSApp.state.events.filter((e) => e.status === 'pending');
  const auto = [];
  for (let i = 0; i < 2500; i++) {
    auto.push(Object.assign({}, base, {
      id: 800000 + i, source: 'auto', status: 'confirmed', type: 'shot', player_id: 1, start_s: 1,
      payload: { made: true, points: 2 }, decided_at: '2026-01-01T00:00:' + String(i % 60).padStart(2, '0'),
    }));
  }
  const manual = [];
  for (let i = 0; i < 1500; i++) {
    manual.push(Object.assign({}, base, {
      id: 900000 + i, source: 'manual', status: 'confirmed', type: 'shot', player_id: 1, start_s: i,
      payload: { made: true, points: 2 },
    }));
  }
  HSApp.state.events = pending.concat(auto, manual);
  HSApp.state.queue = pending.slice();
  HSApp.state.filters = { period: '', group: 'all', team: '' };
  HSApp.state.showAllDecided = false; HSApp.state.decidedLimit = 1000;
  HSApp.state.manualShow = false; HSApp.state.manualLimit = 1000;
  HSApp.paint();
  return true;
`);
await ev(`document.querySelector('[data-act="toggle-decided"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-decided[aria-label="Decided calls"] .dd-decidedrows .dd-decideditem').length === 1000`);
let huge = await ev(`
  const dl = document.querySelector('.dd-decided[aria-label="Decided calls"]');
  const more = dl.querySelector('[data-act="show-more-decided"]');
  return { rows: dl.querySelectorAll('.dd-decidedrows .dd-decideditem').length, more: more && more.textContent };
`);
check(huge.rows === 1000 && huge.more === 'Show 1000 more (1500 remaining)', 'Huge decided list initially windows 1000 rows with show-more', huge);
await ev(`document.querySelector('[data-act="show-more-decided"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-decided[aria-label="Decided calls"] .dd-decidedrows .dd-decideditem').length === 2000`);
await ev(`document.querySelector('[data-act="show-more-decided"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-decided[aria-label="Decided calls"] .dd-decidedrows .dd-decideditem').length === 2500`);
huge = await ev(`
  const dl = document.querySelector('.dd-decided[aria-label="Decided calls"]');
  return { rows: dl.querySelectorAll('.dd-decidedrows .dd-decideditem').length, more: !!dl.querySelector('[data-act="show-more-decided"]') };
`);
check(huge.rows === 2500 && !huge.more, 'Show-more reaches every decided call and removes its button', huge);

await ev(`document.querySelector('[data-act="toggle-manual"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-manuallist .dd-decidedrows .dd-decideditem').length === 1000`);
huge = await ev(`
  const ml = document.querySelector('.dd-manuallist');
  const more = ml.querySelector('[data-act="show-more-manual"]');
  return { rows: ml.querySelectorAll('.dd-decidedrows .dd-decideditem').length, more: more && more.textContent };
`);
check(huge.rows === 1000 && huge.more === 'Show 1000 more (500 remaining)', 'Huge manual list initially windows 1000 rows with show-more', huge);
await ev(`document.querySelector('[data-act="show-more-manual"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-manuallist .dd-decidedrows .dd-decideditem').length === 1500`);
huge = await ev(`
  const ml = document.querySelector('.dd-manuallist');
  return { rows: ml.querySelectorAll('.dd-decidedrows .dd-decideditem').length, more: !!ml.querySelector('[data-act="show-more-manual"]') };
`);
check(huge.rows === 1500 && !huge.more, 'Show-more reaches every manual call and removes its button', huge);

console.log('\nReview-list parity errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL REVIEW LIST PARITY CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
