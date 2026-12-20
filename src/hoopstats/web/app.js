/* HoopStats web UI — Daylight Desk, wired to the local FastAPI backend.
   Plain JS, no build step. Routes: #/games and #/g/{id}/{review|stats|setup}. */
(function () {
  'use strict';

  // ---------- tiny helpers ----------
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const pad2 = (n) => String(n).padStart(2, '0');
  const $ = (sel, root) => (root || document).querySelector(sel);

  const ICON_PATHS = {
    film: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14M3 9h4M3 15h4M17 9h4M17 15h4"/>',
    play: '<path d="M8 5.5v13l11-6.5z" fill="currentColor" stroke="none"/>',
    check: '<path d="M4.5 12.5l5 5L19.5 6.5"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    right: '<path d="M9.5 5.5L16 12l-6.5 6.5"/>',
    upload: '<path d="M12 16V4M7.5 8.5L12 4l4.5 4.5"/><path d="M4 15v3.5A1.5 1.5 0 005.5 20h13a1.5 1.5 0 001.5-1.5V15"/>',
    sliders: '<path d="M4 7h9M17 7h3M4 12h3M11 12h9M4 17h11M19 17h1"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="17" r="2"/>',
    chart: '<path d="M4 20V4M4 20h16"/><path d="M8 16v-5M12 16V8M16 16v-7M20 16V6"/>',
    court: '<rect x="3" y="5" width="18" height="14" rx="1.5"/><path d="M12 5v14M3 9.5h3v5H3M21 9.5h-3v5h3"/><circle cx="12" cy="12" r="2.2"/>',
    list: '<path d="M8 6h12M8 12h12M8 18h12M4 6h.5M4 12h.5M4 18h.5"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    alert: '<path d="M12 4l9 16H3z"/><path d="M12 10v4.5M12 17.2v.3"/>',
    refresh: '<path d="M20 11a8 8 0 10-2.3 6.3"/><path d="M20 5v6h-6"/>',
    ball: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5v17M6 5.7c3 2 3 10.6 0 12.6M18 5.7c-3 2-3 10.6 0 12.6"/>',
  };
  const icon = (name) => '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICON_PATHS[name] || ICON_PATHS.ball) + '</svg>';

  function fmtTime(sec) {
    if (sec == null || !isFinite(Number(sec))) return '—';
    const s = Math.max(0, Math.floor(Number(sec)));
    return pad2(Math.floor(s / 60)) + ':' + pad2(s % 60);
  }
  function parseClock(value) {
    const text = String(value == null ? '' : value).trim();
    if (/^\d+(\.\d+)?$/.test(text)) return Number(text);
    const m = /^(\d+):([0-5]?\d(?:\.\d+)?)$/.exec(text);
    return m ? Number(m[1]) * 60 + Number(m[2]) : NaN;
  }
  function fmtMin(mins) { const s = Math.round((Number(mins) || 0) * 60); return Math.floor(s / 60) + ':' + pad2(s % 60); }
  function fmtDate(iso) {
    if (!iso) return '';
    const d = new Date(String(iso).replace(' ', 'T') + (/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? '' : 'Z'));
    if (isNaN(d.getTime())) return String(iso);
    return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
  }
  function pct(made, att) { return att ? Math.round((made / att) * 100) : 0; }

  function eventLabel(ev) {
    const p = ev.payload || {};
    switch (ev.type) {
      case 'shot': return (p.points === 3 ? '3PT' : '2PT') + ' ' + (p.made ? 'made' : 'missed');
      case 'free_throw': return 'Free throw ' + (p.made ? 'made' : 'missed');
      case 'rebound': return 'Rebound';
      case 'assist': return 'Assist';
      case 'steal': return 'Steal';
      case 'block': return 'Block';
      case 'turnover': return 'Turnover';
      case 'foul': return 'Foul';
      default: return String(ev.type || 'Event');
    }
  }

  function courtDims(standard) {
    return standard === 'NBA'
      ? { L: 28.65, W: 15.24, paintL: 5.79, paintW: 4.88, ftR: 1.83, arcR: 7.24, corner: 0.91, hoopOff: 1.6 }
      : { L: 28, W: 15, paintL: 5.8, paintW: 4.9, ftR: 1.8, arcR: 6.75, corner: 0.9, hoopOff: 1.575 };
  }
  function courtSVG(opts) {
    const g = state.game || {};
    const d = courtDims(opts.standard || g.court_standard);
    const L = d.L * 10, W = d.W * 10, S = 10;
    const half = W / 2, paintW = d.paintW * S, paintL = d.paintL * S;
    const cR = d.arcR * S, dx = Math.sqrt(cR * cR - Math.pow(half - d.corner * S, 2));
    const lc = d.hoopOff * S, rc = L - d.hoopOff * S;
    const ct = d.corner * S, cb = W - ct, ftR = d.ftR * S, py = (W - paintW) / 2;
    const lines =
      '<rect x="0" y="0" width="' + L + '" height="' + W + '"/>' +
      '<path d="M' + L / 2 + ' 0 V' + W + '"/>' +
      '<circle cx="' + L / 2 + '" cy="' + half + '" r="' + 1.8 * S + '"/><circle cx="' + L / 2 + '" cy="' + half + '" r="2.4" class="cl-fill"/>' +
      '<rect x="0" y="' + py + '" width="' + paintL + '" height="' + paintW + '"/>' +
      '<rect x="' + (L - paintL) + '" y="' + py + '" width="' + paintL + '" height="' + paintW + '"/>' +
      '<circle cx="' + paintL + '" cy="' + half + '" r="' + ftR + '"/><circle cx="' + (L - paintL) + '" cy="' + half + '" r="' + ftR + '"/>' +
      '<path d="M0 ' + ct + ' H' + (lc + dx) + ' A ' + cR + ' ' + cR + ' 0 0 1 ' + (lc + dx) + ' ' + cb + ' H0"/>' +
      '<path d="M' + L + ' ' + ct + ' H' + (rc - dx) + ' A ' + cR + ' ' + cR + ' 0 0 0 ' + (rc - dx) + ' ' + cb + ' H' + L + '"/>' +
      '<circle cx="' + lc + '" cy="' + half + '" r="2.25" class="cl-hoop"/><path d="M' + 1.2 * S + ' ' + (half - 8.5) + ' V' + (half + 8.5) + '" class="cl-board"/>' +
      '<circle cx="' + rc + '" cy="' + half + '" r="2.25" class="cl-hoop"/><path d="M' + (L - 1.2 * S) + ' ' + (half - 8.5) + ' V' + (half + 8.5) + '" class="cl-board"/>';
    const homeId = g.home_team_id;
    const shots = (opts.shots || []).filter((s) => typeof s.x === 'number' && typeof s.y === 'number').map((s) => {
      const team = s.team_id === homeId ? 'home' : 'away';
      const cx = (s.x * S).toFixed(1), cy = (s.y * S).toFixed(1);
      return s.made
        ? '<circle class="shot made ' + team + '" cx="' + cx + '" cy="' + cy + '" r="4.2"/>'
        : '<circle class="shot miss ' + team + '" cx="' + cx + '" cy="' + cy + '" r="3.9"/>';
    }).join('');
    let focus = '';
    if (opts.focus) {
      const fx = (opts.focus.x * S).toFixed(1), fy = (opts.focus.y * S).toFixed(1);
      focus = '<g class="shot-focus"><circle class="focus-halo" cx="' + fx + '" cy="' + fy + '" r="11"/>' +
        (opts.focus.made
          ? '<circle class="focus-dot ' + (opts.focus.team || 'home') + '" cx="' + fx + '" cy="' + fy + '" r="4.6"/>'
          : '<circle class="focus-miss" cx="' + fx + '" cy="' + fy + '" r="4.2"/>') + '</g>';
    }
    return '<svg class="court-svg" viewBox="-5 -5 ' + (L + 10) + ' ' + (W + 10) + '" role="img" aria-label="' +
      esc(opts.label || 'Shot chart on a court') + '">' +
      '<rect class="cl-floor" x="-5" y="-5" width="' + (L + 10) + '" height="' + (W + 10) + '"/>' +
      '<g class="cl">' + lines + '</g><g class="shots">' + shots + '</g>' + focus + '</svg>';
  }

  // ---------- state ----------
  const state = {
    teams: [], games: [], thresholds: {}, view: 'games', gameId: null,
    game: null, stats: null, queue: [], events: [], analysis: null,
    tracks: [], reads: [], presets: [], selectedId: null, lastDecidedId: null,
    gamesFormOpen: false, busy: false,
  };
  let renderSeq = 0;
  let pollTimer = null;

  async function api(path, opts) {
    const init = Object.assign({}, opts || {});
    if (init.body && !(init.body instanceof FormData)) {
      init.headers = Object.assign({ 'Content-Type': 'application/json' }, init.headers || {});
    }
    let res;
    try {
      res = await fetch('/api' + path, init);
    } catch (err) {
      throw new Error('Cannot reach the HoopStats server.');
    }
    const text = await res.text();
    let data = null;
    if (text) { try { data = JSON.parse(text); } catch (err) { data = text; } }
    if (!res.ok) {
      let detail = data && data.detail ? data.detail : (res.status + ' ' + (res.statusText || 'request failed'));
      if (typeof detail !== 'string') detail = JSON.stringify(detail);
      throw new Error(detail);
    }
    return data;
  }

  function toast(msg, kind, action) {
    const root = document.getElementById('toast-root');
    if (!root) return;
    const el = document.createElement('div');
    el.className = 'toast ' + (kind || '');
    const span = document.createElement('span');
    span.textContent = msg;
    el.appendChild(span);
    if (action) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'toast-act';
      btn.dataset.act = action.act;
      if (action.id != null) btn.dataset.id = String(action.id);
      btn.textContent = action.label || 'Undo';
      el.appendChild(btn);
    }
    root.appendChild(el);
    while (root.children.length > 3) root.removeChild(root.firstChild);
    const life = action ? 6000 : 3000;
    setTimeout(() => el.classList.add('out'), life);
    setTimeout(() => { if (el.parentNode) el.parentNode.removeChild(el); }, life + 400);
  }

  // ---------- lookups ----------
  function teamOf(id) { return state.teams.find((t) => t.id === id) || null; }
  function teamName(id) { const t = teamOf(id); return t ? t.name : (id == null ? '—' : 'Team ' + id); }
  function playerInfo(id) {
    if (id == null) return null;
    for (const t of state.teams) {
      const p = (t.players || []).find((pl) => pl.id === id);
      if (p) return Object.assign({}, p, { team: t });
    }
    return null;
  }
  function currentGame() { return state.game && state.game.id === state.gameId ? state.game : null; }
  function gameSideTeam(game, side) { return teamOf(side === 'home' ? game.home_team_id : game.away_team_id); }
  function eventTeamId(ev) {
    if (ev.player_id != null) { const p = playerInfo(ev.player_id); if (p) return p.team.id; }
    return ev.team_id != null ? ev.team_id : null;
  }
  function eventSide(ev) {
    const g = currentGame();
    return g && eventTeamId(ev) === g.home_team_id ? 'home' : 'away';
  }
  function currentPending() {
    const q = state.queue || [];
    if (!q.length) return null;
    let cur = q.find((e) => e.id === state.selectedId);
    if (!cur) { cur = q[0]; state.selectedId = cur.id; }
    return cur;
  }
  function segmentFor(trackId, t) {
    const tr = state.tracks.find((x) => x.id === trackId);
    if (!tr) return null;
    const segs = tr.segments || [];
    return segs.find((s) => s.start_s <= t && t < s.end_s) || segs[segs.length - 1] || null;
  }
  function rosterOptions(selectedId) {
    const g = currentGame();
    if (!g) return '';
    const parts = [];
    for (const side of ['home', 'away']) {
      const t = gameSideTeam(g, side);
      if (!t) continue;
      parts.push('<optgroup label="' + esc(t.name) + '">' + (t.players || []).map((p) =>
        '<option value="' + p.id + '"' + (p.id === selectedId ? ' selected' : '') + '>#' + esc(p.number) + ' ' + esc(p.name) + '</option>').join('') + '</optgroup>');
    }
    return parts.join('');
  }
  function hoopDistance(x, y) {
    const d = courtDims((currentGame() || {}).court_standard);
    const hoops = [[d.hoopOff, d.W / 2], [d.L - d.hoopOff, d.W / 2]];
    return Math.min.apply(null, hoops.map((h) => Math.hypot(x - h[0], y - h[1])));
  }
  function shotPayload(ev) {
    if (!ev || ev.type !== 'shot') return null;
    const p = ev.payload || {};
    if (typeof p.x !== 'number' || typeof p.y !== 'number') return null;
    return { x: p.x, y: p.y, made: !!p.made, points: p.points, team: eventSide(ev) };
  }
  function focusFor(ev) {
    if (!ev) return null;
    if (ev.type === 'shot') return shotPayload(ev);
    if (ev.related_event_id != null) {
      const rel = state.events.find((e) => e.id === ev.related_event_id);
      return rel ? shotPayload(rel) : null;
    }
    return null;
  }

  function decidedCalls() {
    return (state.events || []).filter((e) => e.source === 'auto' && e.status !== 'pending')
      .sort((a, b) => String(b.decided_at || '').localeCompare(String(a.decided_at || '')) || b.id - a.id);
  }
  function lastDecidedTarget() {
    if (state.lastDecidedId != null) {
      const e = (state.events || []).find((x) => x.id === state.lastDecidedId && x.status !== 'pending');
      if (e) return e;
    }
    return decidedCalls()[0] || null;
  }
  function decidedList() {
    const list = decidedCalls().slice(0, 4);
    if (!list.length) return '';
    return '<div class="dd-decided" aria-label="Recently decided"><span class="dd-decidedlbl">Recently decided</span>' +
      list.map((e) => {
        const p = playerInfo(e.player_id);
        const who = p ? p.name : teamName(eventTeamId(e));
        return '<span class="dd-decideditem"><span class="dd-decidedtxt">' + esc(eventLabel(e)) + ' · ' + esc(who) +
          ' <em class="' + (e.status === 'confirmed' ? 'posted' : 'scratched') + '">' + (e.status === 'confirmed' ? 'Posted' : 'Scratched') + '</em></span>' +
          '<button type="button" class="dd-btn line small" data-act="undo-event" data-id="' + e.id + '" aria-label="Undo ' + esc(eventLabel(e)) + ' by ' + esc(who) + '">Undo</button></span>';
      }).join('') + '</div>';
  }

  // ---------- data loading ----------
  async function loadShell() {
    const [teams, games, config] = await Promise.all([api('/teams'), api('/games'), api('/config')]);
    state.teams = teams || [];
    state.games = games || [];
    state.thresholds = (config && config.thresholds) || {};
  }
  async function loadGame(id) {
    const game = await api('/games/' + id);
    const [stats, queue, events, analysis, tracks, reads, presets] = await Promise.all([
      api('/games/' + id + '/stats'), api('/games/' + id + '/review'), api('/games/' + id + '/events'),
      api('/games/' + id + '/analysis'), api('/games/' + id + '/tracks'), api('/games/' + id + '/jersey-reads'),
      api('/presets'),
    ]);
    if (state.gameId !== id) { state.selectedId = null; state.lastDecidedId = null; }
    state.gameId = id;
    state.game = game; state.stats = stats; state.queue = queue || []; state.events = events || [];
    state.analysis = analysis; state.tracks = tracks || []; state.reads = reads || []; state.presets = presets || [];
  }
  async function refreshGame() {
    const id = state.gameId;
    if (!id) return;
    const [game, stats, queue, events, tracks, reads, analysis, presets] = await Promise.all([
      api('/games/' + id), api('/games/' + id + '/stats'), api('/games/' + id + '/review'), api('/games/' + id + '/events'),
      api('/games/' + id + '/tracks'), api('/games/' + id + '/jersey-reads'), api('/games/' + id + '/analysis'), api('/presets'),
    ]);
    state.game = game; state.stats = stats; state.queue = queue || []; state.events = events || [];
    state.tracks = tracks || []; state.reads = reads || []; state.analysis = analysis; state.presets = presets || [];
  }

  function parseHash() {
    const h = String(location.hash || '').replace(/^#/, '');
    const m = /^\/g\/(\d+)\/(review|stats|setup)$/.exec(h);
    if (m) return { gameId: Number(m[1]), view: m[2] };
    if (h === '/games') return { gameId: null, view: 'games' };
    return null;
  }

  // ---------- shell ----------
  const NAV = [
    ['review', 'Review', 'film'],
    ['stats', 'Stats', 'chart'],
    ['setup', 'Setup', 'sliders'],
    ['games', 'Games', 'list'],
  ];
  function navHref(view, gid) {
    if (view === 'games') return '#/games';
    return gid ? '#/g/' + gid + '/' + view : '#/games';
  }
  function shell(view, content) {
    const g = currentGame();
    const gid = g ? g.id : null;
    const pend = g && state.stats ? state.stats.pending_count : 0;
    const links = NAV.map(([key, label, ic]) => {
      const on = (view === 'games' && key === 'games') || (view === key && gid);
      const badge = key === 'review' && pend ? '<span class="dd-snavbadge">' + pend + '</span>' : '';
      return '<a class="dd-snavlink' + (on ? ' on' : '') + '" href="' + navHref(key, gid) + '"' + (on ? ' aria-current="page"' : '') + '>' + icon(ic) + '<span>' + label + '</span>' + badge + '</a>';
    }).join('');
    const toplinks = NAV.map(([key, label, ic]) => {
      const on = (view === 'games' && key === 'games') || (view === key && gid);
      return '<a class="dd-navlink' + (on ? ' on' : '') + '" href="' + navHref(key, gid) + '"' + (on ? ' aria-current="page"' : '') + '>' + icon(ic) + label + '</a>';
    }).join('');
    let gcard = '';
    if (g) {
      const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
      gcard = '<div class="dd-sidefoot"><div class="dd-gamecard"><div><b>' + esc(g.title) + '</b>' +
        '<span>' + esc(home ? home.name : 'Home') + ' vs ' + esc(away ? away.name : 'Away') + '</span>' +
        '<span>' + esc(fmtDate(g.created_at)) + ' · ' + esc(g.court_standard) + '</span></div></div></div>';
    }
    return '<div class="dd" data-view="' + view + '"><div class="dd-shell">' +
      '<aside class="dd-side" aria-label="Workspace">' +
        '<a class="dd-sbrand" href="#/games" aria-label="HoopStats, go to games"><span class="dd-slogo" aria-hidden="true">' + icon('court') + '</span><span class="dd-sword">HoopStats</span></a>' +
        '<nav class="dd-snav" aria-label="Primary">' + links + '</nav>' + gcard +
      '</aside>' +
      '<div class="dd-content">' +
        '<header class="dd-top"><div class="dd-topin">' +
          '<a class="dd-brand" href="#/games" aria-label="HoopStats, go to games"><span class="dd-word">HoopStats</span><span class="dd-dot" aria-hidden="true"></span></a>' +
          '<nav class="dd-nav" aria-label="Primary">' + toplinks + '</nav>' +
        '</div></header>' +
        '<main id="main" class="dd-main" tabindex="-1">' + content + '</main>' +
      '</div>' +
    '</div></div>';
  }

  // ---------- review view ----------
  function queueRow(cur) {
    if (!state.queue.length) return '';
    return '<div class="dd-queue" aria-label="Open calls">' + state.queue.map((q) => {
      const on = cur && q.id === cur.id;
      const p = playerInfo(q.player_id);
      const who = p ? p.name : teamName(eventTeamId(q));
      const clock = fmtTime(q.start_s);
      const conf = typeof q.confidence === 'number' ? '<b>' + q.confidence.toFixed(2) + '</b>' : '';
      return '<button type="button" class="dd-qcard' + (on ? ' on' : '') + '" data-act="select-call" data-id="' + q.id + '"' + (on ? ' aria-current="true"' : '') + '>' +
        '<span class="dd-qtop"><span>' + clock + '</span>' + conf + '</span>' +
        '<b>' + esc(eventLabel(q)) + '</b><small>' + esc(who) + '</small></button>';
    }).join('') + '</div>';
  }

  function reviewEvidence(cur) {
    const g = currentGame();
    const p = playerInfo(cur.player_id);
    const team = teamOf(eventTeamId(cur));
    const conf = typeof cur.confidence === 'number' ? cur.confidence : null;
    const threshold = conf != null ? Number(state.thresholds[cur.type] != null ? state.thresholds[cur.type] : 0.85) : null;
    const below = conf != null && threshold != null && conf < threshold;
    const focus = focusFor(cur);
    const facts = [];
    facts.push('Flagged at ' + fmtTime(cur.start_s));
    if (cur.period) facts.push('Period ' + cur.period);
    const shot = shotPayload(cur);
    if (shot) facts.push(hoopDistance(shot.x, shot.y).toFixed(2) + ' m from the hoop');
    else if (focus) facts.push('Linked shot ' + hoopDistance(focus.x, focus.y).toFixed(2) + ' m from the hoop');
    if (cur.detector) facts.push('Detector ' + cur.detector + (cur.detector_version ? ' v' + cur.detector_version : ''));
    const rel = cur.related_event_id != null ? state.events.find((e) => e.id === cur.related_event_id) : null;
    let linked = '';
    if (rel) {
      const rp = playerInfo(rel.player_id);
      linked = '<p class="dd-linked">Linked to the ' + esc(eventLabel(rel)) + (rp ? ' by ' + esc(rp.name) : (rel.team_id ? ' (' + esc(teamName(rel.team_id)) + ')' : '')) + '.</p>';
    }
    let note = '';
    if (conf != null) {
      note = 'Proposed by ' + (cur.detector ? 'the <b>' + esc(cur.detector) + '</b> detector' : 'the pipeline') + ' at <b>' + conf.toFixed(2) + '</b> confidence' +
        (below ? ', below the ' + threshold.toFixed(2) + ' auto line for ' + esc(cur.type.replace('_', ' ')) + ' calls.' : '. It is still open' + (cur.player_id == null ? ' because no player is resolved yet.' : '.'));
      if (!below && cur.player_id == null) note += ' It has no player resolved yet.';
    } else {
      note = 'Waiting in the review queue.';
    }
    const factsHtml = facts.map((f) => '<li>' + icon('check') + '<span>' + esc(f) + '</span></li>').join('');

    const idx = state.queue.findIndex((q) => q.id === cur.id) + 1;
    let gauge = '';
    if (conf != null) {
      const pctV = Math.round(conf * 100), th = Math.round(threshold * 100), gap = Math.max(0, th - pctV);
      gauge = '<div class="dd-gaugebox">' +
        '<div class="dd-gaugelabels"><span class="dd-gaugelabel">Confidence</span><b>' + conf.toFixed(2) + '</b><span class="dd-gaugesub">' + (below ? 'below the ' + threshold.toFixed(2) + ' auto line' : 'above the ' + threshold.toFixed(2) + ' auto line') + '</span></div>' +
        '<div class="dd-gauge" role="img" aria-label="Confidence ' + conf.toFixed(2) + ' out of 1. Auto-confirm line at ' + threshold.toFixed(2) + '">' +
          '<div class="dd-gaugetrack">' +
            '<span class="dd-gaugefill" style="width:' + pctV + '%"></span>' +
            (gap > 0 ? '<span class="dd-gaugegap" style="left:' + pctV + '%;width:' + gap + '%"></span>' : '') +
            '<span class="dd-gaugeneedle" style="left:' + th + '%"></span>' +
          '</div>' +
          '<span class="dd-gaugemark" style="left:' + th + '%">auto ' + threshold.toFixed(2) + '</span>' +
        '</div></div>';
    }

    const identity = cur.player_id == null
      ? '<div class="dd-sidesec"><div class="dd-sechead"><h3>Who is this?</h3><span>Auto call without a player</span></div>' +
          '<div class="dd-identity"><select class="dd-select" data-change="assign-player" aria-label="Assign a player to this call"><option value="">Assign player…</option>' + rosterOptions(null) + '</select>' +
          '<small>Assigning the track segment resolves this call and every other auto call on the same stretch of video.</small></div></div>'
      : '<div class="dd-sidesec"><div class="dd-sechead"><h3>Identity</h3><span>Resolved automatically</span></div>' +
          '<div class="dd-identity"><small>Tracked as <strong>' + esc(p ? p.name : 'player #' + cur.player_id) + '</strong>' + (cur.track_id != null ? ' on track #' + cur.track_id : '') + '. Change it on the Setup screen.</small></div></div>';

    const manualKinds = [['ft_made', 'FT made'], ['ft_miss', 'FT miss'], ['rebound', 'Rebound'], ['steal', 'Steal'], ['block', 'Block'], ['turnover', 'Turnover'], ['foul', 'Foul']];
    const canManual = !!p || (eventTeamId(cur) != null);
    const tags = manualKinds.map(([k, label]) =>
      '<button type="button" class="dd-tag" data-act="manual" data-kind="' + k + '"' + (canManual ? '' : ' disabled') + ' aria-label="Add ' + esc(label) + (p ? ' for ' + esc(p.name) : '') + '">' + esc(label) + '<span aria-hidden="true">+</span></button>').join('');

    const side = '<aside class="dd-evidence" aria-label="Call details">' +
      '<div class="dd-sidehead"><h2><i class="dd-sdot" aria-hidden="true"></i>Details</h2><span>Call ' + idx + ' of ' + state.queue.length + '</span></div>' +
      '<div class="dd-sidesec"><div class="dd-sechead"><h3>Why it surfaced</h3><span>' + (cur.detector ? esc(cur.detector + (cur.detector_version ? ' v' + cur.detector_version : '')) : 'review queue') + '</span></div>' +
        '<ul class="dd-facts">' + factsHtml + '</ul><p class="dd-note">' + note + '</p>' + linked + '</div>' +
      '<div class="dd-sidesec"><div class="dd-sechead"><h3>Shot location</h3><span>' + (focus ? 'Outlined spot is this release' : 'No release point') + '</span></div>' +
        '<div class="dd-court">' + courtSVG({ shots: state.stats ? state.stats.shots : [], focus: focus, label: focus ? 'Shot chart with this release outlined' : 'Shot chart of confirmed shots' }) + '</div>' +
        '<p class="dd-courtcap">' + (focus ? 'Filled dots are makes, rings are misses. The outlined spot is where this call was projected.' : 'Confirmed shots so far. This call has no court spot.') + '</p></div>' +
      identity +
      '<div class="dd-sidesec"><div class="dd-sechead"><h3>Add by hand' + (p ? ' <span>for ' + esc(p.name) + '</span>' : '') + '</h3></div>' +
        (canManual ? '' : '<p class="dd-note">Assign a player or team first.</p>') +
        '<div class="dd-tags">' + tags + '</div></div>' +
    '</aside>';

    return { side: side, gauge: gauge };
  }

  function reviewView() {
    const g = currentGame();
    if (!g) return '<div class="dd-page"><div class="dd-empty"><h1>No game selected.</h1><p>Create a game and upload a video to start reviewing calls.</p><div class="dd-emptybtns"><a class="dd-btn ink" href="#/games">Open games</a></div></div></div>';
    const cur = currentPending();
    if (!cur) {
      return '<div class="dd-flow">' +
        '<section class="dd-empty"><span class="dd-emptyic" aria-hidden="true">' + icon('check') + '</span>' +
          '<h1>All caught up.</h1><p>Every pending call for ' + esc(g.title) + ' has been posted or scratched, and the box score already reflects each decision.</p>' +
          '<div class="dd-emptybtns"><a class="dd-btn ink" href="#/g/' + g.id + '/stats">Open box score</a><a class="dd-btn line" href="#/g/' + g.id + '/setup">Setup</a><a class="dd-btn line" href="#/games">All games</a></div></section>' +
        decidedList() +
      '</div>';
    }
    const p = playerInfo(cur.player_id);
    const team = teamOf(eventTeamId(cur));
    const idx = state.queue.findIndex((q) => q.id === cur.id) + 1;
    const stats = state.stats || { pending_count: state.queue.length, teams: {} };
    const scoreHome = stats.teams && stats.teams.home ? stats.teams.home.pts : 0;
    const scoreAway = stats.teams && stats.teams.away ? stats.teams.away.pts : 0;
    const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
    const ev = reviewEvidence(cur);
    const title = eventLabel(cur) + (p ? ' <span>by ' + esc(p.name) + '</span>' : (team ? ' <span>· ' + esc(team.name) + '</span>' : ' <span>· player needed</span>'));
    const sub = p ? esc(team ? team.name : '') + ' · #' + esc(p.number) : (team ? esc(team.name) + ' · player unassigned' : 'Team not assigned yet');
    const clock = fmtTime(cur.start_s);
    let frame;
    if (g.video_path) {
      frame = '<video class="dd-video" controls preload="metadata" playsinline src="/api/games/' + g.id + '/video" aria-label="Game footage near ' + clock + '"></video>' +
        '<span class="dd-fchip">' + clock + '</span>';
    } else {
      frame = '<div class="dd-novideo">' + icon('film') + '<b>No video uploaded</b><span>Upload the game film on the Setup screen to review calls against the footage.</span><a href="#/g/' + g.id + '/setup">Open Setup</a></div>';
    }
    return '<div class="dd-desk">' +
      '<div class="dd-left">' +
        '<div class="dd-meta"><span class="dd-metaplain"><span>' + clock + '</span><span class="dd-metasep" aria-hidden="true"></span><span>Call ' + idx + ' of ' + state.queue.length + '</span></span>' +
          '<span class="dd-metascore" aria-label="Score: ' + esc(home ? home.name : 'Home') + ' ' + scoreHome + ', ' + esc(away ? away.name : 'Away') + ' ' + scoreAway + '">' + esc((home ? home.name : 'Home').slice(0, 3).toUpperCase()) + ' <b>' + scoreHome + '</b><i>–</i><b>' + scoreAway + '</b> ' + esc((away ? away.name : 'Away').slice(0, 3).toUpperCase()) + '</span></div>' +
        '<h1 class="dd-title">' + title + '</h1>' +
        '<p class="dd-sub">' + sub + '</p>' +
        '<div class="dd-frame">' + frame + '</div>' +
        '<div class="dd-callrow">' + ev.gauge +
          '<div class="dd-actions">' +
            '<button type="button" class="dd-btn line" data-act="decide" data-decision="reject">' + icon('x') + 'Scratch</button>' +
            '<button type="button" class="dd-btn ink" data-act="decide" data-decision="confirm">' + icon('check') + 'Confirm</button>' +
          '</div>' +
        '</div>' +
        queueRow(cur) +
        decidedList() +
        '<p class="dd-keys"><kbd>C</kbd> confirm · <kbd>R</kbd> reject · <kbd>N</kbd>/<kbd>P</kbd> step · <kbd>Z</kbd> undo</p>' +
      '</div>' + ev.side +
    '</div>';
  }

  // ---------- stats view ----------
  function statsView() {
    const g = currentGame();
    const st = state.stats;
    if (!g || !st) return '<div class="dd-page"><h1 class="dd-sr">Stats</h1><p class="dd-emptyline">No stats yet.</p></div>';
    const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
    const homeName = home ? home.name : 'Home', awayName = away ? away.name : 'Away';
    const abbr = (name) => name.replace(/[^A-Za-z0-9]/g, '').slice(0, 3).toUpperCase() || 'TM';
    const rowsFor = (teamId, side) => {
      const rows = st.players.filter((r) => r.team_id === teamId);
      const top = rows.reduce((m, r) => Math.max(m, r.pts), 0);
      return rows.map((r) => '<tr>' +
        '<td><span class="dd-pl"><i class="' + side + '" aria-hidden="true">' + esc(r.number) + '</i><b>' + esc(r.name) + '</b></span></td>' +
        '<td>' + fmtMin(r.minutes) + '</td><td class="' + (r.pts === top && top > 0 ? 'lead' : '') + '">' + r.pts + '</td>' +
        '<td>' + r.fgm + '/' + r.fga + '</td><td>' + r.tpm + '/' + r.tpa + '</td><td>' + r.ftm + '/' + r.fta + '</td>' +
        '<td>' + r.reb + '</td><td>' + r.ast + '</td><td>' + r.stl + '</td><td>' + r.blk + '</td><td>' + r.tov + '</td><td>' + r.pf + '</td></tr>').join('');
    };
    const teamRow = (teamId, side) => {
      const t = teamOf(teamId); const tot = st.teams[side];
      const rows = st.players.filter((r) => r.team_id === teamId);
      return '<tr class="dd-teamrow"><td colspan="12"><div class="dd-teamline"><span class="dd-teamtl ' + side + '"><i aria-hidden="true"></i>' + esc(t ? t.name : tot.name) + '</span>' +
        '<span class="dd-teamsum">' + tot.pts + ' pts · FG ' + tot.fgm + '/' + tot.fga + ' · REB ' + tot.reb + ' · AST ' + tot.ast + '</span></div></td></tr>' +
        (rows.length ? rowsFor(teamId, side) : '<tr><td colspan="12"><span class="dd-emptyline">No players on this roster yet.</span></td></tr>');
    };
    const leader = (teamId, side) => {
      const rows = st.players.filter((r) => r.team_id === teamId).sort((a, b) => b.pts - a.pts);
      return rows[0] && rows[0].pts > 0 ? esc(rows[0].name) + ' · ' + rows[0].pts + ' pts' : 'No confirmed scoring yet';
    };
    const spl = [
      ['FG%', pct(st.teams.home.fgm, st.teams.home.fga), pct(st.teams.away.fgm, st.teams.away.fga), true],
      ['3PT%', pct(st.teams.home.tpm, st.teams.home.tpa), pct(st.teams.away.tpm, st.teams.away.tpa), true],
      ['Rebounds', st.teams.home.reb, st.teams.away.reb, false],
      ['Assists', st.teams.home.ast, st.teams.away.ast, false],
      ['Turnovers', st.teams.home.tov, st.teams.away.tov, false],
    ].map(([label, hv, av, isPct]) => {
      const max = Math.max(hv, av, 1);
      return '<div class="dd-split"><span class="dd-splitlbl">' + label + '</span><b class="dd-splitv">' + hv + (isPct ? '%' : '') + '</b>' +
        '<span class="dd-splittrack home"><i style="transform:scaleX(' + (hv / max).toFixed(3) + ')"></i></span>' +
        '<span class="dd-splittrack away"><i style="transform:scaleX(' + (av / max).toFixed(3) + ')"></i></span>' +
        '<b class="dd-splitv right">' + av + (isPct ? '%' : '') + '</b></div>';
    }).join('');
    const pend = st.pending_count || 0;
    const totalShots = st.shots.length;
    const periods = g.periods && g.periods.length ? g.periods.length + ' periods' : g.court_standard + ' court';
    return '<div class="dd-page">' +
      '<div class="dd-pagehead"><div><h1>Box score</h1><p>Every number comes from confirmed events only. ' + esc(g.title) + '.</p></div>' +
        (pend ? '<a class="dd-btn ink small" href="#/g/' + g.id + '/review">Review ' + pend + ' open</a>' : '<a class="dd-btn line small" href="#/g/' + g.id + '/review">Back to review</a>') + '</div>' +
      '<section class="dd-scorehero" aria-label="Score">' +
        '<div class="dd-hteam"><span class="dd-hbadge home">' + esc(abbr(homeName)) + '</span><div><h2>' + esc(homeName) + '</h2><small>' + leader(g.home_team_id, 'home') + '</small></div></div>' +
        '<div class="dd-hscore"><b>' + st.teams.home.pts + '</b><i>–</i><b>' + st.teams.away.pts + '</b><span>Confirmed events only · ' + esc(periods) + '</span></div>' +
        '<div class="dd-hteam away"><span class="dd-hbadge away">' + esc(abbr(awayName)) + '</span><div><h2>' + esc(awayName) + '</h2><small>' + leader(g.away_team_id, 'away') + '</small></div></div>' +
      '</section>' +
      '<div class="dd-statgrid">' +
        '<section class="dd-card" aria-label="Player box score"><div class="dd-cardhead"><h2>Players</h2><span>' + st.players.length + ' player' + (st.players.length === 1 ? '' : 's') + '</span></div>' +
          '<div class="dd-tablewrap"><table class="dd-bs"><thead><tr><th>Player</th><th>MIN</th><th>PTS</th><th>FG</th><th>3PT</th><th>FT</th><th>REB</th><th>AST</th><th>STL</th><th>BLK</th><th>TOV</th><th>PF</th></tr></thead>' +
          '<tbody>' + teamRow(g.home_team_id, 'home') + teamRow(g.away_team_id, 'away') + '</tbody></table></div></section>' +
        '<div class="dd-statsside">' +
          '<section class="dd-card" aria-label="Shot chart"><div class="dd-cardhead"><h2>Shot chart</h2><span>' + totalShots + ' spot' + (totalShots === 1 ? '' : 's') + '</span></div>' +
            '<div class="dd-chart">' + courtSVG({ shots: st.shots, standard: g.court_standard, label: 'Shot chart: ' + homeName + ' versus ' + awayName }) + '</div>' +
            '<p class="dd-legend"><span><i class="dot home"></i>' + esc(homeName) + '</span><span><i class="dot away"></i>' + esc(awayName) + '</span><span><i class="ring"></i>Miss</span></p></section>' +
          '<section class="dd-card" aria-label="Team comparison"><div class="dd-cardhead"><h2>Team comparison</h2><span>' + esc(homeName) + ' vs ' + esc(awayName) + '</span></div>' +
            '<div class="dd-splits">' + spl + '</div>' +
            (pend ? '<p class="dd-pending">' + pend + ' pending call' + (pend === 1 ? ' is' : 's are') + ' not in these numbers yet. <a class="dd-textbtn" href="#/g/' + g.id + '/review">Review now</a></p>' : '') +
          '</section>' +
        '</div>' +
      '</div></div>';
  }

  // ---------- setup view ----------
  function analysisCard() {
    const g = currentGame();
    const a = state.analysis || { status: 'idle' };
    const active = a.status === 'queued' || a.status === 'running';
    const labels = { idle: 'Not started', queued: 'Queued', running: 'Running', done: 'Complete', failed: 'Failed' };
    const cls = a.status === 'done' ? 'ok' : a.status === 'failed' ? 'bad' : active ? 'warn' : '';
    const prog = active || a.status === 'done' ? Math.max(0, Math.min(1, a.status === 'done' ? 1 : (a.progress || 0))) : 0;
    const caps = g.capabilities && Object.keys(g.capabilities).length ? g.capabilities : null;
    let capsHtml = '';
    if (caps) {
      const items = [];
      if (caps.calibration) items.push(['Calibration', (caps.calibration.source || 'none') + (typeof caps.calibration.quality === 'number' ? ' · quality ' + caps.calibration.quality.toFixed(2) : '')]);
      if (typeof caps.camera_moved === 'boolean') items.push(['Camera', caps.camera_moved ? 'Moved during film — auto detectors disabled' : 'Static']);
      if (typeof caps.hoop_visible === 'boolean') items.push(['Hoops', caps.hoop_visible ? 'Visible' : 'Not detected']);
      if (caps.tracking) items.push(['Tracking', caps.tracking.player_tracks + ' player tracks · ball ' + (caps.tracking.ball_detected ? 'tracked' : 'not tracked') + (caps.tracking.far_players_small ? ' · far players small' : '')]);
      if (caps.jersey_ocr !== undefined) items.push(['Jersey OCR', caps.jersey_ocr ? 'Available' : 'Unavailable']);
      if (caps.detectors) items.push(['Detectors', Object.keys(caps.detectors).filter((k) => caps.detectors[k]).join(', ') || 'none']);
      if (caps.manual_only && caps.manual_only.length) items.push(['Always by hand', caps.manual_only.map((t) => t.replace('_', ' ')).join(', ')]);
      capsHtml = '<ul class="dd-caps">' + items.map(([k, v]) => '<li><b>' + esc(k) + '</b><span>' + esc(v) + '</span></li>').join('') + '</ul>';
    }
    let action;
    if (active) action = '<button type="button" class="dd-btn ink small" disabled>Analyzing…</button>';
    else if (!g.video_path) action = '<span class="dd-formnote">Upload a video below, then start the analysis.</span>';
    else if (a.status === 'done') action = '<button type="button" class="dd-btn line small" data-act="analysis-restart">' + icon('refresh') + 'Run analysis again</button>';
    else action = '<button type="button" class="dd-btn ink small" data-act="analysis-start">' + icon('play') + (a.status === 'failed' ? 'Retry analysis' : 'Start analysis') + '</button>';
    return '<section class="dd-card" aria-label="Video analysis">' +
      '<div class="dd-cardhead"><h2>Analysis</h2><span>' + esc(a.kind === 'redetect' ? 'Re-derive from tracking' : 'Tracking, identity, detection') + '</span></div>' +
      '<div class="dd-cardbody"><div class="dd-runstate"><span class="dd-pill ' + cls + '">' + esc(labels[a.status] || a.status) + '</span>' +
        (active ? '<span class="dd-formnote">' + esc(a.stage || 'queued') + ' · ' + Math.round((a.progress || 0) * 100) + '%</span>' : '') + '</div>' +
        (prog ? '<div class="dd-prog" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + Math.round(prog * 100) + '"><i style="transform:scaleX(' + prog.toFixed(3) + ')"></i></div>' : '') +
        (a.error ? '<p class="dd-anaerr">' + esc(a.error) + '</p>' : '') +
      '</div>' + capsHtml +
      '<div class="dd-cardfoot">' + action + '<span class="dd-formnote">Runs the detectors on the uploaded video and fills the review queue.</span></div>' +
    '</section>';
  }

  function periodsDefault() {
    return [1, 2, 3, 4].map((q) => ({ label: 'Q' + q, start_s: (q - 1) * 600, end_s: q * 600 }));
  }
  function periodRows(periods) {
    return periods.map((p) => '<div class="dd-prow">' +
      '<input data-p="label" aria-label="Period label" placeholder="Q1" value="' + esc(p.label) + '">' +
      '<input data-p="start" aria-label="Period start time" placeholder="0:00" value="' + fmtTime(p.start_s) + '">' +
      '<input data-p="end" aria-label="Period end time" placeholder="10:00" value="' + fmtTime(p.end_s) + '">' +
      '<button type="button" class="dd-iconbtn" data-act="period-del" aria-label="Remove period">' + icon('x') + '</button></div>').join('');
  }

  function videoCard() {
    const g = currentGame();
    const periods = g.periods && g.periods.length ? g.periods : periodsDefault();
    const fileName = g.video_path ? g.video_path.split('/').pop() : null;
    const stdOptions = ['FIBA', 'NBA'].map((s) => '<option value="' + s + '"' + (g.court_standard === s ? ' selected' : '') + '>' + s + (s === 'FIBA' ? ' · 28 × 15 m' : ' · 28.65 × 15.24 m') + '</option>').join('');
    const pOptions = ['FIBA', 'NBA'].map((s) => '<option value="' + s + '"' + (g.court_standard === s ? ' selected' : '') + '>' + (s === 'FIBA' ? 'FIBA' : 'NBA') + '</option>').join('');
    return '<section class="dd-card" aria-label="Video and periods">' +
      '<div class="dd-cardhead"><h2>Video &amp; game</h2><span>' + (g.duration_s ? fmtTime(g.duration_s) + ' · ' + g.fps + ' fps' : 'No video metadata yet') + '</span></div>' +
      '<div class="dd-cardbody">' +
        '<p><strong>' + (fileName ? esc(fileName) : 'No video uploaded') + '</strong>' + (fileName && g.duration_s ? ' · ' + fmtTime(g.duration_s) : '') + '</p>' +
        '<form class="dd-inline" data-form="upload-video" style="margin-top:8px">' +
          '<input class="dd-file" type="file" name="file" accept="video/*" required aria-label="Video file">' +
          '<button class="dd-btn line small" type="submit">' + icon('upload') + (fileName ? 'Replace video' : 'Upload video') + '</button>' +
        '</form>' +
        '<form class="dd-inline" data-form="court-standard" style="margin-top:12px">' +
          '<label class="dd-formnote" for="courtSel">Court standard</label>' +
          '<select id="courtSel" name="court_standard" class="dd-select" aria-label="Court standard">' + stdOptions + '</select>' +
          '<button class="dd-btn line small" type="submit">Save court</button>' +
        '</form>' +
        '<p class="dd-formnote" style="margin-top:4px">Changing the court standard clears calibration and re-derives pending calls.</p>' +
        '<h3 class="dd-subhead">Periods</h3>' +
        '<form data-form="periods">' +
          '<div class="dd-periods">' + periodRows(periods) + '</div>' +
          '<div class="dd-checkrow" style="margin-top:8px">' +
            '<button type="button" class="dd-btn line small" data-act="period-add">' + icon('plus') + 'Add period</button>' +
            '<button type="submit" class="dd-btn ink small">Save periods</button>' +
          '</div>' +
          '<p class="dd-formnote" style="margin-top:6px">Times are m:ss from the start of the video. Periods label each call and drive the minutes calculation.</p>' +
        '</form>' +
      '</div></section>';
  }

  function calibrationCard() {
    const g = currentGame();
    const cal = g.calibration;
    const capsCal = g.capabilities && g.capabilities.calibration ? g.capabilities.calibration : null;
    const source = cal ? cal.source : 'none';
    const quality = cal && typeof cal.quality === 'number' ? cal.quality : (capsCal && typeof capsCal.quality === 'number' ? capsCal.quality : null);
    const labels = { none: 'Not calibrated', auto: 'Detected automatically', preset: 'Saved preset', manual: 'Manual corners' };
    const desc = source === 'auto' ? 'Detected from the footage when analysis ran.'
      : source === 'preset' ? 'Applied from a saved camera preset.'
      : source === 'manual' ? 'Set by hand for this game.'
      : 'Nothing yet — analysis detects the court automatically when it can.';
    const presets = state.presets.filter((p) => p.court_standard === g.court_standard);
    const presetForm = presets.length
      ? '<form class="dd-inline" data-form="apply-preset">' +
          '<select class="dd-select" name="preset_id" aria-label="Saved preset">' + presets.map((p) => '<option value="' + p.id + '"' + (g.camera_preset_id === p.id ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('') + '</select>' +
          '<button class="dd-btn line small" type="submit">Apply preset</button></form>'
      : '<p class="dd-formnote">No saved presets for a ' + esc(g.court_standard) + ' court yet.</p>';
    const saveForm = cal && Array.isArray(cal.points) && cal.points.length >= 4
      ? '<form class="dd-inline" data-form="save-preset" style="margin-top:8px">' +
          '<input type="text" name="name" placeholder="Preset name, e.g. Tripod A" aria-label="Preset name" required style="flex:1 1 150px">' +
          '<button class="dd-btn line small" type="submit">Save as preset</button></form>'
      : '';
    return '<section class="dd-card" aria-label="Camera calibration">' +
      '<div class="dd-cardhead"><h2>Calibration</h2><span>' + esc(g.court_standard) + ' court</span></div>' +
      '<div class="dd-cardbody">' +
        '<div class="dd-checkrow"><span class="dd-pill ' + (cal ? 'ok' : '') + '">' + esc(labels[source] || source) + '</span>' +
          (quality != null ? '<span class="dd-formnote">quality ' + quality.toFixed(2) + '</span>' : '') + '</div>' +
        '<p style="margin-top:6px">' + desc + '</p>' +
        (cal ? '<p>' + cal.points.length + ' court points mapped' + (cal.preset_id ? ' · preset #' + cal.preset_id : '') + '.</p>' : '') +
      '</div>' +
      '<div class="dd-cardbody" style="padding-top:0">' +
        '<h3 class="dd-subhead">Saved presets · ' + esc(g.court_standard) + '</h3>' + presetForm + saveForm +
      '</div></section>';
  }

  function identityCard() {
    const g = currentGame();
    const playerTracks = state.tracks.filter((t) => t.kind === 'player');
    const readsBy = {};
    for (const r of state.reads) (readsBy[r.track_id] = readsBy[r.track_id] || []).push(r);
    let body;
    if (!playerTracks.length) {
      body = '<p class="dd-emptyline">No player tracks yet. Run the analysis to create tracks, then assign the ones without a confident identity.</p>';
    } else {
      body = playerTracks.map((t) => {
        const reads = (readsBy[t.id] || []).slice(0, 3);
        const readText = reads.length ? ' · jersey reads ' + reads.map((r) => '#' + esc(r.number) + ' (' + r.confidence.toFixed(2) + ')').join(', ') : '';
        const segs = t.segments.map((s) => '<div class="dd-segrow">' +
          '<div class="dd-segmain"><b>' + fmtTime(s.start_s) + '–' + fmtTime(s.end_s) + '</b><small>Track #' + t.id + ' · ' + esc(t.team_id != null ? teamName(t.team_id) : 'team unknown') + readText + '</small></div>' +
          '<select class="dd-select" data-change="segment-player" data-segment="' + s.id + '" aria-label="Player for track ' + t.id + ' from ' + fmtTime(s.start_s) + ' to ' + fmtTime(s.end_s) + '">' +
            '<option value="">Unassigned</option>' + rosterOptions(s.player_id) + '</select></div>').join('');
        return segs;
      }).join('');
    }
    const n = playerTracks.length;
    return '<section class="dd-card" aria-label="Player identity">' +
      '<div class="dd-cardhead"><h2>Identity</h2><span>' + n + ' player track' + (n === 1 ? '' : 's') + '</span></div>' +
      '<div class="dd-cardbody">' + body + '</div>' +
      '<div class="dd-cardfoot"><span class="dd-formnote">Assigning a segment links every automatic call on that stretch of video to the player; confirmed events move with it.</span></div>' +
    '</section>';
  }

  function setupView() {
    const g = currentGame();
    if (!g) return '<div class="dd-page"><h1 class="dd-sr">Setup</h1><p class="dd-emptyline">No game selected.</p></div>';
    const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
    const pend = state.stats ? state.stats.pending_count : 0;
    return '<div class="dd-page">' +
      '<div class="dd-pagehead"><div><h1>Setup</h1><p>' + esc(g.title) + ' · ' + esc(g.court_standard) + ' court · ' + esc(home ? home.name : 'Home') + ' vs ' + esc(away ? away.name : 'Away') + '</p></div>' +
        '<a class="dd-btn line small" href="#/g/' + g.id + '/review">Back to review' + (pend ? ' · ' + pend + ' open' : '') + '</a></div>' +
      '<div class="dd-setup">' +
        '<div class="dd-setupcol">' + analysisCard() + videoCard() + '</div>' +
        '<div class="dd-setupcol">' + calibrationCard() + identityCard() + '</div>' +
      '</div></div>';
  }

  // ---------- games view ----------
  function gameBadge(g) {
    const map = {
      created: ['setup', 'Setup needed'],
      uploaded: ['setup', 'Video uploaded'],
      processing: ['processing', 'Analyzing'],
      ready: ['ready', 'Ready to review'],
      failed: ['failed', 'Analysis failed'],
    };
    return map[g.status] || ['setup', g.status];
  }
  function newGameForm() {
    const opts = state.teams.map((t) => '<option value="' + t.id + '">' + esc(t.name) + '</option>').join('');
    if (state.teams.length < 2) {
      return '<form class="dd-form dd-newgame" data-form="new-game"><p class="dd-formnote">Add at least two teams first, then create a game here.</p>' +
        '<div><button class="dd-btn line small" type="button" data-act="new-game-toggle">Close</button></div></form>';
    }
    return '<form class="dd-form dd-newgame" data-form="new-game">' +
      '<label class="dd-field"><span>Game title</span><input name="title" required placeholder="e.g. Harbor City vs Northside" autocomplete="off"></label>' +
      '<div class="dd-formrow">' +
        '<label class="dd-field"><span>Home team</span><select name="home" required>' + opts + '</select></label>' +
        '<label class="dd-field"><span>Away team</span><select name="away" required>' + state.teams.map((t, i) => '<option value="' + t.id + '"' + (i === 1 ? ' selected' : '') + '>' + esc(t.name) + '</option>').join('') + '</select></label>' +
        '<label class="dd-field"><span>Court</span><select name="court"><option value="FIBA">FIBA · 28 × 15 m</option><option value="NBA">NBA · 28.65 × 15.24 m</option></select></label>' +
      '</div>' +
      '<div class="dd-checkrow"><button class="dd-btn ink small" type="submit">' + icon('plus') + 'Create game</button>' +
        '<button class="dd-btn line small" type="button" data-act="new-game-toggle">Cancel</button></div>' +
      '<p class="dd-formnote">Next you\'ll upload the video, set periods and start the analysis on the Setup screen.</p>' +
    '</form>';
  }
  function gamesView() {
    const games = state.games.slice().sort((a, b) => b.id - a.id);
    const list = games.length ? games.map((g) => {
      const home = teamOf(g.home_team_id), away = teamOf(g.away_team_id);
      const [cls, label] = gameBadge(g);
      const href = '#/g/' + g.id + (g.status === 'ready' || g.status === 'processing' ? '/review' : '/setup');
      return '<li><a class="dd-grow" href="' + href + '">' +
        '<span class="dd-gthumb ph" aria-hidden="true">' + icon('film') + '</span>' +
        '<span class="dd-gmain"><h3>' + esc(g.title) + '</h3><p>' + esc(home ? home.name : 'Home') + ' vs ' + esc(away ? away.name : 'Away') + ' · ' + esc(fmtDate(g.created_at)) + ' · ' + esc(g.court_standard) + '</p>' +
        '<span class="dd-badge ' + cls + '"><i></i>' + label + '</span></span>' +
        '<span class="dd-arrow" aria-hidden="true">' + icon('right') + '</span></a></li>';
    }).join('') : '<li><div class="dd-gempty"><b>No games yet.</b><span>Add two teams and their rosters on the right, then create a game and upload your footage.</span></div></li>';
    const teams = state.teams.map((t) => {
      const side = currentGame() ? (t.id === currentGame().home_team_id ? 'home' : t.id === currentGame().away_team_id ? 'away' : '') : '';
      return '<div class="dd-teamblock">' +
        '<div class="dd-teamname' + (side ? ' ' + side : '') + '"><i aria-hidden="true"></i>' + esc(t.name) + '<small>' + (t.players || []).length + ' player' + ((t.players || []).length === 1 ? '' : 's') + '</small></div>' +
        '<div class="dd-rosterc">' + ((t.players || []).length ? t.players.map((p) => '<span><b>#' + esc(p.number) + '</b> ' + esc(p.name) + '</span>').join('') : '<span class="none">No players yet</span>') + '</div>' +
        '<form class="dd-inline" data-form="add-player" data-team="' + t.id + '">' +
          '<input type="text" name="name" placeholder="Player name" aria-label="Player name for ' + esc(t.name) + '" required>' +
          '<input type="text" name="number" placeholder="#" aria-label="Jersey number for ' + esc(t.name) + '" required style="flex:0 0 64px;width:64px">' +
          '<button class="dd-btn line small" type="submit">Add player</button>' +
        '</form></div>';
    }).join('');
    return '<div class="dd-page">' +
      '<div class="dd-pagehead"><div><h1>Games</h1><p>Upload a game, let HoopStats propose the calls, then review the ones it wasn\'t sure about.</p></div>' +
        '<button type="button" class="dd-btn ink small" data-act="new-game-toggle">' + icon('plus') + 'Add a game</button></div>' +
      '<div class="dd-games">' +
        '<section class="dd-card" aria-label="Your games"><div class="dd-cardhead"><h2>Your games</h2><span>' + games.length + ' game' + (games.length === 1 ? '' : 's') + '</span></div>' +
          (state.gamesFormOpen ? newGameForm() : '') +
          '<ul class="dd-glist">' + list + '</ul></section>' +
        '<div class="dd-gamesside"><section class="dd-card" aria-label="Teams and rosters"><div class="dd-cardhead"><h2>Teams &amp; rosters</h2><span>' + state.teams.length + ' team' + (state.teams.length === 1 ? '' : 's') + '</span></div>' +
          (teams || '<p class="dd-emptyline" style="padding:6px 16px 4px">No teams yet. Add one below to get started.</p>') +
          '<form class="dd-form" data-form="add-team">' +
            '<label class="dd-field"><span>New team</span><input name="name" placeholder="Team name" required autocomplete="off"></label>' +
            '<div><button class="dd-btn line small" type="submit">Add team</button></div>' +
          '</form></section></div>' +
      '</div></div>';
  }

  // ---------- paint ----------
  function paint() {
    const root = document.getElementById('app');
    if (!root) return;
    let content;
    if (state.view === 'games') content = gamesView();
    else if (state.view === 'stats') content = statsView();
    else if (state.view === 'setup') content = setupView();
    else content = reviewView();
    root.innerHTML = shell(state.view, content);
    afterPaint();
  }

  function afterPaint() {
    if (state.view === 'setup') { schedulePoll(); return; }
    if (state.view !== 'review') return;
    const v = $('.dd-video');
    const cur = currentPending();
    if (v && cur) {
      const t = Number(cur.start_s) || 0;
      const seek = () => {
        try { v.currentTime = Math.min(t + 0.01, Math.max(0, (isFinite(v.duration) ? v.duration : t + 1) - 0.05)); } catch (err) { /* ignore */ }
      };
      if (v.readyState >= 1) seek(); else v.addEventListener('loadedmetadata', seek, { once: true });
    }
  }

  function schedulePoll() {
    clearTimeout(pollTimer);
    const a = state.analysis;
    if (state.view !== 'setup' || !a || (a.status !== 'queued' && a.status !== 'running')) return;
    pollTimer = setTimeout(async () => {
      const gid = state.gameId;
      try {
        const [analysis, game, stats, queue] = await Promise.all([
          api('/games/' + gid + '/analysis'), api('/games/' + gid), api('/games/' + gid + '/stats'), api('/games/' + gid + '/review'),
        ]);
        if (state.gameId !== gid || state.view !== 'setup') return;
        state.analysis = analysis; state.game = game; state.stats = stats; state.queue = queue || [];
        if (analysis.status === 'queued' || analysis.status === 'running') { paint(); return; }
        if (analysis.status === 'done') { toast('Analysis complete', 'ok'); await refreshGame(); await render(); }
        else { toast('Analysis failed' + (analysis.error ? ': ' + analysis.error : ''), 'bad'); await refreshGame(); await render(); }
      } catch (err) { schedulePoll(); }
    }, 1400);
  }

  async function render() {
    const seq = ++renderSeq;
    clearTimeout(pollTimer);
    const route = parseHash() || { view: state.view || 'games', gameId: state.gameId };
    let view = route.view || 'games';
    let gid = view === 'games' ? null : route.gameId;
    try {
      await loadShell();
      if (seq !== renderSeq) return;
      if (view !== 'games') {
        if (!gid || !state.games.some((g) => g.id === gid)) {
          view = 'games'; gid = null;
        } else {
          await loadGame(gid);
        }
      }
      if (seq !== renderSeq) return;
      state.view = view; state.gameId = gid;
      if (view === 'games') { state.game = null; state.stats = null; state.queue = []; state.events = []; state.analysis = null; state.tracks = []; state.reads = []; state.selectedId = null; }
      const want = view === 'games' ? '#/games' : '#/g/' + gid + '/' + view;
      if (location.hash !== want) { try { history.replaceState(null, '', want); } catch (err) { /* ignore */ } }
      paint();
    } catch (err) {
      if (seq !== renderSeq) return;
      const root = document.getElementById('app');
      if (root) root.innerHTML = shell(view, '<div class="dd-page"><div class="dd-empty"><h1>Could not load HoopStats.</h1><p>' + esc(err.message || String(err)) + '</p><div class="dd-emptybtns"><button type="button" class="dd-btn ink" data-act="reload">Try again</button></div></div></div>');
      toast(err.message || 'Could not load', 'bad');
    }
  }

  // ---------- actions ----------
  async function decide(decision) {
    const cur = currentPending();
    if (!cur || state.busy) return;
    state.busy = true;
    const idx = state.queue.findIndex((q) => q.id === cur.id);
    const who = playerInfo(cur.player_id);
    try {
      await api('/events/' + cur.id, { method: 'PATCH', body: JSON.stringify({ status: decision === 'confirm' ? 'confirmed' : 'rejected' }) });
      state.lastDecidedId = cur.id;
      toast((decision === 'confirm' ? 'Posted ' : 'Scratched ') + eventLabel(cur) + (who ? ' — ' + who.name : ''), decision === 'confirm' ? 'ok' : 'bad', { label: 'Undo', act: 'undo-event', id: cur.id });
      state.selectedId = null;
      await refreshGame();
      const next = state.queue[Math.min(idx, state.queue.length - 1)];
      state.selectedId = next ? next.id : null;
      await render();
    } catch (err) {
      toast(err.message || 'Could not update the call', 'bad');
      if (/player or team/i.test(err.message || '')) { const sel = $('.dd-identity select'); if (sel) sel.focus(); }
    } finally { state.busy = false; }
  }

  async function undoEvent(id) {
    if (!id || state.busy) return;
    state.busy = true;
    try {
      const ev = await api('/events/' + id, { method: 'PATCH', body: JSON.stringify({ status: 'pending' }) });
      if (state.lastDecidedId === ev.id) state.lastDecidedId = null;
      state.selectedId = ev.id;
      toast('Restored ' + eventLabel(ev) + ' to the queue');
      await refreshGame();
      await render();
    } catch (err) {
      toast(err.message || 'Could not undo the decision', 'bad');
    } finally { state.busy = false; }
  }

  async function assignPlayer(playerId) {
    const cur = currentPending();
    if (!cur || !playerId) return;
    const seg = cur.track_id != null ? segmentFor(cur.track_id, cur.start_s) : null;
    try {
      if (seg) await api('/segments/' + seg.id, { method: 'PUT', body: JSON.stringify({ player_id: Number(playerId) }) });
      else await api('/events/' + cur.id, { method: 'PATCH', body: JSON.stringify({ player_id: Number(playerId) }) });
      const p = playerInfo(Number(playerId));
      toast('Assigned to ' + (p ? p.name : 'player'), 'ok');
      await refreshGame();
      await render();
    } catch (err) { toast(err.message || 'Could not assign the player', 'bad'); }
  }

  async function assignSegment(segmentId, playerId) {
    if (!playerId) { return; }
    try {
      await api('/segments/' + segmentId, { method: 'PUT', body: JSON.stringify({ player_id: Number(playerId) }) });
      const p = playerInfo(Number(playerId));
      toast('Track segment assigned to ' + (p ? p.name : 'player'), 'ok');
      await refreshGame();
      await render();
    } catch (err) { toast(err.message || 'Could not assign the segment', 'bad'); }
  }

  async function addManual(kind) {
    const cur = currentPending();
    if (!cur || state.busy) return;
    const map = { ft_made: ['free_throw', { made: true }], ft_miss: ['free_throw', { made: false }], rebound: ['rebound', {}], steal: ['steal', {}], block: ['block', {}], turnover: ['turnover', {}], foul: ['foul', {}] };
    const def = map[kind];
    if (!def) return;
    const playerId = cur.player_id != null ? cur.player_id : null;
    const teamId = playerId != null ? null : eventTeamId(cur);
    if (playerId == null && teamId == null) { toast('Assign a player or team to this call first.', 'bad'); return; }
    state.busy = true;
    try {
      const body = { type: def[0], start_s: cur.start_s, payload: def[1] };
      if (playerId != null) body.player_id = playerId; else body.team_id = teamId;
      await api('/games/' + state.gameId + '/events', { method: 'POST', body: JSON.stringify(body) });
      const p = playerInfo(playerId);
      toast('Logged ' + eventLabel({ type: def[0], payload: def[1] }) + ' for ' + (p ? p.name : teamName(teamId)) + ' (manual)', 'ok');
      await refreshGame();
      await render();
    } catch (err) { toast(err.message || 'Could not add the event', 'bad'); }
    finally { state.busy = false; }
  }

  async function startAnalysis(restart) {
    if (!state.gameId) return;
    try {
      state.analysis = await api('/games/' + state.gameId + (restart ? '/analysis/restart' : '/analysis'), { method: 'POST' });
      toast(restart ? 'Restarting analysis' : 'Analysis queued', 'ok');
      await refreshGame();
      await render();
    } catch (err) { toast(err.message || 'Could not start the analysis', 'bad'); }
  }

  async function submitHandler(e) {
    const form = e.target.closest('form[data-form]');
    if (!form) return;
    e.preventDefault();
    const kind = form.dataset.form;
    const fd = new FormData(form);
    try {
      if (kind === 'new-game') {
        const body = { title: String(fd.get('title') || '').trim(), home_team_id: Number(fd.get('home')), away_team_id: Number(fd.get('away')), court_standard: String(fd.get('court') || 'FIBA') };
        const g = await api('/games', { method: 'POST', body: JSON.stringify(body) });
        state.gamesFormOpen = false;
        toast('Game created — upload the video next', 'ok');
        location.hash = '#/g/' + g.id + '/setup';
      } else if (kind === 'add-team') {
        const name = String(fd.get('name') || '').trim();
        if (!name) return;
        const t = await api('/teams', { method: 'POST', body: JSON.stringify({ name }) });
        toast('Team "' + t.name + '" added', 'ok');
        await render();
        const input = document.querySelector('form[data-form="add-team"] input[name="name"]'); if (input) input.focus();
      } else if (kind === 'add-player') {
        const teamId = form.dataset.team;
        const body = { name: String(fd.get('name') || '').trim(), number: String(fd.get('number') || '').trim() };
        await api('/teams/' + teamId + '/players', { method: 'POST', body: JSON.stringify(body) });
        toast('Player added', 'ok');
        await render();
      } else if (kind === 'upload-video') {
        const file = fd.get('file');
        if (!file || !file.size) { toast('Choose a video file first.', 'bad'); return; }
        await api('/games/' + state.gameId + '/video', { method: 'POST', body: fd });
        toast('Video uploaded', 'ok');
        await refreshGame();
        await render();
      } else if (kind === 'court-standard') {
        const standard = String(fd.get('court_standard'));
        if (standard === state.game.court_standard) { toast('Court standard unchanged'); return; }
        await api('/games/' + state.gameId, { method: 'PATCH', body: JSON.stringify({ court_standard: standard }) });
        toast('Court standard set to ' + standard + '. Calibration cleared.', 'ok');
        await refreshGame();
        await render();
      } else if (kind === 'periods') {
        const rows = Array.from(form.querySelectorAll('.dd-prow'));
        const periods = [];
        for (const row of rows) {
          const label = row.querySelector('[data-p="label"]').value.trim();
          const start = parseClock(row.querySelector('[data-p="start"]').value);
          const end = parseClock(row.querySelector('[data-p="end"]').value);
          if (!label) { toast('Every period needs a label.', 'bad'); return; }
          if (!isFinite(start) || !isFinite(end)) { toast('Enter period times as seconds or m:ss (e.g. 10:00).', 'bad'); return; }
          periods.push({ label, start_s: start, end_s: end });
        }
        await api('/games/' + state.gameId + '/periods', { method: 'PUT', body: JSON.stringify({ periods }) });
        toast('Periods saved', 'ok');
        await refreshGame();
        await render();
      } else if (kind === 'apply-preset') {
        await api('/games/' + state.gameId + '/calibration', { method: 'PUT', body: JSON.stringify({ preset_id: Number(fd.get('preset_id')) }) });
        toast('Camera preset applied', 'ok');
        await refreshGame();
        await render();
      } else if (kind === 'save-preset') {
        const name = String(fd.get('name') || '').trim();
        const cal = state.game.calibration;
        if (!name) { toast('Give the preset a name.', 'bad'); return; }
        if (!cal || !cal.points || cal.points.length < 4) { toast('No calibration points to save yet.', 'bad'); return; }
        await api('/presets', { method: 'POST', body: JSON.stringify({ name, court_standard: state.game.court_standard, points: cal.points }) });
        toast('Preset "' + name + '" saved', 'ok');
        await refreshGame();
        await render();
      }
    } catch (err) { toast(err.message || 'Something went wrong', 'bad'); }
  }

  document.addEventListener('submit', submitHandler);

  document.addEventListener('click', async (e) => {
    const el = e.target.closest('[data-act]');
    if (!el) return;
    const act = el.dataset.act;
    if (act === 'select-call') {
      state.selectedId = Number(el.dataset.id);
      await render();
    } else if (act === 'decide') {
      await decide(el.dataset.decision);
    } else if (act === 'undo-event') {
      await undoEvent(Number(el.dataset.id));
    } else if (act === 'manual') {
      await addManual(el.dataset.kind);
    } else if (act === 'new-game-toggle') {
      state.gamesFormOpen = !state.gamesFormOpen;
      await render();
    } else if (act === 'analysis-start') {
      await startAnalysis(false);
    } else if (act === 'analysis-restart') {
      await startAnalysis(true);
    } else if (act === 'period-add') {
      const wrap = el.closest('form').querySelector('.dd-periods');
      const rows = wrap.querySelectorAll('.dd-prow');
      const lastEnd = rows.length ? parseClock(rows[rows.length - 1].querySelector('[data-p="end"]').value) : NaN;
      const start = isFinite(lastEnd) ? lastEnd : rows.length * 600;
      const div = document.createElement('div');
      div.className = 'dd-prow';
      div.innerHTML = '<input data-p="label" aria-label="Period label" placeholder="Q' + (rows.length + 1) + '" value="Q' + (rows.length + 1) + '">' +
        '<input data-p="start" aria-label="Period start time" value="' + fmtTime(start) + '">' +
        '<input data-p="end" aria-label="Period end time" value="' + fmtTime(start + 600) + '">' +
        '<button type="button" class="dd-iconbtn" data-act="period-del" aria-label="Remove period">' + icon('x') + '</button>';
      wrap.appendChild(div);
    } else if (act === 'period-del') {
      const row = el.closest('.dd-prow');
      const wrap = el.closest('.dd-periods');
      if (row && wrap && wrap.querySelectorAll('.dd-prow').length > 1) row.remove();
      else toast('At least one period is required.', 'bad');
    } else if (act === 'reload') {
      await render();
    }
  });

  document.addEventListener('change', async (e) => {
    const el = e.target.closest('[data-change]');
    if (!el) return;
    const kind = el.dataset.change;
    if (kind === 'assign-player') await assignPlayer(el.value);
    else if (kind === 'segment-player') await assignSegment(el.dataset.segment, el.value);
  });

  document.addEventListener('keydown', (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const tag = (e.target && e.target.tagName) || '';
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target && e.target.isContentEditable)) return;
    if (state.view !== 'review' || !state.gameId) return;
    const key = e.key;
    if (key === 'z' || key === 'Z') {
      e.preventDefault();
      const target = lastDecidedTarget();
      if (target) undoEvent(target.id);
      return;
    }
    if (!state.queue.length) return;
    if (key === 'c' || key === 'C') { e.preventDefault(); decide('confirm'); }
    else if (key === 'r' || key === 'R') { e.preventDefault(); decide('reject'); }
    else if (key === 'n' || key === 'N' || key === 'p' || key === 'P') {
      e.preventDefault();
      const q = state.queue; if (!q.length) return;
      const cur = currentPending(); const i = q.findIndex((x) => x.id === cur.id);
      const next = key.toLowerCase() === 'n' ? (i + 1) % q.length : (i - 1 + q.length) % q.length;
      state.selectedId = q[next].id;
      render();
    }
  });

  window.addEventListener('hashchange', () => render());

  window.addEventListener('DOMContentLoaded', async () => {
    const skip = document.querySelector('.skip-link');
    if (skip) skip.addEventListener('click', (e) => { e.preventDefault(); const m = document.getElementById('main'); if (m) m.focus(); });
    try {
      await loadShell();
    } catch (err) {
      const root = document.getElementById('app');
      if (root) root.innerHTML = '<div class="dd"><main id="main" class="dd-main"><div class="dd-page"><div class="dd-empty"><h1>Could not load HoopStats.</h1><p>' + esc(err.message || String(err)) + '</p></div></div></main></div>';
      return;
    }
    if (!parseHash()) {
      const want = state.games.length ? '#/g/' + state.games[state.games.length - 1].id + '/review' : '#/games';
      try { history.replaceState(null, '', want); } catch (err) { /* ignore */ }
    }
    render();
  });
})();
