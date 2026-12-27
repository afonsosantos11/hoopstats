// Browser regression checks for incremental Setup upload-start paint on a large fixture.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, PYTHON_JSON, SHOTS_DIR).
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown } from './harness.mjs';

console.log('=== Setup upload incremental paint (large fixture) ===');
const teams = await (await fetch(BASE + '/api/teams')).json();
const g = await (await fetch(BASE + '/api/games', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ title: 'Upload Incremental Temp', home_team_id: teams[0].id, away_team_id: teams[1].id }),
})).json();
const uploadGameId = Number(g.id);
await go(BASE + '/#/g/' + uploadGameId + '/setup');
await waitFor(`location.hash === '#/g/${uploadGameId}/setup' && !!document.querySelector('form[data-form="upload-video"]') && window.__hsNet().active === 0`, 20000);

const fx = await ev(`
  const game = HSApp.state.game;
  const HOME = game.home_team_id, AWAY = game.away_team_id;
  const TEAMS = 30, PLAYERS = 40000, TRACKS = 50, SEGS = 30, TOTAL_TRACKS = 150;
  const teams = [];
  let nextPlayer = 50000;
  const baseCount = Math.floor(PLAYERS / TEAMS);
  for (let t = 0; t < TEAMS; t++) {
    const id = t === 0 ? HOME : t === 1 ? AWAY : 9000 + t;
    const count = t === TEAMS - 1 ? PLAYERS - baseCount * (TEAMS - 1) : baseCount;
    const players = [];
    for (let i = 0; i < count; i++) {
      const pid = nextPlayer++;
      players.push({ id: pid, team_id: id, name: 'Big Roster ' + pid, number: String(pid % 100) });
    }
    teams.push({ id, name: t === 0 ? 'Harbor City' : t === 1 ? 'Northside' : 'Big Team ' + t, players });
  }
  const allPlayers = teams.flatMap((t) => t.players);
  const tracks = [];
  const reads = [];
  let nextSeg = 30000;
  for (let ti = 0; ti < TRACKS; ti++) {
    const teamId = ti % 2 === 0 ? HOME : AWAY;
    const segments = [];
    for (let si = 0; si < SEGS; si++) {
      const p = si % 3 === 0 ? allPlayers[(ti * 53 + si * 7) % allPlayers.length] : null;
      segments.push({ id: nextSeg++, track_id: 2000 + ti, start_s: si * 4.5, end_s: si * 4.5 + 3.2, player_id: p ? p.id : null });
    }
    tracks.push({ id: 2000 + ti, game_id: game.id, kind: 'player', team_id: teamId, segments });
    reads.push({ id: 4000 + ti, game_id: game.id, track_id: 2000 + ti, number: String(10 + (ti % 80)), confidence: 0.72 + (ti % 20) * 0.01 });
  }
  HSApp.state.teams = teams;
  HSApp.state.tracks = tracks;
  HSApp.state.reads = reads;
  HSApp.state.identityTotal = TOTAL_TRACKS;
  HSApp.state.identityPage = 0;
  HSApp.state.identityError = null;
  HSApp.state.upload = null;
  HSApp.paint();
  window.__upRefs = {
    root: document.getElementById('app'),
    shell: document.querySelector('.dd'),
    pagehead: document.querySelector('.dd-pagehead'),
    identity: document.querySelector('.dd-card[aria-label="Player identity"]'),
    identityHead: document.querySelector('.dd-card[aria-label="Player identity"] .dd-trackhead'),
    identitySeg: document.querySelector('.dd-card[aria-label="Player identity"] .dd-segrow'),
    video: document.querySelector('.dd-card[aria-label="Video and periods"]'),
    analysis: document.querySelector('.dd-card[aria-label="Video analysis"]'),
  };
  window.__upIdentityHtml = window.__upRefs.identity ? window.__upRefs.identity.innerHTML : '';
  window.__upNodes = document.querySelectorAll('*').length;
  window.__upSameRefs = function () {
    const r = window.__upRefs;
    return !!r.root && document.getElementById('app') === r.root &&
      document.querySelector('.dd') === r.shell &&
      document.querySelector('.dd-pagehead') === r.pagehead &&
      document.querySelector('.dd-card[aria-label="Player identity"]') === r.identity &&
      document.querySelector('.dd-card[aria-label="Player identity"] .dd-trackhead') === r.identityHead &&
      document.querySelector('.dd-card[aria-label="Player identity"] .dd-segrow') === r.identitySeg &&
      document.querySelector('.dd-card[aria-label="Video and periods"]') === r.video &&
      document.querySelector('.dd-card[aria-label="Video analysis"]') === r.analysis;
  };
  window.__upFetch = [];
  window.__upFetchOrig = window.fetch;
  window.fetch = function (url, opts) {
    window.__upFetch.push({ path: String(url).replace(location.origin, ''), method: (opts && opts.method) || 'GET' });
    return window.__upFetchOrig.apply(this, arguments);
  };
  window.__upHeld = [];
  window.__upXhrOrigSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (body) {
    window.__upHeld.push(this);
  };
  return {
    nodes: window.__upNodes,
    tracks: document.querySelectorAll('.dd-trackhead').length,
    segRows: document.querySelectorAll('.dd-segrow').length,
    hasIdentity: !!window.__upRefs.identity,
    hasVideo: !!window.__upRefs.video,
    htmlBytes: document.getElementById('app').innerHTML.length,
  };
`);
check(fx.nodes > 5000 && fx.tracks === 50 && fx.segRows === 1000 && fx.hasIdentity && fx.hasVideo,
  'Large Setup fixture renders 50 tracks and 20 visible segments each with shell/Identity/video', fx);

