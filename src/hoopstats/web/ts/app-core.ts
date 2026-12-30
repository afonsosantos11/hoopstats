/* HoopStats web UI — data loading, painting, polling and routing. */
'use strict';

namespace HSApp {
  // ---------- data loading ----------
  let shellLoaded = false;
  let shellVersion = 0;
  // Server-side shell/config/team changes go through these write paths; force one fresh shell fetch on the next route.
  export function invalidateShell(): void { shellVersion += 1; shellLoaded = false; }
  export async function loadShell(): Promise<void> {
    if (shellLoaded) {
      const route = parseHash();
      if (!route || route.view === 'games' || (route.gameId != null && state.games.some((g) => g.id === route.gameId))) return;
    }
    const version = shellVersion;
    const [teams, overview, config] = await Promise.all([api('/teams'), api('/games/overview'), api('/config')]);
    setTeams(teams);
    state.games = (overview && overview.games) || [];
    state.summaries = (overview && overview.summaries) || {};
    state.thresholds = (config && config.thresholds) || {};
    if (version === shellVersion) shellLoaded = true;
  }
  interface IdentityPageData {
    page: number;
    total: number;
    tracks: HS.Track[];
    reads: HS.JerseyRead[];
  }
  async function fetchIdentityPage(id: number, page: number): Promise<IdentityPageData> {
    const fetchPage = (p: number) => api('/games/' + id + '/identity?offset=' + (p * IDENTITY_PAGE_SIZE) + '&limit=' + IDENTITY_PAGE_SIZE + '&called_only=' + state.identityCalledOnly + '&on_court_only=' + state.identityOnCourtOnly);
    let wanted = Math.max(0, page);
    let data = await fetchPage(wanted);
    let total = Number(data && data.total) || 0;
    const pages = Math.max(1, Math.ceil(total / IDENTITY_PAGE_SIZE));
    if (wanted > pages - 1) {
      wanted = pages - 1;
      data = await fetchPage(wanted);
      total = Number(data && data.total) || 0;
    }
    return { page: wanted, total, tracks: (data && data.tracks) || [], reads: (data && data.reads) || [] };
  }
  function applyIdentityPage(data: IdentityPageData): void {
    state.identityPage = data.page;
    state.identityTotal = data.total;
    state.tracks = data.tracks;
    state.reads = data.reads;
    state.identityError = null;
  }
  function applyIdentityError(message?: string): void {
    state.identityError = message || 'Could not load player tracks.';
    state.tracks = []; state.reads = []; state.identityTotal = 0;
  }
  export async function refreshIdentity(): Promise<void> {
    const id = state.gameId;
    if (!id) return;
    const seq = ++runtime.identitySeq;
    runtime.identityPending += 1;
    try {
      const data = await fetchIdentityPage(id, state.identityPage);
      if (state.gameId !== id || seq !== runtime.identitySeq) return;
      applyIdentityPage(data);
    } catch (err) {
      if (state.gameId !== id || seq !== runtime.identitySeq) return;
      applyIdentityError(err && err.message);
    } finally {
      runtime.identityPending -= 1;
    }
  }
  export function markReviewRefreshPending(gameId: number): void {
    runtime.reviewRefreshPending = true;
    runtime.reviewRefreshPendingGame = gameId;
    runtime.reviewRefreshPendingToken += 1;
  }
  export function reviewRefreshPendingFor(gameId: number | null | undefined): boolean {
    return gameId != null && runtime.reviewRefreshPending && runtime.reviewRefreshPendingGame === gameId;
  }
  function clearReviewRefreshPending(gameId: number, token?: number): void {
    if (runtime.reviewRefreshPendingGame !== gameId) return;
    if (token !== undefined && runtime.reviewRefreshPendingToken !== token) return;
    runtime.reviewRefreshPending = false;
    runtime.reviewRefreshPendingGame = null;
  }
  function reviewRouteGameId(): number | null {
    if (runtime.routeSeq !== runtime.renderSeq) return null;
    if (runtime.routeView === 'review') return runtime.routeGameId;
    if (runtime.routeSeq === 0 && runtime.renderSeq === 0 && state.view === 'review') return state.gameId;
    return null;
  }
  export async function loadGame(id: number, includeIdentity = false, seq?: number, reviewView = true): Promise<void> {
    const identitySeq = ++runtime.identitySeq;
    const changed = state.gameId !== id;
    const reviewVersion = runtime.reviewVersion;
    const reviewFetchSeq = reviewView ? ++runtime.reviewFetchSeq : 0;
    const pendingGameAtStart = runtime.reviewRefreshPendingGame;
    const pendingTokenAtStart = runtime.reviewRefreshPendingToken;
    const identityPage = changed ? 0 : Math.max(0, state.identityPage);
    const identityPromise = includeIdentity
      ? fetchIdentityPage(id, identityPage).then(
          (data) => ({ ok: true as const, data }),
          (err) => ({ ok: false as const, error: (err && err.message) || 'Could not load player tracks.' }),
        )
      : Promise.resolve(null);
    const cachedGame = (state.games || []).find((g) => g.id === id);
    const gamePromise = cachedGame ? Promise.resolve(cachedGame) : api('/games/' + id);
    const presetsPromise = includeIdentity ? api('/presets') : Promise.resolve(null);
    const summary = state.summaries[id] || { pending: 0, status: 'idle', stage: null, progress: 0, eta_s: null, kind: null, error: null };
    const derivedAnalysis: HS.Analysis = {
      game_id: id,
      kind: summary.kind ?? null,
      stage: summary.stage ?? null,
      status: summary.status,
      progress: summary.progress || 0,
      eta_s: summary.eta_s ?? null,
      error: summary.error ?? null,
      updated_at: null,
    };
    const statePromise = reviewView
      ? api('/games/' + id + '/review-state')
      : includeIdentity ? Promise.resolve(null) : api('/games/' + id + '/stats');
    const analysisPromise = (includeIdentity || reviewView) ? Promise.resolve(derivedAnalysis) : Promise.resolve(null);
    const [game, loaded, analysis, presets, identity] = await Promise.all([
      gamePromise, statePromise, analysisPromise, presetsPromise, identityPromise,
    ]);
    const stats = reviewView
      ? loaded.stats
      : includeIdentity ? ({ pending_count: summary.pending } as HS.Stats) : loaded;
    const events = reviewView ? loaded.events || [] : [];
    if (seq !== undefined && seq !== runtime.renderSeq) return;
    if (state.gameId !== id) {
      state.selectedId = null; state.lastDecidedId = null;
      state.batchIds = []; state.undoSteps = []; runtime.undoBlocked.clear();
      state.identityPage = 0;
      state.filters = { period: '', group: 'all', team: '', confidence: 'all', player: 'all' };
    }
    state.gameId = id;
    state.game = game;
    state.analysis = analysis;
    if (reviewView) {
      const staleReview = reviewFetchSeq !== runtime.reviewFetchSeq ||
        reviewVersion !== runtime.reviewVersion ||
        runtime.reviewWrites > 0;
      if (staleReview) {
        markReviewRefreshPending(id);
        if (changed) {
          // Navigating to a different game: never leave the old game's review data under the new game id.
          // Apply the loaded state for the correct game and reconcile again once the write/render settles.
          state.stats = stats; state.events = events; state.queue = reviewQueue(events);
          runtime.reviewVersion += 1;
        }
      } else {
        state.stats = stats; state.events = events; state.queue = reviewQueue(events);
        runtime.reviewVersion += 1;
        if (pendingGameAtStart === id && runtime.reviewRefreshPendingToken === pendingTokenAtStart) clearReviewRefreshPending(id);
      }
    } else {
      state.stats = stats; state.events = events; state.queue = reviewQueue(events);
    }
    if (includeIdentity) state.presets = presets || [];
    if (includeIdentity) {
      if (identitySeq === runtime.identitySeq) {
        if (identity) {
          if (identity.ok) applyIdentityPage(identity.data);
          else applyIdentityError(identity.error);
        }
      } else if (changed) {
        await refreshIdentity();
      }
    } else {
      state.tracks = []; state.reads = []; state.identityTotal = 0; state.identityError = null;
    }
  }
  export async function refreshGame(): Promise<void> {
    const id = state.gameId;
    if (!id) return;
    const seq = runtime.renderSeq;
    const includeIdentity = state.view === 'setup';
    const reviewView = state.view === 'review';
    const reviewVersion = runtime.reviewVersion;
    const reviewFetchSeq = reviewView ? ++runtime.reviewFetchSeq : 0;
    const pendingGameAtStart = runtime.reviewRefreshPendingGame;
    const pendingTokenAtStart = runtime.reviewRefreshPendingToken;
    const identity = includeIdentity ? refreshIdentity() : Promise.resolve();
    const presetsPromise = includeIdentity ? api('/presets') : Promise.resolve(null);
    const stateUrl = reviewView ? '/review-state' : includeIdentity ? '/pending' : '/stats';
    const statePromise = api('/games/' + id + stateUrl);
    const [game, loaded, analysis, presets] = await Promise.all([
      api('/games/' + id), statePromise, api('/games/' + id + '/analysis'), presetsPromise,
    ]);
    invalidateShell();
    const stats = reviewView ? loaded.stats : loaded;
    const events = reviewView ? loaded.events || [] : [];
    if (state.gameId !== id || seq !== runtime.renderSeq) return;
    state.game = game;
    state.analysis = analysis;
    if (includeIdentity) state.presets = presets || [];
    if (reviewView) {
      const stale = reviewFetchSeq !== runtime.reviewFetchSeq || reviewVersion !== runtime.reviewVersion || runtime.reviewWrites > 0;
      if (stale) {
        markReviewRefreshPending(id);
      } else {
        state.stats = stats; state.events = events; state.queue = reviewQueue(events);
        runtime.reviewVersion += 1;
        if (pendingGameAtStart === id && runtime.reviewRefreshPendingToken === pendingTokenAtStart) clearReviewRefreshPending(id);
      }
    } else {
      state.stats = stats; state.events = events; state.queue = reviewQueue(events);
    }
    if (state.view !== 'setup') {
      runtime.identitySeq += 1;
      state.tracks = []; state.reads = []; state.identityTotal = 0; state.identityError = null;
    } else if (includeIdentity) {
      await identity;
    } else {
      await refreshIdentity();
    }
    if (reviewView) flushReviewRefreshPending();
  }
  export async function refreshEventState(): Promise<boolean> {
    const id = state.gameId;
    if (!id) return false;
    const seq = runtime.renderSeq;
    const version = runtime.reviewVersion;
    const fetchSeq = ++runtime.reviewFetchSeq;
    const pendingToken = runtime.reviewRefreshPendingToken;
    const res = await api('/games/' + id + '/review-state');
    if (seq !== runtime.renderSeq || state.gameId !== id) return false;
    if (fetchSeq !== runtime.reviewFetchSeq || version !== runtime.reviewVersion || runtime.reviewWrites > 0) {
      if (state.view === 'review' && reviewRouteGameId() === id) {
        markReviewRefreshPending(id);
        flushReviewRefreshPending();
      }
      return false;
    }
    state.stats = res.stats; state.events = res.events || []; state.queue = reviewQueue(state.events);
    runtime.reviewVersion += 1;
    if (runtime.reviewRefreshPendingGame === id && runtime.reviewRefreshPendingToken === pendingToken) clearReviewRefreshPending(id);
    return true;
  }

