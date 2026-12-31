/* HoopStats web UI — shared state, API access and lookups. */
'use strict';

namespace HSApp {
  // Pure helpers live in lib.js so Node unit tests can cover them (tests/js).
  export const { esc, fmtTime, fmtTimeExact, parseClock, fmtMin, formatEta, pct, gameClock, fmtDate, eventLabel, reviewQueue, matchesConfidenceFilter, confidenceThreshold, matchesPlayerFilter, bulkRejectCandidates, recentDecided, courtDims, courtFocusSVG, courtSVG, calLandmarks, calPreviewReady, calPreviewStatus, manualCallDef, rosterOption, lazyRosterSelectHtml } = window.HS_LIB;
  export type View = HS.View;
  export const $ = <T extends Element = HTMLElement>(sel: string, root?: ParentNode | null): T | null => (root || document).querySelector<T>(sel);
  export const IDENTITY_PAGE_SIZE = 50;
  export const GAMES_PAGE_SIZE = 50;
  export const REVIEW_LIST_PAGE_SIZE = 1000;
  export const PRESET_COLLAPSE_LIMIT = 20;
  export const ROSTER_COLLAPSE_LIMIT = 20;
  export const STATS_TEAM_ROW_LIMIT = 50;
  export const SEGMENT_COLLAPSE_LIMIT = 20;

  export const ICON_PATHS: Record<string, string> = {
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
    refresh: '<path d="M20 11a8 8 0 10-2.3 6.3"/><path d="M20 5v6h-6"/>',
    ball: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5v17M6 5.7c3 2 3 10.6 0 12.6M18 5.7c-3 2-3 10.6 0 12.6"/>',
  };
  export const icon = (name: string): string => '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICON_PATHS[name] || ICON_PATHS.ball) + '</svg>';

  // ---------- state ----------
  export type CalMode = 'corners' | 'custom';
  export interface CalPoint {
    u: number;
    v: number;
    x: number;
    y: number;
    landmarkId: string;
    label: string;
  }
  export interface CalState {
    open: boolean;
    mode: CalMode;
    dataUrl: string | null;
    width: number;
    height: number;
    clicks: { u: number; v: number }[];
    points: CalPoint[];
    landmarkId: string;
    preview: HS.CalPreview | null;
    previewError: string | null;
    previewLoading: boolean;
    previewSeq: number;
    cursor?: { u: number; v: number } | null;
  }
  export function blankCal(open?: boolean, mode?: CalMode): CalState {
    return {
      open: !!open, mode: mode || 'corners', dataUrl: null, width: 0, height: 0,
      clicks: [], points: [], landmarkId: '', preview: null, previewError: null, previewLoading: false, previewSeq: 0,
    };
  }
  export interface UndoEntry {
    id: number;
    label: string;
    to: string;
  }
  export interface UndoStep {
    id: number;
    kind: 'single' | 'batch';
    entries: UndoEntry[];
  }
  export interface State {
    teams: HS.Team[];
    games: HS.Game[];
    thresholds: Record<string, number>;
    view: View;
    gameId: number | null;
    game: HS.Game | null;
    stats: HS.Stats | null;
    queue: HS.Event[];
    events: HS.Event[];
    analysis: HS.Analysis | null;
    tracks: HS.Track[];
    reads: HS.JerseyRead[];
    presets: HS.Preset[];
    selectedId: number | null;
    lastDecidedId: number | null;
    batchIds: number[];
    undoSteps: UndoStep[];
    gamesFormOpen: boolean;
    gamesVisible: number;
    rosterExpanded: Record<number, boolean>;
    segmentsExpanded: Record<number, boolean>;
    statsExpanded: Record<number, boolean>;
    busy: boolean;
    editId: number | null;
    manualOpen: boolean;
    summaries: Record<number, HS.Summary | null>;
    showAllDecided: boolean;
    decidedLimit: number;
    manualShow: boolean;
    manualLimit: number;
    presetsShowAll: boolean;
    rosterEditId: number | null;
    upload: { pct: number; name: string } | null;
    filters: { period: string; group: string; team: string; confidence: string; player: string };
    inflight: Record<string, boolean>;
    videoEl: HTMLVideoElement | null;
    videoKey: string | null;
    videoSeekKey: string | null;
    cal: CalState;
    identityPage: number;
    identityTotal: number;
    identityCalledOnly: boolean;
    identityOnCourtOnly: boolean;
    identityError: string | null;
  }
  export function blankFilters(): State['filters'] {
    return { period: '', group: 'all', team: '', confidence: 'all', player: 'all' };
  }
  export const state: State = {
    teams: [], games: [], thresholds: {}, view: 'games', gameId: null,
    game: null, stats: null, queue: [], events: [], analysis: null,
    tracks: [], reads: [], presets: [], selectedId: null, lastDecidedId: null, batchIds: [], undoSteps: [],
    gamesFormOpen: false, gamesVisible: GAMES_PAGE_SIZE, rosterExpanded: {}, segmentsExpanded: {}, statsExpanded: {}, busy: false, editId: null, manualOpen: false, summaries: {},
    showAllDecided: false, decidedLimit: REVIEW_LIST_PAGE_SIZE, manualShow: false, manualLimit: REVIEW_LIST_PAGE_SIZE, presetsShowAll: false, rosterEditId: null, upload: null,
    filters: blankFilters(),
    inflight: {},
    videoEl: null, videoKey: null, videoSeekKey: null,
    cal: blankCal(),
    identityPage: 0, identityTotal: 0, identityCalledOnly: true, identityOnCourtOnly: false, identityError: null,
  };
  export const runtime: {
    renderSeq: number;
    identitySeq: number;
    identityPending: number;
    pollTimer: ReturnType<typeof setTimeout> | null;
    reviewVersion: number;
    reviewFetchSeq: number;
    reviewWrites: number;
    reviewRefreshPending: boolean;
    reviewRefreshPendingGame: number | null;
    reviewRefreshPendingToken: number;
    reviewRefreshInFlight: boolean;
    undoSeq: number;
    undoBlocked: Set<number>;
    routeSeq: number;
    routeView: View;
    routeGameId: number | null;
    renderedSeq: number;
  } = {
    renderSeq: 0,
    identitySeq: 0,
    identityPending: 0,
    pollTimer: null,
    reviewVersion: 0,
    reviewFetchSeq: 0,
    reviewWrites: 0,
    reviewRefreshPending: false,
    reviewRefreshPendingGame: null,
    reviewRefreshPendingToken: 0,
    reviewRefreshInFlight: false,
    undoSeq: 0,
    undoBlocked: new Set<number>(),
    routeSeq: 0,
    routeView: 'games',
    routeGameId: null,
    renderedSeq: 0,
  };