await ev(`
  const dt = new DataTransfer();
  dt.items.add(new File([new Uint8Array(64 * 1024)], 'incremental-big.mp4', { type: 'video/mp4' }));
  const form = document.querySelector('form[data-form="upload-video"]');
  form.querySelector('input[type="file"]').files = dt.files;
  form.querySelector('button[type="submit"]').click();
  return true;
`);
await waitFor(`!!document.querySelector('.dd-upload') && document.querySelector('form[data-form="upload-video"] button[type="submit"]').disabled && HSApp.state.upload && HSApp.state.upload.pct === 0 && window.__upHeld.length === 1`);

let s = await ev(`
  const form = document.querySelector('form[data-form="upload-video"]');
  const input = form.querySelector('input[type="file"]');
  const btn = form.querySelector('button[type="submit"]');
  const box = document.querySelector('.dd-upload');
  const identity = document.querySelector('.dd-card[aria-label="Player identity"]');
  return {
    sameRefs: window.__upSameRefs(),
    identitySameHtml: identity && identity.innerHTML === window.__upIdentityHtml,
    nodes: document.querySelectorAll('*').length,
    expectedNodes: window.__upNodes + 5,
    inputDisabled: input.disabled,
    buttonDisabled: btn.disabled,
    label: btn.textContent,
    boxRole: box.getAttribute('role'),
    boxMin: box.getAttribute('aria-valuemin'),
    boxMax: box.getAttribute('aria-valuemax'),
    boxNow: box.getAttribute('aria-valuenow'),
    boxAria: box.getAttribute('aria-label'),
    boxText: box.textContent,
    boxHtml: (() => { const d = document.createElement('div'); d.innerHTML = HSApp.uploadBoxHtml(HSApp.state.upload); return !!d.firstElementChild && box.outerHTML === d.firstElementChild.outerHTML; })(),
    fetches: window.__upFetch.slice(),
    held: window.__upHeld.length,
  };
`);
check(s.sameRefs && s.identitySameHtml && s.nodes === s.expectedNodes && s.inputDisabled && s.buttonDisabled &&
  /Uploading…/.test(s.label) && s.boxRole === 'progressbar' && s.boxMin === '0' && s.boxMax === '100' &&
  s.boxNow === '0' && s.boxAria === 'Video upload progress' && /Uploading incremental-big\.mp4 · 0%/.test(s.boxText) &&
  s.boxHtml && s.fetches.length === 0 && s.held === 1,
  'Upload start patches only the upload form and inserts the progress box, keeping shell/Identity/video nodes', s);

s = await ev(`
  const inc = document.getElementById('app').innerHTML;
  HSApp.paint();
  const full = document.getElementById('app').innerHTML;
  let diff = -1;
  if (inc !== full) {
    for (let i = 0; i < Math.min(inc.length, full.length); i++) { if (inc[i] !== full[i]) { diff = i; break; } }
    if (diff < 0) diff = Math.min(inc.length, full.length);
  }
  const box = document.querySelector('.dd-upload');
  const btn = document.querySelector('form[data-form="upload-video"] button[type="submit"]');
  return {
    equal: inc === full, diff,
    nodes: document.querySelectorAll('*').length,
    boxNow: box && box.getAttribute('aria-valuenow'),
    disabled: btn && btn.disabled,
    fetches: window.__upFetch.length,
    incSnippet: diff >= 0 ? inc.slice(Math.max(0, diff - 80), diff + 160) : '',
    fullSnippet: diff >= 0 ? full.slice(Math.max(0, diff - 80), diff + 160) : '',
  };
`);
check(s.equal && s.nodes === fx.nodes + 5 && s.boxNow === '0' && s.disabled && s.fetches === 0,
  'Upload-start incremental DOM matches a full Setup paint byte-for-byte', s);

