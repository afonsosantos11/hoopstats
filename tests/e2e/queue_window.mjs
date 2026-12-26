// Browser regression checks for the large review queue window and lazy Jump-to-call.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, PYTHON, DB_PATH, SHOTS_DIR).
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown, apiGet } from './harness.mjs';

const COUNT = 20000;
const WINDOW = 50;
const winStart = (idx, total) => Math.max(0, Math.min(idx - Math.floor(WINDOW / 2), total - WINDOW));

// ---------- small queues stay byte-identical (no window, no lazy Jump) ----------
console.log('=== Small queue parity ===');
const initialQueue = await apiGet('/games/1/review');
await go(BASE + '/#/g/1/review');
await waitFor(`document.querySelectorAll('.dd-qcard').length === ${initialQueue.length} && HSApp.state.queue.length === ${initialQueue.length}`);
const small = await ev(`
  const q = document.querySelector('.dd-queue');
  const j = document.querySelector('[data-change="jump-call"]');
  const s = HSApp.state;
  s.selectedId = s.queue[1].id;
  HSApp.paintSelection();
  const inc = document.getElementById('app').innerHTML;
  s.selectedId = s.queue[1].id;
  HSApp.paint();
  return {
    qcards: document.querySelectorAll('.dd-qcard').length,
    info: document.querySelector('.dd-queueinfo') ? document.querySelector('.dd-queueinfo').textContent : null,
    attrs: q ? [...q.attributes].map(a => a.name).sort() : [],
    lazyJump: j ? j.hasAttribute('data-lazy-jump') : null,
    jumpOptions: j ? j.options.length : 0,
    on: document.querySelectorAll('.dd-qcard.on').length,
    aria: document.querySelectorAll('.dd-qcard[aria-current="true"]').length,
    equal: inc === document.getElementById('app').innerHTML,
  };
`);
check(initialQueue.length > 0 && initialQueue.length <= 200 && small.qcards === initialQueue.length && small.info === null &&
  small.attrs.join(',') === 'aria-label,class' && small.lazyJump === false && small.jumpOptions === initialQueue.length &&
  small.on === 1 && small.aria === 1 && small.equal,
  'Small queue renders all cards, full Jump options and identical markup', { smallCount: initialQueue.length, ...small });

