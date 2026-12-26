// Browser regression checks for incremental Review panel local paint parity.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, PYTHON, DB_PATH, SHOTS_DIR).
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown, apiGet } from './harness.mjs';

const BASE_PRESERVE = ['.dd', '.dd-queue', '.dd-evidence', '.dd-evidence .court-svg', 'video.dd-video', '.dd-frame'];
const FLOW_PRESERVE = ['.dd', '.dd-flow', '.dd-empty'];
const DECIDED_BTN = '.dd-decided[aria-label="Decided calls"] [data-act="toggle-decided"]';
const MANUAL_BTN = '.dd-manuallist [data-act="toggle-manual"]';
const EDIT_BTN = '.dd-decided[aria-label="Decided calls"] [data-act="edit-event"]';
const CLOSE_BTN = '.dd-edit [data-act="edit-close"]';
const ADD_BTN = '.dd-keys [data-act="manual-toggle"]';

await go(BASE + '/#/g/1/review');
await waitFor(`document.querySelectorAll('.dd-qcard').length === 6 && !!document.querySelector('video.dd-video')`);

const installed = await ev(`
  const s = HSApp.state;
  const homeTeam = s.teams.find(t => t.id === s.game.home_team_id);
  const awayTeam = s.teams.find(t => t.id === s.game.away_team_id);
  const hp = homeTeam.players[0], ap = awayTeam.players[0];
  const pending = [];
  for (let i = 0; i < 2000; i++) {
    const shot = i % 3 === 0;
    pending.push({
      id: 50000 + i, game_id: 1, type: shot ? 'shot' : 'rebound', status: 'pending', source: 'auto',
      confidence: 0.72, detector: 'stress', detector_version: '1', track_id: null,
      player_id: i % 2 ? ap.id : hp.id, team_id: i % 2 ? awayTeam.id : homeTeam.id,
      start_s: 1 + (i % 470), end_s: null,
      payload: shot ? { made: i % 2 === 0, points: 2, x: 8 + (i % 10), y: 5 + (i % 5) } : {},
      related_event_id: null, period: 'Q1', decided_at: null, reopened_at: null,
    });
  }
  const types = ['shot', 'rebound', 'assist', 'shot'];
  const decided = [];
  for (let i = 0; i < 14; i++) {
    const type = types[i % types.length];
    decided.push({
      id: 52000 + i, game_id: 1, type, status: i % 4 === 0 ? 'rejected' : 'confirmed', source: 'auto',
      confidence: 0.88, detector: 'stress', detector_version: '1', track_id: null,
      player_id: i % 2 ? ap.id : hp.id, team_id: i % 2 ? awayTeam.id : homeTeam.id,
      start_s: 30 + i * 9, end_s: null,
      payload: type === 'shot' ? { made: i % 3 !== 0, points: i % 2 ? 3 : 2, x: 9 + i, y: 6 + (i % 5) } : {},
      related_event_id: null, period: 'Q1', decided_at: '2026-01-01T00:00:' + String(i).padStart(2, '0'), reopened_at: null,
    });
  }
  const manualTypes = ['rebound', 'foul', 'steal', 'free_throw', 'turnover'];
  const manual = [];
  for (let i = 0; i < 16; i++) {
    const type = manualTypes[i % manualTypes.length];
    manual.push({
      id: 53000 + i, game_id: 1, type, status: 'confirmed', source: 'manual',
      confidence: null, detector: null, detector_version: null, track_id: null,
      player_id: i % 2 ? ap.id : hp.id, team_id: i % 2 ? awayTeam.id : homeTeam.id,
      start_s: 10 + i * 17, end_s: null,
      payload: type === 'free_throw' ? { made: i % 2 === 0 } : {},
      related_event_id: null, period: 'Q1', decided_at: '2026-01-01T00:00:00', reopened_at: null,
    });
  }
  const base = {
    game: s.game, teams: s.teams, thresholds: s.thresholds, analysis: s.analysis, stats: s.stats,
    pending, decided, manual, events: pending.concat(decided, manual),
  };
  const stress = {
    base,
    apply(opts) {
      opts = opts || {};
      const st = stress.base;
      s.view = 'review'; s.gameId = 1; s.game = st.game; s.teams = st.teams; s.thresholds = st.thresholds;
      s.analysis = st.analysis; s.stats = Object.assign({}, st.stats, { pending_count: opts.queueEmpty ? 0 : st.pending.length });
      s.events = opts.queueEmpty ? st.decided.concat(st.manual) : st.events;
      s.queue = opts.queueEmpty ? [] : st.pending;
      s.filters = opts.filteredEmpty ? { period: '', group: 'free_throws', team: '' } : { period: '', group: 'all', team: '' };
      s.selectedId = s.queue.length ? s.queue[0].id : null;
      s.showAllDecided = !!opts.showAllDecided;
      s.manualShow = !!opts.manualShow;
      s.editId = opts.editId == null ? null : opts.editId;
      s.manualOpen = !!opts.manualOpen;
      s.lastDecidedId = null;
      HSApp.paint();
    },
    snapshot() {
      const decided = document.querySelector('.dd-decided[aria-label="Decided calls"]');
      const manual = document.querySelector('.dd-manuallist');
      const dt = decided ? decided.querySelector('[data-act="toggle-decided"]') : null;
      const mt = manual ? manual.querySelector('[data-act="toggle-manual"]') : null;
      const edit = document.querySelector('.dd-edit');
      const form = edit ? edit.querySelector('form[data-form="edit-event"]') : null;
      return {
        decidedItems: decided ? decided.querySelectorAll('.dd-decidedrows .dd-decideditem').length : 0,
        decidedAll: !!decided && decided.classList.contains('all'),
        decidedToggle: dt ? dt.textContent : null,
        manualItems: manual ? manual.querySelectorAll('.dd-decidedrows .dd-decideditem').length : 0,
        manualAll: !!manual && manual.classList.contains('all'),
        manualToggle: mt ? mt.textContent : null,
        manualAria: mt ? mt.getAttribute('aria-expanded') : null,
        addcallOpen: !!document.querySelector('.dd-addcall'),
        editOpen: !!edit,
        editEvent: form ? form.dataset.id : null,
        keys: !!document.querySelector('.dd-keys'),
        evidence: !!document.querySelector('.dd-evidence'),
        emptyText: document.querySelector('.dd-empty h1') ? document.querySelector('.dd-empty h1').textContent : null,
        flow: !!document.querySelector('.dd-flow'),
        flowChildren: [...document.querySelectorAll('.dd-flow > *')].map(el =>
          el.classList.contains('dd-filters') ? 'filters'
            : el.classList.contains('dd-empty') ? 'empty'
            : el.classList.contains('dd-addcall') ? 'addcall'
              : el.classList.contains('dd-edit') ? 'edit'
                : el.classList.contains('dd-manuallist') ? 'manual'
                  : el.classList.contains('dd-decided') ? 'decided' : el.tagName),
        queue: document.querySelectorAll('.dd-qcard').length,
        qcards: document.querySelectorAll('.dd-qcard').length,
        paintedView: document.getElementById('app').dataset.paintedView,
        paintedGame: document.getElementById('app').dataset.paintedGame,
      };
    },
    run(cfg) {
      if (cfg.apply && cfg.apply.editFirst) cfg.apply.editId = base.decided[0].id;
      if (cfg.apply && cfg.apply.editManual) cfg.apply.editId = base.manual[0].id;
      stress.apply(cfg.apply);
      for (const sel of cfg.before || []) {
        const el = document.querySelector(sel);
        if (!el) return { error: 'missing before selector ' + sel, action: cfg.action };
        el.click();
      }
      const before = {};
      for (const sel of cfg.preserve || []) before[sel] = document.querySelector(sel);
      const typed = [];
      for (const t of cfg.type || []) {
        const el = document.querySelector(t.sel);
        if (!el) return { error: 'missing typed selector ' + t.sel, action: cfg.action };
        el.value = t.value;
        typed.push({ el, sel: t.sel, value: t.value });
      }
      const beforeState = {
        showAllDecided: s.showAllDecided, manualShow: s.manualShow, editId: s.editId, manualOpen: s.manualOpen,
      };
      let actionEl = null;
      if (cfg.action) actionEl = document.querySelector(cfg.action);
      if (cfg.action && !actionEl) return { error: 'missing action selector ' + cfg.action, action: cfg.action };
      if (cfg.action) actionEl.click();
      const inc = document.getElementById('app').innerHTML;
      const preserved = {};
      for (const [sel, el] of Object.entries(before)) {
        const now = document.querySelector(sel);
        preserved[sel] = { existed: el !== null, same: el !== null && now === el, nowExists: now !== null };
      }
      const typedAfter = typed.map(t => {
        const now = document.querySelector(t.sel);
        return { sel: t.sel, same: now === t.el, value: now ? now.value : null };
      });
      const snapshot = stress.snapshot();
      const stateAfter = {
        showAllDecided: s.showAllDecided, manualShow: s.manualShow, editId: s.editId, manualOpen: s.manualOpen,
      };
      HSApp.paint();
      const full = document.getElementById('app').innerHTML;
      let diff = -1;
      if (inc !== full) {
        for (let i = 0; i < Math.min(inc.length, full.length); i++) { if (inc[i] !== full[i]) { diff = i; break; } }
        if (diff < 0) diff = Math.min(inc.length, full.length);
      }
      return {
        equal: inc === full, diff, preserved, typed: typedAfter, beforeState, stateAfter, snapshot,
        incSnippet: diff >= 0 ? inc.slice(Math.max(0, diff - 80), diff + 160) : '',
        fullSnippet: diff >= 0 ? full.slice(Math.max(0, diff - 80), diff + 160) : '',
      };
    },
  };
  window.__stress = stress;
  stress.apply({});
  return {
    pending: pending.length, decided: decided.length, manual: manual.length,
    queue: document.querySelectorAll('.dd-qcard').length,
    windowInfo: document.querySelector('.dd-queueinfo') ? document.querySelector('.dd-queueinfo').textContent : null,
    htmlBytes: document.getElementById('app').innerHTML.length,
    nodes: document.querySelectorAll('*').length,
  };
`);