  export interface ReviewStatsDelta {
    pending_count: number;
    players: ({ player_id: number } & Record<string, number>)[];
    teams: { home: Record<string, number>; away: Record<string, number> };
    shots: { remove: number[]; add: HS.Shot[] };
  }
  export interface ReviewDelta {
    delta: 1;
    game_id: number;
    event: HS.Event | null;
    events: HS.Event[];
    deleted: number[];
    stats: ReviewStatsDelta;
  }
  export const REVIEW_DELTA_HEADERS: Record<string, string> = { 'X-HoopStats-Review-Delta': '1' };

  // Apply an authoritative server delta locally; returns false without mutation when it cannot be applied safely.
  export function applyReviewDelta(delta: ReviewDelta): boolean {
    const stats = state.stats;
    const sd = delta.stats;
    if (!stats || !sd || !Array.isArray(state.events) || !Array.isArray(delta.events) || !Array.isArray(delta.deleted)) return false;
    if (delta.delta !== 1 || typeof delta.game_id !== 'number') return false;
    if (!stats.teams || !stats.teams.home || !stats.teams.away || !Array.isArray(stats.players) || !Array.isArray(stats.shots)) return false;
    if (typeof sd.pending_count !== 'number' || !Number.isFinite(sd.pending_count)) return false;
    const sdTeams = sd.teams;
    if (!sdTeams || typeof sdTeams !== 'object' || !sdTeams.home || typeof sdTeams.home !== 'object' || !sdTeams.away || typeof sdTeams.away !== 'object') return false;
    if (!Array.isArray(sd.players) || !sd.shots || !Array.isArray(sd.shots.remove) || !Array.isArray(sd.shots.add)) return false;
    const numberFields = (fields: unknown, allowPlayerId: boolean): fields is Record<string, number> => {
      if (!fields || typeof fields !== 'object' || Array.isArray(fields)) return false;
      for (const key of Object.keys(fields)) {
        if (allowPlayerId && key === 'player_id') continue;
        if (typeof (fields as Record<string, unknown>)[key] !== 'number') return false;
      }
      return true;
    };
    if (!numberFields(sdTeams.home, false) || !numberFields(sdTeams.away, false)) return false;
    const playerRows = new Map<number, HS.PlayerStats>();
    for (const row of stats.players) playerRows.set(row.player_id, row);
    for (const pd of sd.players) {
      if (!pd || typeof pd !== 'object' || typeof pd.player_id !== 'number' || !playerRows.has(pd.player_id)) return false;
      if (!numberFields(pd, true)) return false;
    }
    for (const id of delta.deleted) if (typeof id !== 'number') return false;
    for (const id of sd.shots.remove) if (typeof id !== 'number') return false;
    for (const shot of sd.shots.add) {
      if (!shot || typeof shot !== 'object' || typeof shot.start_s !== 'number' || (shot.event_id != null && typeof shot.event_id !== 'number')) return false;
    }
    for (const e of delta.events) {
      if (!e || typeof e !== 'object' || typeof e.id !== 'number' || typeof e.start_s !== 'number' || typeof e.type !== 'string' || typeof e.status !== 'string') return false;
    }
    const removeIds = new Set<number>(delta.deleted);
    const changed = delta.events.slice().sort((a, b) => a.start_s - b.start_s || a.id - b.id);
    for (const e of changed) removeIds.add(e.id);
    const kept = state.events.filter((e) => !removeIds.has(e.id));
    const merged: HS.Event[] = [];
    let i = 0, j = 0;
    while (i < kept.length && j < changed.length) {
      const a = kept[i], b = changed[j];
      if (a.start_s < b.start_s || (a.start_s === b.start_s && a.id < b.id)) { merged.push(a); i++; }
      else { merged.push(b); j++; }
    }
    while (i < kept.length) merged.push(kept[i++]);
    while (j < changed.length) merged.push(changed[j++]);
    const nextQueue = reviewQueue(merged);
    const shotRemove = new Set<number>(sd.shots.remove);
    const shotAdd = sd.shots.add;
    const nextShots = (shotRemove.size || shotAdd.length)
      ? (shotRemove.size ? stats.shots.filter((s) => s.event_id == null || !shotRemove.has(s.event_id)) : stats.shots.slice())
        .concat(shotAdd)
        .sort((a, b) => (Number(a.start_s) || 0) - (Number(b.start_s) || 0) || (Number(a.event_id) || 0) - (Number(b.event_id) || 0))
      : stats.shots;
    const applyFields = (target: Record<string, unknown>, fields: Record<string, number>) => {
      for (const key of Object.keys(fields)) {
        if (key === 'player_id' || key === 'team_id' || key === 'name' || key === 'number' || key === 'minutes') continue;
        target[key] = (Number(target[key]) || 0) + fields[key];
      }
    };
    state.events = merged;
    state.queue = nextQueue;
    stats.pending_count = sd.pending_count;
    applyFields(stats.teams.home as unknown as Record<string, unknown>, sdTeams.home);
    applyFields(stats.teams.away as unknown as Record<string, unknown>, sdTeams.away);
    for (const pd of sd.players) {
      const row = playerRows.get(pd.player_id);
      if (row) applyFields(row as unknown as Record<string, unknown>, pd);
    }
    if (nextShots !== stats.shots) stats.shots = nextShots;
    runtime.reviewVersion += 1;
    return true;
  }