  export async function api(path: string, opts?: RequestInit): Promise<any> {
    const init: RequestInit = Object.assign({}, opts || {});
    if (init.body && !(init.body instanceof FormData)) {
      init.headers = Object.assign({ 'Content-Type': 'application/json' }, init.headers || {});
    }
    const method = String(init.method || 'GET').toUpperCase();
    const write = method !== 'GET' && method !== 'HEAD';
    let res: Response;
    try {
      res = await fetch('/api' + path, init);
    } catch (err) {
      if (write) invalidateShell();
      throw new Error('Cannot reach the HoopStats server.');
    }
    const text = await res.text();
    let data: any = null;
    if (text) { try { data = JSON.parse(text); } catch (err) { data = text; } }
    if (!res.ok) {
      if (write) invalidateShell();
      let detail = data && data.detail ? data.detail : (res.status + ' ' + (res.statusText || 'request failed'));
      if (typeof detail !== 'string') detail = JSON.stringify(detail);
      throw new Error(detail);
    }
    return data;
  }

  export function uploadVideo(gameId: number | null, file: File, onProgress: (frac: number) => void): Promise<any> {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/api/games/' + gameId + '/video');
      xhr.upload.onprogress = (e: ProgressEvent) => { if (e.lengthComputable && e.total > 0) onProgress(e.loaded / e.total); };
      xhr.onload = () => {
        let data: any = null;
        if (xhr.responseText) { try { data = JSON.parse(xhr.responseText); } catch (err) { data = xhr.responseText; } }
        if (xhr.status >= 200 && xhr.status < 300) { resolve(data); return; }
        let detail = data && data.detail ? data.detail : (xhr.status + ' ' + (xhr.statusText || 'request failed'));
        if (typeof detail !== 'string') detail = JSON.stringify(detail);
        reject(new Error(detail));
      };
      xhr.onerror = () => reject(new Error('Cannot reach the HoopStats server.'));
      xhr.onabort = () => reject(new Error('Upload cancelled.'));
      const fd = new FormData();
      fd.append('file', file);
      xhr.send(fd);
    });
  }

  export function updateUploadProgress(frac: number): void {
    const pct = Math.max(0, Math.min(1, frac));
    if (state.upload) state.upload.pct = pct;
    const box = document.querySelector('.dd-upload');
    if (!box) return;
    const n = Math.round(pct * 100);
    box.setAttribute('aria-valuenow', String(n));
    const fill = box.querySelector<HTMLElement>('.dd-prog i');
    if (fill) fill.style.transform = 'scaleX(' + pct.toFixed(3) + ')';
    const label = box.querySelector<HTMLElement>('[data-upload-pct]');
    if (label) label.textContent = n + '%';
  }

  export interface ToastAction { label?: string; act: string; id?: number | null }
  export function toast(msg: string, kind?: string, action?: ToastAction): void {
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
    while (root.children.length > 3) root.removeChild(root.firstChild!);
    const life = action ? 6000 : 3000;
    setTimeout(() => el.classList.add('out'), life);
    setTimeout(() => { if (el.parentNode) el.parentNode.removeChild(el); }, life + 400);
  }

  // ---------- lookups ----------
  const eventIndexCache = new WeakMap<HS.Event[], Map<number, HS.Event>>();
  export function eventById(id: number | null | undefined): HS.Event | null {
    if (id == null) return null;
    const events = state.events || [];
    let index = eventIndexCache.get(events);
    if (!index) {
      index = new Map<number, HS.Event>();
      for (const event of events) index.set(event.id, event);
      eventIndexCache.set(events, index);
    }
    return index.get(id) || null;
  }
  const rosterLookup = window.HS_LIB.createRosterLookup();
  let filteredCache: {
    queue: HS.Event[]; period: string | undefined; group: string | undefined; team: string | undefined;
    confidence: string | undefined; player: string | undefined; thresholds: unknown; teams: unknown;
    result: HS.Event[];
  } | null = null;
  export function invalidateRosterLookups(): void { rosterLookup.invalidate(); filteredCache = null; }
  // Roster edits replace state.teams; call invalidateRosterLookups() after in-place team/player edits.
  export function setTeams(teams: HS.Team[] | null | undefined): void {
    state.teams = teams || [];
    invalidateRosterLookups();
  }
  export function teamOf(id: number | null | undefined): HS.Team | null { return rosterLookup.teamOf(state.teams, id); }
  export function teamName(id: number | null | undefined): string { const t = teamOf(id); return t ? t.name : (id == null ? '—' : 'Team ' + id); }
  export function playerInfo(id: number | null | undefined): HS.PlayerInfo | null { return rosterLookup.playerInfo(state.teams, id); }
  export function currentGame(): HS.Game | null { return state.game && state.game.id === state.gameId ? state.game : null; }
  export function gameSideTeam(game: HS.Game, side: HS.Side): HS.Team | null { return teamOf(side === 'home' ? game.home_team_id : game.away_team_id); }
  export function eventTeamId(ev: HS.Event): number | null {
    if (ev.player_id != null) { const p = playerInfo(ev.player_id); if (p) return p.team.id; }
    return ev.team_id != null ? ev.team_id : null;
  }
  export function eventSide(ev: HS.Event): HS.Side | null {
    const g = currentGame();
    const teamId = eventTeamId(ev);
    if (!g || teamId == null) return null;
    return teamId === g.home_team_id ? 'home' : 'away';
  }
  export function callGroup(q: HS.Event): string {
    if (q.type === 'shot') return 'shots';
    if (q.type === 'free_throw') return 'free_throws';
    if (q.type === 'rebound' || q.type === 'assist') return 'boards_ast';
    return 'other';
  }
  export function matchesFilters(q: HS.Event): boolean {
    const f = state.filters;
    if (f.period && q.period !== f.period) return false;
    if (f.group !== 'all' && callGroup(q) !== f.group) return false;
    if (f.team !== '' && String(eventTeamId(q)) !== String(f.team)) return false;
    if (!matchesConfidenceFilter(q.confidence, f.confidence, confidenceThreshold(q.type, state.thresholds))) return false;
    if (!matchesPlayerFilter(q.player_id, f.player)) return false;
    return true;
  }
  export function filteredQueue(): HS.Event[] {
    const queue = state.queue || [];
    const f = state.filters || ({} as typeof state.filters);
    if (filteredCache && filteredCache.queue === queue && filteredCache.period === f.period &&
        filteredCache.group === f.group && filteredCache.team === f.team && filteredCache.confidence === f.confidence &&
        filteredCache.player === f.player && filteredCache.thresholds === state.thresholds && filteredCache.teams === state.teams) {
      return filteredCache.result;
    }
    const result = queue.filter(matchesFilters);
    filteredCache = {
      queue, period: f.period, group: f.group, team: f.team, confidence: f.confidence, player: f.player,
      thresholds: state.thresholds, teams: state.teams, result,
    };
    return result;
  }
  export function currentPending(visible?: HS.Event[]): HS.Event | null {
    const q = visible || filteredQueue();
    if (!q.length) return null;
    let cur: HS.Event | undefined = q.find((e) => e.id === state.selectedId);
    if (!cur) { cur = q[0]; state.selectedId = cur.id; }
    return cur;
  }
  export const QUEUE_WINDOW_THRESHOLD = 200;
  export const QUEUE_WINDOW_SIZE = 50;
  export function batchEvents(visible?: HS.Event[]): HS.Event[] {
    const pendingIds = new Set((state.queue || []).map((e) => e.id));
    if (state.batchIds.some((id) => !pendingIds.has(id))) state.batchIds = state.batchIds.filter((id) => pendingIds.has(id));
    const selected = new Set(state.batchIds);
    return (visible || filteredQueue()).filter((e) => selected.has(e.id));
  }
  export function toggleBatch(id: number): void {
    if (!Number.isFinite(id) || !(state.queue || []).some((e) => e.id === id)) return;
    const i = state.batchIds.indexOf(id);
    if (i >= 0) state.batchIds.splice(i, 1);
    else state.batchIds.push(id);
  }
  export interface QueueWindow { start: number; end: number; total: number; windowed: boolean; }
  export function queueWindowRange(visible: HS.Event[], cur: HS.Event | null): QueueWindow {
    const total = visible.length;
    if (total <= QUEUE_WINDOW_THRESHOLD) return { start: 0, end: total, total, windowed: false };
    const idx = cur ? visible.findIndex((q) => q.id === cur.id) : 0;
    const start = Math.max(0, Math.min(Math.max(0, idx) - Math.floor(QUEUE_WINDOW_SIZE / 2), total - QUEUE_WINDOW_SIZE));
    return { start, end: start + QUEUE_WINDOW_SIZE, total, windowed: true };
  }
  export function jumpOptionHtml(q: HS.Event, selected: boolean): string {
    const p = playerInfo(q.player_id);
    const who = p ? p.name : teamName(eventTeamId(q));
    return '<option value="' + q.id + '"' + (selected ? ' selected' : '') + '>' +
      esc(fmtTime(q.start_s) + ' · ' + eventLabel(q) + ' · ' + who) + '</option>';
  }
  export function jumpOptionsHtml(visible: HS.Event[], selectedId: number | null): string {
    return visible.map((q) => jumpOptionHtml(q, selectedId != null && q.id === selectedId)).join('');
  }
  export function hydrateJumpSelect(el: HTMLSelectElement): void {
    if (!el.hasAttribute('data-lazy-jump')) return;
    el.removeAttribute('data-lazy-jump');
    const visible = filteredQueue();
    const value = el.value;
    const parsed = Number(value);
    const selectedId = value !== '' && Number.isFinite(parsed) ? parsed : (currentPending(visible) || { id: null }).id;
    el.innerHTML = jumpOptionsHtml(visible, selectedId);
    if (value !== '' && el.value !== value) el.value = value;
  }
  export function segmentFor(trackId: number, t: number): HS.Segment | null {
    const tr = state.tracks.find((x) => x.id === trackId);
    if (!tr) return null;
    const segs = tr.segments || [];
    return segs.find((s) => s.start_s <= t && t < s.end_s) || null;
  }
  export function rosterOptions(selectedId: number | null): string {
    const g = currentGame();
    if (!g) return '';
    const parts = [];
    for (const side of ['home', 'away'] as HS.Side[]) {
      const t = gameSideTeam(g, side);
      if (!t) continue;
      parts.push('<optgroup label="' + esc(t.name) + '">' + (t.players || []).map((p) =>
        rosterOption(p, p.id === selectedId)).join('') + '</optgroup>');
    }
    return parts.join('');
  }
  export function rosterPlayer(selectedId: number | null): HS.Player | null {
    const g = currentGame();
    if (!g || selectedId == null) return null;
    for (const side of ['home', 'away'] as HS.Side[]) {
      const t = gameSideTeam(g, side);
      const p = t && (t.players || []).find((pl) => pl.id === selectedId);
      if (p) return p;
    }
    return null;
  }
  export function lazyRosterOptions(placeholder: string, selectedId: number | null): string {
    return lazyRosterSelectHtml(placeholder, rosterPlayer(selectedId));
  }
  export function hydratePresetSelect(el: HTMLSelectElement): void {
    if (!el.hasAttribute('data-lazy-preset')) return;
    el.removeAttribute('data-lazy-preset');
    const g = currentGame();
    const presets = (state.presets || []).filter((p) => p.court_standard === (g ? g.court_standard : ''));
    const value = el.value;
    el.innerHTML = presets.map((p) =>
      '<option value="' + p.id + '"' + (String(p.id) === value ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('');
    if (value !== '' && el.value !== value) el.value = value;
  }
  export function hydrateRosterSelect(el: HTMLSelectElement): void {
    if (!el.hasAttribute('data-lazy-roster')) return;
    el.removeAttribute('data-lazy-roster');
    const value = el.value;
    const placeholder = el.querySelector('option[value=""]');
    const keep = placeholder ? '<option value="">' + esc(placeholder.textContent || '') + '</option>' : '';
    el.innerHTML = keep + rosterOptions(value === '' ? null : Number(value));
    if (value !== '' && el.value !== value) el.value = '';
  }
  export function hoopDistance(x: number, y: number): number {
    const d = courtDims((currentGame() || {} as HS.Game).court_standard);
    const hoops = [[d.hoopOff, d.W / 2], [d.L - d.hoopOff, d.W / 2]];
    return Math.min.apply(null, hoops.map((h) => Math.hypot(x - h[0], y - h[1])));
  }
  export function shotPayload(ev: HS.Event | null | undefined): HS.CourtFocus & { points: number | undefined } | null {
    if (!ev || ev.type !== 'shot') return null;
    const p = ev.payload || {};
    if (typeof p.x !== 'number' || typeof p.y !== 'number') return null;
    return { x: p.x, y: p.y, made: !!p.made, points: p.points, team: eventSide(ev) || undefined };
  }
  export function focusFor(ev: HS.Event | null | undefined): HS.CourtFocus | null {
    if (!ev) return null;
    if (ev.type === 'shot') return shotPayload(ev);
    if (ev.related_event_id != null) {
      const rel = eventById(ev.related_event_id);
      return rel ? shotPayload(rel) : null;
    }
    return null;
  }

  export function decidedCalls(): HS.Event[] {
    return recentDecided(state.events, 4, true).rows;
  }
  export function lastDecidedTarget(blocked?: Set<number>): HS.Event | null {
    if (state.lastDecidedId != null && !(blocked && blocked.has(state.lastDecidedId))) {
      const e = eventById(state.lastDecidedId);
      if (e && e.status !== 'pending') return e;
    }
    const recent = recentDecided(state.events, 1).rows[0] || null;
    return recent && !(blocked && blocked.has(recent.id)) ? recent : null;
  }
  export function decidedList(): string {
    const { total, rows } = recentDecided(state.events, 4, state.showAllDecided);
    if (!total) return '';
    const head = '<div class="dd-decidedhead"><span class="dd-decidedlbl">' + (state.showAllDecided ? 'All decided calls' : 'Recently decided') + ' · ' + total + '</span>' +
      (total > 4 ? '<button type="button" class="dd-textbtn dd-decidedtoggle" data-act="toggle-decided">' + (state.showAllDecided ? 'Show recent' : 'Show all ' + total) + '</button>' : '') + '</div>';
    const limit = Math.max(REVIEW_LIST_PAGE_SIZE, state.decidedLimit || REVIEW_LIST_PAGE_SIZE);
    const list = state.showAllDecided ? rows.slice(0, limit) : rows;
    const remaining = state.showAllDecided ? total - list.length : 0;
    const more = remaining > 0 ? '<button type="button" class="dd-btn line small dd-decidedmore" data-act="show-more-decided">Show ' + REVIEW_LIST_PAGE_SIZE + ' more (' + remaining + ' remaining)</button>' : '';
    return '<div class="dd-decided' + (state.showAllDecided ? ' all' : '') + '" aria-label="Decided calls">' + head + '<div class="dd-decidedrows">' +
      list.map((e) => {
        const p = playerInfo(e.player_id);
        const who = p ? p.name : teamName(eventTeamId(e));
        return '<span class="dd-decideditem"><span class="dd-decidedtxt">' + esc(eventLabel(e)) + ' · ' + esc(who) +
          ' <em class="' + (e.status === 'confirmed' ? 'posted' : 'scratched') + '">' + (e.status === 'confirmed' ? 'Posted' : 'Scratched') + '</em></span>' +
          '<span class="dd-decidedbtns"><button type="button" class="dd-btn line small" data-act="edit-event" data-id="' + e.id + '" aria-label="Edit ' + esc(eventLabel(e)) + ' by ' + esc(who) + '">Edit</button>' +
          '<button type="button" class="dd-btn line small" data-act="undo-event" data-id="' + e.id + '" aria-label="Undo ' + esc(eventLabel(e)) + ' by ' + esc(who) + '">Undo</button></span></span>';
      }).join('') + '</div>' + more + '</div>';
  }

  export function manualList(): string {
    const events = state.events || [];
    const show = state.manualShow;
    let all: HS.Event[] | null = null;
    let count = 0;
    if (show) {
      all = events.filter((e) => e.source === 'manual').sort((a, b) => a.start_s - b.start_s || a.id - b.id);
      count = all.length;
    } else {
      for (const e of events) if (e.source === 'manual') count++;
    }
    if (!count) return '';
    const head = '<div class="dd-decidedhead"><span class="dd-decidedlbl">Manual calls · ' + count + '</span>' +
      '<button type="button" class="dd-textbtn dd-decidedtoggle" data-act="toggle-manual" aria-expanded="' + (show ? 'true' : 'false') + '">' + (show ? 'Hide' : 'Show') + '</button></div>';
    if (!show) return '<div class="dd-decided dd-manuallist" aria-label="Manual calls">' + head + '</div>';
    const limit = Math.max(REVIEW_LIST_PAGE_SIZE, state.manualLimit || REVIEW_LIST_PAGE_SIZE);
    const visible = (all || []).slice(0, limit);
    const remaining = count - visible.length;
    const more = remaining > 0 ? '<button type="button" class="dd-btn line small dd-decidedmore" data-act="show-more-manual">Show ' + REVIEW_LIST_PAGE_SIZE + ' more (' + remaining + ' remaining)</button>' : '';
    return '<div class="dd-decided dd-manuallist all" aria-label="Manual calls">' + head + '<div class="dd-decidedrows">' +
      visible.map((e) => {
        const p = playerInfo(e.player_id);
        const who = p ? p.name : teamName(eventTeamId(e));
        return '<span class="dd-decideditem"><span class="dd-decidedtxt"><span class="dd-qtime">' + fmtTime(e.start_s) + '</span> ' + esc(eventLabel(e)) + ' · ' + esc(who) + '</span>' +
          '<span class="dd-decidedbtns"><button type="button" class="dd-btn line small" data-act="edit-event" data-id="' + e.id + '" aria-label="Edit manual ' + esc(eventLabel(e)) + ' by ' + esc(who) + '">Edit</button>' +
          '<button type="button" class="dd-btn line small dd-dangerline" data-act="delete-event" data-confirm="1" data-id="' + e.id + '" aria-label="Delete manual ' + esc(eventLabel(e)) + ' by ' + esc(who) + '">Delete</button></span></span>';
      }).join('') + '</div>' + more + '</div>';
  }

  // ---------- edit a decided call ----------
  export function editPanel(): string {
    const ev = state.editId != null ? eventById(state.editId) : null;
    if (!ev) { state.editId = null; return ''; }
    const p = ev.payload || {};
    const who = playerInfo(ev.player_id);
    const playerField = ev.source === 'manual'
      ? '<label class="dd-field"><span>Player</span><select name="player_id" data-lazy-roster="1">' + lazyRosterOptions('Select player', ev.player_id) + '</select></label>'
      : '<label class="dd-field"><span>Player</span><select name="player_id" data-lazy-roster="1">' + lazyRosterOptions('Track segment default', ev.player_id) + '</select></label>';
    let fields = '';
    if (ev.type === 'shot') {
      fields = '<label class="dd-field"><span>Result</span><select name="made"><option value="true"' + (p.made ? ' selected' : '') + '>Made</option><option value="false"' + (!p.made ? ' selected' : '') + '>Missed</option></select></label>' +
        '<label class="dd-field"><span>Points</span><select name="points"><option value="2"' + (p.points === 2 ? ' selected' : '') + '>2</option><option value="3"' + (p.points === 3 ? ' selected' : '') + '>3</option></select></label>' +
        '<label class="dd-field"><span>Court x (m)</span><input name="x" inputmode="decimal" value="' + (typeof p.x === 'number' ? p.x : '') + '" placeholder="optional"></label>' +
        '<label class="dd-field"><span>Court y (m)</span><input name="y" inputmode="decimal" value="' + (typeof p.y === 'number' ? p.y : '') + '" placeholder="optional"></label>';
    } else if (ev.type === 'free_throw') {
      fields = '<label class="dd-field"><span>Result</span><select name="made"><option value="true"' + (p.made ? ' selected' : '') + '>Made</option><option value="false"' + (!p.made ? ' selected' : '') + '>Missed</option></select></label>';
    }
    return '<section class="dd-card dd-edit" aria-label="Edit call">' +
      '<div class="dd-cardhead"><h2>Edit ' + esc(eventLabel(ev)) + '</h2><span>' + esc(who ? who.name : teamName(eventTeamId(ev))) + ' · ' + (ev.status === 'confirmed' ? 'Posted' : 'Scratched') + '</span></div>' +
      '<form class="dd-form" data-form="edit-event" data-id="' + ev.id + '">' +
        '<div class="dd-formrow">' +
          playerField +
          '<label class="dd-field"><span>Time (m:ss)</span><input name="start_s" value="' + fmtTime(ev.start_s) + '" required></label>' +
          fields +
        '</div>' +
        '<div class="dd-checkrow"><button class="dd-btn ink small" type="submit">Save changes</button>' +
          '<button class="dd-btn line small" type="button" data-act="edit-close">Cancel</button>' +
          '<span class="dd-formnote">Status stays ' + (ev.status === 'confirmed' ? 'posted' : 'scratched') + (ev.source === 'manual' ? ' · manual event' : '') + '.</span></div>' +
      '</form></section>';
  }

  // ---------- add a manual call anywhere ----------
  export const MANUAL_CALLS: [string, string][] = [
    ['shot_2_made', '2PT made'], ['shot_2_miss', '2PT missed'], ['shot_3_made', '3PT made'], ['shot_3_miss', '3PT missed'],
    ['ft_made', 'Free throw made'], ['ft_miss', 'Free throw missed'], ['rebound', 'Rebound'], ['assist', 'Assist'],
    ['steal', 'Steal'], ['block', 'Block'], ['turnover', 'Turnover'], ['foul', 'Foul'],
  ];
  export function manualAddForm(): string {
    if (!state.manualOpen) return '';
    const opts = MANUAL_CALLS.map(([v, l]) => '<option value="' + v + '">' + l + '</option>').join('');
    return '<section class="dd-card dd-addcall" aria-label="Add a call by hand">' +
      '<div class="dd-cardhead"><h2>Add a call by hand</h2><span>For calls the detectors missed</span></div>' +
      '<form class="dd-form" data-form="add-call">' +
        '<div class="dd-formrow">' +
          '<label class="dd-field"><span>Call</span><select name="kind">' + opts + '</select></label>' +
          '<label class="dd-field"><span>Player</span><select name="player_id" required data-lazy-roster="1">' + lazyRosterOptions('Select player', null) + '</select></label>' +
          '<label class="dd-field"><span>Time in video (m:ss)</span><input name="start_s" value="0:00" required></label>' +
        '</div>' +
        '<div class="dd-checkrow"><button class="dd-btn ink small" type="submit">' + icon('plus') + 'Add call</button>' +
          '<button type="button" class="dd-btn line small" data-act="manual-toggle">Cancel</button></div>' +
      '</form></section>';
  }

  // ---------- manual calibration on a video frame ----------
  export function calCorners(): number[][] {
    const d = courtDims((currentGame() || {}).court_standard);
    return [[0, 0], [d.L, 0], [d.L, d.W], [0, d.W]];
  }
  export function calCornerNames(): string[] {
    const g = currentGame();
    const d = courtDims(g ? g.court_standard : 'FIBA');
    const f = (n: number): string => String(Number(n.toFixed(2)));
    return ['Baseline left (0, 0)', 'Baseline right (' + f(d.L) + ', 0)', 'Far right (' + f(d.L) + ', ' + f(d.W) + ')', 'Far left (0, ' + f(d.W) + ')'];
  }
  export function calLandmarkList(): HS.CalLandmark[] {
    const g = currentGame();
    return calLandmarks(g ? g.court_standard : 'FIBA');
  }
  export function calCurrentLandmark(c: CalState): HS.CalLandmark {
    const list = calLandmarkList();
    return list.find((l) => l.id === c.landmarkId) || list[0];
  }
  export function calCornerHint(c: CalState): string {
    const names = calCornerNames();
    const corners = calCorners();
    if (c.clicks.length < 4) {
      const nx = corners[c.clicks.length];
      return 'Click corner ' + (c.clicks.length + 1) + ' of 4: <strong>' + esc(names[c.clicks.length]) + '</strong> — that is court (' + nx[0] + ' m, ' + nx[1] + ' m).';
    }
    return 'All four corners placed. Saving re-derives pending calls when tracking data exists; confirmed and scratched calls stay as they are.';
  }
  export function calCornerMarksHtml(c: CalState): string {
    return c.clicks.map((pt, i) => '<span class="dd-calpt" style="left:' + ((pt.u / c.width) * 100).toFixed(2) + '%;top:' + ((pt.v / c.height) * 100).toFixed(2) + '%"><b>' + (i + 1) + '</b></span>').join('');
  }
  export interface CalGeometry { W: number; H: number; fs: number; mr: number }
  export function calCustomGeometry(c: CalState): CalGeometry {
    const W = c.width || 1, H = c.height || 1;
    const fs = Math.max(10, Math.min(W, H) * 0.028);
    return { W: W, H: H, fs: fs, mr: fs * 0.95 };
  }
  export function calCustomHint(c: CalState): string {
    return c.points.length + ' known point' + (c.points.length === 1 ? '' : 's') + ' placed. Click a landmark on the frame, or use arrow keys and Enter. More than 4 points are allowed — the server fits the best homography.';
  }
  export function calCustomGuidesHtml(c: CalState): string {
    const pv = c.preview;
    return pv ? (pv.guides || []).map((g) => {
      const pts = (g.points || []).map((p) => Number(p[0]).toFixed(1) + ',' + Number(p[1]).toFixed(1)).join(' ');
      if (!pts) return '';
      const cls = /boundary|outline|perimeter/i.test(g.name || '') ? 'dd-calguide bound' : 'dd-calguide';
      return '<polyline class="' + cls + '" data-guide="' + esc(g.name || '') + '" points="' + pts + '"/>';
    }).join('') : '';
  }
  export function calCustomHoopsHtml(c: CalState, geom: CalGeometry = calCustomGeometry(c)): string {
    const pv = c.preview;
    const fs = geom.fs, H = geom.H;
    return pv ? (pv.hoops || []).map((h) => {
      const r = Number.isFinite(h.radius_px) && h.radius_px > 0 ? h.radius_px : Math.max(8, H * 0.02);
      return '<g class="dd-calhoopg"><circle class="dd-calhoop" cx="' + Number(h.u).toFixed(1) + '" cy="' + Number(h.v).toFixed(1) + '" r="' + r.toFixed(1) + '"/>' +
        '<text class="dd-calhooplbl" x="' + Number(h.u).toFixed(1) + '" y="' + (Number(h.v) - r - fs * 0.3).toFixed(1) + '" font-size="' + (fs * 0.9).toFixed(1) + '" text-anchor="middle">' + esc(h.side || '') + '</text></g>';
    }).join('') : '';
  }
  export function calCustomMarksHtml(c: CalState, geom: CalGeometry = calCustomGeometry(c)): string {
    const fs = geom.fs, mr = geom.mr;
    return c.points.map((pt, i) => {
      const x = Number(pt.u).toFixed(1), y = Number(pt.v).toFixed(1);
      return '<g class="dd-calmark" data-landmark="' + esc(pt.landmarkId) + '">' +
        '<circle class="dd-calmarkdot" cx="' + x + '" cy="' + y + '" r="' + mr.toFixed(1) + '"/>' +
        '<text class="dd-calmarknum" x="' + x + '" y="' + y + '" font-size="' + fs.toFixed(1) + '" text-anchor="middle" dominant-baseline="central">' + (i + 1) + '</text>' +
        '<text class="dd-calmarklbl" x="' + x + '" y="' + (Number(pt.v) + mr + fs * 0.95).toFixed(1) + '" font-size="' + (fs * 0.82).toFixed(1) + '" text-anchor="middle">' + esc(pt.label) + '</text></g>';
    }).join('');
  }
  export function calPreviewCanSave(c: CalState): boolean {
    return calPreviewReady(c.points) && !c.previewLoading && !c.previewError && !!c.preview;
  }
  export function calibrationEditor(): string {
    const c = state.cal;
    if (!c.open) return '';
    if (!c.dataUrl) {
      const hint = c.mode === 'custom'
        ? 'Scrub the video below to a frame where the court lines are visible, then capture it.'
        : 'Scrub the video below to a frame where the whole court is visible (or leave it at the start if the frame is clear), then capture it.';
      return '<div class="dd-caleditor"><p class="dd-calhint">' + hint + '</p>' +
        '<video class="dd-calvid" controls preload="metadata" playsinline src="/api/games/' + state.gameId + '/video" aria-label="Game video for picking a calibration frame"></video>' +
        '<div class="dd-checkrow"><button type="button" class="dd-btn ink small" data-act="cal-capture">Capture this frame</button>' +
        '<button type="button" class="dd-btn line small" data-act="cal-close">Cancel</button></div></div>';
    }
    if (c.mode === 'custom') return customCalEditor(c);
    const names = calCornerNames();
    const cursor = c.cursor ? '<span class="dd-calcur" style="left:' + (c.cursor.u * 100).toFixed(2) + '%;top:' + (c.cursor.v * 100).toFixed(2) + '%" aria-hidden="true"></span>' : '';
    return '<div class="dd-caleditor">' +
      '<p class="dd-calhint">' + calCornerHint(c) + '</p>' +
      '<div class="dd-calstage" data-act="cal-click" data-focus-key="cal-stage" role="button" tabindex="0" aria-label="Captured frame. Click, or use arrow keys and Enter, to place the next court corner.">' +
        '<img src="' + c.dataUrl + '" alt="Captured video frame for manual court calibration" draggable="false" width="' + c.width + '" height="' + c.height + '">' + calCornerMarksHtml(c) + cursor + '</div>' +
      '<ol class="dd-calcornerlist">' + names.map((n, i) => '<li' + (i < c.clicks.length ? ' class="done"' : '') + '><b>' + (i + 1) + '</b> ' + esc(n) + '</li>').join('') + '</ol>' +
      '<div class="dd-checkrow">' +
        '<button type="button" class="dd-btn ink small" data-act="cal-save"' + (c.clicks.length === 4 ? '' : ' disabled') + '>Save calibration</button>' +
        '<button type="button" class="dd-btn line small" data-act="cal-undo"' + (c.clicks.length ? '' : ' disabled') + '>Undo point</button>' +
        '<button type="button" class="dd-btn line small" data-act="cal-retake">Retake frame</button>' +
        '<button type="button" class="dd-btn line small" data-act="cal-close">Cancel</button>' +
      '</div></div>';
  }
  export function customCalEditor(c: CalState): string {
    const list = calLandmarkList();
    const cur = calCurrentLandmark(c);
    const opts = list.map((l) => '<option value="' + esc(l.id) + '"' + (l.id === cur.id ? ' selected' : '') + '>' + esc(l.label) + '</option>').join('');
    const geom = calCustomGeometry(c);
    const W = geom.W, H = geom.H;
    const svg = '<svg class="dd-caloverlay" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" aria-hidden="true">' +
      '<g data-cal-guides>' + calCustomGuidesHtml(c) + '</g>' +
      '<g data-cal-hoops>' + calCustomHoopsHtml(c, geom) + '</g>' +
      '<g data-cal-marks>' + calCustomMarksHtml(c, geom) + '</g>' +
    '</svg>';
    const cursor = c.cursor ? '<span class="dd-calcur" style="left:' + (c.cursor.u * 100).toFixed(2) + '%;top:' + (c.cursor.v * 100).toFixed(2) + '%" aria-hidden="true"></span>' : '';
    const status = calPreviewStatus(c);
    const canSave = calPreviewCanSave(c);
    return '<div class="dd-caleditor dd-calcustom">' +
      '<p class="dd-calhint">' + calCustomHint(c) + '</p>' +
      '<div class="dd-callandmark"><label class="dd-field"><span>Landmark at click</span><select class="dd-select" data-change="cal-landmark" data-focus-key="cal-landmark" aria-label="Landmark at click">' + opts + '</select></label></div>' +
      '<div class="dd-calstage" data-act="cal-click" data-focus-key="cal-stage" role="button" tabindex="0" aria-label="Captured frame. Click, or use arrow keys and Enter, to place the selected landmark.">' +
        '<img src="' + c.dataUrl + '" alt="Captured video frame for manual court calibration" draggable="false" width="' + c.width + '" height="' + c.height + '">' + svg + cursor + '</div>' +
      '<p class="dd-calpreview' + (c.previewError && calPreviewReady(c.points) ? ' bad' : '') + '" role="status" data-cal-preview>' + esc(status) + '</p>' +
      '<div class="dd-checkrow">' +
        '<button type="button" class="dd-btn ink small" data-act="cal-save"' + (canSave ? '' : ' disabled') + '>Save calibration</button>' +
        '<button type="button" class="dd-btn line small" data-act="cal-undo"' + (c.points.length ? '' : ' disabled') + '>Undo point</button>' +
        '<button type="button" class="dd-btn line small" data-act="cal-retake">Retake frame</button>' +
        '<button type="button" class="dd-btn line small" data-act="cal-close">Cancel</button>' +
      '</div></div>';
  }
}