// ---------- deterministic 20,000-pending fixture ----------
console.log('=== 20,000-pending stress fixture ===');
const stress = await ev(`
  const WINDOW = ${WINDOW};
  const winStart = (idx, total) => Math.max(0, Math.min(idx - Math.floor(WINDOW / 2), total - WINDOW));
  const s = HSApp.state;
  const homeTeam = s.teams.find(t => t.id === s.game.home_team_id);
  const awayTeam = s.teams.find(t => t.id === s.game.away_team_id);
  const hp = homeTeam.players[0], ap = awayTeam.players[0];
  const nonShotTypes = ['free_throw', 'rebound', 'assist', 'steal', 'foul'];
  const pending = [];
  for (let i = 0; i < ${COUNT}; i++) {
    const isShot = i % 3 !== 0;
    let type, payload;
    if (isShot) {
      type = 'shot';
      payload = { made: i % 2 === 0, points: i % 5 === 0 ? 3 : 2, x: 8 + (i % 10), y: 5 + (i % 5) };
    } else {
      type = nonShotTypes[Math.floor(i / 3) % nonShotTypes.length];
      payload = type === 'free_throw' ? { made: i % 2 === 0 } : {};
    }
    pending.push({
      id: 700000 + i, game_id: 1, type, status: 'pending', source: 'auto',
      confidence: 0.72, detector: 'stress', detector_version: '1', track_id: null,
      player_id: i % 2 ? ap.id : hp.id, team_id: i % 2 ? awayTeam.id : homeTeam.id,
      start_s: 1 + ((i * 7) % 470) + (i % 100) * 0.001, end_s: null,
      payload, related_event_id: null, period: 'Q1', decided_at: null, reopened_at: null,
    });
  }
  const stress = { pending, events: pending.slice(), nextId: 900000, allQueue: null };
  window.__queueStress = stress;
  const realFetch = window.fetch.bind(window);
  const respond = (data, status) => Promise.resolve(new Response(JSON.stringify(data), {
    status: status || 200, headers: { 'Content-Type': 'application/json' },
  }));
  window.fetch = function (url, opts) {
    const u = typeof url === 'string' ? url : (url && url.url) || '';
    const method = (opts && opts.method) || 'GET';
    if (u === '/api/games/1/review-state' && method === 'GET') {
      const pendingCount = stress.events.filter(e => e.status === 'pending').length;
      return respond({ stats: Object.assign({}, s.stats, { pending_count: pendingCount }), events: stress.events });
    }
    if (u === '/api/games/1/events' && method === 'POST') {
      const body = JSON.parse((opts && opts.body) || '{}');
      const created = {
        id: stress.nextId++, game_id: 1, type: body.type, status: 'confirmed', source: 'manual',
        confidence: null, detector: null, detector_version: null, track_id: null,
        player_id: body.player_id == null ? null : body.player_id, team_id: body.team_id == null ? null : body.team_id,
        start_s: body.start_s, end_s: body.end_s == null ? null : body.end_s,
        payload: body.payload || {}, related_event_id: null, period: 'Q1',
        decided_at: '2026-01-01T00:00:00.000Z', reopened_at: null,
      };
      stress.events.push(created);
      return respond(created, 201);
    }
    if (/^\\/api\\/events\\/\\d+$/.test(u) && method === 'PATCH') {
      const id = Number(u.split('/').pop());
      const body = JSON.parse((opts && opts.body) || '{}');
      const ev = stress.events.find(e => e.id === id);
      if (!ev) return respond({ detail: 'event not found' }, 404);
      if (body.status) {
        ev.status = body.status;
        if (body.status === 'pending') { ev.decided_at = null; ev.reopened_at = '2026-01-01T00:00:01.000Z'; }
        else { ev.decided_at = '2026-01-01T00:00:01.000Z'; ev.reopened_at = null; }
      }
      if (body.payload) ev.payload = body.payload;
      if ('player_id' in body) ev.player_id = body.player_id;
      if ('team_id' in body) ev.team_id = body.team_id;
      return respond(ev);
    }
    return realFetch(url, opts);
  };
  window.__queueSnap = function () {
    const vis = HSApp.filteredQueue();
    const queue = document.querySelector('.dd-queue');
    const cards = [...document.querySelectorAll('.dd-qcard')];
    const ids = cards.map(c => Number(c.dataset.id));
    const first = queue && queue.dataset.windowStart != null ? Number(queue.dataset.windowStart) : 0;
    const last = queue && queue.dataset.windowEnd != null ? Number(queue.dataset.windowEnd) : vis.length;
    const j = document.querySelector('[data-change="jump-call"]');
    const onCards = [...document.querySelectorAll('.dd-qcard.on')];
    return {
      visible: vis.length,
      queueLength: s.queue.length,
      pending: s.stats ? s.stats.pending_count : null,
      selectedId: s.selectedId,
      idx: vis.findIndex(q => q.id === s.selectedId),
      first, last,
      ids,
      expected: vis.slice(first, last).map(q => q.id),
      expectedStart: winStart(vis.findIndex(q => q.id === s.selectedId), vis.length),
      info: document.querySelector('.dd-queueinfo') ? document.querySelector('.dd-queueinfo').textContent : null,
      windowAttrs: queue ? [queue.dataset.windowStart, queue.dataset.windowEnd].map(v => v == null ? null : Number(v)) : null,
      lazyJump: j ? j.hasAttribute('data-lazy-jump') : null,
      jumpOptions: j ? j.options.length : 0,
      jumpValue: j ? j.value : null,
      onId: onCards.length === 1 ? Number(onCards[0].dataset.id) : null,
      onCount: onCards.length,
      ariaCount: document.querySelectorAll('.dd-qcard[aria-current="true"]').length,
      meta: document.querySelector('.dd-meta') ? document.querySelector('.dd-meta').textContent : null,
      h1: document.querySelector('h1') ? document.querySelector('h1').textContent : null,
      nodes: document.querySelectorAll('*').length,
      vids: document.querySelectorAll('video.dd-video').length,
    };
  };
  s.events = stress.events;
  s.queue = HSApp.reviewQueue(s.events);
  stress.allQueue = s.queue;
  s.stats = Object.assign({}, s.stats, { pending_count: s.queue.length });
  s.filters = { period: '', group: 'all', team: '' };
  s.selectedId = s.queue[0].id;
  s.showAllDecided = false; s.manualShow = false; s.editId = null; s.manualOpen = false; s.lastDecidedId = null;
  HSApp.paint();
  window.__queueSnapNow = window.__queueSnap();
  return {
    pending: s.queue.length,
    shots: s.queue.filter(q => q.type === 'shot').length,
    snap: window.__queueSnapNow,
    infoExpected: 'Showing calls 1–${WINDOW} of ${COUNT}. Use N/P or Jump to call to reach the rest.',
  };
`);