  function hasRunnableReviewRefreshPending(): boolean {
    const gid = runtime.reviewRefreshPendingGame;
    return runtime.reviewRefreshPending && gid != null && runtime.reviewWrites === 0 &&
      state.view === 'review' && state.gameId === gid && runtime.renderedSeq === runtime.renderSeq && !runtime.reviewRefreshInFlight;
  }

  export function flushReviewRefreshPending(): void {
    const gid = runtime.reviewRefreshPendingGame;
    if (!hasRunnableReviewRefreshPending()) return;
    const startToken = runtime.reviewRefreshPendingToken;
    runtime.reviewRefreshInFlight = true;
    void refreshEventState().then((ok) => {
      runtime.reviewRefreshInFlight = false;
      if (ok && state.view === 'review') paint();
      if (hasRunnableReviewRefreshPending()) setTimeout(() => flushReviewRefreshPending(), 0);
    }).catch(() => {
      runtime.reviewRefreshInFlight = false;
      // Retry a newer pending marker, but keep the same marker pending for later triggers after network failure.
      if (runtime.reviewRefreshPendingToken !== startToken && hasRunnableReviewRefreshPending()) setTimeout(() => flushReviewRefreshPending(), 0);
    });
  }

  // ---------- paint ----------
  export function paint() {
    const root = document.getElementById('app');
    if (!root) return;
    const active = document.activeElement as HTMLElement | null;
    const focusKey = active && root.contains(active) && active.dataset ? active.dataset.focusKey || null : null;
    const oldVideo = root.querySelector<HTMLVideoElement>('video.dd-video');
    if (oldVideo) state.videoEl = oldVideo;
    const gidKey = state.gameId == null ? null : String(state.gameId);
    if (state.videoEl && state.videoKey !== gidKey) {
      try { state.videoEl.pause(); } catch (err) { /* ignore */ }
      state.videoEl = null; state.videoKey = null; state.videoSeekKey = null;
    }
    if (state.videoEl && state.view !== 'review') { try { state.videoEl.pause(); } catch (err) { /* ignore */ } }
    let content: string;
    if (state.view === 'games') content = gamesView();
    else if (state.view === 'stats') content = statsView();
    else if (state.view === 'setup') content = setupView();
    else content = reviewView();
    root.innerHTML = shell(state.view, content);
    root.dataset.paintedView = state.view;
    root.dataset.paintedGame = state.gameId == null ? '' : String(state.gameId);
    afterPaint();
    if (focusKey) {
      const target = Array.from(root.querySelectorAll<HTMLSelectElement | HTMLButtonElement>('[data-focus-key]')).find((el) => el.dataset.focusKey === focusKey);
      if (target && !target.disabled) {
        try { target.focus({ preventScroll: true }); } catch (err) { target.focus(); }
      }
    }
  }

  // Selection-only repaint: keep the shell, queue, filter/jump controls and video in place.
  export function paintSelection(): void {
    const root = document.getElementById('app');
    if (!root || state.view !== 'review' || root.dataset.paintedView !== 'review' || root.dataset.paintedGame !== String(state.gameId) || !currentGame()) {
      paint();
      return;
    }
    const visible = filteredQueue();
    const cur = currentPending(visible);
    if (!cur) { paint(); return; }
    const desk = root.querySelector<HTMLElement>('.dd-desk');
    const meta = root.querySelector<HTMLElement>('.dd-meta');
    const title = root.querySelector<HTMLElement>('.dd-title');
    const sub = root.querySelector<HTMLElement>('.dd-sub');
    const callrow = root.querySelector<HTMLElement>('.dd-callrow');
    const side = root.querySelector<HTMLElement>('.dd-evidence');
    let queue = root.querySelector<HTMLElement>('.dd-queue');
    const jump = root.querySelector<HTMLSelectElement>('[data-change="jump-call"]');
    if (!desk || !meta || !title || !sub || !callrow || !side || !queue) { paint(); return; }
    const w = queueWindowRange(visible, cur);
    let card: HTMLElement | null;
    if (w.windowed) {
      const oldStart = queue.dataset.windowStart;
      const oldEnd = queue.dataset.windowEnd;
      const prev = queue.previousElementSibling;
      const info = prev && prev.classList.contains('dd-queueinfo') ? prev as HTMLElement : null;
      if (oldStart == null || oldEnd == null || !info || !jump) { paint(); return; }
      const idx = visible.findIndex((q) => q.id === cur.id);
      if (idx < Number(oldStart) || idx >= Number(oldEnd)) {
        const fresh = queueParts(visible, cur);
        if (!fresh.window.windowed || !fresh.info || !fresh.queue) { paint(); return; }
        info.outerHTML = fresh.info;
        queue.outerHTML = fresh.queue;
        queue = root.querySelector<HTMLElement>('.dd-queue');
        if (!queue) { paint(); return; }
      }
      card = queue.querySelector<HTMLElement>('.dd-qcard[data-id="' + cur.id + '"]');
      if (!card) { paint(); return; }
    } else {
      card = queue.querySelector<HTMLElement>('.dd-qcard[data-id="' + cur.id + '"]');
      if (!card) { paint(); return; }
    }
    const parts = reviewCallParts(cur, false, visible);
    if (!updateReviewEvidence(side, cur, parts.evidence)) { paint(); return; }
    meta.innerHTML = parts.meta;
    title.innerHTML = parts.title;
    sub.innerHTML = parts.sub;
    callrow.innerHTML = parts.callrow;
    queue.querySelectorAll<HTMLElement>('.dd-qcard.on').forEach((el) => el.classList.remove('on'));
    queue.querySelectorAll<HTMLElement>('.dd-qcard[aria-current]').forEach((el) => el.removeAttribute('aria-current'));
    card.classList.add('on');
    card.setAttribute('aria-current', 'true');
    if (jump) {
      if (jump.hasAttribute('data-lazy-jump')) {
        jump.innerHTML = jumpOptionHtml(cur, true);
      } else {
        const prevOpt = jump.options[jump.selectedIndex];
        jump.value = String(cur.id);
        const nextOpt = jump.options[jump.selectedIndex];
        if (prevOpt && prevOpt !== nextOpt) prevOpt.removeAttribute('selected');
        if (nextOpt && !nextOpt.hasAttribute('selected')) nextOpt.setAttribute('selected', '');
      }
    }
    const chip = root.querySelector<HTMLElement>('.dd-frame .dd-fchip');
    if (chip) chip.textContent = parts.clock;
    afterPaint();
  }