check(installed.pending === 2000 && installed.decided === 14 && installed.manual === 16 && installed.queue === 50 && installed.nodes < 10000 && /Showing calls 1–50 of 2000/.test(installed.windowInfo || ''),
  'Stress fixture renders 2000 pending with a 50-card window, 14 decided and 16 manual calls with video', installed);

function pres(p, sel) { return p.preserved && p.preserved[sel] ? p.preserved[sel].same : false; }
function allPreserved(p, selectors) { return selectors.every(sel => pres(p, sel)); }
function failExtra(p) { return { diff: p.diff, snapshot: p.snapshot, stateAfter: p.stateAfter, incSnippet: p.incSnippet, fullSnippet: p.fullSnippet, preserved: p.preserved, typed: p.typed }; }

// ---------- desk layout: local actions keep shell/queue/evidence/video and match full paint ----------
console.log('=== Review panel toggles (desk) ===');
let p = await ev(`return window.__stress.run({ action: ${JSON.stringify(DECIDED_BTN)}, preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-manuallist', '.dd-keys'] });`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-manuallist', '.dd-keys']) && p.snapshot.decidedItems === 14 && p.snapshot.decidedAll && p.snapshot.decidedToggle === 'Show recent' && p.stateAfter.showAllDecided === true,
  'toggle-decided expands all 14 decided calls in place with exact HTML parity', failExtra(p));

