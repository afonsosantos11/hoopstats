// Frontend unit tests for the pure browser helpers (src/hoopstats/web/lib.js).
// Run with: node --test tests/js/
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const lib = require('../../src/hoopstats/web/lib.js');

test('esc escapes HTML special characters', () => {
  assert.equal(lib.esc(`<b>"A" & 'B'</b>`), '&lt;b&gt;&quot;A&quot; &amp; &#39;B&#39;&lt;/b&gt;');
  assert.equal(lib.esc(null), '');
  assert.equal(lib.esc(0), '0');
});

test('fmtDate formats dates like toLocaleDateString, keeps invalid input and caches lookups', () => {
  assert.equal(lib.fmtDate(null), '');
  assert.equal(lib.fmtDate(undefined), '');
  assert.equal(lib.fmtDate(''), '');
  assert.equal(lib.fmtDate('not-a-date'), 'not-a-date');
  const iso = '2026-03-05 12:30:00';
  const expected = new Date('2026-03-05T12:30:00Z').toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
  const orig = Date.prototype.toLocaleDateString;
  let calls = 0;
  Date.prototype.toLocaleDateString = function (...args) { calls += 1; return orig.apply(this, args); };
  try {
    assert.equal(lib.fmtDate(iso), expected);
    assert.equal(lib.fmtDate(iso), expected);
    assert.equal(calls, 1);
    assert.equal(lib.fmtDate('2026-03-05T12:30:00Z'), expected);
    assert.equal(lib.fmtDate('2026-03-05T13:30:00+01:00'), expected);
  } finally {
    Date.prototype.toLocaleDateString = orig;
  }
  for (let i = 0; i < 1200; i++) assert.equal(lib.fmtDate('nope-' + i + 'x'), 'nope-' + i + 'x');
  assert.equal(lib.fmtDate(iso), expected);
});

test('fmtTime formats seconds as mm:ss and handles junk', () => {
  assert.equal(lib.fmtTime(0), '00:00');
  assert.equal(lib.fmtTime(59), '00:59');
  assert.equal(lib.fmtTime(60), '01:00');
  assert.equal(lib.fmtTime(3599.9), '59:59');
  assert.equal(lib.fmtTime(462), '07:42');
  assert.equal(lib.fmtTime(null), '—');
  assert.equal(lib.fmtTime('abc'), '—');
  assert.equal(lib.fmtTime(-5), '00:00');
});

test('parseClock accepts m:ss and plain seconds', () => {
  assert.equal(lib.parseClock('10:00'), 600);
  assert.equal(lib.parseClock('0:12'), 12);
  assert.equal(lib.parseClock('1:05.5'), 65.5);
  assert.equal(lib.parseClock('75'), 75);
  assert.equal(lib.parseClock(' 0:07 '), 7);
  assert.ok(Number.isNaN(lib.parseClock('1:60')));
  assert.ok(Number.isNaN(lib.parseClock('abc')));
  assert.ok(Number.isNaN(lib.parseClock('')));
  assert.ok(Number.isNaN(lib.parseClock(null)));
});

test('fmtMin formats decimal minutes and pct rounds percentages', () => {
  assert.equal(lib.fmtMin(30.2), '30:12');
  assert.equal(lib.fmtMin(0), '0:00');
  assert.equal(lib.fmtMin(undefined), '0:00');
  assert.equal(lib.pct(3, 4), 75);
  assert.equal(lib.pct(0, 0), 0);
});

test('formatEta formats remaining seconds, minutes and hours and ignores invalid values', () => {
  assert.equal(lib.formatEta(45), '~45s left');
  assert.equal(lib.formatEta(45.4), '~45s left');
  assert.equal(lib.formatEta(135), '~2m 15s left');
  assert.equal(lib.formatEta(120), '~2m left');
  assert.equal(lib.formatEta(3900), '~1h 5m left');
  assert.equal(lib.formatEta(3600), '~1h left');
  for (const bad of [null, undefined, 0, -1, NaN, Infinity, -Infinity, '', true, 'abc']) {
    assert.equal(lib.formatEta(bad), '');
  }
});