  // Panel-local review repaint: patch decided/manual/edit/add-call panels in place and keep shell, queue, evidence and video.
  export type ReviewPanel = 'decided' | 'manual' | 'addcall' | 'edit';
  const REVIEW_PANEL_SELECTOR: Record<ReviewPanel, string> = {
    decided: '.dd-decided[aria-label="Decided calls"]',
    manual: '.dd-manuallist',
    addcall: '.dd-addcall',
    edit: '.dd-edit',
  };
  const REVIEW_FLOW_PANELS: ReviewPanel[] = ['addcall', 'edit', 'decided', 'manual'];
  function reviewPanelHtml(panel: ReviewPanel): string {
    if (panel === 'decided') return decidedList();
    if (panel === 'manual') return manualList();
    if (panel === 'addcall') return manualAddForm();
    return editPanel();
  }
  export function paintReviewPanels(panels: ReviewPanel[]): void {
    const root = document.getElementById('app');
    const game = currentGame();
    if (!root || state.view !== 'review' || root.dataset.paintedView !== 'review' || root.dataset.paintedGame !== String(state.gameId) || !game) {
      paint();
      return;
    }
    const cur = currentPending();
    let host: HTMLElement;
    let keys: HTMLElement | null = null;
    if (cur) {
      const desk = root.querySelector<HTMLElement>('.dd-desk');
      const left = desk ? desk.querySelector<HTMLElement>(':scope > .dd-left') : null;
      const keyrow = left ? left.querySelector<HTMLElement>(':scope > .dd-keys') : null;
      const frame = left ? left.querySelector<HTMLElement>(':scope > .dd-frame') : null;
      const complete = !!desk && !!left && !!keyrow && !!frame && !!desk.querySelector(':scope > .dd-evidence') &&
        !!left.querySelector(':scope > .dd-meta') && !!left.querySelector(':scope > .dd-title') &&
        !!left.querySelector(':scope > .dd-sub') && !!left.querySelector(':scope > .dd-callrow') &&
        !!left.querySelector(':scope > .dd-filters') && !!left.querySelector(':scope > .dd-queue') &&
        (!game.video_path || frame.hasAttribute('data-video-host'));
      if (!complete || !left) { paint(); return; }
      host = left;
      keys = keyrow;
    } else {
      const flow = root.querySelector<HTMLElement>('.dd-flow');
      if (!flow || !flow.querySelector(':scope > .dd-empty') || (state.queue.length && !flow.querySelector(':scope > .dd-filters'))) { paint(); return; }
      host = flow;
    }
    const nodeFor = (panel: ReviewPanel): HTMLElement | null => host.querySelector<HTMLElement>(':scope > ' + REVIEW_PANEL_SELECTOR[panel]);
    for (const panel of panels) {
      const html = reviewPanelHtml(panel);
      const node = nodeFor(panel);
      if (node) {
        if (html) node.outerHTML = html;
        else node.remove();
        continue;
      }
      if (!html) continue;
      if (panel === 'decided' || panel === 'manual') { paint(); return; }
      if (keys) {
        if (panel === 'addcall') keys.insertAdjacentHTML('afterend', html);
        else (nodeFor('addcall') || keys).insertAdjacentHTML('afterend', html);
      } else {
        let next: HTMLElement | null = null;
        for (let i = REVIEW_FLOW_PANELS.indexOf(panel) + 1; i < REVIEW_FLOW_PANELS.length && !next; i++) next = nodeFor(REVIEW_FLOW_PANELS[i]);
        if (next) next.insertAdjacentHTML('beforebegin', html);
        else host.insertAdjacentHTML('beforeend', html);
      }
    }
    afterPaint();
  }

  // Games view incremental updates: patch roster/list nodes in place, fall back to full paint if expected DOM is missing.
  interface GamesDom {
    root: HTMLElement;
    gamesCard: HTMLElement;
    glist: HTMLElement;
    rosterCard: HTMLElement;
  }
  function gamesIncrementalRoot(): GamesDom | null {
    const root = document.getElementById('app');
    if (!root || state.view !== 'games' || root.dataset.paintedView !== 'games' || root.dataset.paintedGame !== '') return null;
    const gamesCard = root.querySelector<HTMLElement>('.dd-games .dd-card[aria-label="Your games"]');
    const glist = gamesCard ? gamesCard.querySelector<HTMLElement>('.dd-glist') : null;
    const rosterCard = root.querySelector<HTMLElement>('.dd-gamesside .dd-card[aria-label="Teams and rosters"]');
    if (!gamesCard || !glist || !rosterCard) return null;
    if (!rosterCard.querySelector('form[data-form="add-team"]') || !rosterCard.querySelector('.dd-cardhead > span')) return null;
    return { root, gamesCard, glist, rosterCard };
  }
  function teamBlockIn(rosterCard: HTMLElement, teamId: number): HTMLElement | null {
    return rosterCard.querySelector<HTMLElement>('.dd-teamblock[data-team-id="' + teamId + '"]');
  }
  function findPlayerNode(roster: HTMLElement, playerId: number): Element | null {
    let found: Element | null = null;
    for (const child of Array.from(roster.children)) {
      const isChip = child.matches('[data-player-id]') && child.getAttribute('data-player-id') === String(playerId);
      const isForm = child.matches('form[data-form="edit-player"]') && child.getAttribute('data-id') === String(playerId);
      if (isChip || isForm) {
        if (found) return null;
        found = child;
      }
    }
    return found;
  }
  function rosterHasPlayers(roster: HTMLElement): boolean {
    return Array.from(roster.children).some((el) => el.matches('[data-player-id]') || el.matches('form[data-form="edit-player"]'));
  }
  function syncRosterCardCount(rosterCard: HTMLElement): void {
    const span = rosterCard.querySelector<HTMLElement>('.dd-cardhead > span');
    if (span) span.textContent = state.teams.length + ' team' + (state.teams.length === 1 ? '' : 's');
  }
  function syncTeamPlayerCount(block: HTMLElement, team: HS.Team): void {
    const small = block.querySelector<HTMLElement>('.dd-teamname small');
    if (small) small.textContent = teamPlayersLabel(team);
    const btn = block.querySelector<HTMLElement>('[data-act="roster-toggle"]');
    if (btn) {
      const label = teamPlayersLabel(team);
      btn.setAttribute('aria-label', (btn.getAttribute('aria-expanded') === 'true' ? 'Hide' : 'Show') + ' roster for ' + team.name + ' (' + label + ')');
    }
  }
  function syncGamesNewGameForm(root: HTMLElement): boolean {
    const gamesCard = root.querySelector<HTMLElement>('.dd-games .dd-card[aria-label="Your games"]');
    const glist = gamesCard ? gamesCard.querySelector<HTMLElement>('.dd-glist') : null;
    if (!gamesCard || !glist) return false;
    const form = gamesCard.querySelector<HTMLFormElement>('form[data-form="new-game"]');
    if (!state.gamesFormOpen) {
      if (form) form.remove();
      return true;
    }
    if (state.teams.length < 2) {
      if (form) form.outerHTML = newGameForm();
      else glist.insertAdjacentHTML('beforebegin', newGameForm());
      return true;
    }
    if (!form) {
      glist.insertAdjacentHTML('beforebegin', newGameForm());
      return true;
    }
    const home = form.querySelector<HTMLSelectElement>('select[name="home"]');
    const away = form.querySelector<HTMLSelectElement>('select[name="away"]');
    if (!home || !away) {
      form.outerHTML = newGameForm();
      return true;
    }
    home.innerHTML = newGameSelectOptions(false);
    away.innerHTML = newGameSelectOptions(true);
    return true;
  }

