// Browser e2e checks for the HoopStats web UI against a seeded local server.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, DB_PATH, PYTHON, SHOTS_DIR).
import { BASE, send, ev, go, shot, check, apiGet, waitFor, waitQueue, idle, change, focusedChange, key, dbState, dbFixture, errors, getFails, shutdown } from './harness.mjs';

// ---------- Review ----------
console.log('=== Review ===');
await go(BASE + '/#/g/1/review');
let s = await ev(`return {
  hash: location.hash,
  h1: document.querySelector('h1') ? document.querySelector('h1').textContent : null,
  h1count: document.querySelectorAll('h1').length,
  main: !!document.querySelector('main#main'),
  sidebarBg: getComputedStyle(document.querySelector('.dd-side')).backgroundColor,
  queue: document.querySelectorAll('.dd-qcard').length,
  fill: document.querySelector('.dd-gaugefill') && document.querySelector('.dd-gaugefill').style.width,
  gap: document.querySelector('.dd-gaugegap') && document.querySelector('.dd-gaugegap').style.width,
  needle: document.querySelector('.dd-gaugeneedle') && document.querySelector('.dd-gaugeneedle').style.left,
  sub: document.querySelector('.dd-gaugesub') && document.querySelector('.dd-gaugesub').textContent,
  videos: document.querySelectorAll('video.dd-video').length,
  videoSrc: document.querySelector('video.dd-video') && document.querySelector('video.dd-video').getAttribute('src'),
  chart: document.querySelectorAll('.dd-evidence .court-svg').length,
  shots: document.querySelectorAll('.dd-evidence .court-svg .shot').length,
  focus: document.querySelectorAll('.dd-evidence .focus-halo').length,
  facts: [...document.querySelectorAll('.dd-facts li')].map(li => li.textContent.trim()),
  sideCols: getComputedStyle(document.querySelector('.dd-desk')).gridTemplateColumns.split(' ').length,
  badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent
};`);
check(s.h1 && /3PT made/.test(s.h1) && /Dee Santos|Harbor City/.test(s.h1), 'Review loads call "3PT made" with 6 pending', s.h1);
check(s.h1count === 1 && s.main, 'one h1 and main#main', { h1count: s.h1count, main: s.main });
check(s.sidebarBg === 'rgb(251, 250, 248)', 'sidebar is light (#fbfaf8)', s.sidebarBg);
check(s.queue === 6 && s.badge === '6', 'queue renders 6 calls + sidebar badge 6', { q: s.queue, badge: s.badge });
check(s.fill === '80%' && s.needle === '85%' && s.gap === '5%' && /below the 0.85 auto line/.test(s.sub), 'gauge: 80% fill, 5% hatch gap, 0.85 needle, shot threshold', { fill: s.fill, gap: s.gap, needle: s.needle, sub: s.sub });
check(s.videos === 1 && s.videoSrc === '/api/games/1/video', 'video stage streams /api/games/1/video', { v: s.videos, src: s.videoSrc });
check(s.chart === 1 && s.shots >= 4 && s.focus === 1 && s.sideCols === 2, 'evidence right column with shot chart, focus ring, two-column desk', { chart: s.chart, shots: s.shots, focus: s.focus, cols: s.sideCols });
check(s.facts.some(f => /Flagged at 07:42/.test(f)) && s.facts.some(f => /m from the hoop/.test(f)) && s.facts.some(f => /trajectory-shot v1$/.test(f)), 'facts: time, distance, detector', s.facts);
await shot('review');

// filters, jump-to-call select and game clock
s = await ev(`return {
  meta: document.querySelector('.dd-meta').textContent,
  gclock: document.querySelector('.dd-gclock') && document.querySelector('.dd-gclock').textContent,
  periodOpts: [...document.querySelectorAll('[data-change="filter-period"] option')].map(o => o.value),
  groupOpts: [...document.querySelectorAll('[data-change="filter-group"] option')].map(o => o.textContent),
  teamOpts: [...document.querySelectorAll('[data-change="filter-team"] option')].map(o => o.textContent),
  jump: [...document.querySelectorAll('[data-change="jump-call"] option')].map(o => o.textContent)
};`);
check(/07:42/.test(s.meta) && s.gclock === 'Q1 07:42' && /Call 1 of 6/.test(s.meta), 'Review meta shows video time and game clock Q1 07:42', s);
check(s.periodOpts.includes('Q1') && s.periodOpts.includes('Q2') && s.groupOpts.join('|') === 'All|Shots|Free throws|Rebounds+Assists|Other' && s.teamOpts.join('|') === 'All|Harbor City|Northside', 'Filter bar offers periods, type groups and both teams', s);
check(s.jump.length === 6 && s.jump[0] === '07:42 · 3PT made · Harbor City', 'Jump select lists all 6 pending calls with time, label and who', s.jump);
await focusedChange('[data-change="filter-group"]', 'shots');
s = await ev(`return { q: document.querySelectorAll('.dd-qcard').length, meta: document.querySelector('.dd-meta').textContent, side: document.querySelector('.dd-sidehead > span').textContent, badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent, jump: document.querySelectorAll('[data-change="jump-call"] option').length, focus: document.activeElement && document.activeElement.dataset.change, focusKey: document.activeElement && document.activeElement.dataset.focusKey, value: document.activeElement && document.activeElement.value };`);
check(s.q === 3 && /Call 1 of 3/.test(s.meta) && /Call 1 of 3/.test(s.side) && s.badge === '6' && s.jump === 3 && s.focus === 'filter-group' && s.focusKey === 'filter-group' && s.value === 'shots', 'Type filter Shots shows 3 calls, filtered counter, badge stays 6, focus preserved', s);
await key('n');
s = await ev(`return { h1: document.querySelector('h1').textContent, meta: document.querySelector('.dd-meta').textContent, on: document.querySelector('.dd-qcard.on') && document.querySelector('.dd-qcard.on').dataset.id, focus: document.activeElement && document.activeElement.dataset.change };`);
check(/3PT missed/.test(s.h1) && /Call 2 of 3/.test(s.meta) && s.on === '14' && s.focus === 'filter-group', 'N steps to the next filtered call while the filter select keeps focus', s);
await key('p');
s = await ev(`return { h1: document.querySelector('h1').textContent, meta: document.querySelector('.dd-meta').textContent, on: document.querySelector('.dd-qcard.on') && document.querySelector('.dd-qcard.on').dataset.id };`);
check(/3PT made/.test(s.h1) && /Call 1 of 3/.test(s.meta) && s.on === '13', 'P steps back within the filtered list', s);
await change('[data-change="filter-period"]', 'Q2');
s = await ev(`return { q: document.querySelectorAll('.dd-qcard').length, h1: document.querySelector('h1').textContent, meta: document.querySelector('.dd-meta').textContent, gclock: document.querySelector('.dd-gclock') && document.querySelector('.dd-gclock').textContent, badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent };`);
check(s.q === 1 && /3PT missed/.test(s.h1) && /Call 1 of 1/.test(s.meta) && s.gclock === 'Q2 00:00' && s.badge === '6', 'Period filter Q2 + Shots leaves the Q2 3PT missed call, clock Q2 00:00', s);
await change('[data-change="filter-group"]', 'all');
await change('[data-change="filter-period"]', '');
await change('[data-change="filter-team"]', '2');
s = await ev(`return { q: document.querySelectorAll('.dd-qcard').length, h1: document.querySelector('h1').textContent, meta: document.querySelector('.dd-meta').textContent, jump: [...document.querySelectorAll('[data-change="jump-call"] option')].map(o => o.textContent) };`);
check(s.q === 2 && /2PT missed/.test(s.h1) && /Call 1 of 2/.test(s.meta) && s.jump.length === 2, 'Team filter Northside shows its 2 calls and picks the first visible', s);
await focusedChange('[data-change="jump-call"]', '17');
s = await ev(`return { h1: document.querySelector('h1').textContent, meta: document.querySelector('.dd-meta').textContent, on: document.querySelector('.dd-qcard.on') && document.querySelector('.dd-qcard.on').dataset.id, gclock: document.querySelector('.dd-gclock') && document.querySelector('.dd-gclock').textContent, focus: document.activeElement && document.activeElement.dataset.change, focusKey: document.activeElement && document.activeElement.dataset.focusKey };`);
check(/Rebound/.test(s.h1) && /Call 2 of 2/.test(s.meta) && s.on === '17' && s.gclock === 'Q2 00:40' && s.focus === 'jump-call' && s.focusKey === 'jump-call', 'Jump to call selects 17 (Q2 00:40) within the filtered list and keeps focus', s);
await change('[data-change="filter-group"]', 'free_throws');
s = await ev(`return { empty: document.querySelector('.dd-empty h1') && document.querySelector('.dd-empty h1').textContent, clear: !!document.querySelector('[data-act="clear-filters"]'), badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent, q: document.querySelectorAll('.dd-qcard').length };`);
check(/No calls match these filters/.test(s.empty || '') && s.clear && s.badge === '6' && s.q === 0, 'Empty filtered result shows friendly message + Clear filters, badge still 6', s);
await ev(`document.querySelector('[data-act="clear-filters"]').click(); return true;`);
await idle();
s = await ev(`return { q: document.querySelectorAll('.dd-qcard').length, period: document.querySelector('[data-change="filter-period"]').value, group: document.querySelector('[data-change="filter-group"]').value, team: document.querySelector('[data-change="filter-team"]').value, badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent };`);
check(s.q === 6 && s.period === '' && s.group === 'all' && s.team === '' && s.badge === '6', 'Clear filters restores all 6 pending calls', s);
await change('[data-change="filter-group"]', 'shots');
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/stats"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/stats' && !!document.querySelector('.dd-bs')`);
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/review"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/review' && document.querySelectorAll('.dd-qcard').length === 6`);
s = await ev(`return { q: document.querySelectorAll('.dd-qcard').length, period: document.querySelector('[data-change="filter-period"]').value, group: document.querySelector('[data-change="filter-group"]').value, team: document.querySelector('[data-change="filter-team"]').value };`);
check(s.q === 6 && s.period === '' && s.group === 'all' && s.team === '', 'Leaving and returning to Review resets filters', s);
const filterGameId = await ev(`const teams = await (await fetch('/api/teams')).json(); const g = await (await fetch('/api/games', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: 'Filter Switch Temp', home_team_id: teams[0].id, away_team_id: teams[1].id }) })).json(); return g.id;`);
await change('[data-change="filter-team"]', '2');
await ev(`location.hash = '#/g/${filterGameId}/review'; return true;`);
await waitFor(`location.hash === '#/g/${filterGameId}/review' && !!document.querySelector('.dd-empty h1') && /All caught up/.test(document.querySelector('.dd-empty h1').textContent)`);
const tmpReview = await ev(`return { h1: document.querySelector('h1') && document.querySelector('h1').textContent };`);
await ev(`location.hash = '#/g/1/review'; return true;`);
await waitFor(`location.hash === '#/g/1/review' && document.querySelectorAll('.dd-qcard').length === 6`);
s = await ev(`return { q: document.querySelectorAll('.dd-qcard').length, period: document.querySelector('[data-change="filter-period"]') && document.querySelector('[data-change="filter-period"]').value, group: document.querySelector('[data-change="filter-group"]') && document.querySelector('[data-change="filter-group"]').value, team: document.querySelector('[data-change="filter-team"]') && document.querySelector('[data-change="filter-team"]').value };`);
check(/All caught up/.test(tmpReview.h1 || '') && s.q === 6 && s.period === '' && s.group === 'all' && s.team === '', 'Switching games resets filters', { tmp: tmpReview.h1, ...s });
await ev(`await fetch('/api/games/${filterGameId}', { method: 'DELETE' }); return true;`);
await ev(`document.querySelector('.dd-qcard[data-id="13"]').click(); return true;`);
await idle();

// video actually has metadata / can seek
const vinfo = await ev(`const v = document.querySelector('video.dd-video'); await new Promise(r => { if (v.readyState >= 1) r(); else v.addEventListener('loadedmetadata', r, { once: true }); setTimeout(r, 2500); }); return { readyState: v.readyState, duration: v.duration, currentTime: v.currentTime, error: v.error ? v.error.code : null };`);
check(vinfo.readyState >= 1 && vinfo.duration > 0, 'video metadata loads and seeks', vinfo);

// persistent video: same element across panels and call switches, paused when leaving review
let pv = await ev(`const v = document.querySelector('video.dd-video'); window.__vid = v; v.muted = true; v.currentTime = 1.2; await new Promise(r => { v.addEventListener('seeked', r, { once: true }); setTimeout(r, 400); }); return { t: v.currentTime, same: document.querySelector('video.dd-video') === window.__vid };`);
await ev(`document.querySelector('.dd-addcallbtn').click(); return true;`);
await idle();
let pv2 = await ev(`const v = document.querySelector('video.dd-video'); return { same: v === window.__vid, t: v && v.currentTime, form: !!document.querySelector('form[data-form="add-call"]') };`);
check(pv.same && pv2.same && pv2.form && Math.abs(pv2.t - 1.2) < 0.5, 'Opening a panel keeps the same video element and position', { before: pv.t, after: pv2.t, same: pv2.same });
await ev(`document.querySelector('.dd-addcallbtn').click(); return true;`);
await idle();
await ev(`document.querySelector('.dd-qcard[data-id="14"]').click(); return true;`);
await idle();
pv2 = await ev(`const v = document.querySelector('video.dd-video'); return { same: v === window.__vid, t: v && v.currentTime, h1: document.querySelector('h1').textContent };`);
check(pv2.same && /3PT missed/.test(pv2.h1) && pv2.t > 6.5, 'Switching calls reuses the video element and seeks to the new call', pv2);
await ev(`const v = document.querySelector('video.dd-video'); v.muted = true; await v.play().catch(() => {}); await new Promise(r => setTimeout(r, 100)); return true;`);
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/stats"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/stats' && !!document.querySelector('.dd-bs')`);
const pvPaused = await ev(`return window.__vid.paused === true`);
check(pvPaused, 'Leaving Review pauses the persistent video');
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/review"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/review' && document.querySelector('video.dd-video') === window.__vid && !!document.querySelector('h1')`);
pv2 = await ev(`return { same: document.querySelector('video.dd-video') === window.__vid, h1: document.querySelector('h1') && document.querySelector('h1').textContent };`);
check(pv2.same && /3PT (made|missed)/.test(pv2.h1 || ''), 'Returning to Review re-attaches the same video element', pv2);

// select the unassigned 2PT call (event 15)
const pick = await ev(`const b = document.querySelector('.dd-qcard[data-id="15"]'); b.click(); return true;`);
await idle();
s = await ev(`return { h1: document.querySelector('h1').textContent, fill: document.querySelector('.dd-gaugefill').style.width, sub: document.querySelector('.dd-gaugesub').textContent, identity: !!document.querySelector('[data-change="assign-player"]'), on: document.querySelectorAll('.dd-qcard.on').length, aria: document.querySelectorAll('.dd-qcard[aria-current="true"]').length };`);
check(pick && /2PT missed/.test(s.h1) && s.fill === '72%' && s.sub.includes('below the 0.85') && s.identity && s.on === 1 && s.aria === 1, 'Selecting 0.72 call updates gauge, headline and shows "Who is this?"', s);

// assign a player to the call through the segment
await ev(`window.__assignUrls = []; window.__assignOrigFetch = window.fetch; window.fetch = function (url, opts) { window.__assignUrls.push(String(url).replace(location.origin, '')); return window.__assignOrigFetch.apply(this, arguments); }; return true;`);
const asg = await ev(`const sel = document.querySelector('[data-change="assign-player"]'); sel.value = '3'; sel.dispatchEvent(new Event('change', { bubbles: true })); return true;`);
await idle();
s = await ev(`const urls = window.__assignUrls.slice(); window.fetch = window.__assignOrigFetch; const evt = await (await fetch('/api/games/1/review')).json(); const cur = evt.find(e => e.id === 15); return { player: cur && cur.player_id, h1: document.querySelector('h1').textContent, hasSelect: !!document.querySelector('[data-change="assign-player"]'), urls };`);
check(asg && s.player === 3 && /Dee Santos/.test(s.h1) && !s.hasSelect && s.urls.length === 3 && s.urls.filter(u => u.endsWith('/api/games/1/review-state')).length === 1 && !s.urls.some(u => /^\/api\/games\/1$/.test(u) || u.endsWith('/analysis') || u.endsWith('/stats') || u.includes('/events') || u.endsWith('/pending')), 'Assigning player resolves the call through its track segment with only a review-state refresh', s);