test('eventLabel describes every event type', () => {
  assert.equal(lib.eventLabel({ type: 'shot', payload: { made: true, points: 3 } }), '3PT made');
  assert.equal(lib.eventLabel({ type: 'shot', payload: { made: false, points: 2 } }), '2PT missed');
  assert.equal(lib.eventLabel({ type: 'free_throw', payload: { made: false } }), 'Free throw missed');
  assert.equal(lib.eventLabel({ type: 'free_throw', payload: { made: true } }), 'Free throw made');
  for (const [type, label] of [['rebound', 'Rebound'], ['assist', 'Assist'], ['steal', 'Steal'], ['block', 'Block'], ['turnover', 'Turnover'], ['foul', 'Foul']]) {
    assert.equal(lib.eventLabel({ type, payload: {} }), label);
  }
  assert.equal(lib.eventLabel({ type: 'weird' }), 'weird');
  assert.equal(lib.eventLabel({}), 'Event');
});

test('reviewQueue selects pending events and matches backend ordering', () => {
  const events = [
    { id: 1, type: 'rebound', status: 'pending', start_s: 1, payload: {} },
    { id: 2, type: 'shot', status: 'pending', start_s: 20, payload: { made: true, points: 2 } },
    { id: 3, type: 'shot', status: 'pending', start_s: 30, payload: { made: true, points: 3 } },
    { id: 4, type: 'free_throw', status: 'pending', start_s: 10, payload: { made: false } },
    { id: 5, type: 'shot', status: 'confirmed', start_s: 1, payload: { made: true, points: 3 } },
    { id: 6, type: 'shot', status: 'pending', start_s: 20, payload: { made: false, points: 2 } },
    { id: 7, type: 'shot', status: 'pending', start_s: 20, payload: { made: true, points: 2 } },
    { id: 8, type: 'free_throw', status: 'pending', start_s: 5, payload: { made: true } },
    { id: 9, type: 'turnover', status: 'rejected', start_s: 0, payload: {} },
    { id: 10, type: 'shot', status: 'pending', start_s: 15, payload: { made: false } },
    { id: 11, type: 'shot', status: 'pending', start_s: 12, payload: { made: true, points: 3 } },
  ];
  // 3PT (by start_s), 2PT (by start_s, then id), free throw, then 0-importance events
  assert.deepEqual(lib.reviewQueue(events).map((e) => e.id), [11, 3, 2, 6, 7, 8, 4, 1, 10]);
});