  export function paintGamesFormState(): void {
    const ctx = gamesIncrementalRoot();
    if (!ctx) { paint(); return; }
    const form = ctx.gamesCard.querySelector<HTMLFormElement>('form[data-form="new-game"]');
    if (state.gamesFormOpen) {
      if (!form) ctx.glist.insertAdjacentHTML('beforebegin', newGameForm());
      else if (!syncGamesNewGameForm(ctx.root)) { paint(); return; }
    } else if (form) {
      form.remove();
    }
    afterPaint();
  }

  export function paintGamesTeamAdded(team: HS.Team): void {
    const ctx = gamesIncrementalRoot();
    if (!ctx) { paint(); return; }
    if (teamBlockIn(ctx.rosterCard, team.id)) { paint(); return; }
    const empty = ctx.rosterCard.querySelector('.dd-emptyline');
    if (empty) empty.remove();
    const addForm = ctx.rosterCard.querySelector('form[data-form="add-team"]')!;
    addForm.insertAdjacentHTML('beforebegin', teamBlockHtml(team));
    syncRosterCardCount(ctx.rosterCard);
    if (!syncGamesNewGameForm(ctx.root)) { paint(); return; }
    afterPaint();
  }

  export function paintGamesTeamRemoved(teamId: number): void {
    const ctx = gamesIncrementalRoot();
    if (!ctx) { paint(); return; }
    const block = teamBlockIn(ctx.rosterCard, teamId);
    if (!block) { paint(); return; }
    block.remove();
    if (!state.teams.length) {
      const addForm = ctx.rosterCard.querySelector('form[data-form="add-team"]')!;
      if (!ctx.rosterCard.querySelector('.dd-emptyline')) addForm.insertAdjacentHTML('beforebegin', teamsEmptyHtml());
    }
    syncRosterCardCount(ctx.rosterCard);
    if (!syncGamesNewGameForm(ctx.root)) { paint(); return; }
    afterPaint();
  }

  export function paintGamesTeamRenamed(team: HS.Team): void {
    const ctx = gamesIncrementalRoot();
    if (!ctx) { paint(); return; }
    const block = teamBlockIn(ctx.rosterCard, team.id);
    if (!block) { paint(); return; }
    const affected = state.games.filter((g) => g.home_team_id === team.id || g.away_team_id === team.id);
    const lines: HTMLElement[] = [];
    for (const g of affected) {
      const li = ctx.root.querySelector<HTMLElement>('.dd-games .dd-glist li.dd-growwrap[data-game-id="' + g.id + '"]');
      const p = li ? li.querySelector<HTMLElement>('.dd-gmain > p') : null;
      if (!p) { paint(); return; }
      lines.push(p);
    }
    block.outerHTML = teamBlockHtml(team);
    for (let i = 0; i < affected.length; i++) lines[i].outerHTML = gameRowLine(affected[i]);
    if (!syncGamesNewGameForm(ctx.root)) { paint(); return; }
    afterPaint();
  }

  export function paintGamesPlayerAdded(teamId: number, player: HS.Player): void {
    const ctx = gamesIncrementalRoot();
    if (!ctx) { paint(); return; }
    const team = teamOf(teamId);
    const block = teamBlockIn(ctx.rosterCard, teamId);
    const roster = block ? block.querySelector<HTMLElement>('.dd-rosterc') : null;
    if (!team || !block || !roster) { paint(); return; }
    const expanded = isRosterExpanded(team);
    const domExpanded = !roster.classList.contains('dd-rostercollapsed');
    if (!expanded || !domExpanded) {
      roster.outerHTML = teamRosterHtml(team);
      syncTeamPlayerCount(block, team);
      afterPaint();
      return;
    }
    if (findPlayerNode(roster, player.id)) { paint(); return; }
    const none = roster.querySelector('.none');
    if (none) none.remove();
    roster.insertAdjacentHTML('beforeend', playerChipHtml(player, team));
    syncTeamPlayerCount(block, team);
    afterPaint();
  }

  export function paintGamesPlayerRemoved(teamId: number, playerId: number): void {
    const ctx = gamesIncrementalRoot();
    if (!ctx) { paint(); return; }
    const team = teamOf(teamId);
    const block = teamBlockIn(ctx.rosterCard, teamId);
    const roster = block ? block.querySelector<HTMLElement>('.dd-rosterc') : null;
    if (!team || !block || !roster) { paint(); return; }
    const expanded = isRosterExpanded(team);
    const domExpanded = !roster.classList.contains('dd-rostercollapsed');
    const crossedLimit = roster.hasAttribute('data-roster-expanded') && (team.players || []).length <= ROSTER_COLLAPSE_LIMIT;
    if (!expanded || !domExpanded || crossedLimit) {
      roster.outerHTML = teamRosterHtml(team);
      syncTeamPlayerCount(block, team);
      afterPaint();
      return;
    }
    const node = findPlayerNode(roster, playerId);
    if (!node) { paint(); return; }
    node.remove();
    if (!rosterHasPlayers(roster)) {
      if (!roster.querySelector('.none')) roster.insertAdjacentHTML('beforeend', '<span class="none">No players yet</span>');
    }
    syncTeamPlayerCount(block, team);
    afterPaint();
  }

  export function paintGamesPlayerEditor(playerId: number): void {
    const ctx = gamesIncrementalRoot();
    if (!ctx) { paint(); return; }
    const player = playerInfo(playerId);
    if (!player) { paint(); return; }
    const team = teamOf(player.team.id);
    const block = team ? teamBlockIn(ctx.rosterCard, team.id) : null;
    const roster = block ? block.querySelector<HTMLElement>('.dd-rosterc') : null;
    if (!team || !block || !roster) { paint(); return; }
    if (roster.classList.contains('dd-rostercollapsed')) {
      roster.outerHTML = teamRosterHtml(team);
      const btn = block.querySelector<HTMLElement>('[data-act="roster-toggle"][data-team="' + team.id + '"]');
      if (btn) { try { btn.focus({ preventScroll: true }); } catch (err) { btn.focus(); } }
      afterPaint();
      return;
    }
    const node = findPlayerNode(roster, playerId);
    if (!node) { paint(); return; }
    const editing = state.rosterEditId === playerId;
    if (editing !== node.matches('form[data-form="edit-player"]')) {
      node.outerHTML = editing ? playerEditFormHtml(player) : playerChipHtml(player, team);
    }
    if (!editing && (team.players || []).length > ROSTER_COLLAPSE_LIMIT && !isRosterExpanded(team) && !roster.classList.contains('dd-rostercollapsed')) {
      roster.outerHTML = teamRosterHtml(team);
      const btn = block.querySelector<HTMLElement>('[data-act="roster-toggle"][data-team="' + team.id + '"]');
      if (btn) { try { btn.focus({ preventScroll: true }); } catch (err) { btn.focus(); } }
    }
    afterPaint();
  }

  export function toggleTeamRoster(teamId: number): void {
    const team = state.teams.find((t) => t.id === teamId);
    if (!team) { paint(); return; }
    const players = team.players || [];
    if (players.length <= ROSTER_COLLAPSE_LIMIT) return;
    const expanded = isRosterExpanded(team);
    state.rosterExpanded[teamId] = !expanded;
    if (expanded && state.rosterEditId != null && players.some((p) => p.id === state.rosterEditId)) state.rosterEditId = null;
    const ctx = gamesIncrementalRoot();
    if (!ctx) { paint(); return; }
    const block = teamBlockIn(ctx.rosterCard, teamId);
    const roster = block ? block.querySelector<HTMLElement>('.dd-rosterc') : null;
    if (!block || !roster) { paint(); return; }
    roster.outerHTML = teamRosterHtml(team);
    syncTeamPlayerCount(block, team);
    const btn = block.querySelector<HTMLElement>('[data-act="roster-toggle"][data-team="' + teamId + '"]');
    if (btn) { try { btn.focus({ preventScroll: true }); } catch (err) { btn.focus(); } }
    afterPaint();
  }