p = await ev(`return window.__stress.run({
  before: ['.dd-addcallbtn'],
  type: [{ sel: '.dd-addcall input[name="start_s"]', value: '3:21' }],
  action: ${JSON.stringify(DECIDED_BTN)},
  preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-manuallist', '.dd-keys', '.dd-addcall']
});`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-manuallist', '.dd-keys', '.dd-addcall']) && p.typed.length === 1 && p.typed[0].same && p.typed[0].value === '3:21' && p.snapshot.addcallOpen && p.snapshot.decidedItems === 14,
  'toggle-decided preserves an open manual form, its node, typed value and exact parity', failExtra(p));

p = await ev(`return window.__stress.run({
  before: [${JSON.stringify(EDIT_BTN)}],
  type: [{ sel: '.dd-edit input[name="start_s"]', value: '2:34' }],
  action: ${JSON.stringify(DECIDED_BTN)},
  preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-manuallist', '.dd-keys', '.dd-edit']
});`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-manuallist', '.dd-keys', '.dd-edit']) && p.typed.length === 1 && p.typed[0].same && p.typed[0].value === '2:34' && p.snapshot.editOpen && p.snapshot.decidedItems === 14,
  'toggle-decided preserves an open edit form, its node, typed value and exact parity', failExtra(p));

p = await ev(`return window.__stress.run({ action: ${JSON.stringify(MANUAL_BTN)}, preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-keys'] });`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-keys']) && p.snapshot.manualItems === 16 && p.snapshot.manualAll && p.snapshot.manualToggle === 'Hide' && p.snapshot.manualAria === 'true' && p.stateAfter.manualShow === true,
  'toggle-manual expands all 16 manual calls in place with exact HTML parity', failExtra(p));