test('recentDecided selects the exact sorted top-k or all decided calls', () => {
  const events = [];
  const stamps = [
    undefined, null, '', '2025-01-01T12:00:00Z', '2025-01-01T12:00:00Z',
    '2024-12-31T23:59:59Z', '2025-03-05T08:15:00Z', '2025-02-02T02:02:02Z',
  ];
  for (let i = 0; i < 300; i++) {
    events.push({
      id: 1000 + i,
      mark: i,
      source: i % 7 === 0 ? 'manual' : 'auto',
      status: i % 5 === 0 ? 'pending' : i % 4 === 0 ? 'rejected' : 'confirmed',
      decided_at: stamps[(i * 17) % stamps.length],
    });
  }
  // Same timestamp and same id: stable input order decides the tie.
  events.push({ id: 5000, mark: 'first-dup', source: 'auto', status: 'confirmed', decided_at: '2025-01-01T12:00:00Z' });
  events.push({ id: 5000, mark: 'second-dup', source: 'auto', status: 'confirmed', decided_at: '2025-01-01T12:00:00Z' });
  const originalOrder = events.map((e) => e.mark);
  const full = events.filter((e) => e.source === 'auto' && e.status !== 'pending')
    .sort((a, b) => String(b.decided_at || '').localeCompare(String(a.decided_at || '')) || b.id - a.id);
  for (const limit of [0, 1, 2, 4, 10, 500]) {
    const got = lib.recentDecided(events, limit);
    assert.equal(got.total, full.length);
    assert.deepEqual(got.rows.map((e) => e.mark), full.slice(0, limit).map((e) => e.mark));
  }
  const all = lib.recentDecided(events, 4, true);
  assert.equal(all.total, full.length);
  assert.deepEqual(all.rows.map((e) => e.mark), full.map((e) => e.mark));
  assert.deepEqual(events.map((e) => e.mark), originalOrder);

  const tie = [
    { id: 5, mark: 'a', source: 'auto', status: 'confirmed', decided_at: '2025-01-01T00:00:00Z' },
    { id: 7, mark: 'b', source: 'auto', status: 'confirmed', decided_at: '2025-01-01T00:00:00Z' },
    { id: 6, mark: 'c', source: 'auto', status: 'confirmed', decided_at: undefined },
    { id: 9, mark: 'd', source: 'auto', status: 'confirmed', decided_at: '' },
    { id: 8, mark: 'e', source: 'auto', status: 'confirmed', decided_at: '2024-12-31T23:59:59Z' },
    { id: 10, mark: 'f', source: 'manual', status: 'confirmed', decided_at: '2025-01-01T00:00:00Z' },
    { id: 11, mark: 'g', source: 'auto', status: 'pending', decided_at: '2025-01-01T00:00:00Z' },
  ];
  assert.deepEqual(lib.recentDecided(tie, 4).rows.map((e) => e.mark), ['b', 'a', 'e', 'd']);
  assert.equal(lib.recentDecided(tie, 4).total, 5);
  assert.deepEqual(lib.recentDecided(tie, 4, true).rows.map((e) => e.mark), ['b', 'a', 'e', 'd', 'c']);
  assert.deepEqual(lib.recentDecided(null, 4), { total: 0, rows: [] });
  assert.deepEqual(lib.recentDecided(null, 4, true), { total: 0, rows: [] });
});

test('matchesConfidenceFilter splits calls at the 0.85 threshold and handles missing confidence', () => {
  assert.equal(lib.matchesConfidenceFilter(0.84, 'all'), true);
  assert.equal(lib.matchesConfidenceFilter(0.84, 'low'), true);
  assert.equal(lib.matchesConfidenceFilter(0.84, 'high'), false);
  assert.equal(lib.matchesConfidenceFilter(0.85, 'low'), false);
  assert.equal(lib.matchesConfidenceFilter(0.85, 'high'), true);
  assert.equal(lib.matchesConfidenceFilter(0.99, 'high'), true);
  assert.equal(lib.matchesConfidenceFilter(null, 'low'), true);
  assert.equal(lib.matchesConfidenceFilter(null, 'high'), false);
  assert.equal(lib.matchesConfidenceFilter(undefined, 'low'), true);
  assert.equal(lib.matchesConfidenceFilter(NaN, 'high'), false);
  assert.equal(lib.matchesConfidenceFilter(0.5, undefined), true);
  assert.equal(lib.matchesConfidenceFilter(0.5, 'all'), true);
});

test('matchesPlayerFilter separates calls needing a player from assigned calls', () => {
  assert.equal(lib.matchesPlayerFilter(1, 'all'), true);
  assert.equal(lib.matchesPlayerFilter(null, 'all'), true);
  assert.equal(lib.matchesPlayerFilter(1, 'has'), true);
  assert.equal(lib.matchesPlayerFilter(null, 'has'), false);
  assert.equal(lib.matchesPlayerFilter(undefined, 'needs'), true);
  assert.equal(lib.matchesPlayerFilter(1, 'needs'), false);
  assert.equal(lib.matchesPlayerFilter(1, undefined), true);
  assert.equal(lib.matchesPlayerFilter(null, 'weird'), true);
});