  export function showMoreGames(): void {
    const sorted = gamesSorted();
    const total = sorted.length;
    if (total <= GAMES_PAGE_SIZE) return;
    const prev = gamesVisibleCount(total);
    if (prev >= total) return;
    const next = Math.min(total, prev + GAMES_PAGE_SIZE);
    state.gamesVisible = next;
    const ctx = gamesIncrementalRoot();
    if (!ctx) { paint(); return; }
    const rows = Array.from(ctx.glist.querySelectorAll<HTMLElement>('li.dd-growwrap[data-game-id]'));
    const matches = rows.length === prev && rows.every((row, i) => row.dataset.gameId === String(sorted[i].id));
    const more = ctx.gamesCard.querySelector<HTMLElement>('[data-games-more]');
    if (!matches || !more) { paint(); return; }
    rows[rows.length - 1].insertAdjacentHTML('afterend', sorted.slice(prev, next).map(gameRow).join(''));
    more.outerHTML = gamesMoreHtml(total, next);
    const nextBtn = ctx.gamesCard.querySelector<HTMLElement>('[data-act="games-show-more"]');
    if (nextBtn) { try { nextBtn.focus({ preventScroll: true }); } catch (err) { nextBtn.focus(); } }
    afterPaint();
  }

  const calHtmlCache = new WeakMap<Element, string>();
  function syncCalHtml(el: Element, html: string): void {
    if (calHtmlCache.get(el) === html) return;
    calHtmlCache.set(el, html);
    el.innerHTML = html;
  }
  function syncCalText(el: Element, text: string): void {
    if (el.textContent !== text) el.textContent = text;
  }
  function syncCalCursor(stage: HTMLElement, c: CalState): void {
    let cur = stage.querySelector<HTMLElement>('.dd-calcur');
    if (!c.cursor) {
      if (cur) cur.remove();
      return;
    }
    if (!cur) {
      cur = document.createElement('span');
      cur.className = 'dd-calcur';
      cur.setAttribute('aria-hidden', 'true');
      stage.appendChild(cur);
    }
    const left = (c.cursor.u * 100).toFixed(2) + '%';
    const top = (c.cursor.v * 100).toFixed(2) + '%';
    if (cur.style.left !== left) cur.style.left = left;
    if (cur.style.top !== top) cur.style.top = top;
  }
  function syncCornerMarks(stage: HTMLElement, c: CalState): void {
    const marks = Array.from(stage.querySelectorAll<HTMLElement>('.dd-calpt'));
    const cursor = stage.querySelector<HTMLElement>('.dd-calcur');
    for (let i = 0; i < c.clicks.length; i++) {
      const pt = c.clicks[i];
      let mark = marks[i];
      if (!mark) {
        mark = document.createElement('span');
        mark.className = 'dd-calpt';
        const b = document.createElement('b');
        b.textContent = String(i + 1);
        mark.appendChild(b);
        stage.insertBefore(mark, cursor);
      } else {
        let b = mark.querySelector('b');
        if (!b) { b = document.createElement('b'); mark.appendChild(b); }
        const num = String(i + 1);
        if (b.textContent !== num) b.textContent = num;
      }
      const left = ((pt.u / c.width) * 100).toFixed(2) + '%';
      const top = ((pt.v / c.height) * 100).toFixed(2) + '%';
      if (mark.style.left !== left) mark.style.left = left;
      if (mark.style.top !== top) mark.style.top = top;
    }
    for (let i = c.clicks.length; i < marks.length; i++) marks[i].remove();
  }

  function calibrationSetupRoot(): HTMLElement | null {
    const root = document.getElementById('app');
    if (!root || state.view !== 'setup' || root.dataset.paintedView !== 'setup' || root.dataset.paintedGame !== String(state.gameId) || !currentGame()) return null;
    return root;
  }

  // Calibration-only repaint: replace one card, keep Identity and the rest of Setup alive.
  export function paintCalibrationCard(): void {
    const root = calibrationSetupRoot();
    if (!root) { paint(); return; }
    const card = root.querySelector<HTMLElement>('.dd-card[aria-label="Camera calibration"]');
    if (!card) { paint(); return; }
    card.outerHTML = calibrationCard();
    afterPaint();
  }

  // Calibration editor transition (open/capture/retake/close): keep the card, video and identity DOM.
  export function paintCalibrationEditor(): void {
    const root = calibrationSetupRoot();
    if (!root) { paint(); return; }
    const slot = root.querySelector<HTMLElement>('[data-cal-editor]');
    if (!slot) { paintCalibrationCard(); return; }
    slot.innerHTML = calibrationEditor();
    afterPaint();
  }

  // Calibration interaction (click/keyboard/undo/landmark/preview): patch only changed calibration nodes.
  export function paintCalibrationIncremental(): void {
    const root = calibrationSetupRoot();
    if (!root) { paint(); return; }
    const c = state.cal;
    if (!c.open || !c.dataUrl) { paintCalibrationEditor(); return; }
    const editor = root.querySelector<HTMLElement>('.dd-caleditor');
    if (!editor) { paint(); return; }
    const stage = editor.querySelector<HTMLElement>('.dd-calstage');
    const hint = editor.querySelector<HTMLElement>('.dd-calhint');
    const saveBtn = editor.querySelector<HTMLButtonElement>('[data-act="cal-save"]');
    const undoBtn = editor.querySelector<HTMLButtonElement>('[data-act="cal-undo"]');
    if (!stage || !stage.querySelector('img') || !hint || !saveBtn || !undoBtn) { paint(); return; }
    if (c.mode === 'custom') {
      const overlay = stage.querySelector<SVGSVGElement>('svg.dd-caloverlay');
      const guides = overlay ? overlay.querySelector<SVGGElement>('[data-cal-guides]') : null;
      const hoops = overlay ? overlay.querySelector<SVGGElement>('[data-cal-hoops]') : null;
      const marks = overlay ? overlay.querySelector<SVGGElement>('[data-cal-marks]') : null;
      const status = editor.querySelector<HTMLElement>('[data-cal-preview]');
      const select = editor.querySelector<HTMLSelectElement>('[data-change="cal-landmark"]');
      if (!overlay || !guides || !hoops || !marks || !status || !select) { paint(); return; }
      syncCalText(hint, calCustomHint(c));
      const geom = calCustomGeometry(c);
      syncCalHtml(guides, calCustomGuidesHtml(c));
      syncCalHtml(hoops, calCustomHoopsHtml(c, geom));
      syncCalHtml(marks, calCustomMarksHtml(c, geom));
      syncCalCursor(stage, c);
      const cur = calCurrentLandmark(c);
      if (select.value !== cur.id) select.value = cur.id;
      syncCalText(status, calPreviewStatus(c));
      const bad = !!(c.previewError && calPreviewReady(c.points));
      if (status.classList.contains('bad') !== bad) status.classList.toggle('bad', bad);
      saveBtn.disabled = !calPreviewCanSave(c);
      undoBtn.disabled = !c.points.length;
    } else {
      const list = editor.querySelector<HTMLOListElement>('.dd-calcornerlist');
      if (!list) { paint(); return; }
      syncCalHtml(hint, calCornerHint(c));
      syncCornerMarks(stage, c);
      syncCalCursor(stage, c);
      const items = list.querySelectorAll<HTMLElement>('li');
      for (let i = 0; i < items.length; i++) {
        const done = i < c.clicks.length;
        if (items[i].classList.contains('done') !== done) items[i].classList.toggle('done', done);
      }
      saveBtn.disabled = c.clicks.length !== 4;
      undoBtn.disabled = !c.clicks.length;
    }
    afterPaint();
  }