s = await ev(`
  window.__upRefs = {
    root: document.getElementById('app'),
    shell: document.querySelector('.dd'),
    pagehead: document.querySelector('.dd-pagehead'),
    identity: document.querySelector('.dd-card[aria-label="Player identity"]'),
    identityHead: document.querySelector('.dd-card[aria-label="Player identity"] .dd-trackhead'),
    identitySeg: document.querySelector('.dd-card[aria-label="Player identity"] .dd-segrow'),
    video: document.querySelector('.dd-card[aria-label="Video and periods"]'),
    analysis: document.querySelector('.dd-card[aria-label="Video analysis"]'),
  };
  window.__upIdentityHtml = window.__upRefs.identity.innerHTML;
  const held = window.__upHeld[0];
  held.upload.onprogress({ lengthComputable: true, loaded: 4200, total: 10000 });
  const box = document.querySelector('.dd-upload');
  const identity = document.querySelector('.dd-card[aria-label="Player identity"]');
  return {
    pct: HSApp.state.upload.pct,
    sameRefs: window.__upSameRefs(),
    identitySameHtml: identity && identity.innerHTML === window.__upIdentityHtml,
    aria: box.getAttribute('aria-valuenow'),
    fill: box.querySelector('.dd-prog i').style.transform,
    label: box.querySelector('[data-upload-pct]').textContent,
    text: box.textContent,
    fetches: window.__upFetch.length,
    held: window.__upHeld.length,
  };
`);
check(Math.abs(s.pct - 0.42) < 1e-9 && s.sameRefs && s.identitySameHtml && s.aria === '42' && s.fill === 'scaleX(0.42)' &&
  s.label === '42%' && /Uploading incremental-big\.mp4 · 42%/.test(s.text) && s.fetches === 0 && s.held === 1,
  'Upload progress updates only the progress box in place with no requests and no rebuild', s);

s = await ev(`
  window.__upRefs = {
    root: document.getElementById('app'),
    shell: document.querySelector('.dd'),
    pagehead: document.querySelector('.dd-pagehead'),
    identity: document.querySelector('.dd-card[aria-label="Player identity"]'),
    identityHead: document.querySelector('.dd-card[aria-label="Player identity"] .dd-trackhead'),
    identitySeg: document.querySelector('.dd-card[aria-label="Player identity"] .dd-segrow'),
    video: document.querySelector('.dd-card[aria-label="Video and periods"]'),
    analysis: document.querySelector('.dd-card[aria-label="Video analysis"]'),
  };
  window.__upIdentityHtml = window.__upRefs.identity.innerHTML;
  HSApp.state.upload = null;
  HSApp.paintUploadState();
  const form = document.querySelector('form[data-form="upload-video"]');
  const input = form.querySelector('input[type="file"]');
  const btn = form.querySelector('button[type="submit"]');
  const inc = document.getElementById('app').innerHTML;
  const out = {
    sameRefs: window.__upSameRefs(),
    identitySameHtml: document.querySelector('.dd-card[aria-label="Player identity"]').innerHTML === window.__upIdentityHtml,
    box: !!document.querySelector('.dd-upload'),
    inputDisabled: input.disabled,
    buttonDisabled: btn.disabled,
    label: btn.textContent,
    nodes: document.querySelectorAll('*').length,
    fetches: window.__upFetch.length,
  };
  HSApp.paint();
  out.equal = inc === document.getElementById('app').innerHTML;
  return out;
`);
check(s.sameRefs && s.identitySameHtml && !s.box && !s.inputDisabled && !s.buttonDisabled &&
  s.label === 'Upload video' && s.nodes === fx.nodes && s.equal && s.fetches === 0,
  'Clearing upload removes the progress box and restores the form in place with exact parity', s);