let snap = await ev(`return window.__queueSnap();`);
check(stress.pending === COUNT && stress.shots === 13333, 'Stress fixture has 20,000 pending calls including 13,333 shots', { pending: stress.pending, shots: stress.shots });
check(snap.visible === COUNT && snap.ids.length === WINDOW && snap.ids.join(',') === snap.expected.join(',') &&
  snap.first === 0 && snap.last === WINDOW && snap.expectedStart === 0 && snap.onId === snap.selectedId &&
  snap.onCount === 1 && snap.ariaCount === 1 && snap.info === stress.infoExpected &&
  snap.windowAttrs[0] === 0 && snap.windowAttrs[1] === WINDOW && snap.lazyJump === true && snap.jumpOptions === 1 &&
  snap.jumpValue === String(snap.selectedId) && snap.vids === 1 && snap.nodes < 6000 && /Call 1 of 20000/.test(snap.meta || ''),
  'Initial stress Review renders a 50-card window, info line and single-option lazy Jump', snap);

// ---------- filter change to Shots ----------
console.log('=== Filter to Shots ===');
const filtered = await ev(`
  const fg = document.querySelector('[data-change="filter-group"]');
  fg.focus();
  fg.value = 'shots';
  fg.dispatchEvent(new Event('change', { bubbles: true }));
  return {
    snap: window.__queueSnap(),
    focus: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.change : null,
    value: document.querySelector('[data-change="filter-group"]').value,
  };
`);
snap = filtered.snap;
check(filtered.value === 'shots' && filtered.focus === 'filter-group' && snap.visible === 13333 &&
  snap.ids.length === WINDOW && snap.idx >= 0 && snap.first === snap.expectedStart && snap.last === snap.first + WINDOW &&
  snap.ids.join(',') === snap.expected.join(',') && snap.info === `Showing calls ${snap.first + 1}–${snap.last} of 13333. Use N/P or Jump to call to reach the rest.` &&
  snap.onId === snap.selectedId && snap.onCount === 1 && snap.ariaCount === 1 && snap.lazyJump === true && snap.jumpOptions === 1 &&
  snap.jumpValue === String(snap.selectedId) && /of 13333/.test(snap.meta || '') && snap.nodes < 6000,
  'Filtering to 13,333 shots keeps a 50-card window and lazy Jump with focus preserved', filtered);

// ---------- click a card, then N/P across both window boundaries ----------
console.log('=== Card click and N/P across window boundaries ===');
const clickNav = await ev(`
  const first = window.__queueSnap();
  const refs = {
    shell: document.querySelector('.dd'), queue: document.querySelector('.dd-queue'),
    evidence: document.querySelector('.dd-evidence'), svg: document.querySelector('.dd-evidence .court-svg'),
    video: document.querySelector('video.dd-video'), jumpsel: document.querySelector('[data-change="jump-call"]'),
  };
  const cards = [...document.querySelectorAll('.dd-qcard')];
  const lastCard = cards[cards.length - 1];
  lastCard.click();
  const clicked = window.__queueSnap();
  const afterClickRefs = {
    sameShell: document.querySelector('.dd') === refs.shell,
    sameQueue: document.querySelector('.dd-queue') === refs.queue,
    sameEvidence: document.querySelector('.dd-evidence') === refs.evidence,
    sameSvg: document.querySelector('.dd-evidence .court-svg') === refs.svg,
    sameVideo: document.querySelector('video.dd-video') === refs.video,
    sameJump: document.querySelector('[data-change="jump-call"]') === refs.jumpsel,
  };
  document.activeElement && document.activeElement.blur && document.activeElement.blur();
  const dispatchKey = (k) => document.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }));
  dispatchKey('n');
  const afterN = window.__queueSnap();
  const afterNRefs = {
    sameShell: document.querySelector('.dd') === refs.shell,
    sameEvidence: document.querySelector('.dd-evidence') === refs.evidence,
    sameSvg: document.querySelector('.dd-evidence .court-svg') === refs.svg,
    sameVideo: document.querySelector('video.dd-video') === refs.video,
  };
  const pFirst = [...document.querySelectorAll('.dd-qcard')][0];
  pFirst.click();
  const beforeP = window.__queueSnap();
  document.activeElement && document.activeElement.blur && document.activeElement.blur();
  dispatchKey('p');
  const afterP = window.__queueSnap();
  return { first, clicked, afterClickRefs, afterN, afterNRefs, beforeP, afterP };
`);
check(clickNav.clicked.selectedId === clickNav.first.ids[WINDOW - 1] && clickNav.clicked.onId === clickNav.clicked.selectedId &&
  clickNav.clicked.first === clickNav.first.first && clickNav.clicked.last === clickNav.first.last &&
  clickNav.clicked.ids.join(',') === clickNav.first.ids.join(',') && clickNav.clicked.jumpValue === String(clickNav.clicked.selectedId) &&
  Object.values(clickNav.afterClickRefs).every(Boolean),
  'Clicking a card in the window selects it and keeps shell/queue/evidence/svg/video/jump nodes', clickNav.clicked);