  // Upload state repaint: toggle only the Setup upload form state and progress box, keeping the cards and Identity DOM.
  export function paintUploadState(): void {
    const root = document.getElementById('app');
    const g = currentGame();
    if (!root || state.view !== 'setup' || root.dataset.paintedView !== 'setup' || root.dataset.paintedGame !== String(state.gameId) || !g) {
      paint();
      return;
    }
    const form = root.querySelector<HTMLFormElement>('.dd-card[aria-label="Video and periods"] form[data-form="upload-video"]');
    const input = form ? form.querySelector<HTMLInputElement>('input[type="file"][name="file"]') : null;
    const button = form ? form.querySelector<HTMLButtonElement>('button[type="submit"]') : null;
    const next = form ? form.nextElementSibling : null;
    const hasBox = !!next && next.classList.contains('dd-upload');
    const anchor = hasBox ? next!.nextElementSibling : next;
    if (!form || !input || !button || !anchor || !anchor.matches('form[data-form="court-standard"]')) {
      paint();
      return;
    }
    const up = state.upload;
    const disabled = !!up;
    if (input.disabled !== disabled) input.disabled = disabled;
    if (button.disabled !== disabled) button.disabled = disabled;
    const buttonHtml = uploadButtonHtml(up, !!g.video_path);
    if (button.innerHTML !== buttonHtml) button.innerHTML = buttonHtml;
    if (up) {
      if (hasBox) next!.outerHTML = uploadBoxHtml(up);
      else form.insertAdjacentHTML('afterend', uploadBoxHtml(up));
    } else if (hasBox) {
      next!.remove();
    }
    afterPaint();
  }

  export function afterPaint() {
    clearTimeout(runtime.pollTimer!);
    runtime.pollTimer = null;
    if (state.view === 'games') {
      clearTimeout(runtime.pollTimer!);
      const running = state.games.some((g) => { const sm = state.summaries[g.id]; return sm && (sm.status === 'queued' || sm.status === 'running'); });
      if (running && !document.hidden) runtime.pollTimer = setTimeout(async () => {
        runtime.pollTimer = null;
        if (state.view !== 'games' || document.hidden) return;
        const before = gamesSummaryRows();
        await refreshActiveSummaries();
        if (state.view !== 'games') return;
        if (paintGamesSummaryChanges(before)) afterPaint();
        else paint();
      }, 2000);
      return;
    }
    if (state.view === 'setup') { schedulePoll(); return; }
    if (state.view !== 'review') return;
    const g = currentGame();
    const host = $('.dd-frame[data-video-host]');
    if (host && g && g.video_path) {
      const gidKey = String(g.id);
      const cur = currentPending();
      const posterTime = cur ? Math.max(0, Number(cur.start_s) || 0) : 0;
      const posterUrl = '/api/games/' + g.id + '/frame.jpg?t=' + posterTime.toFixed(3);
      let v = state.videoEl;
      if (!v || state.videoKey !== gidKey) {
        v = document.createElement('video');
        v.className = 'dd-video';
        v.controls = true; v.preload = 'metadata'; v.playsInline = true;
        v.setAttribute('aria-label', 'Game footage');
        v.src = '/api/games/' + g.id + '/video';
        v.poster = posterUrl;
        state.videoEl = v; state.videoKey = gidKey; state.videoSeekKey = null;
      }
      if (v.parentNode !== host) host.insertBefore(v, host.firstChild);
      if (cur) {
        const key = gidKey + ':' + cur.id;
        if (state.videoSeekKey !== key) {
          state.videoSeekKey = key;
          if (v.readyState < 2 && v.getAttribute('poster') !== posterUrl) v.poster = posterUrl;
          const t = Number(cur.start_s) || 0;
          const seek = () => {
            try { v.currentTime = Math.min(t + 0.01, Math.max(0, (Number.isFinite(v.duration) ? v.duration : t + 1) - 0.05)); } catch (err) { /* ignore */ }
          };
          if (v.readyState >= 1) seek(); else v.addEventListener('loadedmetadata', seek, { once: true });
        }
      }
    }
    schedulePoll();
  }

  export function schedulePoll() {
    clearTimeout(runtime.pollTimer!);
    runtime.pollTimer = null;
    if (document.hidden) return;
    const a = state.analysis;
    const view = state.view;
    if ((view !== 'setup' && view !== 'review') || !a || (a.status !== 'queued' && a.status !== 'running')) return;
    runtime.pollTimer = setTimeout(async () => {
      runtime.pollTimer = null;
      if (document.hidden) return;
      const gid = state.gameId;
      try {
        const analysis = await api('/games/' + gid + '/analysis');
        if (state.gameId !== gid || state.view !== view) return;
        const prevStatus = state.analysis ? state.analysis.status : null;
        state.analysis = analysis;
        const active = analysis.status === 'queued' || analysis.status === 'running';
        if (active) {
          if (view === 'setup') updateAnalysisProgress(analysis);
          else if (prevStatus !== analysis.status) paint();
          else updateProgressPill(analysis);
          schedulePoll();
          return;
        }
        if (analysis.status === 'done') toast('Analysis complete', 'ok');
        else toast('Analysis failed' + (analysis.error ? ': ' + analysis.error : ''), 'bad');
        try { await refreshGame(); } catch (err) { toast(err.message || 'Could not refresh the game', 'bad'); }
        if (state.gameId !== gid || state.view !== view) return;
        paint();
      } catch (err) { if (state.gameId === gid && state.view === view) schedulePoll(); }
    }, 1400);
  }

  export function updateProgressPill(analysis: HS.Analysis): void {
    const eta = formatEta(analysis.eta_s);
    const text = 'Analyzing' + (analysis.stage ? ' · ' + analysis.stage : '') + ' · ' + Math.round((analysis.progress || 0) * 100) + '%' + (eta ? ' · ' + eta : '');
    document.querySelectorAll('.dd-meta .dd-pill.warn, .dd-empty-note .dd-pill.warn').forEach((el) => { el.textContent = text; });
  }

  export function updateAnalysisProgress(analysis: HS.Analysis): void {
    const card = document.querySelector('.dd-card[aria-label="Video analysis"]');
    if (!card) return;
    const pill = card.querySelector<HTMLElement>('[data-analysis-pill]');
    if (pill) pill.textContent = ANALYSIS_LABELS[analysis.status] || analysis.status;
    const stage = card.querySelector<HTMLElement>('[data-analysis-stage]');
    const eta = formatEta(analysis.eta_s);
    if (stage) stage.textContent = (analysis.stage || 'queued') + ' · ' + Math.round((analysis.progress || 0) * 100) + '%' + (eta ? ' · ' + eta : '');
    const bar = card.querySelector<HTMLElement>('[data-analysis-progress]');
    if (bar) {
      const prog = Math.max(0, Math.min(1, analysis.progress || 0));
      bar.setAttribute('aria-valuenow', String(Math.round(prog * 100)));
      const fill = bar.querySelector<HTMLElement>('i');
      if (fill) fill.style.transform = 'scaleX(' + prog.toFixed(3) + ')';
    }
  }