// keyboard confirm
await ev(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true })); return true;`);
await waitQueue(5);
s = await ev(`return { badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent, queue: document.querySelectorAll('.dd-qcard').length, h1: document.querySelector('h1') && document.querySelector('h1').textContent, toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | '), undoBtn: !!document.querySelector('.toast .toast-act[data-act="undo-event"]') };`);
check(s.queue === 5 && s.badge === '5' && /Posted 2PT missed/.test(s.toast || '') && s.undoBtn, 'Key C confirms the call: 5 pending, toast with Undo', s);

// undo from the toast
await ev(`const b = [...document.querySelectorAll('.toast .toast-act[data-act="undo-event"]')].pop(); b.click(); return true;`);
await waitQueue(6);
s = await ev(`const q = await (await fetch('/api/games/1/review')).json(); return { queue: document.querySelectorAll('.dd-qcard').length, badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent, api: q.length, isPending: q.some(e => e.id === 15), h1: document.querySelector('h1').textContent, fill: document.querySelector('.dd-gaugefill') && document.querySelector('.dd-gaugefill').style.width, decided: document.querySelectorAll('.dd-decideditem').length };`);
check(s.queue === 6 && s.badge === '6' && s.api === 6 && s.isPending && /2PT missed/.test(s.h1) && s.fill === '72%' && s.decided === 0, 'Toast Undo restores the confirmed call to pending and reselects it', s);
const stAfterUndo = await apiGet('/games/1/stats');
check(stAfterUndo.teams.home.pts + stAfterUndo.teams.away.pts === 11, "Undo removes the confirmed points from stats", stAfterUndo.teams);

// confirm again, then reject via button, then undo with Z
await ev(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true })); return true;`);
await waitQueue(5);
await ev(`const b = document.querySelector('[data-act="decide"][data-decision="reject"]'); b.click(); return true;`);
await waitQueue(4);
let apiQueue = await apiGet('/games/1/review');
const q4 = await ev(`return document.querySelectorAll('.dd-qcard').length`);
check(apiQueue.length === 4 && q4 === 4, 'Scratch rejects next call: 4 pending in API and DOM', { api: apiQueue.map(e => e.id), dom: q4 });
const decidedBefore = await ev(`return [...document.querySelectorAll('.dd-decideditem')].map(x => x.textContent)`);
check(decidedBefore.length === 2 && /Posted/.test(decidedBefore.join(' ')) && /Scratched/.test(decidedBefore.join(' ')), 'Recently decided lists the posted and scratched calls with Undo', decidedBefore);
await ev(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', bubbles: true })); return true;`);
await waitQueue(5);
s = await ev(`const q = await (await fetch('/api/games/1/review')).json(); return { queue: document.querySelectorAll('.dd-qcard').length, badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent, isPending: q.some(e => e.id === 18), h1: document.querySelector('h1').textContent, decided: [...document.querySelectorAll('.dd-decideditem')].map(x => x.textContent) };`);
check(s.queue === 5 && s.badge === '5' && s.isPending && /Assist/.test(s.h1) && s.decided.length === 1 && /2PT missed/.test(s.decided[0]), 'Key Z undoes the scratched call; it returns to pending and is selected', s);
await shot('review-decided');

// undo the older confirmed call from the Recently decided list
await ev(`document.querySelector('.dd-decided [data-act="undo-event"]').click(); return true;`);
await waitQueue(6);
s = await ev(`const q = await (await fetch('/api/games/1/review')).json(); return { queue: document.querySelectorAll('.dd-qcard').length, h1: document.querySelector('h1').textContent, isPending: q.some(e => e.id === 15) };`);
check(s.queue === 6 && s.isPending && /2PT missed/.test(s.h1), 'Recently decided Undo restores an older decision', s);
// confirm 15 again and scratch the assist to get back to 4 pending
await ev(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true })); return true;`);
await waitQueue(5);
await ev(`const b = document.querySelector('[data-act="decide"][data-decision="reject"]'); b.click(); return true;`);
await waitQueue(4);
apiQueue = await apiGet('/games/1/review');
check(apiQueue.length === 4, 'Back to 4 pending for the remaining checks', apiQueue.map(e => e.id));

// manual add on current call (assist 0.70, track t2 no player) => button disabled
let st = await apiGet('/games/1/stats');
const beforeHome = st.teams.home.pts + st.teams.away.pts;
await ev(`const cur = document.querySelector('.dd-tag[data-kind="ft_made"]'); if (cur && !cur.disabled) cur.click(); return true;`);
await waitFor(`(async () => { const s = await (await fetch('/api/games/1/stats')).json(); return s.teams.home.pts + s.teams.away.pts === ${beforeHome + 1}; })()`);
await idle();
const st2 = await apiGet('/games/1/stats');
const afterT = st2.teams.home.pts + st2.teams.away.pts;
check(afterT === beforeHome + 1, 'Manual "FT made" adds a confirmed point', { beforeHome, afterT });
await shot('review-after');

// ---------- Stats ----------
console.log('=== Stats ===');
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/stats"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/stats' && !!document.querySelector('.dd-bs')`);
s = await ev(`return {
  h1: document.querySelector('h1').textContent,
  hash: location.hash,
  rows: document.querySelectorAll('.dd-bs tbody tr:not(.dd-teamrow)').length,
  teamRows: document.querySelectorAll('.dd-teamrow').length,
  score: document.querySelector('.dd-hscore').textContent,
  shots: document.querySelectorAll('.dd-chart .shot').length,
  pending: document.querySelector('.dd-pending') && document.querySelector('.dd-pending').textContent,
  splits: document.querySelectorAll('.dd-split').length,
  leads: document.querySelectorAll('.dd-bs td.lead').length
};`);
check(/Box score/.test(s.h1) && s.hash === '#/g/1/stats' && s.rows === 10 && s.teamRows === 2, 'Stats: box score with 10 players in 2 teams', { h1: s.h1, rows: s.rows, teams: s.teamRows });
check(s.shots >= 5 && s.splits === 5 && s.leads >= 2 && /4 pending/.test(s.pending || ''), 'Stats: shot chart, comparison bars, pending note', { shots: s.shots, splits: s.splits, leads: s.leads, pending: s.pending });
const exp = await ev(`const links = [...document.querySelectorAll('.dd-pagehead a[download]')].map(a => ({ href: a.getAttribute('href'), download: a.hasAttribute('download'), text: a.textContent.trim() }));
  const csvRes = await fetch('/api/games/1/export.csv');
  const csvType = csvRes.headers.get('content-type');
  const csvText = await csvRes.text();
  const jsonRes = await fetch('/api/games/1/export.json');
  const jsonType = jsonRes.headers.get('content-type');
  const json = await jsonRes.json();
  return {
    links,
    csv: { status: csvRes.status, type: csvType, disp: csvRes.headers.get('content-disposition'), head: csvText.split('\\n')[0] },
    json: { status: jsonRes.status, type: jsonType, disp: jsonRes.headers.get('content-disposition'), keys: Object.keys(json).sort() }
  };`);
check(exp.links.length === 2 && exp.links.some(l => l.href === '/api/games/1/export.csv' && l.download && l.text === 'Download CSV') && exp.links.some(l => l.href === '/api/games/1/export.json' && l.download && l.text === 'Download JSON'), 'Stats: Download CSV and JSON links point at export endpoints', exp.links);
check(exp.csv.status === 200 && /^text\/csv/.test(exp.csv.type || '') && /attachment; filename="harbor-city-vs-northside\.csv"/.test(exp.csv.disp || '') && /^Team,Player,Number,MIN,/.test(exp.csv.head || ''), 'Stats: CSV export downloads with expected type, filename and header', exp.csv);
check(exp.json.status === 200 && /^application\/json/.test(exp.json.type || '') && /attachment; filename="harbor-city-vs-northside\.json"/.test(exp.json.disp || '') && ['events', 'game', 'periods', 'stats', 'teams'].every(k => exp.json.keys.includes(k)), 'Stats: JSON export downloads with expected type, filename and shape', exp.json);
await shot('stats');

// ---------- Setup ----------
console.log('=== Setup ===');
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/setup"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/setup' && !!document.querySelector('form[data-form="tracking"]')`);
s = await ev(`return {
  h1: document.querySelector('h1').textContent,
  pill: document.querySelector('.dd-pill') && document.querySelector('.dd-pill').textContent,
  caps: document.querySelectorAll('.dd-caps li').length,
  periods: document.querySelectorAll('.dd-prow').length,
  calPill: [...document.querySelectorAll('.dd-pill')].map(p => p.textContent),
  segs: document.querySelectorAll('[data-change="segment-player"]').length,
  tracks: document.querySelectorAll('.dd-segrow').length,
  videoName: document.querySelector('[data-form="upload-video"]') && document.querySelector('[data-form="upload-video"]').textContent,
  presetBtn: !!document.querySelector('[data-form="save-preset"]'),
  trackFps: document.querySelector('form[data-form="tracking"] [name="tracking_fps"]').value,
  trackBatch: document.querySelector('form[data-form="tracking"] [name="tracking_batch_size"]').value,
  trackDev: document.querySelector('form[data-form="tracking"] [name="tracking_device"]').value,
  trackModel: document.querySelector('form[data-form="tracking"] [name="tracking_model"]').value,
  trackImgsz: document.querySelector('form[data-form="tracking"] [name="tracking_imgsz"]').value,
  trackBallConf: document.querySelector('form[data-form="tracking"] [name="tracking_ball_conf"]').value,
  lastRun: document.querySelector('.dd-lastrun') && document.querySelector('.dd-lastrun').textContent,
  applyDisabled: (() => { const b = [...document.querySelectorAll('.dd-card button')].find(x => /Apply preset/.test(x.textContent)); return b ? b.disabled : null; })()
};`);
check(/Setup/.test(s.h1) && (s.pill === 'Complete' || s.pill === 'Not started'), 'Setup renders analysis card', s);
check(s.caps >= 5 && s.periods === 4 && s.segs === 3 && s.tracks === 3 && s.calPill.includes('Manual corners') && s.presetBtn && s.applyDisabled === true, 'Setup: caps, 4 periods, 3 track segments, calibration, preset save, Apply disabled with no presets', s);
check(s.trackFps === '10' && s.trackBatch === '8' && s.trackDev === 'cuda:0' && s.trackModel === 'yolo11s.pt' && s.trackImgsz === '1280' && s.trackBallConf === '0.08' && s.lastRun === 'Last run: 10 fps · batch 8 · cuda:0 · yolo11n.pt @ 640 px · ball conf 0.10', 'Setup shows tracking controls prefilled and last run config', s);
await shot('setup');

// identity tools: per-track team select and segment split
await ev(`window.__confirms = []; window.confirm = (m) => { window.__confirms.push(m); return true; }; return true;`);
s = await ev(`return {
  heads: document.querySelectorAll('.dd-trackhead').length,
  teamOpts: [...document.querySelectorAll('[data-change="track-team"]')].map(sel => [...sel.options].map(o => o.textContent)),
  teamVals: [...document.querySelectorAll('[data-change="track-team"]')].map(sel => sel.value),
  splits: [...document.querySelectorAll('form[data-form="split-segment"] input[name="at_s"]')].map(i => i.value)
};`);
check(s.heads === 3 && s.teamOpts[0].join('|') === 'Team unknown|Harbor City|Northside' && s.teamVals.join('|') === '1|1|2' && s.splits.join('|') === '09:00|08:50|09:30', 'Identity: per-track team select and split inputs prefilled with segment midpoints', s);
await ev(`
  window.__trackPuts = 0;
  window.__origFetch = window.fetch;
  window.fetch = function (url, opts) {
    if (String(url).endsWith('/api/tracks/2') && opts && opts.method === 'PUT') {
      window.__trackPuts++;
      const orig = window.__origFetch;
      return new Promise((resolve) => setTimeout(() => resolve(orig.call(window, url, opts)), 250));
    }
    return window.__origFetch.call(window, url, opts);
  };
  return true;
`);
const tchg = await ev(`const sel = document.querySelector('[data-change="track-team"][data-track="2"]'); sel.value = '2'; sel.dispatchEvent(new Event('change', { bubbles: true })); const dis = sel.disabled; sel.value = '1'; sel.dispatchEvent(new Event('change', { bubbles: true })); return { dis };`);
await waitFor(`window.__trackPuts === 1 && (async () => { const t = (await (await fetch('/api/games/1/tracks')).json()).find(t => t.id === 2); return Boolean(t && t.team_id === 2); })()`);
let trk = (await apiGet('/games/1/tracks')).find(t => t.id === 2);
const trackPuts = await ev(`const n = window.__trackPuts; window.fetch = window.__origFetch; return n;`);
check(tchg.dis && trackPuts === 1 && trk.team_id === 2, 'Track team select disables while pending and ignores concurrent changes (one PUT)', { tchg, trackPuts, team: trk.team_id });
await waitFor(`!document.querySelector('[data-change="track-team"][data-track="2"]').disabled`);
await change('[data-change="track-team"][data-track="2"]', '1');
trk = (await apiGet('/games/1/tracks')).find(t => t.id === 2);
check(trk.team_id === 1, 'Track team can be set back to the home team', trk);
const segCount = async (trackId) => ((await apiGet('/games/1/tracks')).find(t => t.id === trackId) || { segments: [] }).segments.length;
const segsBefore = await segCount(2);
await ev(`document.getElementById('toast-root').innerHTML = ''; window.__confirms = []; const f = document.querySelector('form[data-form="split-segment"][data-id="2"]'); f.querySelector('input[name="at_s"]').value = '01:00'; f.querySelector('button[type="submit"]').click(); return true;`);
await idle();
s = await ev(`return { toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | '), forms: document.querySelectorAll('form[data-form="split-segment"][data-id="2"]').length, confirms: window.__confirms.slice() };`);
check((await segCount(2)) === segsBefore && /strictly inside/.test(s.toast) && s.forms === 1 && s.confirms.length === 1 && /Split this segment at 01:00/.test(s.confirms[0]), 'Splitting outside the segment asks for confirmation and is rejected with a toast', { before: segsBefore, toast: s.toast, confirms: s.confirms });
await ev(`
  document.getElementById('toast-root').innerHTML = '';
  window.__confirms = [];
  window.__splitPosts = 0;
  window.__splitUrls = [];
  window.__origFetch = window.fetch;
  window.fetch = function (url, opts) {
    window.__splitUrls.push({ path: String(url).replace(location.origin, ''), method: (opts && opts.method) || 'GET' });
    if (String(url).endsWith('/api/segments/2/split') && opts && opts.method === 'POST') {
      window.__splitPosts++;
      return new Promise((resolve) => setTimeout(() => resolve(window.__origFetch.call(window, url, opts)), 250));
    }
    return window.__origFetch.call(window, url, opts);
  };
  const f = document.querySelector('form[data-form="split-segment"][data-id="2"]');
  f.querySelector('input[name="at_s"]').value = '08:50';
  const b = f.querySelector('button[type="submit"]');
  b.click();
  window.__splitDisabled = b.disabled && f.querySelector('input[name="at_s"]').disabled;
  b.click();
  f.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  return true;
`);
await waitFor(`window.__splitPosts === 1 && document.querySelectorAll('.dd-segrow').length === 4 && [...document.querySelectorAll('.toast')].some(t => /Segment split at 08:50/.test(t.textContent))`);
const trk2 = (await apiGet('/games/1/tracks')).find(t => t.id === 2);
s = await ev(`const n = window.__splitPosts; window.fetch = window.__origFetch; const t2 = [...document.querySelectorAll('[data-change="segment-player"]')].filter(x => /^Player for track 2 /.test(x.getAttribute('aria-label') || '')).map(x => Number(x.dataset.segment)); return { rows: document.querySelectorAll('.dd-segrow').length, splitForms: document.querySelectorAll('form[data-form="split-segment"]').length, toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | '), disabled: window.__splitDisabled, posts: n, confirms: window.__confirms.slice(), splitUrls: window.__splitUrls.slice(), t2 };`);
check(trk2.segments.length === 2 && trk2.segments[0].end_s === 530 && trk2.segments[1].start_s === 530 && s.rows === 4 && s.splitForms === 4 && s.disabled && s.posts === 1 && s.confirms.length === 1 && /Split this segment at 08:50/.test(s.confirms[0]) && /Segment split at 08:50/.test(s.toast) && !/strictly inside/.test(s.toast), 'Split disables while pending, ignores double submits, confirms first, and shows only the success toast', { segs: trk2.segments, rows: s.rows, toast: s.toast, disabled: s.disabled, posts: s.posts, confirms: s.confirms });
check(s.splitUrls.length === 1 && s.splitUrls[0].method === 'POST' && s.splitUrls[0].path === '/api/segments/2/split' && s.t2.join('|') === trk2.segments.map(x => x.id).join('|'), 'Split applies the POST response locally with ordered segments and no identity GET', { urls: s.splitUrls, domSegments: s.t2, apiSegments: trk2.segments.map(x => x.id) });