const afterN = clickNav.afterN;
const expectedNWindowStart = winStart(clickNav.first.last, afterN.visible);
check(afterN.idx === clickNav.first.last && afterN.first === expectedNWindowStart &&
  afterN.last === afterN.first + WINDOW && afterN.ids.join(',') === afterN.expected.join(',') &&
  afterN.ids.length === WINDOW && afterN.onId === afterN.selectedId && afterN.onCount === 1 && afterN.ariaCount === 1 &&
  afterN.info === `Showing calls ${afterN.first + 1}–${afterN.last} of 13333. Use N/P or Jump to call to reach the rest.` &&
  Object.values(clickNav.afterNRefs).every(Boolean),
  'N across the upper window boundary recenters the window and keeps shell/evidence/svg/video', afterN);

const afterP = clickNav.afterP;
const expectedPWindowStart = winStart(clickNav.beforeP.idx - 1, afterP.visible);
check(afterP.idx === clickNav.beforeP.idx - 1 && afterP.ids.length === WINDOW &&
  afterP.first === expectedPWindowStart && afterP.last === afterP.first + WINDOW &&
  afterP.ids.join(',') === afterP.expected.join(',') && afterP.onId === afterP.selectedId &&
  afterP.onCount === 1 && afterP.ariaCount === 1 &&
  afterP.info === `Showing calls ${afterP.first + 1}–${afterP.last} of ${afterP.visible}. Use N/P or Jump to call to reach the rest.`,
  'P across the lower window boundary recenters the window and keeps selection/highlight exact', afterP);

// ---------- lazy Jump hydration and jumping to a far call ----------
console.log('=== Lazy Jump hydration and far-call jump ===');
const hydration = await ev(`
  const el = document.querySelector('[data-change="jump-call"]');
  const before = { value: el.value, lazy: el.hasAttribute('data-lazy-jump'), options: el.options.length, selectedId: HSApp.state.selectedId };
  const t0 = performance.now();
  el.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
  const ms = performance.now() - t0;
  const vis = HSApp.filteredQueue();
  const far = vis[10000];
  return {
    before, ms, lazy: el.hasAttribute('data-lazy-jump'), options: el.options.length, visible: vis.length,
    value: el.value, selectedId: HSApp.state.selectedId, farId: far.id,
    farLabel: el.options[10000] ? el.options[10000].textContent : null,
    farSelected: el.options[10000] ? el.options[10000].selected : null,
  };
`);
check(hydration.before.lazy === true && hydration.before.options === 1 && hydration.lazy === false &&
  hydration.options === hydration.visible && hydration.options === 13333 && hydration.value === hydration.before.value &&
  hydration.selectedId === hydration.before.selectedId,
  'Focusing the lazy Jump hydrates all 13,333 options and preserves the selected call', { ms: hydration.ms, ...hydration });