p = await ev(`return window.__stress.run({
  before: [${JSON.stringify(EDIT_BTN)}],
  type: [{ sel: '.dd-edit input[name="start_s"]', value: '4:56' }],
  action: ${JSON.stringify(MANUAL_BTN)},
  preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-keys', '.dd-edit']
});`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-keys', '.dd-edit']) && p.typed.length === 1 && p.typed[0].same && p.typed[0].value === '4:56' && p.snapshot.manualItems === 16 && p.snapshot.editOpen,
  'toggle-manual preserves an open edit form, its node, typed value and exact parity', failExtra(p));

p = await ev(`return window.__stress.run({
  before: ['.dd-addcallbtn'],
  type: [{ sel: '.dd-addcall input[name="start_s"]', value: '1:23' }],
  action: ${JSON.stringify(MANUAL_BTN)},
  preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-keys', '.dd-addcall']
});`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-keys', '.dd-addcall']) && p.typed.length === 1 && p.typed[0].same && p.typed[0].value === '1:23' && p.snapshot.manualItems === 16 && p.snapshot.addcallOpen,
  'toggle-manual preserves an open manual form, its node, typed value and exact parity', failExtra(p));

// ---------- desk layout: edit/manual panel transitions ----------
console.log('=== Edit and manual panel transitions (desk) ===');
p = await ev(`return window.__stress.run({
  before: ['.dd-addcallbtn'],
  action: ${JSON.stringify(EDIT_BTN)},
  preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']
});`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']) && !p.snapshot.addcallOpen && p.snapshot.editOpen && p.snapshot.editEvent === '52013',
  'edit-event closes an open manual form and inserts the edit panel in place with parity', failExtra(p));

p = await ev(`return window.__stress.run({
  before: [${JSON.stringify(EDIT_BTN)}],
  action: ${JSON.stringify(CLOSE_BTN)},
  preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']
});`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']) && !p.snapshot.editOpen && !p.snapshot.addcallOpen && p.stateAfter.editId === null,
  'edit-close removes the edit panel in place with exact parity', failExtra(p));

p = await ev(`return window.__stress.run({
  action: ${JSON.stringify(ADD_BTN)},
  preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']
});`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']) && p.snapshot.addcallOpen && !p.snapshot.editOpen,
  'manual-toggle opens the add-call form in place with exact parity', failExtra(p));

p = await ev(`return window.__stress.run({
  before: [${JSON.stringify(EDIT_BTN)}],
  action: ${JSON.stringify(ADD_BTN)},
  preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']
});`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']) && p.snapshot.addcallOpen && !p.snapshot.editOpen && p.stateAfter.editId === null,
  'manual-toggle while editing replaces the edit panel with the add-call form in place with parity', failExtra(p));

p = await ev(`return window.__stress.run({
  before: ['.dd-addcallbtn'],
  action: '.dd-addcall [data-act="manual-toggle"]',
  preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']
});`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']) && !p.snapshot.addcallOpen && !p.snapshot.editOpen,
  'manual-toggle closes the add-call form in place with exact parity', failExtra(p));