// add a period row via DOM button then save
await ev(`document.querySelector('[data-act="period-add"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-prow').length === 5`);
s = await ev(`return document.querySelectorAll('.dd-prow').length`);
check(s === 5, 'Add period appends a row', s);
await ev(`const rows = [...document.querySelectorAll('.dd-prow')]; const last = rows[rows.length - 1]; last.remove(); document.querySelector('form[data-form="periods"] button[type="submit"]').click(); return true;`);
await idle();
const game1 = await apiGet('/games/1');
check(game1.periods.length === 4, 'Periods save round-trips', game1.periods.length);

// save per-game tracking overrides then clear them back to the server defaults
await ev(`const f = document.querySelector('form[data-form="tracking"]'); f.querySelector('[name="tracking_fps"]').value = '0.05'; f.querySelector('[name="tracking_batch_size"]').value = '12'; f.querySelector('[name="tracking_device"]').value = 'cpu'; f.querySelector('[name="tracking_model"]').value = 'yolo11m.pt'; f.querySelector('[name="tracking_imgsz"]').value = '1920'; f.querySelector('[name="tracking_ball_conf"]').value = '0.07'; f.querySelector('button[type="submit"]').click(); return true;`);
await idle();
let gameTrack = await apiGet('/games/1');
check(typeof gameTrack.tracking_fps === 'number' && Math.abs(gameTrack.tracking_fps - 0.05) < 1e-9 && gameTrack.tracking_batch_size === 12 && gameTrack.tracking_device === 'cpu' && gameTrack.tracking_model === 'yolo11m.pt' && gameTrack.tracking_imgsz === 1920 && Math.abs(gameTrack.tracking_ball_conf - 0.07) < 1e-9, 'Tracking overrides save via PATCH (including fps < 0.1 and detector tuning)', { fps: gameTrack.tracking_fps, batch: gameTrack.tracking_batch_size, device: gameTrack.tracking_device, model: gameTrack.tracking_model, imgsz: gameTrack.tracking_imgsz, ballConf: gameTrack.tracking_ball_conf });
s = await ev(`return { fps: document.querySelector('form[data-form="tracking"] [name="tracking_fps"]').value, model: document.querySelector('form[data-form="tracking"] [name="tracking_model"]').value, imgsz: document.querySelector('form[data-form="tracking"] [name="tracking_imgsz"]').value, ballConf: document.querySelector('form[data-form="tracking"] [name="tracking_ball_conf"]').value, lastRun: document.querySelector('.dd-lastrun') && document.querySelector('.dd-lastrun').textContent, devLabels: [...document.querySelectorAll('form[data-form="tracking"] [name="tracking_device"] option')].map(o => o.textContent) };`);
check(s.fps === '0.05' && s.model === 'yolo11m.pt' && s.imgsz === '1920' && s.ballConf === '0.07' && s.lastRun === 'Last run: 10 fps · batch 8 · cuda:0 · yolo11n.pt @ 640 px · ball conf 0.10' && new Set(s.devLabels).size === s.devLabels.length && s.devLabels.length === 5, 'Setup reflects saved tracking overrides, keeps last run values, and has distinct device labels', s);
await ev(`const f = document.querySelector('form[data-form="tracking"]'); f.querySelector('[name="tracking_fps"]').value = ''; f.querySelector('[name="tracking_batch_size"]').value = ''; f.querySelector('[name="tracking_device"]').value = ''; f.querySelector('[name="tracking_model"]').value = ''; f.querySelector('[name="tracking_imgsz"]').value = ''; f.querySelector('[name="tracking_ball_conf"]').value = ''; f.querySelector('button[type="submit"]').click(); return true;`);
await idle();
gameTrack = await apiGet('/games/1');
check(gameTrack.tracking_fps === null && gameTrack.tracking_batch_size === null && gameTrack.tracking_device === null && gameTrack.tracking_model === null && gameTrack.tracking_imgsz === null && gameTrack.tracking_ball_conf === null, 'Clearing tracking fields resets overrides to null', { fps: gameTrack.tracking_fps, batch: gameTrack.tracking_batch_size, device: gameTrack.tracking_device, model: gameTrack.tracking_model, imgsz: gameTrack.tracking_imgsz, ballConf: gameTrack.tracking_ball_conf });
await ev(`const f = document.querySelector('form[data-form="tracking"]'); f.querySelector('[name="tracking_fps"]').value = '10'; f.querySelector('[name="tracking_batch_size"]').value = '8'; f.querySelector('[name="tracking_device"]').value = 'cuda:0'; f.querySelector('[name="tracking_model"]').value = 'yolo11s.pt'; f.querySelector('[name="tracking_imgsz"]').value = '1280'; f.querySelector('[name="tracking_ball_conf"]').value = '0.08'; f.querySelector('button[type="submit"]').click(); return true;`);
await idle();
gameTrack = await apiGet('/games/1');
check(gameTrack.tracking_fps === 10 && gameTrack.tracking_batch_size === 8 && gameTrack.tracking_device === 'cuda:0' && gameTrack.tracking_model === 'yolo11s.pt' && gameTrack.tracking_imgsz === 1280 && Math.abs(gameTrack.tracking_ball_conf - 0.08) < 1e-9, 'Tracking overrides restore via PATCH', { fps: gameTrack.tracking_fps, batch: gameTrack.tracking_batch_size, device: gameTrack.tracking_device, model: gameTrack.tracking_model, imgsz: gameTrack.tracking_imgsz, ballConf: gameTrack.tracking_ball_conf });

// save preset
await ev(`const f = document.querySelector('form[data-form="save-preset"]'); f.querySelector('input[name="name"]').value = 'Tripod A'; f.querySelector('button[type="submit"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-presetrow').length === 1 && [...document.querySelectorAll('.toast')].some(t => /Preset "Tripod A" saved/.test(t.textContent)) && !!document.querySelector('form[data-form="apply-preset"] button[type="submit"]:not(:disabled)')`);
const presets = await apiGet('/presets');
check(presets.some(p => p.name === 'Tripod A'), 'Calibration saved as a preset', presets.map(p => p.name));
s = await ev(`return { rows: document.querySelectorAll('.dd-presetrow').length, applyDisabled: document.querySelector('form[data-form="apply-preset"] button[type="submit"]').disabled };`);
check(s.rows === 1 && s.applyDisabled === false, 'Saved preset appears as a row and Apply is enabled', s);

// rename the preset inline through the UI
await ev(`const f = document.querySelector('form[data-form="rename-preset"]'); f.querySelector('input[name="name"]').value = 'Tripod Main'; f.querySelector('button[type="submit"]').click(); return true;`);
await waitFor(`document.querySelector('form[data-form="rename-preset"] input[name="name"]')?.getAttribute('aria-label') === 'Rename preset Tripod Main' && [...document.querySelectorAll('.toast')].some(t => /Preset renamed/.test(t.textContent))`);
const renamedPresets = await apiGet('/presets');
s = await ev(`return { rows: document.querySelectorAll('.dd-presetrow').length, val: document.querySelector('form[data-form="rename-preset"] input[name="name"]').value, toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ') };`);
check(renamedPresets.length === 1 && renamedPresets[0].name === 'Tripod Main' && s.rows === 1 && s.val === 'Tripod Main' && /Preset renamed/.test(s.toast), 'Preset rename updates API and inline list', { names: renamedPresets.map(p => p.name), ...s });

// apply the preset, then delete it via the UI: the game keeps its calibration
await ev(`document.querySelector('form[data-form="apply-preset"] button[type="submit"]').click(); return true;`);
await waitFor(`[...document.querySelectorAll('.toast')].some(t => /Camera preset applied/.test(t.textContent)) && /preset #\\d+/.test((document.querySelector('.dd-card[aria-label="Camera calibration"]') || {}).textContent || '')`);
await ev(`window.confirm = () => true; document.querySelector('[data-act="delete-preset"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-presetrow').length === 0 && [...document.querySelectorAll('.dd-card button')].some(x => /Apply preset/.test(x.textContent) && x.disabled) && [...document.querySelectorAll('.toast')].some(t => /Preset deleted/.test(t.textContent))`);
const presetsAfter = await apiGet('/presets');
const gameAfterPresetDelete = await apiGet('/games/1');
s = await ev(`const b = [...document.querySelectorAll('.dd-card button')].find(x => /Apply preset/.test(x.textContent)); return { rows: document.querySelectorAll('.dd-presetrow').length, applyDisabled: b ? b.disabled : null, toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ') };`);
check(presetsAfter.length === 0 && s.rows === 0 && s.applyDisabled === true && /Preset deleted/.test(s.toast), 'Preset delete removes it from API and list, Apply disabled when none', { n: presetsAfter.length, ...s });
check(gameAfterPresetDelete.camera_preset_id === null && gameAfterPresetDelete.calibration.source === 'preset' && gameAfterPresetDelete.calibration.points.length === 4, 'Deleting an applied preset keeps the game calibration', { preset: gameAfterPresetDelete.camera_preset_id, cal: gameAfterPresetDelete.calibration.source });

// ---------- Games ----------
console.log('=== Games ===');
await ev(`document.querySelector('.dd-snavlink[href="#/games"]').click(); return true;`);
await waitFor(`location.hash === '#/games' && !!document.querySelector('.dd-gamesside')`);
s = await ev(`return { h1: document.querySelector('h1').textContent, rows: document.querySelectorAll('.dd-grow').length, teams: document.querySelectorAll('.dd-teamblock').length, hash: location.hash, side: document.querySelectorAll('.dd-side').length };`);
check(/Games/.test(s.h1) && s.rows === 1 && s.teams === 2 && s.hash === '#/games', 'Games view: 1 game, 2 teams', s);
await shot('games');
await ev(`
  window.__rosterOrigFetch = window.fetch;
  window.__rosterUrls = [];
  window.fetch = function (url, opts) {
    window.__rosterUrls.push({ path: String(url).replace(location.origin, ''), method: (opts && opts.method) || 'GET' });
    return window.__rosterOrigFetch.apply(this, arguments);
  };
  return true;
`);
await ev(`window.__rosterUrls = []; document.querySelector('[data-form="add-team"] input[name="name"]').value = 'Riverside'; document.querySelector('[data-form="add-team"] button[type="submit"]').click(); return true;`);
await idle();
const tb = await ev(`return { blocks: document.querySelectorAll('.dd-teamblock').length, focus: !!(document.activeElement && document.activeElement.matches && document.activeElement.matches('form[data-form="add-team"] input[name="name"]')), urls: window.__rosterUrls.slice() };`);
check((await apiGet('/teams')).length === 3 && tb.blocks === 3 && tb.focus, 'Add team form adds a team and keeps focus in its name input', { api: (await apiGet('/teams')).length, blocks: tb.blocks, focus: tb.focus });
check(tb.urls.length === 2 && tb.urls.some(x => x.method === 'POST' && x.path === '/api/teams') && tb.urls.some(x => x.method === 'GET' && x.path === '/api/teams') && !tb.urls.some(x => x.path.endsWith('/games/overview') || x.path.endsWith('/config')), 'Add team refreshes teams only (no overview/config)', tb.urls);
await ev(`window.__rosterUrls = []; const f = document.querySelector('form[data-form="add-player"][data-team="3"]'); f.querySelector('[name="name"]').value = 'Test Player'; f.querySelector('[name="number"]').value = '9'; f.querySelector('button[type="submit"]').click(); return true;`);
await idle();
const teams3 = await apiGet('/teams');
const addPlayerUrls = await ev(`return window.__rosterUrls.slice()`);
check(teams3.find(t => t.id === 3).players.length === 1, 'Add player form adds a player to a team');
check(addPlayerUrls.length === 2 && addPlayerUrls.some(x => x.method === 'POST' && x.path === '/api/teams/3/players') && addPlayerUrls.some(x => x.method === 'GET' && x.path === '/api/teams') && !addPlayerUrls.some(x => x.path.endsWith('/games/overview') || x.path.endsWith('/config')), 'Add player refreshes teams only (no overview/config)', addPlayerUrls);

// rename team via inline form
await ev(`window.__rosterUrls = []; const f = document.querySelector('form[data-form="rename-team"][data-id="3"]'); f.querySelector('input[name="name"]').value = 'Riverside B'; f.querySelector('button[type="submit"]').click(); return true;`);
await idle();
let renamedTeams = await apiGet('/teams');
s = await ev(`return { input: document.querySelector('form[data-form="rename-team"][data-id="3"] input').value, aria: document.querySelector('form[data-form="add-player"][data-team="3"] input[name="name"]').getAttribute('aria-label'), toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | '), urls: window.__rosterUrls.slice() };`);
check(renamedTeams.some(t => t.id === 3 && t.name === 'Riverside B') && s.input === 'Riverside B' && s.aria === 'Player name for Riverside B' && /Team renamed/.test(s.toast), 'Rename team form updates the team and roster controls', { teams: renamedTeams.map(t => t.name), ...s });
check(s.urls.length === 2 && s.urls.some(x => x.method === 'PATCH' && x.path === '/api/teams/3') && s.urls.some(x => x.method === 'GET' && x.path === '/api/teams') && !s.urls.some(x => x.path.endsWith('/games/overview') || x.path.endsWith('/config')), 'Rename team refreshes teams only (no overview/config)', s.urls);