await ev(`window.__jumpRefs = { shell: document.querySelector('.dd'), evidence: document.querySelector('.dd-evidence'), svg: document.querySelector('.dd-evidence .court-svg'), video: document.querySelector('video.dd-video') }; return true;`);
const jumped = await ev(`
  const el = document.querySelector('[data-change="jump-call"]');
  const target = ${hydration.farId};
  el.value = String(target);
  el.dispatchEvent(new Event('change', { bubbles: true }));
  return {
    snap: window.__queueSnap(),
    jumpValue: el.value,
    sameShell: document.querySelector('.dd') === window.__jumpRefs.shell,
    sameEvidence: document.querySelector('.dd-evidence') === window.__jumpRefs.evidence,
    sameSvg: document.querySelector('.dd-evidence .court-svg') === window.__jumpRefs.svg,
    sameVideo: document.querySelector('video.dd-video') === window.__jumpRefs.video,
  };
`);
const farSnap = jumped.snap;
check(farSnap.selectedId === hydration.farId && farSnap.idx === 10000 && farSnap.first === winStart(10000, 13333) &&
  farSnap.last === farSnap.first + WINDOW && farSnap.ids.length === WINDOW && farSnap.ids.join(',') === farSnap.expected.join(',') &&
  farSnap.onId === hydration.farId && farSnap.onCount === 1 && farSnap.ariaCount === 1 &&
  farSnap.info === `Showing calls ${farSnap.first + 1}–${farSnap.last} of 13333. Use N/P or Jump to call to reach the rest.` &&
  farSnap.jumpOptions === 13333 && farSnap.jumpValue === String(hydration.farId) && /Call 10001 of 13333/.test(farSnap.meta || '') &&
  jumped.sameShell && jumped.sameEvidence && jumped.sameSvg && jumped.sameVideo,
  'Jumping to a far call recenters the 50-card window and keeps shell/evidence/svg/video', jumped);

// ---------- more filter changes + pointer hydration ----------
console.log('=== Filter changes and pointer hydration ===');
const filterChanges = await ev(`
  const setGroup = (value) => {
    const el = document.querySelector('[data-change="filter-group"]');
    el.value = value;
    el.dispatchEvent(new Event('change', { bubbles: true }));
  };
  setGroup('free_throws');
  const freeThrows = window.__queueSnap();
  setGroup('all');
  const all = window.__queueSnap();
  const el = document.querySelector('[data-change="jump-call"]');
  const before = { value: el.value, lazy: el.hasAttribute('data-lazy-jump'), options: el.options.length, selectedId: HSApp.state.selectedId };
  const t0 = performance.now();
  el.dispatchEvent(new Event('pointerdown', { bubbles: true }));
  const ms = performance.now() - t0;
  return {
    freeThrows, all, before, ms,
    hydratedLazy: el.hasAttribute('data-lazy-jump'), hydratedOptions: el.options.length,
    hydratedValue: el.value, hydratedSelectedId: HSApp.state.selectedId,
  };
`);
check(filterChanges.freeThrows.visible === 1334 && filterChanges.freeThrows.ids.length === WINDOW &&
  filterChanges.freeThrows.ids.join(',') === filterChanges.freeThrows.expected.join(',') &&
  filterChanges.freeThrows.info === `Showing calls ${filterChanges.freeThrows.first + 1}–${filterChanges.freeThrows.last} of 1334. Use N/P or Jump to call to reach the rest.` &&
  filterChanges.freeThrows.lazyJump === true && filterChanges.freeThrows.jumpOptions === 1 &&
  filterChanges.all.visible === COUNT && filterChanges.all.ids.length === WINDOW &&
  filterChanges.all.ids.join(',') === filterChanges.all.expected.join(',') &&
  filterChanges.all.lazyJump === true && filterChanges.all.jumpOptions === 1 &&
  filterChanges.before.lazy === true && filterChanges.hydratedLazy === false && filterChanges.hydratedOptions === COUNT &&
  filterChanges.hydratedValue === filterChanges.before.value && filterChanges.hydratedSelectedId === filterChanges.before.selectedId,
  'Shots -> Free throws -> All keeps windowed rendering and pointerdown hydrates all 20,000 Jump options without dropping selection',
  { freeThrows: filterChanges.freeThrows, all: filterChanges.all, hydrateMs: filterChanges.ms, ...filterChanges.before });