  interface GamesSummaryRow {
    status: string | null;
    cls: string;
    label: string;
    href: string;
  }
  function gamesSummaryRows(): Record<number, GamesSummaryRow> {
    const rows: Record<number, GamesSummaryRow> = {};
    for (const g of state.games) {
      const sm = state.summaries[g.id];
      const [cls, label] = gameBadge(g);
      rows[g.id] = { status: sm ? sm.status : null, cls, label, href: gameRowHref(g) };
    }
    return rows;
  }
  // Patch only game rows whose badge/href changed; false requests a full paint on transitions or missing DOM.
  function paintGamesSummaryChanges(before: Record<number, GamesSummaryRow>): boolean {
    const ctx = gamesIncrementalRoot();
    if (!ctx) return false;
    const sorted = gamesSorted();
    const visible = new Set(sorted.slice(0, gamesVisibleCount(sorted.length)).map((g) => g.id));
    const patches: { link: HTMLElement; badge: HTMLElement; cls: string; label: string; href: string }[] = [];
    for (const g of state.games) {
      if (!visible.has(g.id)) continue;
      const prev = before[g.id];
      const sm = state.summaries[g.id];
      if (!prev || prev.status !== (sm ? sm.status : null)) return false;
      const [cls, label] = gameBadge(g);
      const href = gameRowHref(g);
      if (cls === prev.cls && label === prev.label && href === prev.href) continue;
      const row = ctx.glist.querySelector<HTMLElement>('li.dd-growwrap[data-game-id="' + g.id + '"]');
      const link = row ? row.querySelector<HTMLElement>('a.dd-grow') : null;
      const badge = link ? link.querySelector<HTMLElement>('.dd-badge') : null;
      if (!row || !link || !badge || !badge.querySelector('i') || !badge.lastChild || badge.lastChild.nodeType !== Node.TEXT_NODE) return false;
      patches.push({ link, badge, cls, label, href });
    }
    for (const p of patches) {
      const cls = 'dd-badge ' + p.cls;
      if (p.badge.className !== cls) p.badge.className = cls;
      if (p.badge.textContent !== p.label) (p.badge.lastChild as Text).nodeValue = p.label;
      if (p.link.getAttribute('href') !== p.href) p.link.setAttribute('href', p.href);
    }
    return true;
  }

  const ACTIVE_SUMMARY_OVERVIEW_THRESHOLD = 8;
  export async function refreshActiveSummaries(): Promise<void> {
    const ids = (state.games || []).filter((g) => {
      const sm = state.summaries[g.id];
      return !sm || sm.status === 'queued' || sm.status === 'running';
    }).map((g) => g.id);
    if (!ids.length) return;
    if (ids.length >= ACTIVE_SUMMARY_OVERVIEW_THRESHOLD) {
      try {
        const overview = await api('/games/overview');
        const summaries = overview && overview.summaries;
        if (summaries && typeof summaries === 'object') {
          for (const g of state.games) {
            const sm = summaries[g.id];
            if (sm) state.summaries[g.id] = sm;
          }
          return;
        }
      } catch (err) { return; }
    }
    await Promise.all(ids.map(async (id) => {
      try {
        const an = await api('/games/' + id + '/analysis');
        const prev = state.summaries[id];
        const active = an.status === 'queued' || an.status === 'running';
        if (active && prev) {
          state.summaries[id] = { pending: prev.pending, status: an.status, stage: an.stage, progress: an.progress, eta_s: an.eta_s, kind: an.kind, error: an.error };
        } else {
          const st = await api('/games/' + id + '/pending');
          state.summaries[id] = { pending: st.pending_count, status: an.status, stage: an.stage, progress: an.progress, eta_s: an.eta_s, kind: an.kind, error: an.error };
        }
      } catch (err) { /* keep the previous summary */ }
    }));
  }

  export async function render(): Promise<void> {
    const seq = ++runtime.renderSeq;
    runtime.identitySeq += 1;
    clearTimeout(runtime.pollTimer!);
    runtime.pollTimer = null;
    const initialRoute = parseHash();
    runtime.routeSeq = seq;
    runtime.routeView = initialRoute ? initialRoute.view : (state.view || 'games');
    runtime.routeGameId = initialRoute ? (initialRoute.view === 'games' ? null : initialRoute.gameId) : (state.view === 'games' ? null : state.gameId);
    let view: View = state.view || 'games';
    let gid: number | null = null;
    try {
      await loadShell();
      if (seq !== runtime.renderSeq) return;
      if (!parseHash()) {
        const want = state.games.length ? '#/g/' + state.games[state.games.length - 1].id + '/review' : '#/games';
        try { history.replaceState(null, '', want); } catch (err) { /* ignore */ }
      }
      const route = parseHash() || { view: state.view || 'games', gameId: state.gameId };
      view = route.view || 'games';
      gid = view === 'games' ? null : route.gameId;
      if (view !== 'games' && (!gid || !state.games.some((g) => g.id === gid))) {
        view = 'games'; gid = null;
      }
      runtime.routeView = view;
      runtime.routeGameId = gid;
      if (runtime.reviewRefreshPendingGame != null && (view !== 'review' || gid !== runtime.reviewRefreshPendingGame)) {
        runtime.reviewRefreshPending = false;
        runtime.reviewRefreshPendingGame = null;
      }
      const previousGameId = state.gameId;
      if (view !== 'games') {
        if (gid == null) return;
        await loadGame(gid, view === 'setup', seq, view === 'review');
        if (seq !== runtime.renderSeq) return;
      }
      state.view = view; state.gameId = gid;
      runtime.routeView = view; runtime.routeGameId = gid;
      if (runtime.reviewRefreshPendingGame != null && (view !== 'review' || gid !== runtime.reviewRefreshPendingGame)) {
        runtime.reviewRefreshPending = false;
        runtime.reviewRefreshPendingGame = null;
      }
      const gameChanged = view !== 'games' && gid !== previousGameId;
      if (gameChanged || view !== 'review') {
        state.editId = null; state.manualOpen = false;
        state.filters = { period: '', group: 'all', team: '', confidence: 'all', player: 'all' };
      }
      if (view !== 'games') state.rosterEditId = null;
      if (gameChanged || view !== 'setup') { state.cal = blankCal(); state.presetsShowAll = false; state.segmentsExpanded = {}; }
      if (gameChanged || view !== 'stats') state.statsExpanded = {};
      if (view === 'games') { state.gamesVisible = GAMES_PAGE_SIZE; state.rosterExpanded = {}; state.segmentsExpanded = {}; state.game = null; state.stats = null; state.queue = []; state.events = []; state.analysis = null; state.tracks = []; state.reads = []; state.identityTotal = 0; state.identityError = null; state.selectedId = null; state.batchIds = []; state.undoSteps = []; runtime.undoBlocked.clear(); }
      const want = view === 'games' ? '#/games' : '#/g/' + gid + '/' + view;
      if (location.hash !== want) { try { history.replaceState(null, '', want); } catch (err) { /* ignore */ } }
      runtime.renderedSeq = seq;
      paint();
      flushReviewRefreshPending();
    } catch (err) {
      if (seq !== runtime.renderSeq) return;
      invalidateShell();
      if (view !== 'games' && gid != null && err && err.message === 'game ' + gid + ' not found') {
        try { history.replaceState(null, '', '#/games'); } catch (e) { /* ignore */ }
        return render();
      }
      const root = document.getElementById('app');
      if (root) root.innerHTML = shell(view, '<div class="dd-page"><div class="dd-empty"><h1>Could not load HoopStats.</h1><p>' + esc(err.message || String(err)) + '</p><div class="dd-emptybtns"><button type="button" class="dd-btn ink" data-act="reload">Try again</button></div></div></div>');
      toast(err.message || 'Could not load', 'bad');
    }
  }
}