// edit a player inline (name + number via PATCH /api/players/{id})
await ev(`document.querySelector('[aria-label="Edit Test Player"]').click(); return true;`);
await idle();
s = await ev(`const f = document.querySelector('form[data-form="edit-player"]'); return { open: !!f, name: f && f.querySelector('input[name="name"]').value, number: f && f.querySelector('input[name="number"]').value };`);
check(s.open && s.name === 'Test Player' && s.number === '9', 'Edit player opens inline name + number inputs prefilled', s);
await ev(`window.__rosterUrls = []; const f = document.querySelector('form[data-form="edit-player"]'); f.querySelector('input[name="name"]').value = 'Test Player Two'; f.querySelector('input[name="number"]').value = '10'; f.querySelector('button[type="submit"]').click(); return true;`);
await idle();
renamedTeams = await apiGet('/teams');
const editedPlayer = renamedTeams.find(t => t.id === 3).players[0];
s = await ev(`return { form: !!document.querySelector('form[data-form="edit-player"]'), chip: [...document.querySelectorAll('.dd-rosterc span')].map(x => x.textContent.trim()).join(' | '), toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | '), urls: window.__rosterUrls.slice() };`);
check(editedPlayer && editedPlayer.name === 'Test Player Two' && editedPlayer.number === '10' && !s.form && /#10 Test Player Two/.test(s.chip) && /Player updated/.test(s.toast), 'Player edit saves name and number and updates the roster chip', { player: editedPlayer, ...s });
check(s.urls.length === 2 && s.urls.some(x => x.method === 'PATCH' && /^\/api\/players\/\d+$/.test(x.path)) && s.urls.some(x => x.method === 'GET' && x.path === '/api/teams') && !s.urls.some(x => x.path.endsWith('/games/overview') || x.path.endsWith('/config')), 'Edit player refreshes teams only (no overview/config)', s.urls);

// open new game form
await ev(`document.querySelector('[data-act="new-game-toggle"]').click(); return true;`);
await idle();
const nf = await ev(`return { form: !!document.querySelector('form[data-form="new-game"]'), awayOpts: document.querySelectorAll('form[data-form="new-game"] select[name="away"] option').length };`);
check(nf.form && nf.awayOpts === 3, 'New game form opens with team options', nf);

// ---------- edit / manual calls / calibration / deletes ----------
console.log('=== Edit / manual calls / calibration / deletes ===');
await ev(`window.confirm = () => true; return true;`);
// temp game created via API, deleted from the Games screen
const tempGameId = await ev(`const teams = await (await fetch('/api/teams')).json(); const g = await (await fetch('/api/games', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: 'Temp Game', home_team_id: teams[0].id, away_team_id: teams[1].id }) })).json(); return g.id;`);
await go(BASE + '/#/games');
await ev(`
  window.__rosterOrigFetch = window.fetch;
  window.__rosterUrls = [];
  window.fetch = function (url, opts) {
    window.__rosterUrls.push({ path: String(url).replace(location.origin, ''), method: (opts && opts.method) || 'GET' });
    return window.__rosterOrigFetch.apply(this, arguments);
  };
  window.confirm = () => true;
  return true;
`);
s = await ev(`return { del: !!document.querySelector('[aria-label="Delete game Temp Game"]'), rows: document.querySelectorAll('.dd-grow').length, badges: [...document.querySelectorAll('.dd-grow .dd-badge')].map(b => b.textContent) };`);
check(s.del && s.rows === 2, 'Games list shows both games with delete buttons', s);
await ev(`window.__rosterUrls = []; document.querySelector('[aria-label="Delete game Temp Game"]').click(); return true;`);
await idle();
s = await ev(`return { rows: document.querySelectorAll('.dd-grow').length, badges: [...document.querySelectorAll('.dd-grow .dd-badge')].map(b => b.textContent), urls: window.__rosterUrls.slice() };`);
const gamesNow = await apiGet('/games');
check(s.rows === 1 && gamesNow.length === 1 && gamesNow[0].id === 1, 'Delete game removes it from list + API', { rows: s.rows, ids: gamesNow.map(g => g.id) });
check(/Ready · 4 pending/.test(s.badges[0] || ''), 'Games badge shows per-game pending count from summaries', s.badges);
check(s.urls.some(x => x.method === 'DELETE' && x.path === '/api/games/' + tempGameId) && s.urls.some(x => x.method === 'GET' && x.path === '/api/games/overview') && s.urls.some(x => x.method === 'GET' && x.path === '/api/config'), 'Delete game still re-renders Games (overview + config)', s.urls);
// delete the temp player and team, and refuse deleting a team in use
await ev(`window.__rosterUrls = []; document.querySelector('[aria-label="Remove Test Player Two from Riverside B"]').click(); return true;`);
await idle();
let teamsNow = await apiGet('/teams');
const delPlayerUrls = await ev(`return window.__rosterUrls.slice()`);
check(teamsNow.find(t => t.name === 'Riverside B').players.length === 0, 'Player delete button removes a player');
check(delPlayerUrls.length === 2 && delPlayerUrls.some(x => x.method === 'DELETE' && /^\/api\/players\/\d+$/.test(x.path)) && delPlayerUrls.some(x => x.method === 'GET' && x.path === '/api/teams') && !delPlayerUrls.some(x => x.path.endsWith('/games/overview') || x.path.endsWith('/config')), 'Player delete refreshes teams only (no overview/config)', delPlayerUrls);
await ev(`window.__rosterUrls = []; document.querySelector('[aria-label="Delete team Riverside B"]').click(); return true;`);
await idle();
teamsNow = await apiGet('/teams');
const delTeamUrls = await ev(`return window.__rosterUrls.slice()`);
check(teamsNow.length === 2 && !teamsNow.some(t => t.name === 'Riverside B'), 'Team delete button removes an unused team', teamsNow.map(t => t.name));
check(delTeamUrls.length === 2 && delTeamUrls.some(x => x.method === 'DELETE' && x.path === '/api/teams/3') && delTeamUrls.some(x => x.method === 'GET' && x.path === '/api/teams') && !delTeamUrls.some(x => x.path.endsWith('/games/overview') || x.path.endsWith('/config')), 'Team delete refreshes teams only (no overview/config)', delTeamUrls);
await ev(`document.querySelector('[aria-label="Delete team Harbor City"]').click(); return true;`);
await idle();
teamsNow = await apiGet('/teams');
s = await ev(`return [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ')`);
check(teamsNow.length === 2 && /used by a game/.test(s), 'Deleting a team used by a game is refused with a toast', s);

// deleting a game from another view lets the hashchange render once instead of double-loading the shell
const offGameId = await ev(`const teams = await (await fetch('/api/teams')).json(); const g = await (await fetch('/api/games', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: 'Off Games Temp', home_team_id: teams[0].id, away_team_id: teams[1].id }) })).json(); return g.id;`);
await go(BASE + '/#/g/' + offGameId + '/setup');
await waitFor(`location.hash === '#/g/${offGameId}/setup' && !!document.querySelector('form[data-form="upload-video"]') && window.__hsNet().active === 0`);
await ev(`
  window.__offDelOrig = window.fetch;
  window.__offDelCalls = [];
  window.fetch = function (url, opts) {
    window.__offDelCalls.push({ path: String(url).replace(location.origin, ''), method: (opts && opts.method) || 'GET' });
    return window.__offDelOrig.apply(this, arguments);
  };
  window.confirm = () => true;
  await HSApp.deleteGame(${offGameId});
  return true;
`);
await waitFor(`location.hash === '#/games' && !!document.querySelector('.dd-gamesside') && !document.querySelector('[aria-label="Delete game Off Games Temp"]') && window.__hsNet().active === 0`);
const offCalls = await ev(`const calls = window.__offDelCalls.slice(); window.fetch = window.__offDelOrig; delete window.__offDelOrig; return calls;`);
check(offCalls.length === 4 && offCalls.some(x => x.method === 'DELETE' && x.path === '/api/games/' + offGameId) && offCalls.filter(x => x.method === 'GET' && x.path === '/api/games/overview').length === 1 && offCalls.filter(x => x.method === 'GET' && x.path === '/api/teams').length === 1 && offCalls.filter(x => x.method === 'GET' && x.path === '/api/config').length === 1, 'Delete game off Games triggers one shell render (no double loadShell)', offCalls);

// video upload through the UI: XHR progress bar, disabled Upload button, then refresh
const uploadGameId = await ev(`const teams = await (await fetch('/api/teams')).json(); const g = await (await fetch('/api/games', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: 'Upload Test', home_team_id: teams[0].id, away_team_id: teams[1].id }) })).json(); return g.id;`);
await go(BASE + '/#/g/' + uploadGameId + '/setup');
await ev(`
  window.__uploadFetch = [];
  window.__uploadFetchOrig = window.fetch;
  window.fetch = function (url, opts) {
    window.__uploadFetch.push({ path: String(url).replace(location.origin, ''), method: (opts && opts.method) || 'GET' });
    return window.__uploadFetchOrig.apply(this, arguments);
  };
  const orig = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (body) { window.__usedXHR = true; const xhr = this; setTimeout(() => orig.call(xhr, body), 400); };
  const dt = new DataTransfer();
  dt.items.add(new File([new Uint8Array(64 * 1024)], 'tiny.mp4', { type: 'video/mp4' }));
  const form = document.querySelector('form[data-form="upload-video"]');
  form.querySelector('input[type="file"]').files = dt.files;
  form.querySelector('button[type="submit"]').click();
  return true;
`);
await waitFor(`!!document.querySelector('.dd-upload') && document.querySelector('form[data-form="upload-video"] button[type="submit"]').disabled && !!window.__usedXHR`);
const upMid = await ev(`const box = document.querySelector('.dd-upload'); const btn = document.querySelector('form[data-form="upload-video"] button[type="submit"]'); return { bar: !!box, role: box && box.getAttribute('role'), pct: box && box.textContent, disabled: btn && btn.disabled, label: btn && btn.textContent, used: !!window.__usedXHR, fetches: window.__uploadFetch.slice() };`);
check(upMid.bar && upMid.role === 'progressbar' && upMid.disabled && /Uploading/.test(upMid.label || '') && /Uploading tiny\.mp4/.test(upMid.pct || '') && upMid.used && upMid.fetches.length === 0, 'Video upload paints progress bar and disables Upload without refetching', upMid);
await waitFor(`!document.querySelector('.dd-upload') && !document.querySelector('form[data-form="upload-video"] button[type="submit"]').disabled && [...document.querySelectorAll('.toast')].some(t => /Video uploaded/.test(t.textContent))`);
const upDone = await ev(`return { bar: !!document.querySelector('.dd-upload'), disabled: document.querySelector('form[data-form="upload-video"] button[type="submit"]').disabled, file: document.querySelector('[aria-label="Video and periods"] strong') && document.querySelector('[aria-label="Video and periods"] strong').textContent, toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | '), fetches: window.__uploadFetch.slice(), videoPath: HSApp.state.game && HSApp.state.game.video_path, calibration: HSApp.state.game && HSApp.state.game.calibration, analysis: HSApp.state.analysis, pending: HSApp.state.stats && HSApp.state.stats.pending_count, tracks: HSApp.state.tracks.length, reads: HSApp.state.reads.length, identityTotal: HSApp.state.identityTotal, identityError: HSApp.state.identityError };`);
const upGame = await apiGet('/games/' + uploadGameId);
check(upGame.video_path && /source\.mp4$/.test(upGame.video_path) && !upDone.bar && !upDone.disabled && upDone.file === 'source.mp4' && /Video uploaded/.test(upDone.toast) && upDone.fetches.length === 0 && upDone.videoPath === upGame.video_path && upDone.calibration === null && upDone.analysis === null && upDone.pending === 0 && upDone.tracks === 0 && upDone.reads === 0 && upDone.identityTotal === 0 && upDone.identityError === null, 'Video upload applies the XHR response locally and clears progress with zero extra GETs', { path: upGame.video_path, ...upDone });

// idle first analysis start uses the POST response alone (navigate away before asserting to clear the poll timer)
await ev(`window.fetch = window.__uploadFetchOrig; delete window.__uploadFetchOrig; return true;`);
await go(BASE + '/#/g/' + uploadGameId + '/setup');
await waitFor(`!!document.querySelector('[data-act="analysis-start"]') && HSApp.state.analysis && HSApp.state.analysis.status === 'idle' && window.__hsNet().active === 0`);
s = await ev(`
  document.getElementById('toast-root').innerHTML = '';
  const urls = [];
  const orig = window.fetch;
  window.fetch = function (url, opts) {
    const path = String(url).replace(location.origin, '');
    const method = (opts && opts.method) || 'GET';
    urls.push({ path, method });
    if (method === 'POST' && path === '/api/games/${uploadGameId}/analysis') {
      return Promise.resolve(new Response(JSON.stringify({ game_id: ${uploadGameId}, kind: 'full', stage: null, status: 'queued', progress: 0, error: null, updated_at: null }), { status: 202, headers: { 'Content-Type': 'application/json' } }));
    }
    return orig.apply(this, arguments);
  };
  await HSApp.startAnalysis(false);
  window.fetch = orig;
  const toast = [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ');
  const analysis = HSApp.state.analysis && HSApp.state.analysis.status;
  location.hash = '#/games';
  return { urls, toast, analysis };
`);
check(s.urls.length === 1 && s.urls[0].method === 'POST' && s.urls[0].path === '/api/games/' + uploadGameId + '/analysis' && /Analysis queued/.test(s.toast) && s.analysis === 'queued', 'Idle first analysis start uses only the POST response', s);
await waitFor(`location.hash === '#/games' && !!document.querySelector('.dd-gamesside') && !!document.querySelector('[aria-label="Delete game Upload Test"]') && window.__hsNet().active === 0`);
await ev(`await fetch('/api/games/${uploadGameId}', { method: 'DELETE' }); return true;`);

// review: manual tag undo, add manual call, edit a decided call
await go(BASE + '/#/g/1/review');
await ev(`window.confirm = () => true; return true;`);
s = await ev(`return { head: document.querySelector('.dd-manuallist .dd-decidedlbl') && document.querySelector('.dd-manuallist .dd-decidedlbl').textContent, rows: document.querySelectorAll('.dd-manuallist .dd-decideditem').length, toggle: !!document.querySelector('[data-act="toggle-manual"]') };`);
check(/Manual calls · 13/.test(s.head || '') && s.rows === 0 && s.toggle, 'Manual calls panel is collapsed by default with its count', s);
await ev(`document.querySelector('[data-act="toggle-manual"]').click(); return true;`);
await idle();
s = await ev(`return { rows: document.querySelectorAll('.dd-manuallist .dd-decideditem').length, first: document.querySelector('.dd-manuallist .dd-decideditem') && document.querySelector('.dd-manuallist .dd-decideditem').textContent, buttons: document.querySelectorAll('.dd-manuallist [data-act="edit-event"]').length + document.querySelectorAll('.dd-manuallist [data-act="delete-event"]').length };`);
check(s.rows === 13 && /3PT made/.test(s.first || '') && s.buttons === 26, 'Manual calls panel lists every manual call with Edit and Delete', { rows: s.rows, first: s.first, buttons: s.buttons });
await ev(`document.querySelector('.dd-manuallist [data-act="edit-event"]').click(); return true;`);
await idle();
s = await ev(`const f = document.querySelector('form[data-form="edit-event"]'); return { open: !!f, options: f ? f.querySelectorAll('select[name="player_id"] option').length : 0, label: f ? f.querySelector('select[name="player_id"] option').textContent : '' };`);
check(s.open && s.options === 10 && s.label.indexOf('Track segment default') < 0, 'Editing a manual call offers the roster (no track default)', s);
await ev(`document.querySelector('[data-act="edit-close"]').click(); return true;`);
await idle();
await ev(`document.querySelector('.dd-qcard[data-id="16"]').click(); return true;`);
await idle();
s = await ev(`const dl = document.querySelector('.dd-decided[aria-label="Decided calls"]'); return { logged: [...document.querySelectorAll('.dd-manualtag')].map(x => x.textContent), editBtns: dl.querySelectorAll('[data-act="edit-event"]').length, undoBtns: dl.querySelectorAll('[data-act="undo-event"]').length, decided: dl.querySelectorAll('.dd-decideditem').length, addBtn: !!document.querySelector('.dd-addcallbtn') };`);
check(s.logged.length === 1 && /Free throw made/.test(s.logged[0]) && s.editBtns === 2 && s.undoBtns === 2 && s.decided === 2 && s.addBtn, 'Selected call lists its manual tag with remove button; decided calls have Edit + Undo', s);
const ptsBeforeDel = await ev(`return (await (await fetch('/api/games/1/stats')).json()).teams.home.pts`);
await ev(`document.querySelector('.dd-manualtag button[data-act="delete-event"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-manualtag').length === 0 && (async () => { const s = await (await fetch('/api/games/1/stats')).json(); return s.teams.home.pts === ${ptsBeforeDel - 1}; })()`);
await idle();
const ptsAfterDel = await ev(`return (await (await fetch('/api/games/1/stats')).json()).teams.home.pts`);
s = await ev(`return { logged: document.querySelectorAll('.dd-manualtag').length, toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ') };`);
check(ptsAfterDel === ptsBeforeDel - 1 && s.logged === 0 && /Manual event removed/.test(s.toast), 'Removing a manual tag updates stats', { ptsBeforeDel, ptsAfterDel, toast: s.toast });

// add a manual call outside the queue (steal at 0:12 for player 1) and undo it from the toast
const manualCountBefore = await ev(`return (await (await fetch('/api/games/1/events')).json()).filter(e => e.source === 'manual').length`);
await ev(`document.querySelector('.dd-addcallbtn').click(); return true;`);
await idle();
s = await ev(`return { form: !!document.querySelector('form[data-form="add-call"]'), options: document.querySelectorAll('form[data-form="add-call"] select[name="kind"] option').length };`);
check(s.form && s.options === 12, 'Add a call by hand opens a form with 12 call types', s);
await ev(`const f = document.querySelector('form[data-form="add-call"]'); f.querySelector('[name="kind"]').value = 'steal'; f.querySelector('[name="player_id"]').value = '1'; f.querySelector('[name="start_s"]').value = '0:12'; f.querySelector('button[type="submit"]').click(); return true;`);
await waitFor(`!document.querySelector('form[data-form="add-call"]') && (async () => { const evs = await (await fetch('/api/games/1/events')).json(); return evs.some(e => e.source === 'manual' && e.type === 'steal' && e.start_s === 12); })()`);
await idle();
let evs = await apiGet('/games/1/events');
const added = evs.filter(e => e.source === 'manual');
s = await ev(`return { form: !!document.querySelector('form[data-form="add-call"]'), undo: !!document.querySelector('.toast .toast-act[data-act="delete-event"]') };`);
check(added.length === manualCountBefore + 1 && added.some(e => e.type === 'steal' && e.start_s === 12 && e.player_id === 1 && e.status === 'confirmed') && !s.form && s.undo, 'Manual call added outside the queue, toast offers Undo', { n: added.length, undo: s.undo });
await ev(`const b = [...document.querySelectorAll('.toast .toast-act[data-act="delete-event"]')].pop(); b.click(); return true;`);
await waitFor(`!(await (await fetch('/api/games/1/events')).json()).some(e => e.source === 'manual' && e.type === 'steal' && e.start_s === 12)`);
await idle();
evs = await apiGet('/games/1/events');
check(evs.filter(e => e.source === 'manual').length === manualCountBefore, 'Toast Undo deletes the manual call');

// edit the 2PT missed (event 15) to made: stats gain 2 points
await ev(`const item = [...document.querySelectorAll('.dd-decided[aria-label="Decided calls"] .dd-decideditem')].find(x => /2PT missed/.test(x.textContent)); item.querySelector('[data-act="edit-event"]').click(); return true;`);
await idle();
s = await ev(`const f = document.querySelector('form[data-form="edit-event"]'); return { id: f && f.dataset.id, fields: f ? f.querySelectorAll('select, input').length : 0, made: f && f.querySelector('[name="made"]').value };`);
check(s.id === '15' && s.made === 'false' && s.fields >= 5, 'Edit panel opens for the decided 2PT call with its fields', s);
await ev(`const f = document.querySelector('form[data-form="edit-event"]'); f.querySelector('[name="made"]').value = 'true'; f.querySelector('button[type="submit"]').click(); return true;`);
await waitFor(`!document.querySelector('.dd-edit') && [...document.querySelectorAll('.toast')].some(t => /Call updated/.test(t.textContent))`);
await idle();
const e15 = (await apiGet('/games/1/events')).find(e => e.id === 15);
const stEdit = await apiGet('/games/1/stats');
s = await ev(`return { panel: !!document.querySelector('.dd-edit'), t: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ') };`);
check(e15.payload.made === true && e15.status === 'confirmed' && e15.payload.points === 2 && stEdit.teams.home.pts === 9 && !s.panel && /Call updated/.test(s.t), 'Editing a decided call updates payload and stats', { payload: e15.payload, homePts: stEdit.teams.home.pts });

// setup: title edit + manual calibration on a captured video frame
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/setup"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/setup' && !!document.querySelector('form[data-form="edit-title"]')`);
await ev(`const f = document.querySelector('form[data-form="edit-title"]'); f.querySelector('[name="title"]').value = 'Harbor City vs Northside — Film'; f.querySelector('button[type="submit"]').click(); return true;`);
await idle();
check((await apiGet('/games/1')).title === 'Harbor City vs Northside — Film', 'Game title can be edited in Setup');
await ev(`const f = document.querySelector('form[data-form="edit-title"]'); f.querySelector('[name="title"]').value = 'Harbor City vs Northside'; f.querySelector('button[type="submit"]').click(); return true;`);
await idle();
await ev(`window.__calIdentity = document.querySelector('.dd-card[aria-label="Player identity"]');
  window.__calPaints = 0;
  if (!window.__calPaintOrig) { window.__calPaintOrig = HSApp.paint; HSApp.paint = function () { window.__calPaints++; return window.__calPaintOrig.apply(this, arguments); }; }
  return true;`);
await ev(`document.querySelector('[data-act="cal-open"]').click(); return true;`);
await waitFor(`!!document.querySelector('.dd-calvid')`);
const vinfo2 = await ev(`const v = document.querySelector('.dd-calvid'); await new Promise(r => { if (v.readyState >= 1) r(); else v.addEventListener('loadedmetadata', r, { once: true }); setTimeout(r, 2500); }); return { w: v.videoWidth, h: v.videoHeight, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(vinfo2.w > 0 && vinfo2.h > 0, 'Calibration editor loads the video for frame capture', vinfo2);
check(vinfo2.identitySame && vinfo2.paints === 0, 'Opening calibration updates only the editor, keeping Identity and Setup DOM in place', vinfo2);
await ev(`document.querySelector('[data-act="cal-capture"]').click(); return true;`);
await idle();
s = await ev(`window.__calImg = document.querySelector('.dd-calstage img'); return { stage: !!window.__calImg, list: document.querySelectorAll('.dd-calcornerlist li').length, saveDisabled: document.querySelector('[data-act="cal-save"]').disabled, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.stage && s.list === 4 && s.saveDisabled, 'Captured frame opens the corner picker with 4 corners armed', s);
check(s.identitySame && s.paints === 0, 'Capture replaces only the calibration editor, keeping Identity and Setup DOM in place', s);
await ev(`const st = document.querySelector('.dd-calstage'); st.focus(); st.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })); return true;`);
await waitFor(`!!document.querySelector('.dd-calcur')`);
s = await ev(`return { focus: document.activeElement === document.querySelector('.dd-calstage'), cursor: document.querySelector('.dd-calcur').style.left, pts: document.querySelectorAll('.dd-calpt').length, imgSame: document.querySelector('.dd-calstage img') === window.__calImg, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.focus && Math.abs(parseFloat(s.cursor) - 51) < 0.01 && s.pts === 0 && s.imgSame && s.identitySame && s.paints === 0, 'Arrow keys move the corner cursor in place and keep stage focus and the frame image', s);
await ev(`const st = document.querySelector('.dd-calstage'); st.focus(); st.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); return true;`);
await waitFor(`document.querySelectorAll('.dd-calpt').length === 1`);
s = await ev(`return { focus: document.activeElement === document.querySelector('.dd-calstage'), pts: document.querySelectorAll('.dd-calpt').length, hint: document.querySelector('.dd-calhint').textContent, done: document.querySelectorAll('.dd-calcornerlist li.done').length, undoDisabled: document.querySelector('[data-act="cal-undo"]').disabled, saveDisabled: document.querySelector('[data-act="cal-save"]').disabled, imgSame: document.querySelector('.dd-calstage img') === window.__calImg, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.focus && s.pts === 1 && /Click corner 2 of 4/.test(s.hint) && s.done === 1 && !s.undoDisabled && s.saveDisabled && s.imgSame && s.identitySame && s.paints === 0, 'Enter places a corner in place, updates hint/list/buttons and keeps the frame image alive', s);
await ev(`document.querySelector('[data-act="cal-undo"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-calpt').length === 0`);
s = await ev(`return { pts: document.querySelectorAll('.dd-calpt').length, hint: document.querySelector('.dd-calhint').textContent, done: document.querySelectorAll('.dd-calcornerlist li.done').length, undoDisabled: document.querySelector('[data-act="cal-undo"]').disabled, saveDisabled: document.querySelector('[data-act="cal-save"]').disabled, imgSame: document.querySelector('.dd-calstage img') === window.__calImg, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.pts === 0 && /Click corner 1 of 4/.test(s.hint) && s.done === 0 && s.undoDisabled && s.saveDisabled && s.imgSame && s.identitySame && s.paints === 0, 'Undo removes a corner in place and restores the hint, list and buttons', s);
const fracs = [[0.2, 0.3], [0.8, 0.3], [0.8, 0.9], [0.2, 0.9]];
for (const [i, [fx, fy]] of fracs.entries()) {
  await ev(`const img = document.querySelector('.dd-calstage img'); const r = img.getBoundingClientRect(); const el = document.querySelector('.dd-calstage'); el.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: r.left + r.width * ${fx}, clientY: r.top + r.height * ${fy} })); return true;`);
  await waitFor(`document.querySelectorAll('.dd-calpt').length === ${i + 1}`);
}
s = await ev(`return { pts: document.querySelectorAll('.dd-calpt').length, saveDisabled: document.querySelector('[data-act="cal-save"]').disabled, hint: document.querySelector('.dd-calhint').textContent, imgSame: document.querySelector('.dd-calstage img') === window.__calImg, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.pts === 4 && !s.saveDisabled && /All four corners placed/.test(s.hint) && s.imgSame && s.identitySame && s.paints === 0, 'Four corner clicks update markers/hint/buttons in place and keep the frame image alive', s);
await ev(`document.querySelector('[data-act="cal-save"]').click(); return true;`);
await waitFor(`!document.querySelector('.dd-caleditor')`);
await idle();
const gcal = await apiGet('/games/1');
s = await ev(`return { editor: !!document.querySelector('.dd-caleditor'), calPill: [...document.querySelectorAll('.dd-pill')].map(p => p.textContent), identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(gcal.calibration.source === 'manual' && gcal.calibration.points.length === 4 && gcal.calibration.points[0].x === 0 && gcal.calibration.points[0].y === 0 && gcal.calibration.points[2].x === 28 && gcal.calibration.points[2].y === 15 && gcal.calibration.points[0].u > 150 && gcal.calibration.points[0].u < 240 && !s.editor && s.calPill.includes('Manual corners') && s.identitySame && s.paints === 0, 'Manual calibration saved with pixel clicks mapped to court corners without rebuilding Setup', { cal: gcal.calibration.points[0], pills: s.calPill, identitySame: s.identitySame, paints: s.paints });

// custom known-point calibration: mocked preview endpoint, guide overlay, undo, error and save
await ev(`
  window.__previewCalls = [];
  window.__previewFail = false;
  window.__origFetchCal = window.fetch;
  window.fetch = function (url, opts) {
    if (String(url).endsWith('/api/calibration/preview')) {
      const body = JSON.parse(opts.body);
      window.__previewCalls.push(body);
      if (window.__previewFail) {
        return Promise.resolve(new Response(JSON.stringify({ detail: 'Points are degenerate.' }), { status: 422, headers: { 'Content-Type': 'application/json' } }));
      }
      return Promise.resolve(new Response(JSON.stringify({
        homography: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        hoops: [{ side: 'left', u: 200, v: 300, radius_px: 14 }, { side: 'right', u: 700, v: 300, radius_px: 14 }],
        guides: [
          { name: 'boundary', points: [[100, 100], [900, 100], [900, 700], [100, 700], [100, 100]] },
          { name: 'center_circle', points: [[450, 350], [500, 350], [500, 400], [450, 400], [450, 350]] }
        ]
      }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    return window.__origFetchCal.apply(this, arguments);
  };
  return true;
`);
await ev(`document.querySelector('[data-act="cal-open-custom"]').click(); return true;`);
await waitFor(`!!document.querySelector('.dd-calvid')`);
await ev(`const v = document.querySelector('.dd-calvid'); await new Promise(r => { if (v.readyState >= 1) r(); else v.addEventListener('loadedmetadata', r, { once: true }); setTimeout(r, 2500); }); return true;`);
s = await ev(`return { identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.identitySame && s.paints === 0, 'Opening custom calibration replaces only the editor, keeping Identity and Setup DOM in place', s);
await ev(`document.querySelector('[data-act="cal-capture"]').click(); return true;`);
await idle();
s = await ev(`window.__calImg = document.querySelector('.dd-calstage img'); return { mode: !!document.querySelector('.dd-calcustom'), opts: document.querySelectorAll('[data-change="cal-landmark"] option').length, first: document.querySelector('[data-change="cal-landmark"] option').textContent, saveDisabled: document.querySelector('[data-act="cal-save"]').disabled, status: document.querySelector('.dd-calpreview').textContent, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.mode && s.opts === 25 && /Baseline left \(0, 0\)/.test(s.first) && s.saveDisabled && /Preview: place 4 more points/.test(s.status), 'Custom calibration opens with 25 court landmarks and a disabled Save', s);
check(s.identitySame && s.paints === 0, 'Custom frame capture replaces only the calibration editor, keeping Identity and Setup DOM in place', s);
const cf = [[0.2, 0.9], [0.8, 0.9], [0.8, 0.35], [0.2, 0.35]];
for (const [i, [fx, fy]] of cf.entries()) {
  await ev(`const img = document.querySelector('.dd-calstage img'); const r = img.getBoundingClientRect(); const el = document.querySelector('.dd-calstage'); el.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: r.left + r.width * ${fx}, clientY: r.top + r.height * ${fy} })); return true;`);
  await waitFor(`document.querySelectorAll('.dd-calmark').length === ${i + 1}`);
  if (i < 3) {
    const point = await ev(`return { marks: document.querySelectorAll('.dd-calmark').length, calls: window.__previewCalls.length, status: document.querySelector('.dd-calpreview').textContent, saveDisabled: document.querySelector('[data-act="cal-save"]').disabled, imgSame: document.querySelector('.dd-calstage img') === window.__calImg, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
    check(point.marks === i + 1 && point.calls === 0 && new RegExp('place ' + (3 - i) + ' more point').test(point.status) && point.saveDisabled && point.imgSame && point.identitySame && point.paints === 0, 'Known point ' + (i + 1) + ' updates markers/status in place without a preview request or full paint', point);
  }
}
await waitFor(`document.querySelectorAll('.dd-calmark').length === 4 && !document.querySelector('[data-act="cal-save"]').disabled`);
s = await ev(`return {
  marks: document.querySelectorAll('.dd-calmark').length,
  guides: document.querySelectorAll('.dd-caloverlay polyline').length,
  hoops: document.querySelectorAll('.dd-caloverlay .dd-calhoop').length,
  nextLandmark: document.querySelector('[data-change="cal-landmark"]').value,
  status: document.querySelector('.dd-calpreview').textContent,
  lastBody: window.__previewCalls[window.__previewCalls.length - 1],
  calls: window.__previewCalls.length,
  saveDisabled: document.querySelector('[data-act="cal-save"]').disabled,
  imgSame: document.querySelector('.dd-calstage img') === window.__calImg,
  identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity,
  paints: window.__calPaints
};`);
check(s.marks === 4 && s.guides === 2 && s.hoops === 2 && s.nextLandmark === 'center' && /Preview: 2 hoops · 2 guides/.test(s.status) && !s.saveDisabled && s.calls === 1 && s.imgSame && s.identitySame && s.paints === 0, 'Known-point clicks place markers, auto-select the next landmark, and draw projected guides/hoops in place', s);
check(s.lastBody.court_standard === 'FIBA' && s.lastBody.width === vinfo2.w && s.lastBody.height === vinfo2.h && s.lastBody.points.length === 4 && s.lastBody.points[3].x === 0 && s.lastBody.points[3].y === 15, 'Preview request carries court standard, frame size and mapped court points', s.lastBody);
await ev(`const sel = document.querySelector('[data-change="cal-landmark"]'); sel.focus(); sel.value = 'center-circle-left'; sel.dispatchEvent(new Event('change', { bubbles: true })); return true;`);
s = await ev(`return { focus: document.activeElement === document.querySelector('[data-change="cal-landmark"]'), value: document.querySelector('[data-change="cal-landmark"]').value, imgSame: document.querySelector('.dd-calstage img') === window.__calImg, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.focus && s.value === 'center-circle-left' && s.imgSame && s.identitySame && s.paints === 0, 'Changing the landmark select keeps focus and the frame image alive', s);
await ev(`document.querySelector('[data-act="cal-undo"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-calmark').length === 3 && document.querySelector('[data-change="cal-landmark"]').value === 'corner-0-W'`);
s = await ev(`return { marks: document.querySelectorAll('.dd-calmark').length, sel: document.querySelector('[data-change="cal-landmark"]').value, calls: window.__previewCalls.length, status: document.querySelector('.dd-calpreview').textContent, saveDisabled: document.querySelector('[data-act="cal-save"]').disabled, imgSame: document.querySelector('.dd-calstage img') === window.__calImg, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.marks === 3 && s.sel === 'corner-0-W' && s.calls === 1 && /place 1 more point/.test(s.status) && s.saveDisabled && s.imgSame && s.identitySame && s.paints === 0, 'Undo removes the last known point, restores its landmark and skips preview below four points', s);
await ev(`window.__previewFail = true; const img = document.querySelector('.dd-calstage img'); const r = img.getBoundingClientRect(); const el = document.querySelector('.dd-calstage'); el.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: r.left + r.width * 0.2, clientY: r.top + r.height * 0.35 })); return true;`);
await waitFor(`/degenerate/i.test(document.querySelector('.dd-calpreview').textContent)`);
s = await ev(`return { status: document.querySelector('.dd-calpreview').textContent, bad: document.querySelector('.dd-calpreview').classList.contains('bad'), saveDisabled: document.querySelector('[data-act="cal-save"]').disabled, calls: window.__previewCalls.length, imgSame: document.querySelector('.dd-calstage img') === window.__calImg, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.bad && /Points are degenerate/.test(s.status) && s.saveDisabled && s.calls === 2 && s.imgSame && s.identitySame && s.paints === 0, 'Preview errors are shown and block Save', s);
await ev(`window.__previewFail = false; return true;`);
s = await ev(`return { sel: document.querySelector('[data-change="cal-landmark"]').value };`);
check(s.sel === 'center', 'After the fourth corner the next unused landmark is the center circle', s);
await ev(`const img = document.querySelector('.dd-calstage img'); const r = img.getBoundingClientRect(); const el = document.querySelector('.dd-calstage'); el.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: r.left + r.width * 0.5, clientY: r.top + r.height * 0.62 })); return true;`);
await waitFor(`document.querySelectorAll('.dd-calmark').length === 5 && !document.querySelector('[data-act="cal-save"]').disabled`);
s = await ev(`return { marks: document.querySelectorAll('.dd-calmark').length, calls: window.__previewCalls.length, lastPts: window.__previewCalls[window.__previewCalls.length - 1].points.length, imgSame: document.querySelector('.dd-calstage img') === window.__calImg, identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(s.marks === 5 && s.calls === 3 && s.lastPts === 5 && s.imgSame && s.identitySame && s.paints === 0, 'More than four known points are allowed', s);
await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 800, deviceScaleFactor: 1, mobile: false });
s = await ev(`return { overflow: document.documentElement.scrollWidth - window.innerWidth };`);
check(s.overflow <= 0, 'Custom calibration editor does not overflow on mobile', s);
await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await ev(`document.querySelector('[data-act="cal-save"]').click(); return true;`);
await waitFor(`!document.querySelector('.dd-caleditor')`);
await idle();
const gcal2 = await apiGet('/games/1');
s = await ev(`window.fetch = window.__origFetchCal; if (window.__calPaintOrig) { HSApp.paint = window.__calPaintOrig; window.__calPaintOrig = null; } return { editor: !!document.querySelector('.dd-caleditor'), toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | '), identitySame: document.querySelector('.dd-card[aria-label="Player identity"]') === window.__calIdentity, paints: window.__calPaints };`);
check(gcal2.calibration.points.length === 5 && gcal2.calibration.points[0].x === 0 && gcal2.calibration.points[4].x === 14 && gcal2.calibration.points[4].y === 7.5 && !s.editor && /Manual calibration saved/.test(s.toast) && s.identitySame && s.paints === 0, 'Known-point calibration saves the mapped points and closes the editor without rebuilding Setup', { cal: gcal2.calibration.points, toast: s.toast, identitySame: s.identitySame, paints: s.paints });