test('bulkRejectCandidates only returns pending finite calls strictly below 0.85', () => {
  const ev = (id, extra = {}) => ({ id, status: 'pending', confidence: 0.5, ...extra });
  const events = [
    ev(1, { confidence: 0.84 }),
    ev(2, { confidence: 0.85 }),
    ev(3, { confidence: 0.95 }),
    ev(4, { confidence: null }),
    ev(5, { confidence: NaN }),
    ev(6, { confidence: 0.2, status: 'confirmed' }),
    ev(7, { confidence: 0.7 }),
  ];
  assert.deepEqual(lib.bulkRejectCandidates(events).map((e) => e.id), [1, 7]);
  assert.deepEqual(lib.bulkRejectCandidates(null), []);
  assert.deepEqual(lib.bulkRejectCandidates(undefined), []);
});

test('suggestPlayerFromReads uses the top read and resolves collisions by team', () => {
  const teams = [
    { id: 1, name: 'Home', players: [
      { id: 10, team_id: 1, name: 'Ana', number: '11' },
      { id: 11, team_id: 1, name: 'Lu', number: '4' },
    ] },
    { id: 2, name: 'Away', players: [
      { id: 20, team_id: 2, name: 'Bea', number: '11' },
      { id: 21, team_id: 2, name: 'Eve', number: '7' },
    ] },
  ];
  const reads = (list) => list.map(([number, confidence], i) => ({ id: i + 1, track_id: 1, number, confidence, at_s: i }));
  assert.equal(lib.suggestPlayerFromReads(reads([['4', 0.6], ['7', 0.9]]), teams, 1).name, 'Eve');
  assert.equal(lib.suggestPlayerFromReads(reads([['11', 0.95], ['4', 0.5]]), teams, 1).name, 'Ana');
  assert.equal(lib.suggestPlayerFromReads(reads([['11', 0.95]]), teams, 2).name, 'Bea');
  assert.equal(lib.suggestPlayerFromReads(reads([['11', 0.95]]), teams, null), null);
  assert.equal(lib.suggestPlayerFromReads(reads([['99', 0.95]]), teams, 1), null);
  assert.equal(lib.suggestPlayerFromReads([], teams, 1), null);
  assert.equal(lib.suggestPlayerFromReads(null, teams, 1), null);
  assert.equal(lib.suggestPlayerFromReads(reads([['7', 0.9]]), [teams[0]], 1), null);
  assert.equal(lib.suggestPlayerFromReads(reads([['11', 0.9]]), [teams[0], teams[0]], 1).name, 'Ana');
});

test('manualCallDef maps the picker values to API payloads', () => {
  assert.deepEqual(lib.manualCallDef('shot_3_made'), { type: 'shot', payload: { made: true, points: 3 } });
  assert.deepEqual(lib.manualCallDef('shot_2_miss'), { type: 'shot', payload: { made: false, points: 2 } });
  assert.deepEqual(lib.manualCallDef('ft_miss'), { type: 'free_throw', payload: { made: false } });
  assert.deepEqual(lib.manualCallDef('steal'), { type: 'steal', payload: {} });
  assert.equal(lib.manualCallDef('nope'), null);
  // returns a fresh payload each time
  const a = lib.manualCallDef('rebound');
  a.payload.x = 1;
  assert.deepEqual(lib.manualCallDef('rebound').payload, {});
  assert.equal(Object.keys(lib.MANUAL_DEFS).length, 12);
});

test('fmtTimeExact keeps fractional seconds and round-trips through parseClock', () => {
  assert.equal(lib.fmtTimeExact(540), '09:00');
  assert.equal(lib.fmtTimeExact(530.5), '08:50.5');
  assert.equal(lib.fmtTimeExact(530.25), '08:50.25');
  assert.equal(lib.fmtTimeExact(59.999), '00:59.999');
  assert.equal(lib.fmtTimeExact(3610.25), '60:10.25');
  assert.equal(lib.fmtTimeExact(0), '00:00');
  assert.equal(lib.fmtTimeExact(null), '');
  assert.equal(lib.fmtTimeExact('abc'), '');
  assert.equal(lib.parseClock(lib.fmtTimeExact(530.5)), 530.5);
  assert.equal(lib.parseClock(lib.fmtTimeExact(530.25)), 530.25);
});