s = await ev(`
  document.querySelector('form[data-form="upload-video"]').remove();
  HSApp.state.upload = { pct: 0.25, name: 'fallback.mp4' };
  HSApp.paintUploadState();
  const form = document.querySelector('form[data-form="upload-video"]');
  const box = document.querySelector('.dd-upload');
  const inc = document.getElementById('app').innerHTML;
  const out = {
    form: !!form,
    inputDisabled: form && form.querySelector('input[type="file"]').disabled,
    buttonDisabled: form && form.querySelector('button[type="submit"]').disabled,
    box: !!box,
    boxNow: box && box.getAttribute('aria-valuenow'),
    boxText: box && box.textContent,
    identity: !!document.querySelector('.dd-card[aria-label="Player identity"]'),
    paintedView: document.getElementById('app').dataset.paintedView,
    paintedGame: document.getElementById('app').dataset.paintedGame,
    rows: document.querySelectorAll('.dd-segrow').length,
    fetches: window.__upFetch.length,
  };
  HSApp.paint();
  out.equal = inc === document.getElementById('app').innerHTML;
  return out;
`);
check(s.form && s.inputDisabled && s.buttonDisabled && s.box && s.boxNow === '25' &&
  /Uploading fallback\.mp4 · 25%/.test(s.boxText) && s.identity && s.paintedView === 'setup' &&
  s.paintedGame === String(uploadGameId) && s.rows === 1000 && s.equal && s.fetches === 0,
  'Missing upload form falls back to full paint with active upload state', s);

s = await ev(`
  document.querySelector('form[data-form="court-standard"]').remove();
  HSApp.state.upload = { pct: 0.6, name: 'anchor.mp4' };
  HSApp.paintUploadState();
  const form = document.querySelector('form[data-form="upload-video"]');
  const boxes = document.querySelectorAll('.dd-upload');
  return {
    form: !!form,
    court: !!document.querySelector('form[data-form="court-standard"]'),
    boxes: boxes.length,
    boxNow: boxes.length ? boxes[0].getAttribute('aria-valuenow') : null,
    identity: !!document.querySelector('.dd-card[aria-label="Player identity"]'),
    paintedView: document.getElementById('app').dataset.paintedView,
  };
`);
check(s.form && s.court && s.boxes === 1 && s.boxNow === '60' && s.identity && s.paintedView === 'setup',
  'Missing mount anchor falls back to full paint and restores one upload box', s);

await ev(`window.__upHeld[0].onerror(); return true;`);
const restored = await waitFor(`!HSApp.state.upload && !document.querySelector('.dd-upload') &&
  !!document.querySelector('form[data-form="upload-video"]') &&
  !document.querySelector('form[data-form="upload-video"] button[type="submit"]').disabled &&
  !document.querySelector('form[data-form="upload-video"] input[type="file"]').disabled &&
  [...document.querySelectorAll('.toast')].some(t => /Cannot reach the HoopStats server/.test(t.textContent)) &&
  window.__hsNet().active === 0`, 15000);
s = await ev(`
  const form = document.querySelector('form[data-form="upload-video"]');
  const btn = form.querySelector('button[type="submit"]');
  const input = form.querySelector('input[type="file"]');
  return {
    box: !!document.querySelector('.dd-upload'),
    disabled: btn.disabled,
    inputDisabled: input.disabled,
    label: btn.textContent,
    toast: [...document.querySelectorAll('.toast')].map(t => t.textContent).join(' | '),
    videoPath: HSApp.state.game && HSApp.state.game.video_path,
    paintedView: document.getElementById('app').dataset.paintedView,
    paintedGame: document.getElementById('app').dataset.paintedGame,
    fetches: window.__upFetch.map((u) => u.method + ' ' + u.path),
  };
`);
check(restored && !s.box && !s.disabled && !s.inputDisabled && s.label === 'Upload video' &&
  /Cannot reach the HoopStats server/.test(s.toast) && s.videoPath === null && s.paintedView === 'setup' &&
  s.paintedGame === String(uploadGameId) && !s.fetches.some((u) => u === 'POST /api/games/' + uploadGameId + '/video'),
  'Upload failure restores the enabled upload form, removes the box and shows the error toast', s);

await ev(`window.fetch = window.__upFetchOrig; XMLHttpRequest.prototype.send = window.__upXhrOrigSend; return true;`);
await fetch(BASE + '/api/games/' + encodeURIComponent(String(uploadGameId)), { method: 'DELETE' });

console.log('\nUpload incremental errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL UPLOAD INCREMENTAL CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);