// simulated running analysis shows on the Review screen and in the Games summary
dbState('running');
await go(BASE + '/#/g/1/review');
s = await ev(`return { pill: document.querySelector('.dd-meta .dd-pill') && document.querySelector('.dd-meta .dd-pill').textContent, video: !!document.querySelector('video.dd-video') };`);
check(/Analyzing · tracking · 40%/.test(s.pill || ''), 'Review shows the analysis running pill', s);
await shot('review-analyzing');
await go(BASE + '/#/games');
s = await ev(`return { badge: document.querySelector('.dd-grow .dd-badge') && document.querySelector('.dd-grow .dd-badge').textContent, cls: document.querySelector('.dd-grow .dd-badge') && document.querySelector('.dd-grow .dd-badge').className };`);
check(/Analyzing · 40%/.test(s.badge || '') && /processing/.test(s.cls || ''), 'Games summary shows the running job progress', s);

// Games polling keeps exactly one chain across repeated interactions, view switches, dropped polls and job completion
const pollBase = await ev(`const before = window.__hsAnalysisCount(); for (let i = 0; i < 10; i++) document.querySelector('[data-act="new-game-toggle"]').click(); await Promise.resolve(); return { before, timers: window.__hsGamesPollTimers() };`);
await waitFor(`window.__hsAnalysisCount() >= ${pollBase.before + 2} && window.__hsGamesPollTimers() === 1`, 10000);
s = await ev(`return { count: window.__hsAnalysisCount(), timers: window.__hsGamesPollTimers() };`);
check(pollBase.timers === 1 && s.timers === 1 && s.count - pollBase.before === 2, 'Games polling keeps one timer chain after 10 interactions', { base: pollBase, after: s });