// ---------- decide / undo / manual actions on the stress fixture ----------
console.log('=== Decide / undo / manual on stress fixture ===');
const actions = await ev(`
  const setGroup = (value) => {
    const el = document.querySelector('[data-change="filter-group"]');
    el.value = value;
    el.dispatchEvent(new Event('change', { bubbles: true }));
  };
  setGroup('shots');
  const s = HSApp.state;
  const before = window.__queueSnap();
  const curId = s.selectedId;
  document.querySelector('[data-act="decide"][data-decision="confirm"]').click();
  return { before, curId };
`);
await waitFor(`HSApp.state.queue.length === 19999 && document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent === '19999' && !!document.querySelector('.toast .toast-act[data-act="undo-event"]')`);
const decided = await ev(`return { snap: window.__queueSnap(), status: window.__queueStress.events.find(e => e.id === ${actions.curId}).status, toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ') };`);
snap = decided.snap;
check(decided.status === 'confirmed' && snap.queueLength === 19999 && snap.pending === 19999 && snap.visible === 13332 &&
  snap.ids.length === WINDOW && snap.idx >= 0 && snap.first === snap.expectedStart && snap.ids.join(',') === snap.expected.join(',') &&
  snap.onId === snap.selectedId && snap.onCount === 1 && snap.ariaCount === 1 &&
  snap.info === `Showing calls ${snap.first + 1}–${snap.last} of 13332. Use N/P or Jump to call to reach the rest.` &&
  snap.selectedId !== actions.curId && /Posted /.test(decided.toast),
  'Confirming a call removes it from the filtered queue, recenters the window and updates the pending badge', decided);

const undoTarget = await ev(`return document.querySelector('.toast .toast-act[data-act="undo-event"]').dataset.id;`);
await ev(`document.querySelector('.toast .toast-act[data-act="undo-event"]').click(); return true;`);
await waitFor(`HSApp.state.queue.length === 20000 && document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent === '20000'`);
const undone = await ev(`return { snap: window.__queueSnap(), status: window.__queueStress.events.find(e => e.id === ${actions.curId}).status, toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ') };`);
snap = undone.snap;
check(undone.status === 'pending' && snap.selectedId === actions.curId && snap.queueLength === 20000 && snap.pending === 20000 &&
  snap.visible === 13333 && snap.ids.length === WINDOW && snap.first === snap.expectedStart &&
  snap.ids.join(',') === snap.expected.join(',') && snap.onId === actions.curId && snap.onCount === 1 && snap.ariaCount === 1 &&
  /Restored /.test(undone.toast), 'Undo restores the call, its selection, the window and the pending badge', { undoId: undoTarget, ...undone });

const manual = await ev(`
  const s = HSApp.state;
  const beforeEvents = s.events.length;
  const beforeQueue = s.queue.length;
  const beforeSnap = window.__queueSnap();
  const curId = s.selectedId;
  document.querySelector('.dd-evidence .dd-tags [data-act="manual"][data-kind="ft_made"]').click();
  return { beforeEvents, beforeQueue, beforeSnap, curId };
`);
await waitFor(`HSApp.state.events.length === ${manual.beforeEvents + 1} && !!document.querySelector('.toast')`);
const manualDone = await ev(`
  const s = HSApp.state;
  const manual = s.events.filter(e => e.source === 'manual');
  return {
    snap: window.__queueSnap(), events: s.events.length, manual: manual.length,
    manualId: manual.length ? manual[manual.length - 1].id : null,
    manualStatus: manual.length ? manual[manual.length - 1].status : null,
    logged: document.querySelectorAll('.dd-evidence .dd-manualtag').length,
    toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | '),
  };
`);
check(manualDone.events === manual.beforeEvents + 1 && manualDone.manual === 1 && manualDone.manualStatus === 'confirmed' &&
  manualDone.snap.queueLength === manual.beforeQueue && manualDone.snap.ids.length === WINDOW &&
  manualDone.snap.ids.join(',') === manual.beforeSnap.ids.join(',') && manualDone.snap.selectedId === manual.curId &&
  manualDone.snap.onId === manual.curId && manualDone.logged === 1 && /Logged /.test(manualDone.toast),
  'Adding a manual call logs it in the evidence panel without changing the pending window', manualDone);