p = await ev(`return window.__stress.run({
  before: [${JSON.stringify(MANUAL_BTN)}],
  action: '.dd-manuallist [data-act="edit-event"]',
  preserve: [...${JSON.stringify(BASE_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']
});`);
check(p.equal && allPreserved(p, [...BASE_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist', '.dd-keys']) && p.snapshot.editOpen && p.snapshot.editEvent === '53000' && p.snapshot.manualItems === 16,
  'edit-event from an expanded manual row opens the edit panel in place with parity', failExtra(p));

// ---------- flow layout: all caught up + filtered empty ----------
console.log('=== Review panel toggles (all caught up flow) ===');
p = await ev(`return window.__stress.run({
  apply: { queueEmpty: true },
  action: ${JSON.stringify(DECIDED_BTN)},
  preserve: [...${JSON.stringify(FLOW_PRESERVE)}, '.dd-manuallist']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.queue === 0 && p.snapshot.decidedItems === 14 && allPreserved(p, [...FLOW_PRESERVE, '.dd-manuallist']),
  'All-caught-up flow: toggle-decided matches full paint and keeps flow nodes', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { queueEmpty: true },
  action: ${JSON.stringify(MANUAL_BTN)},
  preserve: [...${JSON.stringify(FLOW_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.manualItems === 16 && allPreserved(p, [...FLOW_PRESERVE, '.dd-decided[aria-label="Decided calls"]']),
  'All-caught-up flow: toggle-manual matches full paint and keeps flow nodes', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { queueEmpty: true },
  action: ${JSON.stringify(EDIT_BTN)},
  preserve: [...${JSON.stringify(FLOW_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.editOpen && p.snapshot.flowChildren.join('|') === 'empty|edit|decided|manual' && allPreserved(p, [...FLOW_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']),
  'All-caught-up flow: edit-event inserts edit panel before decided/manual with parity', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { queueEmpty: true },
  before: [${JSON.stringify(EDIT_BTN)}],
  action: ${JSON.stringify(CLOSE_BTN)},
  preserve: [...${JSON.stringify(FLOW_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']
});`);
check(p.equal && p.snapshot.flow && !p.snapshot.editOpen && allPreserved(p, [...FLOW_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']),
  'All-caught-up flow: edit-close removes the edit panel with parity', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { queueEmpty: true },
  action: '.dd-empty [data-act="manual-toggle"]',
  preserve: [...${JSON.stringify(FLOW_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.addcallOpen && p.snapshot.flowChildren.join('|') === 'empty|addcall|decided|manual' && allPreserved(p, [...FLOW_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']),
  'All-caught-up flow: manual-toggle inserts add-call form before decided/manual with parity', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { queueEmpty: true },
  before: [${JSON.stringify(EDIT_BTN)}],
  action: '.dd-empty [data-act="manual-toggle"]',
  preserve: [...${JSON.stringify(FLOW_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.addcallOpen && !p.snapshot.editOpen && p.snapshot.flowChildren.join('|') === 'empty|addcall|decided|manual' && allPreserved(p, [...FLOW_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']),
  'All-caught-up flow: manual-toggle replaces open edit panel in correct order with parity', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { queueEmpty: true },
  before: [${JSON.stringify(EDIT_BTN)}],
  type: [{ sel: '.dd-edit input[name="start_s"]', value: '5:05' }],
  action: ${JSON.stringify(DECIDED_BTN)},
  preserve: [...${JSON.stringify(FLOW_PRESERVE)}, '.dd-manuallist', '.dd-edit']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.editOpen && p.snapshot.decidedItems === 14 && p.typed.length === 1 && p.typed[0].same && p.typed[0].value === '5:05' && allPreserved(p, [...FLOW_PRESERVE, '.dd-manuallist', '.dd-edit']),
  'All-caught-up flow: toggle-decided preserves an open edit form and typed value with parity', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { queueEmpty: true },
  before: ['.dd-empty [data-act="manual-toggle"]'],
  type: [{ sel: '.dd-addcall input[name="start_s"]', value: '6:07' }],
  action: ${JSON.stringify(MANUAL_BTN)},
  preserve: [...${JSON.stringify(FLOW_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-addcall']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.addcallOpen && p.snapshot.manualItems === 16 && p.typed.length === 1 && p.typed[0].same && p.typed[0].value === '6:07' && allPreserved(p, [...FLOW_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-addcall']),
  'All-caught-up flow: toggle-manual preserves an open manual form and typed value with parity', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { queueEmpty: true },
  before: ['.dd-empty [data-act="manual-toggle"]'],
  action: ${JSON.stringify(EDIT_BTN)},
  preserve: [...${JSON.stringify(FLOW_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.editOpen && !p.snapshot.addcallOpen && p.snapshot.flowChildren.join('|') === 'empty|edit|decided|manual' && allPreserved(p, [...FLOW_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']),
  'All-caught-up flow: edit-event closes manual form and inserts edit panel in order with parity', failExtra(p));

console.log('=== Review panel toggles (filtered-empty flow) ===');
const FILTERED_PRESERVE = [...FLOW_PRESERVE, '.dd-filters'];
p = await ev(`return window.__stress.run({
  apply: { filteredEmpty: true },
  action: ${JSON.stringify(DECIDED_BTN)},
  preserve: [...${JSON.stringify(FILTERED_PRESERVE)}, '.dd-manuallist']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.emptyText === 'No calls match these filters' && p.snapshot.decidedItems === 14 && allPreserved(p, [...FILTERED_PRESERVE, '.dd-manuallist']),
  'Filtered-empty flow: toggle-decided matches full paint and keeps flow nodes', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { filteredEmpty: true },
  action: ${JSON.stringify(MANUAL_BTN)},
  preserve: [...${JSON.stringify(FILTERED_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.manualItems === 16 && allPreserved(p, [...FILTERED_PRESERVE, '.dd-decided[aria-label="Decided calls"]']),
  'Filtered-empty flow: toggle-manual matches full paint and keeps flow nodes', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { filteredEmpty: true },
  action: ${JSON.stringify(EDIT_BTN)},
  preserve: [...${JSON.stringify(FILTERED_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']
});`);
check(p.equal && p.snapshot.flow && p.snapshot.editOpen && p.snapshot.flowChildren.join('|') === 'filters|empty|edit|decided|manual' && allPreserved(p, [...FILTERED_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']),
  'Filtered-empty flow: edit-event inserts edit panel in order with parity', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { filteredEmpty: true },
  before: [${JSON.stringify(EDIT_BTN)}],
  action: ${JSON.stringify(CLOSE_BTN)},
  preserve: [...${JSON.stringify(FILTERED_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']
});`);
check(p.equal && p.snapshot.flow && !p.snapshot.editOpen && allPreserved(p, [...FILTERED_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']),
  'Filtered-empty flow: edit-close removes edit panel with parity', failExtra(p));

p = await ev(`return window.__stress.run({
  apply: { filteredEmpty: true, manualOpen: true },
  action: '.dd-addcall [data-act="manual-toggle"]',
  preserve: [...${JSON.stringify(FILTERED_PRESERVE)}, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']
});`);
check(p.equal && p.snapshot.flow && !p.snapshot.addcallOpen && allPreserved(p, [...FILTERED_PRESERVE, '.dd-decided[aria-label="Decided calls"]', '.dd-manuallist']),
  'Filtered-empty flow: manual-toggle closes add-call form with parity', failExtra(p));

// ---------- fallback to full paint when expected DOM is missing/stale ----------
console.log('=== Fallback to full paint ===');
const fallbackCases = [
  ['missing .dd-left', `document.querySelector('.dd-left').remove();`, 'showAllDecided = true', `HSApp.paintReviewPanels(['decided'])`, { decidedItems: 14, decidedAll: true, manualItems: 0, manualAll: false, addcallOpen: false }],
  ['missing .dd-meta', `document.querySelector('.dd-meta').remove();`, 'showAllDecided = true', `HSApp.paintReviewPanels(['decided'])`, { decidedItems: 14, decidedAll: true, manualItems: 0, manualAll: false, addcallOpen: false }],
  ['missing .dd-keys', `document.querySelector('.dd-keys').remove();`, 'manualOpen = true', `HSApp.paintReviewPanels(['addcall', 'edit'])`, { decidedItems: 4, decidedAll: false, manualItems: 0, manualAll: false, addcallOpen: true }],
  ['missing .dd-evidence', `document.querySelector('.dd-evidence').remove();`, 'manualShow = true', `HSApp.paintReviewPanels(['manual'])`, { decidedItems: 4, decidedAll: false, manualItems: 16, manualAll: true, addcallOpen: false }],
  ['missing .dd-queue', `document.querySelector('.dd-queue').remove();`, 'showAllDecided = true', `HSApp.paintReviewPanels(['decided'])`, { decidedItems: 14, decidedAll: true, manualItems: 0, manualAll: false, addcallOpen: false }],
  ['missing .dd-filters', `document.querySelector('.dd-filters').remove();`, 'showAllDecided = true', `HSApp.paintReviewPanels(['decided'])`, { decidedItems: 14, decidedAll: true, manualItems: 0, manualAll: false, addcallOpen: false }],
  ['missing decided panel', `document.querySelector('.dd-decided[aria-label="Decided calls"]').remove();`, 'showAllDecided = true', `HSApp.paintReviewPanels(['decided'])`, { decidedItems: 14, decidedAll: true, manualItems: 0, manualAll: false, addcallOpen: false }],
  ['stale painted view', `delete document.getElementById('app').dataset.paintedView;`, 'showAllDecided = true', `HSApp.paintReviewPanels(['decided'])`, { decidedItems: 14, decidedAll: true, manualItems: 0, manualAll: false, addcallOpen: false }],
  ['stale painted game', `document.getElementById('app').dataset.paintedGame = '999';`, 'manualShow = true', `HSApp.paintReviewPanels(['manual'])`, { decidedItems: 4, decidedAll: false, manualItems: 16, manualAll: true, addcallOpen: false }],
];
for (const [label, mutate, stateChange, call, expected] of fallbackCases) {
  const res = await ev(`
    window.__stress.apply({});
    const oldShell = document.querySelector('.dd');
    ${mutate}
    HSApp.state.${stateChange};
    ${call};
    const inc = document.getElementById('app').innerHTML;
    const snap = window.__stress.snapshot();
    snap.shellReplaced = document.querySelector('.dd') !== oldShell;
    HSApp.paint();
    const full = document.getElementById('app').innerHTML;
    snap.equal = inc === full;
    return snap;
  `);
  const ok = res.equal && res.shellReplaced && res.keys && res.evidence && res.queue === 50 &&
    res.decidedItems === expected.decidedItems && res.decidedAll === expected.decidedAll &&
    res.manualItems === expected.manualItems && res.manualAll === expected.manualAll &&
    res.addcallOpen === expected.addcallOpen && !res.editOpen &&
    res.paintedView === 'review' && res.paintedGame === '1';
  check(ok, 'Falls back to full paint on ' + label, res);
}

const flowFallbackCases = [
  ['missing .dd-flow', `document.querySelector('.dd-flow').remove();`, 'showAllDecided = true', `HSApp.paintReviewPanels(['decided'])`, { decidedItems: 14, manualItems: 0 }],
  ['missing .dd-empty', `document.querySelector('.dd-empty').remove();`, 'manualShow = true', `HSApp.paintReviewPanels(['manual'])`, { decidedItems: 4, manualItems: 16 }],
  ['missing .dd-filters in filtered flow', `document.querySelector('.dd-filters').remove();`, 'manualShow = true', `HSApp.paintReviewPanels(['manual'])`, { decidedItems: 4, manualItems: 16 }, true],
  ['missing manual list in flow', `document.querySelector('.dd-manuallist').remove();`, 'manualShow = true', `HSApp.paintReviewPanels(['manual'])`, { decidedItems: 4, manualItems: 16 }],
];
for (const [label, mutate, stateChange, call, expected, filtered] of flowFallbackCases) {
  const res = await ev(`
    window.__stress.apply({ ${filtered ? 'filteredEmpty: true' : 'queueEmpty: true'} });
    const oldShell = document.querySelector('.dd');
    ${mutate}
    HSApp.state.${stateChange};
    ${call};
    const inc = document.getElementById('app').innerHTML;
    const snap = window.__stress.snapshot();
    snap.shellReplaced = document.querySelector('.dd') !== oldShell;
    HSApp.paint();
    const full = document.getElementById('app').innerHTML;
    snap.equal = inc === full;
    return snap;
  `);
  const ok = res.equal && res.shellReplaced && res.flow && res.emptyText === (filtered ? 'No calls match these filters' : 'All caught up.') &&
    res.decidedItems === expected.decidedItems && res.manualItems === expected.manualItems &&
    res.manualAll === (expected.manualItems > 0) &&
    res.paintedView === 'review' && res.paintedGame === '1';
  check(ok, 'Falls back to full paint on flow ' + label, res);
}

// ---------- restore clean page and verify server fixture untouched ----------
await go(BASE + '/#/g/1/review');
await waitFor(`document.querySelectorAll('.dd-qcard').length === 6 && !!document.querySelector('video.dd-video')`);
const clean = await ev(`return {
  queue: document.querySelectorAll('.dd-qcard').length,
  decidedItems: document.querySelectorAll('.dd-decided[aria-label="Decided calls"] .dd-decideditem').length,
  manualItems: document.querySelectorAll('.dd-manuallist .dd-decideditem').length,
  paintedView: document.getElementById('app').dataset.paintedView,
  paintedGame: document.getElementById('app').dataset.paintedGame,
};`);
const apiQueue = await apiGet('/games/1/review');
check(clean.queue === 6 && clean.decidedItems === 0 && clean.manualItems === 0 && clean.paintedView === 'review' && clean.paintedGame === '1' && apiQueue.length === 6,
  'Stress fixture is cleaned up from the page and server state is untouched', { clean, apiQueue: apiQueue.length });

console.log('\nReview-panel paint parity errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL REVIEW-PANEL PAINT CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