await ev(`location.hash = '#/g/1/stats'; return true;`);
await waitFor(`location.hash === '#/g/1/stats' && !!document.querySelector('.dd-bs') && window.__hsNet().active === 0`);
s = await ev(`return { timers: window.__hsGamesPollTimers() };`);
check(s.timers === 0, 'Leaving Games clears the Games poll timer during an active job', s);
await ev(`location.hash = '#/games'; return true;`);
await waitFor(`location.hash === '#/games' && !!document.querySelector('.dd-gamesside') && window.__hsNet().active === 0`);
s = await ev(`return { timers: window.__hsGamesPollTimers() };`);
check(s.timers === 1, 'Returning to Games with a running job starts one poll chain', s);

const hiddenBase = await ev(`Object.defineProperty(document, 'hidden', { configurable: true, get: () => true }); Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' }); const before = window.__hsAnalysisCount(); document.dispatchEvent(new Event('visibilitychange')); return { before, timers: window.__hsGamesPollTimers() };`);
await ev(`await new Promise(r => setTimeout(r, 6500)); return true;`);
s = await ev(`return { count: window.__hsAnalysisCount(), timers: window.__hsGamesPollTimers() };`);
check(hiddenBase.timers === 0 && s.timers === 0 && s.count === hiddenBase.before, 'Hidden tab pauses Games polling and sends no analysis requests', { base: hiddenBase, after: s });
s = await ev(`delete document.hidden; delete document.visibilityState; document.dispatchEvent(new Event('visibilitychange')); return { timers: window.__hsGamesPollTimers() };`);
check(s.timers === 1, 'Becoming visible resumes exactly one Games poll chain', s);
await waitFor(`window.__hsAnalysisCount() >= ${hiddenBase.before + 1} && window.__hsGamesPollTimers() === 1`, 10000);
s = await ev(`return { count: window.__hsAnalysisCount(), timers: window.__hsGamesPollTimers() };`);
check(s.timers === 1 && s.count > hiddenBase.before, 'Resumed Games poll fetches analysis through the single chain', { base: hiddenBase, after: s });

const failBase = await ev(`window.__hsDrop = { count: 0, orig: window.fetch }; window.fetch = function (...args) { const u = typeof args[0] === 'string' ? args[0] : ((args[0] && args[0].url) || ''); if (!window.__hsDrop.count && /\\/api\\/games\\/\\d+\\/analysis(?:\\?|$)/.test(u)) { window.__hsDrop.count += 1; return Promise.reject(new Error('simulated dropped poll')); } return window.__hsDrop.orig.apply(this, args); }; return { before: window.__hsAnalysisCount(), timers: window.__hsGamesPollTimers() };`);
await waitFor(`window.__hsAnalysisCount() >= ${failBase.before + 1} && window.__hsGamesPollTimers() === 1`, 10000);
s = await ev(`return { count: window.__hsAnalysisCount(), timers: window.__hsGamesPollTimers(), dropped: window.__hsDrop.count, badge: (document.querySelector('a.dd-grow[href^="#/g/1/"] .dd-badge') || {}).textContent };`);
check(s.dropped === 1 && s.count - failBase.before === 1 && s.timers === 1 && /Analyzing/.test(s.badge || ''), 'A dropped poll is retried by the same single chain on the next tick', { base: failBase, after: s });
await ev(`window.fetch = window.__hsDrop.orig; delete window.__hsDrop; return true;`);

dbState('clear');
await waitFor(`/Ready/.test((document.querySelector('a.dd-grow[href^="#/g/1/"] .dd-badge') || {}).textContent || '')`, 10000);
s = await ev(`return { timers: window.__hsGamesPollTimers(), badge: (document.querySelector('a.dd-grow[href^="#/g/1/"] .dd-badge') || {}).textContent };`);
check(s.timers === 0 && /Ready · 4 pending/.test(s.badge || ''), 'Processing finishing mid-chain clears the Games poll timer and badge returns to ready', s);

// restart confirmation: cancelling leaves the job alone; Show all lists every decided call
dbState('done');
await go(BASE + '/#/g/1/setup');
s = await ev(`return { btn: !!document.querySelector('[data-act="analysis-restart"]'), pill: [...document.querySelectorAll('.dd-pill')].map(p => p.textContent) };`);
check(s.btn && s.pill.includes('Complete'), 'Setup shows "Run analysis again" when the job is complete', s);
await ev(`window.__confirms = []; window.confirm = (m) => { window.__confirms.push(m); return false; }; document.querySelector('[data-act="analysis-restart"]').click(); return true;`);
await waitFor(`window.__confirms.length === 1`);
s = await ev(`return { confirms: window.__confirms, analysis: (await (await fetch('/api/games/1/analysis')).json()).status, toast: document.querySelectorAll('.toast').length };`);
check(s.confirms.length === 1 && /cleared and regenerated/.test(s.confirms[0]) && s.analysis === 'done', 'Restart asks for confirmation and cancelling does nothing', s);
dbState('clear');
// confirm the remaining 4 pending calls through the API to get 6 decided calls
await go(BASE + '/#/g/1/review');
await ev(`for (const id of [13, 14, 16, 17]) { await fetch('/api/events/' + id, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: 'confirmed' }) }); } return true;`);
await go(BASE + '/#/g/1/review');
s = await ev(`const dl = document.querySelector('.dd-decided[aria-label="Decided calls"]'); return { h1: document.querySelector('h1') && document.querySelector('h1').textContent, rows: dl.querySelectorAll('.dd-decidedrows .dd-decideditem').length, toggle: dl.querySelector('[data-act="toggle-decided"]') && dl.querySelector('[data-act="toggle-decided"]').textContent, manuallist: !!document.querySelector('.dd-manuallist') };`);
check(/All caught up/.test(s.h1 || '') && s.rows === 4 && s.toggle === 'Show all 6' && s.manuallist, 'Empty state keeps 4 recent decisions and offers "Show all 6"', s);
await ev(`document.querySelector('[data-act="toggle-decided"]').click(); return true;`);
await idle();
s = await ev(`const dl = document.querySelector('.dd-decided[aria-label="Decided calls"]'); return { rows: dl.querySelectorAll('.dd-decidedrows .dd-decideditem').length, toggle: dl.querySelector('[data-act="toggle-decided"]').textContent, label: dl.querySelector('.dd-decidedlbl').textContent };`);
check(s.rows === 6 && s.toggle === 'Show recent' && /All decided calls · 6/.test(s.label), 'Show all expands every decided call with Edit/Undo', s);
await shot('review-all-caught-up');
await ev(`for (const id of [13, 14, 16, 17]) { await fetch('/api/events/' + id, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: 'pending' }) }); } return true;`);
await go(BASE + '/#/g/1/review');

// post-decision selection under an active filter stays inside the filtered list
await change('[data-change="filter-group"]', 'shots');
await ev(`document.querySelector('.dd-qcard[data-id="14"]').click(); return true;`);
await waitFor(`document.querySelector('.dd-qcard.on') && document.querySelector('.dd-qcard.on').dataset.id === '14'`);
s = await ev(`return { h1: document.querySelector('h1').textContent, meta: document.querySelector('.dd-meta').textContent, on: document.querySelector('.dd-qcard.on') && document.querySelector('.dd-qcard.on').dataset.id };`);
check(/3PT missed/.test(s.h1) && /Call 2 of 2/.test(s.meta) && s.on === '14', 'Filtered shots list selects call 2 of 2 (event 14)', s);
await ev(`document.getElementById('toast-root').innerHTML = ''; document.querySelector('[data-act="decide"][data-decision="confirm"]').click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-qcard').length === 1 && document.querySelectorAll('.dd-snavbadge').length === 1 && document.querySelector('.dd-snavbadge').textContent === '3'`);
s = await ev(`return { h1: document.querySelector('h1') && document.querySelector('h1').textContent, meta: document.querySelector('.dd-meta') && document.querySelector('.dd-meta').textContent, q: document.querySelectorAll('.dd-qcard').length, on: document.querySelector('.dd-qcard.on') && document.querySelector('.dd-qcard.on').dataset.id, badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent, group: document.querySelector('[data-change="filter-group"]') && document.querySelector('[data-change="filter-group"]').value, toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ') };`);
check(s.q === 1 && s.on === '13' && /3PT made/.test(s.h1 || '') && /Call 1 of 1/.test(s.meta || '') && s.badge === '3' && s.group === 'shots' && /Posted 3PT missed/.test(s.toast || ''), 'Post-decision selection stays within the active filter (picks 13, not unfiltered 16)', s);
await ev(`const b = [...document.querySelectorAll('.toast .toast-act[data-act="undo-event"]')].pop(); b.click(); return true;`);
await waitFor(`document.querySelectorAll('.dd-qcard').length === 2 && document.querySelectorAll('.dd-snavbadge').length === 1 && document.querySelector('.dd-snavbadge').textContent === '4'`);
const restored14 = (await apiGet('/games/1/review')).some(e => e.id === 14);
s = await ev(`return { badge: document.querySelector('.dd-snavbadge') && document.querySelector('.dd-snavbadge').textContent, q: document.querySelectorAll('.dd-qcard').length };`);
check(restored14 && s.badge === '4' && s.q === 2, 'Undo restores event 14 to pending under the active filter', { restored14, ...s });

// ---------- redundant fetch trimming ----------
console.log('=== Redundant fetch trimming ===');
await go(BASE + '/#/g/1/review');
await ev(`
  window.__trimOrigFetch = window.fetch;
  window.__trimUrls = [];
  window.__trimCalls = [];
  window.fetch = function (url, opts) {
    const path = String(url).replace(location.origin, '');
    window.__trimUrls.push(path);
    window.__trimCalls.push({ path, method: (opts && opts.method) || 'GET' });
    return window.__trimOrigFetch.apply(this, arguments);
  };
  return true;
`);
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/setup"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/setup' && !!document.querySelector('form[data-form="tracking"]') && window.__hsNet().active === 0`);
s = await ev(`return { setupUrls: window.__trimUrls.slice().map(u => u.replace(location.origin, '')) };`);
check(!s.setupUrls.some(u => u.endsWith('/api/games/1/events')) && !s.setupUrls.some(u => u.endsWith('/api/games/1/pending')) && !s.setupUrls.some(u => u.endsWith('/api/games/1/analysis')) && !s.setupUrls.some(u => u.endsWith('/api/games/1/stats')) && s.setupUrls.some(u => u.includes('/api/games/1/identity')) && s.setupUrls.some(u => u.endsWith('/api/presets')) && !s.setupUrls.some(u => /\/api\/games\/1$/.test(u)), 'Setup navigation uses overview game/analysis data, loads presets and identity, and skips events/pending/analysis', s.setupUrls);

// Setup writes apply the write response (or targeted game + analysis refresh) without full GET fan-out
const trimWrite = async (click, done) => {
  await ev(`window.__trimUrls = []; window.__trimCalls = []; document.getElementById('toast-root').innerHTML = ''; ${click} return true;`);
  await waitFor(`(${done}) && window.__hsNet().active === 0`);
  return ev(`return window.__trimCalls.slice()`);
};
let calls = await trimWrite(
  `const f = document.querySelector('form[data-form="edit-title"]'); f.querySelector('[name="title"]').value = 'Harbor City vs Northside — Trim'; f.querySelector('button[type="submit"]').click();`,
  `HSApp.state.game.title === 'Harbor City vs Northside — Trim' && [...document.querySelectorAll('.toast')].some(t => /Title saved/.test(t.textContent))`,
);
check(calls.length === 1 && calls[0].method === 'PATCH' && calls[0].path === '/api/games/1', 'Title save uses PATCH response without extra GETs', calls);
await trimWrite(
  `const f = document.querySelector('form[data-form="edit-title"]'); f.querySelector('[name="title"]').value = 'Harbor City vs Northside'; f.querySelector('button[type="submit"]').click();`,
  `HSApp.state.game.title === 'Harbor City vs Northside' && [...document.querySelectorAll('.toast')].some(t => /Title saved/.test(t.textContent))`,
);

calls = await trimWrite(
  `const f = document.querySelector('form[data-form="tracking"]'); f.querySelector('[name="tracking_fps"]').value = '9'; f.querySelector('button[type="submit"]').click();`,
  `HSApp.state.game.tracking_fps === 9 && [...document.querySelectorAll('.toast')].some(t => /Tracking settings saved/.test(t.textContent))`,
);
check(calls.length === 1 && calls[0].method === 'PATCH' && calls[0].path === '/api/games/1', 'Tracking save uses PATCH response without extra GETs', calls);
await trimWrite(
  `const f = document.querySelector('form[data-form="tracking"]'); f.querySelector('[name="tracking_fps"]').value = '10'; f.querySelector('button[type="submit"]').click();`,
  `HSApp.state.game.tracking_fps === 10 && [...document.querySelectorAll('.toast')].some(t => /Tracking settings saved/.test(t.textContent))`,
);

calls = await trimWrite(
  `document.querySelector('form[data-form="periods"] button[type="submit"]').click();`,
  `[...document.querySelectorAll('.toast')].some(t => /Periods saved/.test(t.textContent))`,
);
check(calls.length === 1 && calls[0].method === 'PUT' && calls[0].path === '/api/games/1/periods', 'Periods save uses PUT response without extra GETs', calls);