// ---------- fallback when window DOM/state is missing ----------
console.log('=== Missing DOM fallbacks ===');
const fallbackCases = [
  ['missing .dd-queue', `document.querySelector('.dd-queue').remove();`],
  ['missing .dd-queueinfo', `document.querySelector('.dd-queueinfo').remove();`],
  ['missing jump select', `document.querySelector('.dd-jump').remove();`],
  ['missing selected card', `{ const s = HSApp.state; const vis = HSApp.filteredQueue(); const cur = HSApp.currentPending(vis); const idx = vis.findIndex(q => q.id === cur.id); const next = vis[(idx + 1) % vis.length]; s.selectedId = next.id; const card = document.querySelector('.dd-qcard[data-id="' + s.selectedId + '"]'); if (card) card.remove(); }`],
];
for (const [label, mutate] of fallbackCases) {
  const res = await ev(`
    HSApp.paint();
    ${mutate}
    HSApp.state.selectedId = HSApp.state.selectedId;
    if (${JSON.stringify(label)} === 'missing selected card') {
      HSApp.paintSelection();
    } else {
      const vis = HSApp.filteredQueue();
      const cur = HSApp.currentPending(vis);
      const idx = vis.findIndex(q => q.id === cur.id);
      HSApp.state.selectedId = vis[(idx + 1) % vis.length].id;
      HSApp.paintSelection();
    }
    const inc = document.getElementById('app').innerHTML;
    const s = window.__queueSnap();
    HSApp.paint();
    return { snap: s, equal: inc === document.getElementById('app').innerHTML };
  `);
  check(res.equal && res.snap.ids.length === WINDOW && res.snap.ids.join(',') === res.snap.expected.join(',') &&
    res.snap.onId === res.snap.selectedId && res.snap.onCount === 1 && res.snap.ariaCount === 1 &&
    res.snap.lazyJump === true && res.snap.jumpOptions === 1 && !!res.snap.info,
    'paintSelection falls back to full paint on ' + label, res);
}

// ---------- threshold boundary: 200 full, 201 windowed ----------
console.log('=== Window threshold boundary ===');
const threshold = await ev(`
  const s = HSApp.state;
  s.filters = { period: '', group: 'all', team: '' };
  s.queue = window.__queueStress.allQueue.slice(0, 200);
  s.selectedId = s.queue[0].id;
  HSApp.paint();
  const at200 = window.__queueSnap();
  s.queue = window.__queueStress.allQueue.slice(0, 201);
  s.selectedId = s.queue[0].id;
  HSApp.paint();
  const at201 = window.__queueSnap();
  return { at200, at201 };
`);
check(threshold.at200.visible === 200 && threshold.at200.ids.length === 200 && threshold.at200.info === null &&
  threshold.at200.lazyJump === false && threshold.at200.jumpOptions === 200 && threshold.at200.windowAttrs[0] == null &&
  threshold.at201.visible === 201 && threshold.at201.ids.length === WINDOW && threshold.at201.first === 0 &&
  threshold.at201.last === WINDOW && threshold.at201.windowAttrs[0] === 0 && threshold.at201.windowAttrs[1] === WINDOW &&
  threshold.at201.lazyJump === true && threshold.at201.jumpOptions === 1 && /of 201/.test(threshold.at201.info || ''),
  '200 visible calls render unchanged; 201 switches to the 50-card window and lazy Jump', threshold);

// ---------- restore clean page and verify server fixture untouched ----------
await go(BASE + '/#/g/1/review');
await waitFor(`document.querySelectorAll('.dd-qcard').length === ${initialQueue.length}`);
const clean = await ev(`return { qcards: document.querySelectorAll('.dd-qcard').length, info: !!document.querySelector('.dd-queueinfo'), lazy: document.querySelector('[data-change="jump-call"]').hasAttribute('data-lazy-jump') };`);
const apiQueue = await apiGet('/games/1/review');
check(clean.qcards === initialQueue.length && !clean.info && !clean.lazy && apiQueue.length === initialQueue.length,
  'Reload restores the clean small review page and server state is untouched', { clean, apiQueue: apiQueue.length });

console.log('\nHydration cost (13,333 options): ' + hydration.ms.toFixed(1) + 'ms; (20,000 options): ' + filterChanges.ms.toFixed(1) + 'ms');
console.log('\nQueue-window errors: ' + errors.length);
errors.slice(0, 12).forEach(e => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL QUEUE-WINDOW CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