test('gameClock labels period elapsed time and ignores unknown periods', () => {
  const periods = [{ label: 'Q1', start_s: 0, end_s: 600 }, { label: 'Q2', start_s: 600, end_s: 1200 }, { label: 'OT1', start_s: 2400, end_s: 2700 }];
  assert.equal(lib.gameClock(462, 'Q1', periods), 'Q1 07:42');
  assert.equal(lib.gameClock(600, 'Q2', periods), 'Q2 00:00');
  assert.equal(lib.gameClock(640, 'Q2', periods), 'Q2 00:40');
  assert.equal(lib.gameClock(2455, 'OT1', periods), 'OT1 00:55');
  // end is exclusive, and a label that doesn't cover the time returns nothing
  assert.equal(lib.gameClock(599.9, 'Q1', periods), 'Q1 09:59');
  assert.equal(lib.gameClock(600, 'Q1', periods), '');
  assert.equal(lib.gameClock(590, 'Q2', periods), '');
  assert.equal(lib.gameClock(1200, 'Q2', periods), '');
  assert.equal(lib.gameClock(-1, 'Q1', periods), '');
  assert.equal(lib.gameClock(462, null, periods), '');
  assert.equal(lib.gameClock(462, 'Q9', periods), '');
  assert.equal(lib.gameClock(462, 'Q1', []), '');
  assert.equal(lib.gameClock(462, 'Q1', null), '');
  assert.equal(lib.gameClock('abc', 'Q1', periods), '');
});

test('gameClock resolves duplicate labels by time range and supports long games', () => {
  const dup = [{ label: 'Q1', start_s: 0, end_s: 600 }, { label: 'Q1', start_s: 600, end_s: 1200 }];
  assert.equal(lib.gameClock(60, 'Q1', dup), 'Q1 01:00');
  assert.equal(lib.gameClock(600, 'Q1', dup), 'Q1 00:00');
  assert.equal(lib.gameClock(790, 'Q1', dup), 'Q1 03:10');
  assert.equal(lib.gameClock(1200, 'Q1', dup), '');
  assert.equal(lib.gameClock(450, 'Q1', [{ label: 'Q1', start_s: 0, end_s: 300 }, { label: 'Q1', start_s: 600, end_s: 900 }]), '');
  assert.equal(lib.gameClock(3661, 'Q1', [{ label: 'Q1', start_s: 0, end_s: 4200 }]), 'Q1 61:01');
  assert.equal(lib.gameClock(3600, 'Q1', [{ label: 'Q1', start_s: 0, end_s: 4200 }]), 'Q1 60:00');
});

test('courtDims returns FIBA and NBA dimensions', () => {
  assert.deepEqual(lib.courtDims('FIBA'), { L: 28, W: 15, paintL: 5.8, paintW: 4.9, ftR: 1.8, arcR: 6.75, corner: 0.9, hoopOff: 1.575 });
  assert.equal(lib.courtDims('NBA').L, 28.65);
  assert.equal(lib.courtDims('NBA').W, 15.24);
  assert.equal(lib.courtDims(undefined).L, 28);
});