calls = await trimWrite(
  `const f = document.querySelector('form[data-form="court-standard"]'); f.querySelector('[name="court_standard"]').value = 'NBA'; f.querySelector('button[type="submit"]').click();`,
  `HSApp.state.game.court_standard === 'NBA' && [...document.querySelectorAll('.toast')].some(t => /Court standard set to NBA/.test(t.textContent))`,
);
check(calls.length === 2 && calls.some(c => c.method === 'PATCH' && c.path === '/api/games/1') && calls.filter(c => c.method === 'GET' && c.path === '/api/games/1/analysis').length === 1 && !calls.some(c => c.method === 'GET' && c.path === '/api/games/1') && !calls.some(c => /\/identity|\/pending|\/stats|\/presets/.test(c.path)), 'Court standard change uses write response and refreshes analysis only', calls);
await trimWrite(
  `const f = document.querySelector('form[data-form="court-standard"]'); f.querySelector('[name="court_standard"]').value = 'FIBA'; f.querySelector('button[type="submit"]').click();`,
  `HSApp.state.game.court_standard === 'FIBA' && [...document.querySelectorAll('.toast')].some(t => /Court standard set to FIBA/.test(t.textContent))`,
);

// calibration save / apply preset
await ev(`document.getElementById('toast-root').innerHTML = ''; document.querySelector('[data-act="cal-open"]').click(); return true;`);
await waitFor(`!!document.querySelector('.dd-calvid')`);
await ev(`const v = document.querySelector('.dd-calvid'); await new Promise(r => { if (v.readyState >= 1) r(); else v.addEventListener('loadedmetadata', r, { once: true }); setTimeout(r, 2500); }); return true;`);
await ev(`document.querySelector('[data-act="cal-capture"]').click(); return true;`);
await waitFor(`!!document.querySelector('.dd-calstage img')`);
const trimFracs = [[0.2, 0.3], [0.8, 0.3], [0.8, 0.9], [0.2, 0.9]];
for (const [i, [fx, fy]] of trimFracs.entries()) {
  await ev(`const img = document.querySelector('.dd-calstage img'); const r = img.getBoundingClientRect(); const el = document.querySelector('.dd-calstage'); el.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: r.left + r.width * ${fx}, clientY: r.top + r.height * ${fy} })); return true;`);
  await waitFor(`document.querySelectorAll('.dd-calpt').length === ${i + 1}`);
}
calls = await trimWrite(
  `document.querySelector('[data-act="cal-save"]').click();`,
  `!document.querySelector('.dd-caleditor') && HSApp.state.game.calibration && HSApp.state.game.calibration.source === 'manual' && [...document.querySelectorAll('.toast')].some(t => /Manual calibration saved/.test(t.textContent))`,
);
check(calls.length === 2 && calls.some(c => c.method === 'PUT' && c.path === '/api/games/1/calibration') && calls.filter(c => c.method === 'GET' && c.path === '/api/games/1/analysis').length === 1 && !calls.some(c => c.method === 'GET' && c.path === '/api/games/1') && !calls.some(c => /\/identity|\/pending|\/stats|\/presets/.test(c.path)), 'Manual calibration save uses write response and refreshes analysis only', calls);

calls = await trimWrite(
  `const f = document.querySelector('form[data-form="save-preset"]'); f.querySelector('input[name="name"]').value = 'Trim Preset'; f.querySelector('button[type="submit"]').click();`,
  `document.querySelectorAll('.dd-presetrow').length === 1 && [...document.querySelectorAll('.toast')].some(t => /Preset "Trim Preset" saved/.test(t.textContent)) && !!document.querySelector('form[data-form="apply-preset"] button[type="submit"]:not(:disabled)')`,
);
check(calls.length === 1 && calls[0].method === 'POST' && calls[0].path === '/api/presets', 'Save preset appends write response without extra GETs', calls);

calls = await trimWrite(
  `const f = document.querySelector('form[data-form="rename-preset"]'); f.querySelector('input[name="name"]').value = 'Trim Preset B'; f.querySelector('button[type="submit"]').click();`,
  `document.querySelector('form[data-form="rename-preset"] input[name="name"]')?.getAttribute('aria-label') === 'Rename preset Trim Preset B' && [...document.querySelectorAll('.toast')].some(t => /Preset renamed/.test(t.textContent))`,
);
check(calls.length === 1 && calls[0].method === 'PATCH' && /^\/api\/presets\/\d+$/.test(calls[0].path), 'Rename preset replaces row from write response without extra GETs', calls);

calls = await trimWrite(
  `document.querySelector('form[data-form="apply-preset"] button[type="submit"]').click();`,
  `[...document.querySelectorAll('.toast')].some(t => /Camera preset applied/.test(t.textContent)) && HSApp.state.game.camera_preset_id != null && ((document.querySelector('.dd-card[aria-label="Camera calibration"]') || {}).textContent || '').includes('preset #')`,
);
check(calls.length === 2 && calls.some(c => c.method === 'PUT' && c.path === '/api/games/1/calibration') && calls.filter(c => c.method === 'GET' && c.path === '/api/games/1/analysis').length === 1 && !calls.some(c => c.method === 'GET' && c.path === '/api/games/1') && !calls.some(c => /\/identity|\/pending|\/stats|\/presets/.test(c.path)), 'Apply preset uses write response and refreshes analysis only', calls);

calls = await trimWrite(
  `window.confirm = () => true; document.querySelector('[data-act="delete-preset"]').click();`,
  `document.querySelectorAll('.dd-presetrow').length === 0 && [...document.querySelectorAll('.dd-card button')].some(x => /Apply preset/.test(x.textContent) && x.disabled) && HSApp.state.game.camera_preset_id === null && HSApp.state.game.calibration && HSApp.state.game.calibration.source === 'preset' && [...document.querySelectorAll('.toast')].some(t => /Preset deleted/.test(t.textContent))`,
);
s = await ev(`return { preset: HSApp.state.game.camera_preset_id, cal: HSApp.state.game.calibration.source };`);
check(calls.length === 1 && calls[0].method === 'DELETE' && /^\/api\/presets\/\d+$/.test(calls[0].path), 'Delete preset removes row without extra GETs', calls);
check(s.preset === null && s.cal === 'preset', 'Deleting an applied preset clears camera_preset_id in UI state and keeps calibration', s);

calls = await trimWrite(
  `document.querySelector('[data-act="swap-teams"]').click();`,
  `HSApp.state.game.swap_teams === true && [...document.querySelectorAll('.toast')].some(t => /Home and away team labels swapped/.test(t.textContent)) && !document.querySelector('[data-act="swap-teams"]').disabled`,
);
check(calls.length === 2 && calls.some(c => c.method === 'POST' && c.path === '/api/games/1/swap-teams') && calls.filter(c => c.method === 'GET' && c.path.startsWith('/api/games/1/identity?')).length === 1 && !calls.some(c => /^\/api\/games\/1$/.test(c.path) || /\/pending|\/stats|\/analysis|\/presets/.test(c.path)), 'Swap teams refreshes identity only after write', calls);
await trimWrite(
  `document.querySelector('[data-act="swap-teams"]').click();`,
  `HSApp.state.game.swap_teams === false && !document.querySelector('[data-act="swap-teams"]').disabled`,
);
await ev(`window.__trimUrls = []; window.__trimCalls = []; return true;`);
s = await ev(`
  window.__trimUrls = [];
  const sel = document.querySelector('[data-change="track-team"][data-track="2"]');
  sel.value = '2';
  sel.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
`);
await waitFor(`!!document.querySelector('[data-change="track-team"][data-track="2"]') && document.querySelector('[data-change="track-team"][data-track="2"]').value === '2' && !document.querySelector('[data-change="track-team"][data-track="2"]').disabled && window.__hsNet().active === 0`);
s = await ev(`return { identityEditUrls: window.__trimUrls.slice().map(u => u.replace(location.origin, '')) };`);
check(s.identityEditUrls.length === 1 && s.identityEditUrls[0] === '/api/tracks/2', 'Setup identity edit applies the PUT response without extra GETs', s.identityEditUrls);
s = await ev(`
  window.__trimUrls = [];
  const sel = document.querySelector('[data-change="track-team"][data-track="2"]');
  sel.value = '1';
  sel.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
`);
await waitFor(`!!document.querySelector('[data-change="track-team"][data-track="2"]') && document.querySelector('[data-change="track-team"][data-track="2"]').value === '1' && !document.querySelector('[data-change="track-team"][data-track="2"]').disabled && window.__hsNet().active === 0`);
s = await ev(`return { identityRestoreUrls: window.__trimUrls.slice().map(u => u.replace(location.origin, '')) };`);
const restoredTrack = (await apiGet('/games/1/tracks')).find(t => t.id === 2);
check(restoredTrack && restoredTrack.team_id === 1 && s.identityRestoreUrls.length === 1 && s.identityRestoreUrls[0] === '/api/tracks/2', 'Setup identity edit restores track team with only the PUT', { team: restoredTrack && restoredTrack.team_id, urls: s.identityRestoreUrls });
s = await ev(`window.__trimUrls = []; const tr = document.getElementById('toast-root'); if (tr) tr.innerHTML = ''; return true;`);
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/stats"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/stats' && !!document.querySelector('.dd-bs') && window.__hsNet().active === 0`);
s = await ev(`return { statsUrls: window.__trimUrls.slice().map(u => u.replace(location.origin, '')), analysis: HSApp.state.analysis };`);
check(s.statsUrls.some(u => u.endsWith('/api/games/1/stats')) && !s.statsUrls.some(u => u.endsWith('/api/games/1/events')) && !s.statsUrls.some(u => u.endsWith('/api/presets')) && !s.statsUrls.some(u => u.endsWith('/api/games/1/analysis')) && s.analysis === null, 'Stats navigation loads stats without events, presets or analysis', s);
s = await ev(`window.__trimUrls = []; return true;`);
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/review"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/review' && document.querySelectorAll('.dd-qcard').length === 6 && window.__hsNet().active === 0`);
s = await ev(`
  const reviewUrls = window.__trimUrls.map(u => u.replace(location.origin, ''));
  return { reviewUrls };
`);
check(s.reviewUrls.some(u => u.endsWith('/api/games/1/review-state')) && !s.reviewUrls.some(u => u.endsWith('/api/games/1/stats') || u.endsWith('/api/games/1/events')) && !s.reviewUrls.some(u => u.endsWith('/api/games/1/analysis') || u.endsWith('/api/games/1/pending')) && !s.reviewUrls.some(u => /\/api\/games\/1$/.test(u)) && !s.reviewUrls.some(u => u.endsWith('/api/presets')), 'Review navigation uses overview game/analysis data, loads combined state, and skips presets/stats/events/analysis/pending', s.reviewUrls);
s = await ev(`
  window.__trimUrls = [];
  await HSApp.refreshEventState();
  await HSApp.refreshGame();
  const refreshUrls = window.__trimUrls.map(u => u.replace(location.origin, ''));
  window.fetch = window.__trimOrigFetch;
  return { refreshUrls };
`);
check(s.refreshUrls.filter(u => u.endsWith('/api/games/1/review-state')).length === 2 && !s.refreshUrls.some(u => u.endsWith('/api/games/1/stats') || u.endsWith('/api/games/1/events')), 'Review refresh uses combined review-state instead of stats/events', s.refreshUrls);

// ---------- identity lazy-page hardening ----------
console.log('=== Identity lazy-page hardening ===');
await go(BASE + '/#/g/1/review');
await ev(`
  window.__timeline = [];
  window.__hardeningOrigFetch = window.fetch;
  window.fetch = function (url, opts) {
    const u = String(url);
    const rec = { url: u, start: performance.now(), end: null };
    if (u.includes('/identity')) {
      window.__timeline.push(rec);
      return window.__hardeningOrigFetch.apply(this, arguments).then((r) => { rec.end = performance.now(); return r; });
    }
    if (u.endsWith('/api/presets')) {
      window.__timeline.push(rec);
      const self = this, args = arguments;
      return new Promise((resolve, reject) => setTimeout(() => window.__hardeningOrigFetch.apply(self, args).then((r) => { rec.end = performance.now(); resolve(r); }, reject), 350));
    }
    return window.__hardeningOrigFetch.apply(this, arguments);
  };
  return true;
`);
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/setup"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/setup' && !!document.querySelector('[aria-label="Player identity"] .dd-segrow') && window.__timeline.length >= 2`);
const tl = await ev(`window.fetch = window.__hardeningOrigFetch; return window.__timeline.map(x => ({ url: x.url.replace(location.origin, ''), start: x.start, end: x.end }))`);
const tlBase = tl.find((x) => /\/api\/presets$/.test(x.url));
const tlId = tl.find((x) => /\/identity/.test(x.url));
check(tlBase && tlId && tlId.start < tlBase.end && tlId.start - tlBase.start < 150, 'Setup initial load fetches identity page in parallel with base game requests', tl);

await go(BASE + '/#/g/1/review');
await ev(`
  window.__hardeningOrigFetch2 = window.fetch;
  window.fetch = function (url, opts) {
    if (String(url).includes('/identity')) return Promise.reject(new TypeError('simulated identity failure'));
    return window.__hardeningOrigFetch2.apply(this, arguments);
  };
  return true;
`);
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/setup"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/setup' && !!document.querySelector('[aria-label="Player identity"]') && /Could not load player tracks/.test(document.querySelector('[aria-label="Player identity"]').textContent)`);
s = await ev(`window.fetch = window.__hardeningOrigFetch2; return { h1: document.querySelector('h1') && document.querySelector('h1').textContent, inlineError: document.querySelector('[aria-label="Player identity"] .dd-emptyline') && document.querySelector('[aria-label="Player identity"] .dd-emptyline').textContent, wholeError: document.body.innerText.includes('Could not load HoopStats.') }`);
check(s.h1 === 'Setup' && /Could not load player tracks/.test(s.inlineError || '') && !s.wholeError, 'Failed identity fetch falls back inline without bricking Setup', s);

await go(BASE + '/#/g/1/review');
const assignable = (await apiGet('/games/1/review')).find(e => e.track_id != null && e.player_id == null);
check(!!assignable, 'A pending track call without a player exists for assignment hardening test', assignable);
const assignEventId = assignable.id, assignTrackId = assignable.track_id;
await ev(`document.querySelector('.dd-qcard[data-id="${assignEventId}"]').click(); return true;`);
await idle();
const preEvent = (await apiGet('/games/1/events')).find(e => e.id === assignEventId);
const preTrack = await apiGet('/tracks/' + assignTrackId);
s = await ev(`return { select: !!document.querySelector('[data-change="assign-player"]'), label: document.querySelector('h1') && document.querySelector('h1').textContent }`);
check(s.select && preEvent && preEvent.player_id == null, 'Unassigned track call exposes Assign player control for hardening test', { preEvent, ...s });
await ev(`
  window.__hardeningOrigFetch3 = window.fetch;
  window.fetch = function (url, opts) {
    if (String(url).endsWith('/api/tracks/${assignTrackId}') && (!opts || !opts.method || opts.method === 'GET')) {
      return Promise.reject(new TypeError('simulated track fetch failure'));
    }
    return window.__hardeningOrigFetch3.apply(this, arguments);
  };
  document.getElementById('toast-root').innerHTML = '';
  const sel = document.querySelector('[data-change="assign-player"]');
  sel.value = '3';
  sel.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
`);
await waitFor(`[...document.querySelectorAll('.toast')].some(t => /Could not load track #${assignTrackId}/.test(t.textContent))`);
await idle();
s = await ev(`window.fetch = window.__hardeningOrigFetch3; return { toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | '), selectValue: document.querySelector('[data-change="assign-player"]') && document.querySelector('[data-change="assign-player"]').value, stillSelect: !!document.querySelector('[data-change="assign-player"]') }`);
const postEvent = (await apiGet('/games/1/events')).find(e => e.id === assignEventId);
const postTrack = await apiGet('/tracks/' + assignTrackId);
check(s.toast.includes('Could not load track #' + assignTrackId) && postEvent.player_id === preEvent.player_id && JSON.stringify(postTrack.segments.map(x => x.player_id)) === JSON.stringify(preTrack.segments.map(x => x.player_id)) && s.stillSelect && s.selectValue === '', 'Failed track fetch shows an error toast and never silently assigns only the event', { toast: s.toast, eventPlayer: postEvent.player_id, segmentPlayers: postTrack.segments.map(x => x.player_id), ...s });

await ev(`
  window.__hardeningOrigFetch4 = window.fetch;
  window.fetch = function (url, opts) {
    if (String(url).endsWith('/api/tracks/${assignTrackId}') && (!opts || !opts.method || opts.method === 'GET')) {
      return Promise.resolve(new Response(JSON.stringify({ id: ${assignTrackId}, game_id: 1, kind: 'player', team_id: 1, segments: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    return window.__hardeningOrigFetch4.apply(this, arguments);
  };
  document.getElementById('toast-root').innerHTML = '';
  const sel = document.querySelector('[data-change="assign-player"]');
  sel.value = '3';
  sel.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
`);
await waitFor(`[...document.querySelectorAll('.toast')].some(t => /Assigned to/.test(t.textContent))`);
await idle();
s = await ev(`window.fetch = window.__hardeningOrigFetch4; return { toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | ') }`);
const fallbackEvent = (await apiGet('/games/1/events')).find(e => e.id === assignEventId);
check(fallbackEvent.player_id === 3 && /Assigned to/.test(s.toast), 'Track with no segments keeps event-level fallback when assigning player', { eventPlayer: fallbackEvent.player_id, toast: s.toast });

// ---------- stale response hardening ----------
console.log('=== Stale response hardening ===');
await go(BASE + '/#/g/1/review');
await ev(`
  window.__staleRefreshState = { started: false, release: null };
  window.__staleRefreshOrig = window.fetch;
  window.fetch = function (url, opts) {
    const u = String(url);
    if (u.endsWith('/api/games/1/review-state') && !window.__staleRefreshState.started) {
      window.__staleRefreshState.started = true;
      const self = this, args = arguments, orig = window.__staleRefreshOrig;
      return new Promise((resolve, reject) => {
        window.__staleRefreshState.release = () => orig.apply(self, args).then(resolve, reject);
      });
    }
    return window.__staleRefreshOrig.apply(this, arguments);
  };
  window.__staleRefresh = HSApp.refreshGame();
  return true;
`);
await waitFor(`window.__staleRefreshState.started && !!window.__staleRefreshState.release`);
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/setup"]').click(); return true;`);
await waitFor(`location.hash === '#/g/1/setup' && HSApp.state.view === 'setup' && !!document.querySelector('[aria-label="Player identity"] .dd-segrow') && HSApp.state.tracks.length > 0`);
s = await ev(`
  const before = { tracks: HSApp.state.tracks.length, total: HSApp.state.identityTotal, error: HSApp.state.identityError };
  window.__staleRefreshState.release();
  await window.__staleRefresh.catch(() => {});
  window.fetch = window.__staleRefreshOrig;
  HSApp.paint();
  return { before, view: HSApp.state.view, tracks: HSApp.state.tracks.length, reads: HSApp.state.reads.length, total: HSApp.state.identityTotal, error: HSApp.state.identityError, segs: document.querySelectorAll('.dd-segrow').length, head: document.querySelector('[aria-label="Player identity"] .dd-cardhead span') && document.querySelector('[aria-label="Player identity"] .dd-cardhead span').textContent };
`);
check(s.before.tracks > 0 && s.view === 'setup' && s.tracks === s.before.tracks && s.total === s.before.total && s.error === null && s.segs > 0 && /player track/.test(s.head || ''), 'Stale Review refresh does not overwrite or clear Setup identity state after navigation', s);

await go(BASE + '/#/g/1/review');
await ev(`
  window.__staleId = { count: 0, started: false, release: null };
  window.__staleIdOrig = window.fetch;
  window.fetch = function (url, opts) {
    const u = String(url);
    if (u.includes('/api/games/1/identity')) {
      window.__staleId.count += 1;
      if (window.__staleId.count === 1) {
        window.__staleId.started = true;
        const self = this, args = arguments, orig = window.__staleIdOrig;
        return new Promise((resolve, reject) => {
          window.__staleId.release = () => orig.apply(self, args).then(resolve, reject);
        });
      }
      return window.__staleIdOrig.apply(this, arguments).then(async (res) => {
        const data = await res.clone().json();
        data.tracks = data.tracks.slice(0, 1);
        return new Response(JSON.stringify(data), { status: res.status, headers: { 'Content-Type': 'application/json' } });
      });
    }
    return window.__staleIdOrig.apply(this, arguments);
  };
  return true;
`);
await ev(`document.querySelector('.dd-snavlink[href="#/g/1/setup"]').click(); return true;`);
await waitFor(`window.__staleId.started && !!window.__staleId.release`);
s = await ev(`
  window.__newerIdentity = HSApp.refreshIdentity();
  await window.__newerIdentity;
  return { tracks: HSApp.state.tracks.length, total: HSApp.state.identityTotal, page: HSApp.state.identityPage, error: HSApp.state.identityError };
`);
check(s.tracks === 1 && s.total > 1 && s.error === null, 'Newer identity refresh applies before stale loadGame identity response', s);
await ev(`window.__staleId.release(); return true;`);
await waitFor(`location.hash === '#/g/1/setup' && HSApp.state.view === 'setup' && !!document.querySelector('#app .dd[data-view="setup"]') && document.querySelectorAll('.dd-segrow').length > 0`);
s = await ev(`window.fetch = window.__staleIdOrig; return { view: HSApp.state.view, tracks: HSApp.state.tracks.length, total: HSApp.state.identityTotal, page: HSApp.state.identityPage, error: HSApp.state.identityError, segs: document.querySelectorAll('.dd-segrow').length, head: document.querySelector('[aria-label="Player identity"] .dd-cardhead span') && document.querySelector('[aria-label="Player identity"] .dd-cardhead span').textContent };`);
check(s.view === 'setup' && s.tracks === 1 && s.total > 1 && s.error === null && s.segs > 0 && /player track/.test(s.head || ''), 'Stale loadGame identity response does not overwrite a newer identity refresh', s);

// ---------- identity lazy roster selects ----------
console.log('=== Identity lazy roster selects ===');
const lazy = JSON.parse(dbFixture('create'));
try {
  await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  await go(BASE + `/#/g/${lazy.game}/setup`);
  await waitFor(`location.hash === '#/g/${lazy.game}/setup' && !!document.querySelector('[aria-label="Player identity"] .dd-segrow')`);
  const lazyOpts = (sel) => `(() => { const el = document.querySelector(${JSON.stringify(sel)}); const o = el.selectedOptions[0]; return { value: el.value, text: o ? o.textContent : '', opts: el.options.length, lazy: el.hasAttribute('data-lazy-roster') }; })()`;
  s = await ev(`return {
    tracks: document.querySelectorAll('[data-change="track-player"]').length,
    segments: document.querySelectorAll('[data-change="segment-player"]').length,
    lazy: document.querySelectorAll('[data-change="track-player"][data-lazy-roster], [data-change="segment-player"][data-lazy-roster]').length,
    options: document.querySelectorAll('[data-change="track-player"] option, [data-change="segment-player"] option').length,
    track0: ${lazyOpts(`[data-change="track-player"][data-track="${lazy.trackIds[0]}"]`)},
    seg0: ${lazyOpts(`[data-change="segment-player"][data-segment="${lazy.segmentIds[0]}"]`)},
    awaySeg: ${lazyOpts(`[data-change="segment-player"][data-segment="${lazy.segmentIds[5]}"]`)},
    unassigned: ${lazyOpts(`[data-change="segment-player"][data-segment="${lazy.segmentIds[6]}"]`)},
    unknown: ${lazyOpts(`[data-change="segment-player"][data-segment="${lazy.unknownSegment}"]`)}
  };`);
  check(s.tracks === 12 && s.segments === 60 && s.lazy === 72 && s.options < 100, 'Lazy roster selects keep the initial DOM small (72 selects, <100 options)', s);
  check(s.track0.value === String(lazy.playerIds[0]) && s.track0.text === '#1 Lazy Home 1' && s.track0.opts === 2 && s.seg0.value === String(lazy.playerIds[0]) && s.seg0.text === '#1 Lazy Home 1' && s.seg0.opts === 2 && s.awaySeg.value === String(lazy.playerIds[30]) && s.awaySeg.text === '#1 Lazy Away 1', 'Initial lazy selects show placeholder plus the current selected player', s);
  check(s.unassigned.value === '' && s.unassigned.text === 'Unassigned' && s.unassigned.opts === 1 && s.unknown.value === '' && s.unknown.text === 'Unassigned' && s.unknown.opts === 1, 'Unassigned and unknown player ids start on the placeholder option', s);

  s = await ev(`
    const sel = document.querySelector('[data-change="segment-player"][data-segment="${lazy.segmentIds[2]}"]');
    const before = sel.options.length;
    sel.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, pointerType: 'mouse' }));
    const after = sel.options.length;
    sel.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, pointerType: 'mouse' }));
    const again = sel.options.length;
    return { before, after, again, value: sel.value, text: sel.selectedOptions[0].textContent, optgroups: sel.querySelectorAll('optgroup').length, lazy: sel.hasAttribute('data-lazy-roster') };
  `);
  check(s.before === 2 && s.after === 61 && s.again === 61 && s.value === String(lazy.playerIds[0]) && s.text === '#1 Lazy Home 1' && s.optgroups === 2 && !s.lazy, 'Pointerdown hydrates the full roster once and preserves the selected player', s);

  s = await ev(`
    const sel = document.querySelector('[data-change="track-player"][data-track="${lazy.trackIds[2]}"]');
    const before = sel.options.length;
    sel.focus();
    return { before, after: sel.options.length, value: sel.value, text: sel.selectedOptions[0].textContent, active: document.activeElement === sel, lazy: sel.hasAttribute('data-lazy-roster') };
  `);
  check(s.before === 1 && s.after === 61 && s.value === '' && s.text === 'Whole track player' && s.active && !s.lazy, 'Focus hydrates a lazy track select and keeps focus', s);

  s = await ev(`
    const sel = document.querySelector('[data-change="segment-player"][data-segment="${lazy.segmentIds[6]}"]');
    const before = sel.options.length;
    sel.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));
    return { before, after: sel.options.length, value: sel.value, text: sel.selectedOptions[0].textContent, lazy: sel.hasAttribute('data-lazy-roster') };
  `);
  check(s.before === 1 && s.after === 61 && s.value === '' && s.text === 'Unassigned' && !s.lazy, 'Keyboard navigation hydrates the lazy segment select', s);

  s = await ev(`
    const sel = document.querySelector('[data-change="segment-player"][data-segment="${lazy.unknownSegment}"]');
    sel.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, pointerType: 'mouse' }));
    return { after: sel.options.length, value: sel.value, text: sel.selectedOptions[0].textContent };
  `);
  check(s.after === 61 && s.value === '' && s.text === 'Unassigned', 'Unknown selected player falls back to the placeholder after hydration', s);

  await focusedChange(`[data-change="track-player"][data-track="${lazy.trackIds[2]}"]`, String(lazy.playerIds[5]));
  await waitFor(`HSApp.state.tracks.find(t => t.id === ${lazy.trackIds[2]})?.segments.every(s => s.player_id === ${lazy.playerIds[5]}) && document.querySelector('[data-change="track-player"][data-track="${lazy.trackIds[2]}"]').value === '${lazy.playerIds[5]}'`);
  let lazyTracks = await apiGet('/games/' + lazy.game + '/tracks');
  s = await ev(`return ${lazyOpts(`[data-change="track-player"][data-track="${lazy.trackIds[2]}"]`)}`);
  check(lazyTracks.find(t => t.id === lazy.trackIds[2]).segments.every(x => x.player_id === lazy.playerIds[5]) && s.value === String(lazy.playerIds[5]) && s.text === '#6 Lazy Home 6' && s.opts === 2 && s.lazy, 'Focused track assignment works through a lazy select and re-renders lazily', s);

  const segAssign = await ev(`
    window.confirm = () => true;
    const sel = document.querySelector('[data-change="segment-player"][data-segment="${lazy.segmentIds[7]}"]');
    sel.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, pointerType: 'mouse' }));
    const hydrated = sel.options.length;
    sel.value = '${lazy.playerIds[35]}';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    return { hydrated };
  `);
  await waitFor(`HSApp.state.tracks.find(t => t.id === ${lazy.trackIds[1]})?.segments.find(s => s.id === ${lazy.segmentIds[7]})?.player_id === ${lazy.playerIds[35]} && document.querySelector('[data-change="segment-player"][data-segment="${lazy.segmentIds[7]}"]').value === '${lazy.playerIds[35]}'`);
  lazyTracks = await apiGet('/games/' + lazy.game + '/tracks');
  s = await ev(`return ${lazyOpts(`[data-change="segment-player"][data-segment="${lazy.segmentIds[7]}"]`)}`);
  check(segAssign.hydrated === 61 && lazyTracks.find(t => t.id === lazy.trackIds[1]).segments.find(x => x.id === lazy.segmentIds[7]).player_id === lazy.playerIds[35] && s.value === String(lazy.playerIds[35]) && s.text === '#6 Lazy Away 6' && s.opts === 2 && s.lazy, 'Pointerdown segment assignment hydrates, saves and re-renders lazily', s);

  await ev(`
    const f = document.querySelector('form[data-form="split-segment"][data-id="${lazy.segmentIds[8]}"]');
    f.querySelector('input[name="at_s"]').value = '01:02';
    f.querySelector('button[type="submit"]').click();
    return true;
  `);
  await waitFor(`HSApp.state.tracks.find(t => t.id === ${lazy.trackIds[1]})?.segments.length === 6 && document.querySelectorAll('[data-change="segment-player"]').length === 61`);
  lazyTracks = await apiGet('/games/' + lazy.game + '/tracks');
  const splitSegs = lazyTracks.find(t => t.id === lazy.trackIds[1]).segments;
  check(splitSegs.length === 6 && splitSegs.some(x => x.start_s === 60 && x.end_s === 62) && splitSegs.some(x => x.start_s === 62 && x.end_s === 70), 'Splitting a segment still works on the lazy roster fixture', splitSegs);
  check(errors.length === 0, 'Lazy roster select interactions produced no console errors', errors);
} finally {
  await send('Emulation.setFocusEmulationEnabled', { enabled: false });
  dbFixture('delete', JSON.stringify(lazy));
}

// ---------- deep link + a11y + mobile ----------
console.log('=== Deep links, a11y, mobile ===');
for (const [path, h1] of [['/#/g/1/review', /./], ['/#/g/1/stats', /Box score/], ['/#/g/1/setup', /Setup/], ['/#/games', /Games/]]) {
  await go(BASE + path, 1440, 900);
  const m = await ev(`return { sw: document.documentElement.scrollWidth, iw: window.innerWidth, h1: document.querySelector('h1') && document.querySelector('h1').textContent };`);
  check(m.sw <= m.iw + 1 && h1.test(m.h1 || ''), `desktop ${path}: no overflow, h1 "${m.h1}"`, m);
  const issues = await ev(`
    const issues = [];
    const scope = document.querySelector('.dd');
    const acc = (el) => (el.getAttribute('aria-label') || el.textContent || '').trim();
    scope.querySelectorAll('button').forEach((b) => { if (!acc(b)) issues.push('button without name'); });
    scope.querySelectorAll('a').forEach((a) => { if (!a.getAttribute('href')) issues.push('link without href'); if (!acc(a)) issues.push('link without name'); });
    scope.querySelectorAll('input, select').forEach((i) => { if (!(i.getAttribute('aria-label') || i.closest('label'))) issues.push('control without label: ' + i.outerHTML.slice(0, 60)); });
    const ids = {}; scope.querySelectorAll('[id]').forEach((el) => { ids[el.id] = (ids[el.id] || 0) + 1; });
    Object.entries(ids).forEach(([k, n]) => { if (n > 1) issues.push('dup id ' + k); });
    if (scope.querySelectorAll('h1').length !== 1) issues.push('h1 count ' + scope.querySelectorAll('h1').length);
    if (!document.querySelector('main#main')) issues.push('no main#main');
    scope.querySelectorAll('img').forEach((i) => { if (!i.hasAttribute('alt')) issues.push('img without alt'); });
    return issues;
  `);
  check(issues.length === 0, `a11y ${path}`, issues);
}
for (const [path, name] of [['/#/g/1/review', 'm-review'], ['/#/g/1/stats', 'm-stats'], ['/#/g/1/setup', 'm-setup'], ['/#/games', 'm-games']]) {
  await go(BASE + path, 390, 844);
  const m = await ev(`return { sw: document.documentElement.scrollWidth, iw: window.innerWidth, top: document.querySelector('.dd-top') && getComputedStyle(document.querySelector('.dd-top')).display, side: document.querySelector('.dd-side') && getComputedStyle(document.querySelector('.dd-side')).display, h1: document.querySelector('h1') && document.querySelector('h1').textContent };`);
  check(m.sw <= m.iw + 1, `mobile 390 ${path}: no overflow (h=${m.h1})`, m);
  await shot(name);
}
console.log('\nConsole errors captured: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