test('courtSVG draws made/missed shots per team, focus ring and escaped label', () => {
  const svg = lib.courtSVG({
    standard: 'FIBA',
    homeTeamId: 1,
    label: 'Shots <vs> Away',
    shots: [
      { x: 24.5, y: 4.2, made: true, team_id: 1 },
      { x: 5.2, y: 7.4, made: false, team_id: 2 },
      { x: null, y: 2, made: true, team_id: 1 },
      { x: NaN, y: 2, made: true, team_id: 1 },
    ],
    focus: { x: 23.6, y: 11.8, made: true, team: 'home' },
  });
  assert.match(svg, /class="court-svg"/);
  assert.match(svg, /viewBox="-5 -5 290 160"/);
  assert.match(svg, /aria-label="Shots &lt;vs&gt; Away"/);
  assert.match(svg, /class="shot made home" cx="245\.0" cy="42\.0"/);
  assert.match(svg, /class="shot miss away" cx="52\.0" cy="74\.0"/);
  assert.equal((svg.match(/class="shot /g) || []).length, 2);
  assert.match(svg, /class="focus-halo" cx="236\.0" cy="118\.0"/);
  assert.match(svg, /class="focus-dot home"/);
  const nba = lib.courtSVG({ standard: 'NBA', homeTeamId: 1, shots: [], focus: { x: 10, y: 5, made: false } });
  assert.match(nba, /viewBox="-5 -5 296\.5 162\.4"/);
  assert.match(nba, /class="focus-miss"/);
});

test('courtFocusSVG renders made/missed focus marks and ignores invalid focus', () => {
  assert.equal(lib.courtFocusSVG(null), '');
  assert.equal(lib.courtFocusSVG({ x: NaN, y: 2 }), '');
  assert.equal(lib.courtFocusSVG({ x: 2, y: Infinity }), '');
  assert.equal(
    lib.courtFocusSVG({ x: 23.6, y: 11.8, made: true, team: 'home' }),
    '<g class="shot-focus"><circle class="focus-halo" cx="236.0" cy="118.0" r="11"/><circle class="focus-dot home" cx="236.0" cy="118.0" r="4.6"/></g>'
  );
  assert.match(lib.courtFocusSVG({ x: 10, y: 5, made: true, team: 'away' }), /class="focus-dot away"/);
  assert.match(lib.courtFocusSVG({ x: 10, y: 5, made: false }), /class="focus-miss"/);
});

test('calLandmarks covers FIBA and NBA floor landmarks with coordinates', () => {
  const fiba = lib.calLandmarks('FIBA');
  const byId = Object.fromEntries(fiba.map((l) => [l.id, l]));
  assert.equal(fiba.length, 25);
  assert.deepEqual([byId['corner-0-0'].x, byId['corner-0-0'].y], [0, 0]);
  assert.deepEqual([byId['corner-L-W'].x, byId['corner-L-W'].y], [28, 15]);
  assert.deepEqual([byId['center'].x, byId['center'].y], [14, 7.5]);
  assert.deepEqual([byId['center-circle-left'].x, byId['center-circle-left'].y], [12.2, 7.5]);
  assert.deepEqual([byId['center-circle-right'].x, byId['center-circle-right'].y], [15.8, 7.5]);
  assert.deepEqual([byId['center-circle-far'].x, byId['center-circle-far'].y], [14, 9.3]);
  assert.deepEqual([byId['center-circle-near'].x, byId['center-circle-near'].y], [14, 5.7]);
  assert.deepEqual([byId['ft-left'].x, byId['ft-left'].y], [5.8, 7.5]);
  assert.deepEqual([byId['ft-right'].x, byId['ft-right'].y], [22.2, 7.5]);
  assert.deepEqual([byId['arc-left'].x, byId['arc-left'].y], [8.325, 7.5]);
  assert.deepEqual([byId['arc-right'].x, byId['arc-right'].y], [19.675, 7.5]);
  assert.equal(Number(byId['lane-ft-left-top'].y.toFixed(2)), 5.05);
  assert.equal(Number(byId['lane-ft-left-bottom'].y.toFixed(2)), 9.95);
  assert.match(byId['center'].label, /Center circle center \(14, 7\.5\)/);
  assert.match(byId['arc-left'].label, /\(8\.32, 7\.5\)/);
  const nba = lib.calLandmarks('NBA');
  const nbaById = Object.fromEntries(nba.map((l) => [l.id, l]));
  assert.deepEqual([nbaById['corner-L-W'].x, nbaById['corner-L-W'].y], [28.65, 15.24]);
  assert.equal(nbaById['center'].x, 14.325);
  assert.equal(nbaById['ft-left'].x, 5.79);
  assert.equal(nbaById['arc-left'].x, 8.84);
  assert.equal(new Set(fiba.map((l) => l.id)).size, fiba.length);
});

test('calPreviewReady requires at least four known points', () => {
  assert.equal(lib.calPreviewReady(null), false);
  assert.equal(lib.calPreviewReady([]), false);
  assert.equal(lib.calPreviewReady([1, 2, 3]), false);
  assert.equal(lib.calPreviewReady([1, 2, 3, 4]), true);
  assert.equal(lib.calPreviewReady([1, 2, 3, 4, 5]), true);
});

test('createRosterLookup preserves first-match order, shapes and missing-id behavior', () => {
  const lookup = lib.createRosterLookup();
  const t1 = { id: 1, name: 'One', players: [{ id: 10, team_id: 1, name: 'A', number: '1', extra: 'kept' }] };
  const t2 = { id: 2, name: 'Two', players: [{ id: 10, team_id: 2, name: 'B', number: '2' }, { id: 20, team_id: 2, name: 'C', number: '3' }] };
  const t1dup = { id: 1, name: 'Duplicate one', players: [{ id: 10, team_id: 1, name: 'Dup', number: '9' }] };
  const empty = { id: 3, name: 'No roster' };
  const teams = [t1, t2, t1dup, empty];
  assert.equal(lookup.teamOf(teams, 1), t1);
  assert.equal(lookup.teamOf(teams, 2), t2);
  assert.equal(lookup.teamOf(teams, 3), empty);
  assert.equal(lookup.teamOf(teams, 999), null);
  assert.equal(lookup.teamOf(teams, null), null);
  assert.equal(lookup.teamOf(teams, undefined), null);
  assert.equal(lookup.teamOf(teams, NaN), null);
  const p = lookup.playerInfo(teams, 10);
  assert.equal(p.team, t1);
  assert.equal(p.name, 'A');
  assert.equal(p.number, '1');
  assert.equal(p.extra, 'kept');
  assert.notEqual(p, t1.players[0]);
  assert.equal(lookup.playerInfo(teams, 20).team, t2);
  assert.equal(lookup.playerInfo(teams, 999), null);
  assert.equal(lookup.playerInfo(teams, null), null);
  assert.equal(lookup.playerInfo(teams, undefined), null);
  assert.equal(lookup.playerInfo(teams, NaN), null);
  assert.equal(lookup.playerInfo([empty], 10), null);
  assert.equal(lib.createRosterLookup().teamOf([{ id: null, name: 'Null id', players: [] }], null).name, 'Null id');
});

test('createRosterLookup invalidates on roster replacement, in-place mutation and explicit bump', () => {
  const lookup = lib.createRosterLookup();
  const teams = [
    { id: 1, name: 'One', players: [{ id: 10, team_id: 1, name: 'A', number: '1' }] },
    { id: 2, name: 'Two', players: [{ id: 20, team_id: 2, name: 'B', number: '2' }] },
  ];
  assert.equal(lookup.teamOf(teams, 1).name, 'One');
  assert.equal(lookup.playerInfo(teams, 10).name, 'A');

  // Replacing state.teams with a new array (filter/reload path) invalidates.
  const next = teams.map((t) => ({ ...t, name: t.name + ' B', players: t.players.map((p) => ({ ...p, name: p.name + ' B' })) }));
  assert.equal(lookup.teamOf(next, 1).name, 'One B');
  assert.equal(lookup.playerInfo(next, 10).name, 'A B');

  // In-place push of a team.
  next.push({ id: 3, name: 'Three', players: [{ id: 30, team_id: 3, name: 'D', number: '3' }] });
  assert.equal(lookup.teamOf(next, 3).name, 'Three');
  assert.equal(lookup.playerInfo(next, 30).name, 'D');

  // Replacing one team's players array (incremental Games roster path).
  next[0].players = [{ id: 10, team_id: 1, name: 'A C', number: '4' }];
  assert.equal(lookup.playerInfo(next, 10).name, 'A C');
  assert.equal(lookup.playerInfo(next, 10).number, '4');

  // In-place push and splice on a players array.
  next[0].players.push({ id: 11, team_id: 1, name: 'New', number: '5' });
  assert.equal(lookup.playerInfo(next, 11).name, 'New');
  next[0].players.splice(1, 1);
  assert.equal(lookup.playerInfo(next, 11), null);
  assert.equal(lookup.teamOf(next, 1).name, 'One B');

  // Same-length replacement of a team entry.
  next[1] = { id: 2, name: 'Two C', players: [{ id: 20, team_id: 2, name: 'B C', number: '2' }] };
  assert.equal(lookup.teamOf(next, 2).name, 'Two C');
  assert.equal(lookup.playerInfo(next, 20).name, 'B C');
  next.splice(0, 1, { id: 4, name: 'Four', players: [] });
  assert.equal(lookup.teamOf(next, 4).name, 'Four');
  assert.equal(lookup.teamOf(next, 1), null);
  assert.equal(lookup.playerInfo(next, 10), null);

  // In-place field edits require the explicit bump used by mutation handlers.
  next[1].players[0].name = 'B D';
  next[1].name = 'Two D';
  lookup.invalidate();
  assert.equal(lookup.playerInfo(next, 20).name, 'B D');
  assert.equal(lookup.teamOf(next, 2).name, 'Two D');
});

test('rosterOption and lazyRosterSelectHtml escape labels and keep the selected option', () => {
  const player = { id: 7, team_id: 1, name: 'A <B> & "C"', number: '3' };
  assert.equal(lib.rosterOption(player), '<option value="7">#3 A &lt;B&gt; &amp; &quot;C&quot;</option>');
  assert.equal(lib.rosterOption(player, true), '<option value="7" selected>#3 A &lt;B&gt; &amp; &quot;C&quot;</option>');
  assert.equal(
    lib.lazyRosterSelectHtml('Whole track player', player),
    '<option value="">Whole track player</option><option value="7" selected>#3 A &lt;B&gt; &amp; &quot;C&quot;</option>'
  );
  assert.equal(lib.lazyRosterSelectHtml('Unassigned', null), '<option value="">Unassigned</option>');
  assert.equal(lib.lazyRosterSelectHtml('Unassigned'), '<option value="">Unassigned</option>');
  assert.equal(lib.lazyRosterSelectHtml('<x>', undefined), '<option value="">&lt;x&gt;</option>');
});

test('calPreviewStatus reports prompt, loading, result and error states', () => {
  const base = { points: [], preview: null, previewError: null, previewLoading: false };
  assert.equal(lib.calPreviewStatus({ ...base, points: [1] }), 'Preview: place 3 more points to project the court.');
  assert.equal(lib.calPreviewStatus({ ...base, points: [1, 2, 3] }), 'Preview: place 1 more point to project the court.');
  assert.equal(lib.calPreviewStatus({ ...base, points: [1, 2, 3, 4] }), 'Preview: waiting for the server.');
  assert.equal(lib.calPreviewStatus({ ...base, points: [1, 2, 3, 4], previewLoading: true }), 'Preview: updating…');
  assert.equal(lib.calPreviewStatus({
    ...base,
    points: [1, 2, 3, 4],
    preview: { homography: [], hoops: [{ side: 'left', u: 0, v: 0, radius_px: 1 }], guides: [{ name: 'boundary', points: [] }] },
  }), 'Preview: 1 hoop · 1 guide');
  assert.equal(lib.calPreviewStatus({
    ...base,
    points: [1, 2, 3, 4],
    preview: { homography: [], hoops: [], guides: [] },
  }), 'Preview: 0 hoops · 0 guides');
  assert.equal(lib.calPreviewStatus({ ...base, points: [1, 2, 3], previewLoading: true }), 'Preview: updating…');
  assert.equal(lib.calPreviewStatus({ ...base, points: [1, 2, 3], previewError: 'ignored below 4' }), 'Preview: place 1 more point to project the court.');
  assert.equal(lib.calPreviewStatus({ ...base, points: [1, 2, 3, 4], previewError: 'Points are degenerate.' }), 'Preview: Points are degenerate.');
});
