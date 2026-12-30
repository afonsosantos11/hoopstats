/* HoopStats web UI — data loading, painting, polling and routing. */
'use strict';
var HSApp;
(function (HSApp) {
    // ---------- data loading ----------
    let shellLoaded = false;
    let shellVersion = 0;
    // Server-side shell/config/team changes go through these write paths; force one fresh shell fetch on the next route.
    function invalidateShell() { shellVersion += 1; shellLoaded = false; }
    HSApp.invalidateShell = invalidateShell;
    async function loadShell() {
        if (shellLoaded) {
            const route = HSApp.parseHash();
            if (!route || route.view === 'games' || (route.gameId != null && HSApp.state.games.some((g) => g.id === route.gameId)))
                return;
        }
        const version = shellVersion;
        const [teams, overview, config] = await Promise.all([HSApp.api('/teams'), HSApp.api('/games/overview'), HSApp.api('/config')]);
        HSApp.setTeams(teams);
        HSApp.state.games = (overview && overview.games) || [];
        HSApp.state.summaries = (overview && overview.summaries) || {};
        HSApp.state.thresholds = (config && config.thresholds) || {};
        if (version === shellVersion)
            shellLoaded = true;
    }
    HSApp.loadShell = loadShell;
    async function fetchIdentityPage(id, page) {
        const fetchPage = (p) => HSApp.api('/games/' + id + '/identity?offset=' + (p * HSApp.IDENTITY_PAGE_SIZE) + '&limit=' + HSApp.IDENTITY_PAGE_SIZE + '&called_only=' + HSApp.state.identityCalledOnly + '&on_court_only=' + HSApp.state.identityOnCourtOnly);
        let wanted = Math.max(0, page);
        let data = await fetchPage(wanted);
        let total = Number(data && data.total) || 0;
        const pages = Math.max(1, Math.ceil(total / HSApp.IDENTITY_PAGE_SIZE));
        if (wanted > pages - 1) {
            wanted = pages - 1;
            data = await fetchPage(wanted);
            total = Number(data && data.total) || 0;
        }
        return { page: wanted, total, tracks: (data && data.tracks) || [], reads: (data && data.reads) || [] };
    }
    function applyIdentityPage(data) {
        HSApp.state.identityPage = data.page;
        HSApp.state.identityTotal = data.total;
        HSApp.state.tracks = data.tracks;
        HSApp.state.reads = data.reads;
        HSApp.state.identityError = null;
    }
    function applyIdentityError(message) {
        HSApp.state.identityError = message || 'Could not load player tracks.';
        HSApp.state.tracks = [];
        HSApp.state.reads = [];
        HSApp.state.identityTotal = 0;
    }
    async function refreshIdentity() {
        const id = HSApp.state.gameId;
        if (!id)
            return;
        const seq = ++HSApp.runtime.identitySeq;
        HSApp.runtime.identityPending += 1;
        try {
            const data = await fetchIdentityPage(id, HSApp.state.identityPage);
            if (HSApp.state.gameId !== id || seq !== HSApp.runtime.identitySeq)
                return;
            applyIdentityPage(data);
        }
        catch (err) {
            if (HSApp.state.gameId !== id || seq !== HSApp.runtime.identitySeq)
                return;
            applyIdentityError(err && err.message);
        }
        finally {
            HSApp.runtime.identityPending -= 1;
        }
    }
    HSApp.refreshIdentity = refreshIdentity;
    function markReviewRefreshPending(gameId) {
        HSApp.runtime.reviewRefreshPending = true;
        HSApp.runtime.reviewRefreshPendingGame = gameId;
        HSApp.runtime.reviewRefreshPendingToken += 1;
    }
    HSApp.markReviewRefreshPending = markReviewRefreshPending;
    function reviewRefreshPendingFor(gameId) {
        return gameId != null && HSApp.runtime.reviewRefreshPending && HSApp.runtime.reviewRefreshPendingGame === gameId;
    }
    HSApp.reviewRefreshPendingFor = reviewRefreshPendingFor;
    function clearReviewRefreshPending(gameId, token) {
        if (HSApp.runtime.reviewRefreshPendingGame !== gameId)
            return;
        if (token !== undefined && HSApp.runtime.reviewRefreshPendingToken !== token)
            return;
        HSApp.runtime.reviewRefreshPending = false;
        HSApp.runtime.reviewRefreshPendingGame = null;
    }
    function reviewRouteGameId() {
        if (HSApp.runtime.routeSeq !== HSApp.runtime.renderSeq)
            return null;
        if (HSApp.runtime.routeView === 'review')
            return HSApp.runtime.routeGameId;
        if (HSApp.runtime.routeSeq === 0 && HSApp.runtime.renderSeq === 0 && HSApp.state.view === 'review')
            return HSApp.state.gameId;
        return null;
    }
    async function loadGame(id, includeIdentity = false, seq, reviewView = true) {
        const identitySeq = ++HSApp.runtime.identitySeq;
        const changed = HSApp.state.gameId !== id;
        const reviewVersion = HSApp.runtime.reviewVersion;
        const reviewFetchSeq = reviewView ? ++HSApp.runtime.reviewFetchSeq : 0;
        const pendingGameAtStart = HSApp.runtime.reviewRefreshPendingGame;
        const pendingTokenAtStart = HSApp.runtime.reviewRefreshPendingToken;
        const identityPage = changed ? 0 : Math.max(0, HSApp.state.identityPage);
        const identityPromise = includeIdentity
            ? fetchIdentityPage(id, identityPage).then((data) => ({ ok: true, data }), (err) => ({ ok: false, error: (err && err.message) || 'Could not load player tracks.' }))
            : Promise.resolve(null);
        const cachedGame = (HSApp.state.games || []).find((g) => g.id === id);
        const gamePromise = cachedGame ? Promise.resolve(cachedGame) : HSApp.api('/games/' + id);
        const presetsPromise = includeIdentity ? HSApp.api('/presets') : Promise.resolve(null);
        const summary = HSApp.state.summaries[id] || { pending: 0, status: 'idle', stage: null, progress: 0, eta_s: null, kind: null, error: null };
        const derivedAnalysis = {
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
            ? HSApp.api('/games/' + id + '/review-state')
            : includeIdentity ? Promise.resolve(null) : HSApp.api('/games/' + id + '/stats');
        const analysisPromise = (includeIdentity || reviewView) ? Promise.resolve(derivedAnalysis) : Promise.resolve(null);
        const [game, loaded, analysis, presets, identity] = await Promise.all([
            gamePromise, statePromise, analysisPromise, presetsPromise, identityPromise,
        ]);
        const stats = reviewView
            ? loaded.stats
            : includeIdentity ? { pending_count: summary.pending } : loaded;
        const events = reviewView ? loaded.events || [] : [];
        if (seq !== undefined && seq !== HSApp.runtime.renderSeq)
            return;
        if (HSApp.state.gameId !== id) {
            HSApp.state.selectedId = null;
            HSApp.state.lastDecidedId = null;
            HSApp.state.batchIds = [];
            HSApp.state.undoSteps = [];
            HSApp.runtime.undoBlocked.clear();
            HSApp.state.identityPage = 0;
            HSApp.state.filters = { period: '', group: 'all', team: '', confidence: 'all', player: 'all' };
        }
        HSApp.state.gameId = id;
        HSApp.state.game = game;
        HSApp.state.analysis = analysis;
        if (reviewView) {
            const staleReview = reviewFetchSeq !== HSApp.runtime.reviewFetchSeq ||
                reviewVersion !== HSApp.runtime.reviewVersion ||
                HSApp.runtime.reviewWrites > 0;
            if (staleReview) {
                markReviewRefreshPending(id);
                if (changed) {
                    // Navigating to a different game: never leave the old game's review data under the new game id.
                    // Apply the loaded state for the correct game and reconcile again once the write/render settles.
                    HSApp.state.stats = stats;
                    HSApp.state.events = events;
                    HSApp.state.queue = HSApp.reviewQueue(events);
                    HSApp.runtime.reviewVersion += 1;
                }
            }
            else {
                HSApp.state.stats = stats;
                HSApp.state.events = events;
                HSApp.state.queue = HSApp.reviewQueue(events);
                HSApp.runtime.reviewVersion += 1;
                if (pendingGameAtStart === id && HSApp.runtime.reviewRefreshPendingToken === pendingTokenAtStart)
                    clearReviewRefreshPending(id);
            }
        }
        else {
            HSApp.state.stats = stats;
            HSApp.state.events = events;
            HSApp.state.queue = HSApp.reviewQueue(events);
        }
        if (includeIdentity)
            HSApp.state.presets = presets || [];
        if (includeIdentity) {
            if (identitySeq === HSApp.runtime.identitySeq) {
                if (identity) {
                    if (identity.ok)
                        applyIdentityPage(identity.data);
                    else
                        applyIdentityError(identity.error);
                }
            }
            else if (changed) {
                await refreshIdentity();
            }
        }
        else {
            HSApp.state.tracks = [];
            HSApp.state.reads = [];
            HSApp.state.identityTotal = 0;
            HSApp.state.identityError = null;
        }
    }
    HSApp.loadGame = loadGame;
    async function refreshGame() {
        const id = HSApp.state.gameId;
        if (!id)
            return;
        const seq = HSApp.runtime.renderSeq;
        const includeIdentity = HSApp.state.view === 'setup';
        const reviewView = HSApp.state.view === 'review';
        const reviewVersion = HSApp.runtime.reviewVersion;
        const reviewFetchSeq = reviewView ? ++HSApp.runtime.reviewFetchSeq : 0;
        const pendingGameAtStart = HSApp.runtime.reviewRefreshPendingGame;
        const pendingTokenAtStart = HSApp.runtime.reviewRefreshPendingToken;
        const identity = includeIdentity ? refreshIdentity() : Promise.resolve();
        const presetsPromise = includeIdentity ? HSApp.api('/presets') : Promise.resolve(null);
        const stateUrl = reviewView ? '/review-state' : includeIdentity ? '/pending' : '/stats';
        const statePromise = HSApp.api('/games/' + id + stateUrl);
        const [game, loaded, analysis, presets] = await Promise.all([
            HSApp.api('/games/' + id), statePromise, HSApp.api('/games/' + id + '/analysis'), presetsPromise,
        ]);
        invalidateShell();
        const stats = reviewView ? loaded.stats : loaded;
        const events = reviewView ? loaded.events || [] : [];
        if (HSApp.state.gameId !== id || seq !== HSApp.runtime.renderSeq)
            return;
        HSApp.state.game = game;
        HSApp.state.analysis = analysis;
        if (includeIdentity)
            HSApp.state.presets = presets || [];
        if (reviewView) {
            const stale = reviewFetchSeq !== HSApp.runtime.reviewFetchSeq || reviewVersion !== HSApp.runtime.reviewVersion || HSApp.runtime.reviewWrites > 0;
            if (stale) {
                markReviewRefreshPending(id);
            }
            else {
                HSApp.state.stats = stats;
                HSApp.state.events = events;
                HSApp.state.queue = HSApp.reviewQueue(events);
                HSApp.runtime.reviewVersion += 1;
                if (pendingGameAtStart === id && HSApp.runtime.reviewRefreshPendingToken === pendingTokenAtStart)
                    clearReviewRefreshPending(id);
            }
        }
        else {
            HSApp.state.stats = stats;
            HSApp.state.events = events;
            HSApp.state.queue = HSApp.reviewQueue(events);
        }
        if (HSApp.state.view !== 'setup') {
            HSApp.runtime.identitySeq += 1;
            HSApp.state.tracks = [];
            HSApp.state.reads = [];
            HSApp.state.identityTotal = 0;
            HSApp.state.identityError = null;
        }
        else if (includeIdentity) {
            await identity;
        }
        else {
            await refreshIdentity();
        }
        if (reviewView)
            flushReviewRefreshPending();
    }
    HSApp.refreshGame = refreshGame;
    async function refreshEventState() {
        const id = HSApp.state.gameId;
        if (!id)
            return false;
        const seq = HSApp.runtime.renderSeq;
        const version = HSApp.runtime.reviewVersion;
        const fetchSeq = ++HSApp.runtime.reviewFetchSeq;
        const pendingToken = HSApp.runtime.reviewRefreshPendingToken;
        const res = await HSApp.api('/games/' + id + '/review-state');
        if (seq !== HSApp.runtime.renderSeq || HSApp.state.gameId !== id)
            return false;
        if (fetchSeq !== HSApp.runtime.reviewFetchSeq || version !== HSApp.runtime.reviewVersion || HSApp.runtime.reviewWrites > 0) {
            if (HSApp.state.view === 'review' && reviewRouteGameId() === id) {
                markReviewRefreshPending(id);
                flushReviewRefreshPending();
            }
            return false;
        }
        HSApp.state.stats = res.stats;
        HSApp.state.events = res.events || [];
        HSApp.state.queue = HSApp.reviewQueue(HSApp.state.events);
        HSApp.runtime.reviewVersion += 1;
        if (HSApp.runtime.reviewRefreshPendingGame === id && HSApp.runtime.reviewRefreshPendingToken === pendingToken)
            clearReviewRefreshPending(id);
        return true;
    }
    HSApp.refreshEventState = refreshEventState;
    HSApp.REVIEW_DELTA_HEADERS = { 'X-HoopStats-Review-Delta': '1' };
    // Apply an authoritative server delta locally; returns false without mutation when it cannot be applied safely.
    function applyReviewDelta(delta) {
        const stats = HSApp.state.stats;
        const sd = delta.stats;
        if (!stats || !sd || !Array.isArray(HSApp.state.events) || !Array.isArray(delta.events) || !Array.isArray(delta.deleted))
            return false;
        if (delta.delta !== 1 || typeof delta.game_id !== 'number')
            return false;
        if (!stats.teams || !stats.teams.home || !stats.teams.away || !Array.isArray(stats.players) || !Array.isArray(stats.shots))
            return false;
        if (typeof sd.pending_count !== 'number' || !Number.isFinite(sd.pending_count))
            return false;
        const sdTeams = sd.teams;
        if (!sdTeams || typeof sdTeams !== 'object' || !sdTeams.home || typeof sdTeams.home !== 'object' || !sdTeams.away || typeof sdTeams.away !== 'object')
            return false;
        if (!Array.isArray(sd.players) || !sd.shots || !Array.isArray(sd.shots.remove) || !Array.isArray(sd.shots.add))
            return false;
        const numberFields = (fields, allowPlayerId) => {
            if (!fields || typeof fields !== 'object' || Array.isArray(fields))
                return false;
            for (const key of Object.keys(fields)) {
                if (allowPlayerId && key === 'player_id')
                    continue;
                if (typeof fields[key] !== 'number')
                    return false;
            }
            return true;
        };
        if (!numberFields(sdTeams.home, false) || !numberFields(sdTeams.away, false))
            return false;
        const playerRows = new Map();
        for (const row of stats.players)
            playerRows.set(row.player_id, row);
        for (const pd of sd.players) {
            if (!pd || typeof pd !== 'object' || typeof pd.player_id !== 'number' || !playerRows.has(pd.player_id))
                return false;
            if (!numberFields(pd, true))
                return false;
        }
        for (const id of delta.deleted)
            if (typeof id !== 'number')
                return false;
        for (const id of sd.shots.remove)
            if (typeof id !== 'number')
                return false;
        for (const shot of sd.shots.add) {
            if (!shot || typeof shot !== 'object' || typeof shot.start_s !== 'number' || (shot.event_id != null && typeof shot.event_id !== 'number'))
                return false;
        }
        for (const e of delta.events) {
            if (!e || typeof e !== 'object' || typeof e.id !== 'number' || typeof e.start_s !== 'number' || typeof e.type !== 'string' || typeof e.status !== 'string')
                return false;
        }
        const removeIds = new Set(delta.deleted);
        const changed = delta.events.slice().sort((a, b) => a.start_s - b.start_s || a.id - b.id);
        for (const e of changed)
            removeIds.add(e.id);
        const kept = HSApp.state.events.filter((e) => !removeIds.has(e.id));
        const merged = [];
        let i = 0, j = 0;
        while (i < kept.length && j < changed.length) {
            const a = kept[i], b = changed[j];
            if (a.start_s < b.start_s || (a.start_s === b.start_s && a.id < b.id)) {
                merged.push(a);
                i++;
            }
            else {
                merged.push(b);
                j++;
            }
        }
        while (i < kept.length)
            merged.push(kept[i++]);
        while (j < changed.length)
            merged.push(changed[j++]);
        const nextQueue = HSApp.reviewQueue(merged);
        const shotRemove = new Set(sd.shots.remove);
        const shotAdd = sd.shots.add;
        const nextShots = (shotRemove.size || shotAdd.length)
            ? (shotRemove.size ? stats.shots.filter((s) => s.event_id == null || !shotRemove.has(s.event_id)) : stats.shots.slice())
                .concat(shotAdd)
                .sort((a, b) => (Number(a.start_s) || 0) - (Number(b.start_s) || 0) || (Number(a.event_id) || 0) - (Number(b.event_id) || 0))
            : stats.shots;
        const applyFields = (target, fields) => {
            for (const key of Object.keys(fields)) {
                if (key === 'player_id' || key === 'team_id' || key === 'name' || key === 'number' || key === 'minutes')
                    continue;
                target[key] = (Number(target[key]) || 0) + fields[key];
            }
        };
        HSApp.state.events = merged;
        HSApp.state.queue = nextQueue;
        stats.pending_count = sd.pending_count;
        applyFields(stats.teams.home, sdTeams.home);
        applyFields(stats.teams.away, sdTeams.away);
        for (const pd of sd.players) {
            const row = playerRows.get(pd.player_id);
            if (row)
                applyFields(row, pd);
        }
        if (nextShots !== stats.shots)
            stats.shots = nextShots;
        HSApp.runtime.reviewVersion += 1;
        return true;
    }
    HSApp.applyReviewDelta = applyReviewDelta;
    function hasRunnableReviewRefreshPending() {
        const gid = HSApp.runtime.reviewRefreshPendingGame;
        return HSApp.runtime.reviewRefreshPending && gid != null && HSApp.runtime.reviewWrites === 0 &&
            HSApp.state.view === 'review' && HSApp.state.gameId === gid && HSApp.runtime.renderedSeq === HSApp.runtime.renderSeq && !HSApp.runtime.reviewRefreshInFlight;
    }
    function flushReviewRefreshPending() {
        const gid = HSApp.runtime.reviewRefreshPendingGame;
        if (!hasRunnableReviewRefreshPending())
            return;
        const startToken = HSApp.runtime.reviewRefreshPendingToken;
        HSApp.runtime.reviewRefreshInFlight = true;
        void refreshEventState().then((ok) => {
            HSApp.runtime.reviewRefreshInFlight = false;
            if (ok && HSApp.state.view === 'review')
                paint();
            if (hasRunnableReviewRefreshPending())
                setTimeout(() => flushReviewRefreshPending(), 0);
        }).catch(() => {
            HSApp.runtime.reviewRefreshInFlight = false;
            // Retry a newer pending marker, but keep the same marker pending for later triggers after network failure.
            if (HSApp.runtime.reviewRefreshPendingToken !== startToken && hasRunnableReviewRefreshPending())
                setTimeout(() => flushReviewRefreshPending(), 0);
        });
    }
    HSApp.flushReviewRefreshPending = flushReviewRefreshPending;
    // ---------- paint ----------
    function paint() {
        const root = document.getElementById('app');
        if (!root)
            return;
        const active = document.activeElement;
        const focusKey = active && root.contains(active) && active.dataset ? active.dataset.focusKey || null : null;
        const oldVideo = root.querySelector('video.dd-video');
        if (oldVideo)
            HSApp.state.videoEl = oldVideo;
        const gidKey = HSApp.state.gameId == null ? null : String(HSApp.state.gameId);
        if (HSApp.state.videoEl && HSApp.state.videoKey !== gidKey) {
            try {
                HSApp.state.videoEl.pause();
            }
            catch (err) { /* ignore */ }
            HSApp.state.videoEl = null;
            HSApp.state.videoKey = null;
            HSApp.state.videoSeekKey = null;
        }
        if (HSApp.state.videoEl && HSApp.state.view !== 'review') {
            try {
                HSApp.state.videoEl.pause();
            }
            catch (err) { /* ignore */ }
        }
        let content;
        if (HSApp.state.view === 'games')
            content = HSApp.gamesView();
        else if (HSApp.state.view === 'stats')
            content = HSApp.statsView();
        else if (HSApp.state.view === 'setup')
            content = HSApp.setupView();
        else
            content = HSApp.reviewView();
        root.innerHTML = HSApp.shell(HSApp.state.view, content);
        root.dataset.paintedView = HSApp.state.view;
        root.dataset.paintedGame = HSApp.state.gameId == null ? '' : String(HSApp.state.gameId);
        afterPaint();
        if (focusKey) {
            const target = Array.from(root.querySelectorAll('[data-focus-key]')).find((el) => el.dataset.focusKey === focusKey);
            if (target && !target.disabled) {
                try {
                    target.focus({ preventScroll: true });
                }
                catch (err) {
                    target.focus();
                }
            }
        }
    }
    HSApp.paint = paint;
    // Selection-only repaint: keep the shell, queue, filter/jump controls and video in place.
    function paintSelection() {
        const root = document.getElementById('app');
        if (!root || HSApp.state.view !== 'review' || root.dataset.paintedView !== 'review' || root.dataset.paintedGame !== String(HSApp.state.gameId) || !HSApp.currentGame()) {
            paint();
            return;
        }
        const visible = HSApp.filteredQueue();
        const cur = HSApp.currentPending(visible);
        if (!cur) {
            paint();
            return;
        }
        const desk = root.querySelector('.dd-desk');
        const meta = root.querySelector('.dd-meta');
        const title = root.querySelector('.dd-title');
        const sub = root.querySelector('.dd-sub');
        const callrow = root.querySelector('.dd-callrow');
        const side = root.querySelector('.dd-evidence');
        let queue = root.querySelector('.dd-queue');
        const jump = root.querySelector('[data-change="jump-call"]');
        if (!desk || !meta || !title || !sub || !callrow || !side || !queue) {
            paint();
            return;
        }
        const w = HSApp.queueWindowRange(visible, cur);
        let card;
        if (w.windowed) {
            const oldStart = queue.dataset.windowStart;
            const oldEnd = queue.dataset.windowEnd;
            const prev = queue.previousElementSibling;
            const info = prev && prev.classList.contains('dd-queueinfo') ? prev : null;
            if (oldStart == null || oldEnd == null || !info || !jump) {
                paint();
                return;
            }
            const idx = visible.findIndex((q) => q.id === cur.id);
            if (idx < Number(oldStart) || idx >= Number(oldEnd)) {
                const fresh = HSApp.queueParts(visible, cur);
                if (!fresh.window.windowed || !fresh.info || !fresh.queue) {
                    paint();
                    return;
                }
                info.outerHTML = fresh.info;
                queue.outerHTML = fresh.queue;
                queue = root.querySelector('.dd-queue');
                if (!queue) {
                    paint();
                    return;
                }
            }
            card = queue.querySelector('.dd-qcard[data-id="' + cur.id + '"]');
            if (!card) {
                paint();
                return;
            }
        }
        else {
            card = queue.querySelector('.dd-qcard[data-id="' + cur.id + '"]');
            if (!card) {
                paint();
                return;
            }
        }
        const parts = HSApp.reviewCallParts(cur, false, visible);
        if (!HSApp.updateReviewEvidence(side, cur, parts.evidence)) {
            paint();
            return;
        }
        meta.innerHTML = parts.meta;
        title.innerHTML = parts.title;
        sub.innerHTML = parts.sub;
        callrow.innerHTML = parts.callrow;
        queue.querySelectorAll('.dd-qcard.on').forEach((el) => el.classList.remove('on'));
        queue.querySelectorAll('.dd-qcard[aria-current]').forEach((el) => el.removeAttribute('aria-current'));
        card.classList.add('on');
        card.setAttribute('aria-current', 'true');
        if (jump) {
            if (jump.hasAttribute('data-lazy-jump')) {
                jump.innerHTML = HSApp.jumpOptionHtml(cur, true);
            }
            else {
                const prevOpt = jump.options[jump.selectedIndex];
                jump.value = String(cur.id);
                const nextOpt = jump.options[jump.selectedIndex];
                if (prevOpt && prevOpt !== nextOpt)
                    prevOpt.removeAttribute('selected');
                if (nextOpt && !nextOpt.hasAttribute('selected'))
                    nextOpt.setAttribute('selected', '');
            }
        }
        const chip = root.querySelector('.dd-frame .dd-fchip');
        if (chip)
            chip.textContent = parts.clock;
        afterPaint();
    }
    HSApp.paintSelection = paintSelection;
    const REVIEW_PANEL_SELECTOR = {
        decided: '.dd-decided[aria-label="Decided calls"]',
        manual: '.dd-manuallist',
        addcall: '.dd-addcall',
        edit: '.dd-edit',
    };
    const REVIEW_FLOW_PANELS = ['addcall', 'edit', 'decided', 'manual'];
    function reviewPanelHtml(panel) {
        if (panel === 'decided')
            return HSApp.decidedList();
        if (panel === 'manual')
            return HSApp.manualList();
        if (panel === 'addcall')
            return HSApp.manualAddForm();
        return HSApp.editPanel();
    }
    function paintReviewPanels(panels) {
        const root = document.getElementById('app');
        const game = HSApp.currentGame();
        if (!root || HSApp.state.view !== 'review' || root.dataset.paintedView !== 'review' || root.dataset.paintedGame !== String(HSApp.state.gameId) || !game) {
            paint();
            return;
        }
        const cur = HSApp.currentPending();
        let host;
        let keys = null;
        if (cur) {
            const desk = root.querySelector('.dd-desk');
            const left = desk ? desk.querySelector(':scope > .dd-left') : null;
            const keyrow = left ? left.querySelector(':scope > .dd-keys') : null;
            const frame = left ? left.querySelector(':scope > .dd-frame') : null;
            const complete = !!desk && !!left && !!keyrow && !!frame && !!desk.querySelector(':scope > .dd-evidence') &&
                !!left.querySelector(':scope > .dd-meta') && !!left.querySelector(':scope > .dd-title') &&
                !!left.querySelector(':scope > .dd-sub') && !!left.querySelector(':scope > .dd-callrow') &&
                !!left.querySelector(':scope > .dd-filters') && !!left.querySelector(':scope > .dd-queue') &&
                (!game.video_path || frame.hasAttribute('data-video-host'));
            if (!complete || !left) {
                paint();
                return;
            }
            host = left;
            keys = keyrow;
        }
        else {
            const flow = root.querySelector('.dd-flow');
            if (!flow || !flow.querySelector(':scope > .dd-empty') || (HSApp.state.queue.length && !flow.querySelector(':scope > .dd-filters'))) {
                paint();
                return;
            }
            host = flow;
        }
        const nodeFor = (panel) => host.querySelector(':scope > ' + REVIEW_PANEL_SELECTOR[panel]);
        for (const panel of panels) {
            const html = reviewPanelHtml(panel);
            const node = nodeFor(panel);
            if (node) {
                if (html)
                    node.outerHTML = html;
                else
                    node.remove();
                continue;
            }
            if (!html)
                continue;
            if (panel === 'decided' || panel === 'manual') {
                paint();
                return;
            }
            if (keys) {
                if (panel === 'addcall')
                    keys.insertAdjacentHTML('afterend', html);
                else
                    (nodeFor('addcall') || keys).insertAdjacentHTML('afterend', html);
            }
            else {
                let next = null;
                for (let i = REVIEW_FLOW_PANELS.indexOf(panel) + 1; i < REVIEW_FLOW_PANELS.length && !next; i++)
                    next = nodeFor(REVIEW_FLOW_PANELS[i]);
                if (next)
                    next.insertAdjacentHTML('beforebegin', html);
                else
                    host.insertAdjacentHTML('beforeend', html);
            }
        }
        afterPaint();
    }
    HSApp.paintReviewPanels = paintReviewPanels;
    function gamesIncrementalRoot() {
        const root = document.getElementById('app');
        if (!root || HSApp.state.view !== 'games' || root.dataset.paintedView !== 'games' || root.dataset.paintedGame !== '')
            return null;
        const gamesCard = root.querySelector('.dd-games .dd-card[aria-label="Your games"]');
        const glist = gamesCard ? gamesCard.querySelector('.dd-glist') : null;
        const rosterCard = root.querySelector('.dd-gamesside .dd-card[aria-label="Teams and rosters"]');
        if (!gamesCard || !glist || !rosterCard)
            return null;
        if (!rosterCard.querySelector('form[data-form="add-team"]') || !rosterCard.querySelector('.dd-cardhead > span'))
            return null;
        return { root, gamesCard, glist, rosterCard };
    }
    function teamBlockIn(rosterCard, teamId) {
        return rosterCard.querySelector('.dd-teamblock[data-team-id="' + teamId + '"]');
    }
    function findPlayerNode(roster, playerId) {
        let found = null;
        for (const child of Array.from(roster.children)) {
            const isChip = child.matches('[data-player-id]') && child.getAttribute('data-player-id') === String(playerId);
            const isForm = child.matches('form[data-form="edit-player"]') && child.getAttribute('data-id') === String(playerId);
            if (isChip || isForm) {
                if (found)
                    return null;
                found = child;
            }
        }
        return found;
    }
    function rosterHasPlayers(roster) {
        return Array.from(roster.children).some((el) => el.matches('[data-player-id]') || el.matches('form[data-form="edit-player"]'));
    }
    function syncRosterCardCount(rosterCard) {
        const span = rosterCard.querySelector('.dd-cardhead > span');
        if (span)
            span.textContent = HSApp.state.teams.length + ' team' + (HSApp.state.teams.length === 1 ? '' : 's');
    }
    function syncTeamPlayerCount(block, team) {
        const small = block.querySelector('.dd-teamname small');
        if (small)
            small.textContent = HSApp.teamPlayersLabel(team);
        const btn = block.querySelector('[data-act="roster-toggle"]');
        if (btn) {
            const label = HSApp.teamPlayersLabel(team);
            btn.setAttribute('aria-label', (btn.getAttribute('aria-expanded') === 'true' ? 'Hide' : 'Show') + ' roster for ' + team.name + ' (' + label + ')');
        }
    }
    function syncGamesNewGameForm(root) {
        const gamesCard = root.querySelector('.dd-games .dd-card[aria-label="Your games"]');
        const glist = gamesCard ? gamesCard.querySelector('.dd-glist') : null;
        if (!gamesCard || !glist)
            return false;
        const form = gamesCard.querySelector('form[data-form="new-game"]');
        if (!HSApp.state.gamesFormOpen) {
            if (form)
                form.remove();
            return true;
        }
        if (HSApp.state.teams.length < 2) {
            if (form)
                form.outerHTML = HSApp.newGameForm();
            else
                glist.insertAdjacentHTML('beforebegin', HSApp.newGameForm());
            return true;
        }
        if (!form) {
            glist.insertAdjacentHTML('beforebegin', HSApp.newGameForm());
            return true;
        }
        const home = form.querySelector('select[name="home"]');
        const away = form.querySelector('select[name="away"]');
        if (!home || !away) {
            form.outerHTML = HSApp.newGameForm();
            return true;
        }
        home.innerHTML = HSApp.newGameSelectOptions(false);
        away.innerHTML = HSApp.newGameSelectOptions(true);
        return true;
    }
    function paintGamesFormState() {
        const ctx = gamesIncrementalRoot();
        if (!ctx) {
            paint();
            return;
        }
        const form = ctx.gamesCard.querySelector('form[data-form="new-game"]');
        if (HSApp.state.gamesFormOpen) {
            if (!form)
                ctx.glist.insertAdjacentHTML('beforebegin', HSApp.newGameForm());
            else if (!syncGamesNewGameForm(ctx.root)) {
                paint();
                return;
            }
        }
        else if (form) {
            form.remove();
        }
        afterPaint();
    }
    HSApp.paintGamesFormState = paintGamesFormState;
    function paintGamesTeamAdded(team) {
        const ctx = gamesIncrementalRoot();
        if (!ctx) {
            paint();
            return;
        }
        if (teamBlockIn(ctx.rosterCard, team.id)) {
            paint();
            return;
        }
        const empty = ctx.rosterCard.querySelector('.dd-emptyline');
        if (empty)
            empty.remove();
        const addForm = ctx.rosterCard.querySelector('form[data-form="add-team"]');
        addForm.insertAdjacentHTML('beforebegin', HSApp.teamBlockHtml(team));
        syncRosterCardCount(ctx.rosterCard);
        if (!syncGamesNewGameForm(ctx.root)) {
            paint();
            return;
        }
        afterPaint();
    }
    HSApp.paintGamesTeamAdded = paintGamesTeamAdded;
    function paintGamesTeamRemoved(teamId) {
        const ctx = gamesIncrementalRoot();
        if (!ctx) {
            paint();
            return;
        }
        const block = teamBlockIn(ctx.rosterCard, teamId);
        if (!block) {
            paint();
            return;
        }
        block.remove();
        if (!HSApp.state.teams.length) {
            const addForm = ctx.rosterCard.querySelector('form[data-form="add-team"]');
            if (!ctx.rosterCard.querySelector('.dd-emptyline'))
                addForm.insertAdjacentHTML('beforebegin', HSApp.teamsEmptyHtml());
        }
        syncRosterCardCount(ctx.rosterCard);
        if (!syncGamesNewGameForm(ctx.root)) {
            paint();
            return;
        }
        afterPaint();
    }
    HSApp.paintGamesTeamRemoved = paintGamesTeamRemoved;
    function paintGamesTeamRenamed(team) {
        const ctx = gamesIncrementalRoot();
        if (!ctx) {
            paint();
            return;
        }
        const block = teamBlockIn(ctx.rosterCard, team.id);
        if (!block) {
            paint();
            return;
        }
        const affected = HSApp.state.games.filter((g) => g.home_team_id === team.id || g.away_team_id === team.id);
        const lines = [];
        for (const g of affected) {
            const li = ctx.root.querySelector('.dd-games .dd-glist li.dd-growwrap[data-game-id="' + g.id + '"]');
            const p = li ? li.querySelector('.dd-gmain > p') : null;
            if (!p) {
                paint();
                return;
            }
            lines.push(p);
        }
        block.outerHTML = HSApp.teamBlockHtml(team);
        for (let i = 0; i < affected.length; i++)
            lines[i].outerHTML = HSApp.gameRowLine(affected[i]);
        if (!syncGamesNewGameForm(ctx.root)) {
            paint();
            return;
        }
        afterPaint();
    }
    HSApp.paintGamesTeamRenamed = paintGamesTeamRenamed;
    function paintGamesPlayerAdded(teamId, player) {
        const ctx = gamesIncrementalRoot();
        if (!ctx) {
            paint();
            return;
        }
        const team = HSApp.teamOf(teamId);
        const block = teamBlockIn(ctx.rosterCard, teamId);
        const roster = block ? block.querySelector('.dd-rosterc') : null;
        if (!team || !block || !roster) {
            paint();
            return;
        }
        const expanded = HSApp.isRosterExpanded(team);
        const domExpanded = !roster.classList.contains('dd-rostercollapsed');
        if (!expanded || !domExpanded) {
            roster.outerHTML = HSApp.teamRosterHtml(team);
            syncTeamPlayerCount(block, team);
            afterPaint();
            return;
        }
        if (findPlayerNode(roster, player.id)) {
            paint();
            return;
        }
        const none = roster.querySelector('.none');
        if (none)
            none.remove();
        roster.insertAdjacentHTML('beforeend', HSApp.playerChipHtml(player, team));
        syncTeamPlayerCount(block, team);
        afterPaint();
    }
    HSApp.paintGamesPlayerAdded = paintGamesPlayerAdded;
    function paintGamesPlayerRemoved(teamId, playerId) {
        const ctx = gamesIncrementalRoot();
        if (!ctx) {
            paint();
            return;
        }
        const team = HSApp.teamOf(teamId);
        const block = teamBlockIn(ctx.rosterCard, teamId);
        const roster = block ? block.querySelector('.dd-rosterc') : null;
        if (!team || !block || !roster) {
            paint();
            return;
        }
        const expanded = HSApp.isRosterExpanded(team);
        const domExpanded = !roster.classList.contains('dd-rostercollapsed');
        const crossedLimit = roster.hasAttribute('data-roster-expanded') && (team.players || []).length <= HSApp.ROSTER_COLLAPSE_LIMIT;
        if (!expanded || !domExpanded || crossedLimit) {
            roster.outerHTML = HSApp.teamRosterHtml(team);
            syncTeamPlayerCount(block, team);
            afterPaint();
            return;
        }
        const node = findPlayerNode(roster, playerId);
        if (!node) {
            paint();
            return;
        }
        node.remove();
        if (!rosterHasPlayers(roster)) {
            if (!roster.querySelector('.none'))
                roster.insertAdjacentHTML('beforeend', '<span class="none">No players yet</span>');
        }
        syncTeamPlayerCount(block, team);
        afterPaint();
    }
    HSApp.paintGamesPlayerRemoved = paintGamesPlayerRemoved;
    function paintGamesPlayerEditor(playerId) {
        const ctx = gamesIncrementalRoot();
        if (!ctx) {
            paint();
            return;
        }
        const player = HSApp.playerInfo(playerId);
        if (!player) {
            paint();
            return;
        }
        const team = HSApp.teamOf(player.team.id);
        const block = team ? teamBlockIn(ctx.rosterCard, team.id) : null;
        const roster = block ? block.querySelector('.dd-rosterc') : null;
        if (!team || !block || !roster) {
            paint();
            return;
        }
        if (roster.classList.contains('dd-rostercollapsed')) {
            roster.outerHTML = HSApp.teamRosterHtml(team);
            const btn = block.querySelector('[data-act="roster-toggle"][data-team="' + team.id + '"]');
            if (btn) {
                try {
                    btn.focus({ preventScroll: true });
                }
                catch (err) {
                    btn.focus();
                }
            }
            afterPaint();
            return;
        }
        const node = findPlayerNode(roster, playerId);
        if (!node) {
            paint();
            return;
        }
        const editing = HSApp.state.rosterEditId === playerId;
        if (editing !== node.matches('form[data-form="edit-player"]')) {
            node.outerHTML = editing ? HSApp.playerEditFormHtml(player) : HSApp.playerChipHtml(player, team);
        }
        if (!editing && (team.players || []).length > HSApp.ROSTER_COLLAPSE_LIMIT && !HSApp.isRosterExpanded(team) && !roster.classList.contains('dd-rostercollapsed')) {
            roster.outerHTML = HSApp.teamRosterHtml(team);
            const btn = block.querySelector('[data-act="roster-toggle"][data-team="' + team.id + '"]');
            if (btn) {
                try {
                    btn.focus({ preventScroll: true });
                }
                catch (err) {
                    btn.focus();
                }
            }
        }
        afterPaint();
    }
    HSApp.paintGamesPlayerEditor = paintGamesPlayerEditor;
    function toggleTeamRoster(teamId) {
        const team = HSApp.state.teams.find((t) => t.id === teamId);
        if (!team) {
            paint();
            return;
        }
        const players = team.players || [];
        if (players.length <= HSApp.ROSTER_COLLAPSE_LIMIT)
            return;
        const expanded = HSApp.isRosterExpanded(team);
        HSApp.state.rosterExpanded[teamId] = !expanded;
        if (expanded && HSApp.state.rosterEditId != null && players.some((p) => p.id === HSApp.state.rosterEditId))
            HSApp.state.rosterEditId = null;
        const ctx = gamesIncrementalRoot();
        if (!ctx) {
            paint();
            return;
        }
        const block = teamBlockIn(ctx.rosterCard, teamId);
        const roster = block ? block.querySelector('.dd-rosterc') : null;
        if (!block || !roster) {
            paint();
            return;
        }
        roster.outerHTML = HSApp.teamRosterHtml(team);
        syncTeamPlayerCount(block, team);
        const btn = block.querySelector('[data-act="roster-toggle"][data-team="' + teamId + '"]');
        if (btn) {
            try {
                btn.focus({ preventScroll: true });
            }
            catch (err) {
                btn.focus();
            }
        }
        afterPaint();
    }
    HSApp.toggleTeamRoster = toggleTeamRoster;
    function showMoreGames() {
        const sorted = HSApp.gamesSorted();
        const total = sorted.length;
        if (total <= HSApp.GAMES_PAGE_SIZE)
            return;
        const prev = HSApp.gamesVisibleCount(total);
        if (prev >= total)
            return;
        const next = Math.min(total, prev + HSApp.GAMES_PAGE_SIZE);
        HSApp.state.gamesVisible = next;
        const ctx = gamesIncrementalRoot();
        if (!ctx) {
            paint();
            return;
        }
        const rows = Array.from(ctx.glist.querySelectorAll('li.dd-growwrap[data-game-id]'));
        const matches = rows.length === prev && rows.every((row, i) => row.dataset.gameId === String(sorted[i].id));
        const more = ctx.gamesCard.querySelector('[data-games-more]');
        if (!matches || !more) {
            paint();
            return;
        }
        rows[rows.length - 1].insertAdjacentHTML('afterend', sorted.slice(prev, next).map(HSApp.gameRow).join(''));
        more.outerHTML = HSApp.gamesMoreHtml(total, next);
        const nextBtn = ctx.gamesCard.querySelector('[data-act="games-show-more"]');
        if (nextBtn) {
            try {
                nextBtn.focus({ preventScroll: true });
            }
            catch (err) {
                nextBtn.focus();
            }
        }
        afterPaint();
    }
    HSApp.showMoreGames = showMoreGames;
    const calHtmlCache = new WeakMap();
    function syncCalHtml(el, html) {
        if (calHtmlCache.get(el) === html)
            return;
        calHtmlCache.set(el, html);
        el.innerHTML = html;
    }
    function syncCalText(el, text) {
        if (el.textContent !== text)
            el.textContent = text;
    }
    function syncCalCursor(stage, c) {
        let cur = stage.querySelector('.dd-calcur');
        if (!c.cursor) {
            if (cur)
                cur.remove();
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
        if (cur.style.left !== left)
            cur.style.left = left;
        if (cur.style.top !== top)
            cur.style.top = top;
    }
    function syncCornerMarks(stage, c) {
        const marks = Array.from(stage.querySelectorAll('.dd-calpt'));
        const cursor = stage.querySelector('.dd-calcur');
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
            }
            else {
                let b = mark.querySelector('b');
                if (!b) {
                    b = document.createElement('b');
                    mark.appendChild(b);
                }
                const num = String(i + 1);
                if (b.textContent !== num)
                    b.textContent = num;
            }
            const left = ((pt.u / c.width) * 100).toFixed(2) + '%';
            const top = ((pt.v / c.height) * 100).toFixed(2) + '%';
            if (mark.style.left !== left)
                mark.style.left = left;
            if (mark.style.top !== top)
                mark.style.top = top;
        }
        for (let i = c.clicks.length; i < marks.length; i++)
            marks[i].remove();
    }
    function calibrationSetupRoot() {
        const root = document.getElementById('app');
        if (!root || HSApp.state.view !== 'setup' || root.dataset.paintedView !== 'setup' || root.dataset.paintedGame !== String(HSApp.state.gameId) || !HSApp.currentGame())
            return null;
        return root;
    }
    // Calibration-only repaint: replace one card, keep Identity and the rest of Setup alive.
    function paintCalibrationCard() {
        const root = calibrationSetupRoot();
        if (!root) {
            paint();
            return;
        }
        const card = root.querySelector('.dd-card[aria-label="Camera calibration"]');
        if (!card) {
            paint();
            return;
        }
        card.outerHTML = HSApp.calibrationCard();
        afterPaint();
    }
    HSApp.paintCalibrationCard = paintCalibrationCard;
    // Calibration editor transition (open/capture/retake/close): keep the card, video and identity DOM.
    function paintCalibrationEditor() {
        const root = calibrationSetupRoot();
        if (!root) {
            paint();
            return;
        }
        const slot = root.querySelector('[data-cal-editor]');
        if (!slot) {
            paintCalibrationCard();
            return;
        }
        slot.innerHTML = HSApp.calibrationEditor();
        afterPaint();
    }
    HSApp.paintCalibrationEditor = paintCalibrationEditor;
    // Calibration interaction (click/keyboard/undo/landmark/preview): patch only changed calibration nodes.
    function paintCalibrationIncremental() {
        const root = calibrationSetupRoot();
        if (!root) {
            paint();
            return;
        }
        const c = HSApp.state.cal;
        if (!c.open || !c.dataUrl) {
            paintCalibrationEditor();
            return;
        }
        const editor = root.querySelector('.dd-caleditor');
        if (!editor) {
            paint();
            return;
        }
        const stage = editor.querySelector('.dd-calstage');
        const hint = editor.querySelector('.dd-calhint');
        const saveBtn = editor.querySelector('[data-act="cal-save"]');
        const undoBtn = editor.querySelector('[data-act="cal-undo"]');
        if (!stage || !stage.querySelector('img') || !hint || !saveBtn || !undoBtn) {
            paint();
            return;
        }
        if (c.mode === 'custom') {
            const overlay = stage.querySelector('svg.dd-caloverlay');
            const guides = overlay ? overlay.querySelector('[data-cal-guides]') : null;
            const hoops = overlay ? overlay.querySelector('[data-cal-hoops]') : null;
            const marks = overlay ? overlay.querySelector('[data-cal-marks]') : null;
            const status = editor.querySelector('[data-cal-preview]');
            const select = editor.querySelector('[data-change="cal-landmark"]');
            if (!overlay || !guides || !hoops || !marks || !status || !select) {
                paint();
                return;
            }
            syncCalText(hint, HSApp.calCustomHint(c));
            const geom = HSApp.calCustomGeometry(c);
            syncCalHtml(guides, HSApp.calCustomGuidesHtml(c));
            syncCalHtml(hoops, HSApp.calCustomHoopsHtml(c, geom));
            syncCalHtml(marks, HSApp.calCustomMarksHtml(c, geom));
            syncCalCursor(stage, c);
            const cur = HSApp.calCurrentLandmark(c);
            if (select.value !== cur.id)
                select.value = cur.id;
            syncCalText(status, HSApp.calPreviewStatus(c));
            const bad = !!(c.previewError && HSApp.calPreviewReady(c.points));
            if (status.classList.contains('bad') !== bad)
                status.classList.toggle('bad', bad);
            saveBtn.disabled = !HSApp.calPreviewCanSave(c);
            undoBtn.disabled = !c.points.length;
        }
        else {
            const list = editor.querySelector('.dd-calcornerlist');
            if (!list) {
                paint();
                return;
            }
            syncCalHtml(hint, HSApp.calCornerHint(c));
            syncCornerMarks(stage, c);
            syncCalCursor(stage, c);
            const items = list.querySelectorAll('li');
            for (let i = 0; i < items.length; i++) {
                const done = i < c.clicks.length;
                if (items[i].classList.contains('done') !== done)
                    items[i].classList.toggle('done', done);
            }
            saveBtn.disabled = c.clicks.length !== 4;
            undoBtn.disabled = !c.clicks.length;
        }
        afterPaint();
    }
    HSApp.paintCalibrationIncremental = paintCalibrationIncremental;
    // Upload state repaint: toggle only the Setup upload form state and progress box, keeping the cards and Identity DOM.
    function paintUploadState() {
        const root = document.getElementById('app');
        const g = HSApp.currentGame();
        if (!root || HSApp.state.view !== 'setup' || root.dataset.paintedView !== 'setup' || root.dataset.paintedGame !== String(HSApp.state.gameId) || !g) {
            paint();
            return;
        }
        const form = root.querySelector('.dd-card[aria-label="Video and periods"] form[data-form="upload-video"]');
        const input = form ? form.querySelector('input[type="file"][name="file"]') : null;
        const button = form ? form.querySelector('button[type="submit"]') : null;
        const next = form ? form.nextElementSibling : null;
        const hasBox = !!next && next.classList.contains('dd-upload');
        const anchor = hasBox ? next.nextElementSibling : next;
        if (!form || !input || !button || !anchor || !anchor.matches('form[data-form="court-standard"]')) {
            paint();
            return;
        }
        const up = HSApp.state.upload;
        const disabled = !!up;
        if (input.disabled !== disabled)
            input.disabled = disabled;
        if (button.disabled !== disabled)
            button.disabled = disabled;
        const buttonHtml = HSApp.uploadButtonHtml(up, !!g.video_path);
        if (button.innerHTML !== buttonHtml)
            button.innerHTML = buttonHtml;
        if (up) {
            if (hasBox)
                next.outerHTML = HSApp.uploadBoxHtml(up);
            else
                form.insertAdjacentHTML('afterend', HSApp.uploadBoxHtml(up));
        }
        else if (hasBox) {
            next.remove();
        }
        afterPaint();
    }
    HSApp.paintUploadState = paintUploadState;
    function afterPaint() {
        clearTimeout(HSApp.runtime.pollTimer);
        HSApp.runtime.pollTimer = null;
        if (HSApp.state.view === 'games') {
            clearTimeout(HSApp.runtime.pollTimer);
            const running = HSApp.state.games.some((g) => { const sm = HSApp.state.summaries[g.id]; return sm && (sm.status === 'queued' || sm.status === 'running'); });
            if (running && !document.hidden)
                HSApp.runtime.pollTimer = setTimeout(async () => {
                    HSApp.runtime.pollTimer = null;
                    if (HSApp.state.view !== 'games' || document.hidden)
                        return;
                    const before = gamesSummaryRows();
                    await refreshActiveSummaries();
                    if (HSApp.state.view !== 'games')
                        return;
                    if (paintGamesSummaryChanges(before))
                        afterPaint();
                    else
                        paint();
                }, 2000);
            return;
        }
        if (HSApp.state.view === 'setup') {
            schedulePoll();
            return;
        }
        if (HSApp.state.view !== 'review')
            return;
        const g = HSApp.currentGame();
        const host = HSApp.$('.dd-frame[data-video-host]');
        if (host && g && g.video_path) {
            const gidKey = String(g.id);
            const cur = HSApp.currentPending();
            const posterTime = cur ? Math.max(0, Number(cur.start_s) || 0) : 0;
            const posterUrl = '/api/games/' + g.id + '/frame.jpg?t=' + posterTime.toFixed(3);
            let v = HSApp.state.videoEl;
            if (!v || HSApp.state.videoKey !== gidKey) {
                v = document.createElement('video');
                v.className = 'dd-video';
                v.controls = true;
                v.preload = 'metadata';
                v.playsInline = true;
                v.setAttribute('aria-label', 'Game footage');
                v.src = '/api/games/' + g.id + '/video';
                v.poster = posterUrl;
                HSApp.state.videoEl = v;
                HSApp.state.videoKey = gidKey;
                HSApp.state.videoSeekKey = null;
            }
            if (v.parentNode !== host)
                host.insertBefore(v, host.firstChild);
            if (cur) {
                const key = gidKey + ':' + cur.id;
                if (HSApp.state.videoSeekKey !== key) {
                    HSApp.state.videoSeekKey = key;
                    if (v.readyState < 2 && v.getAttribute('poster') !== posterUrl)
                        v.poster = posterUrl;
                    const t = Number(cur.start_s) || 0;
                    const seek = () => {
                        try {
                            v.currentTime = Math.min(t + 0.01, Math.max(0, (Number.isFinite(v.duration) ? v.duration : t + 1) - 0.05));
                        }
                        catch (err) { /* ignore */ }
                    };
                    if (v.readyState >= 1)
                        seek();
                    else
                        v.addEventListener('loadedmetadata', seek, { once: true });
                }
            }
        }
        schedulePoll();
    }
    HSApp.afterPaint = afterPaint;
    function schedulePoll() {
        clearTimeout(HSApp.runtime.pollTimer);
        HSApp.runtime.pollTimer = null;
        if (document.hidden)
            return;
        const a = HSApp.state.analysis;
        const view = HSApp.state.view;
        if ((view !== 'setup' && view !== 'review') || !a || (a.status !== 'queued' && a.status !== 'running'))
            return;
        HSApp.runtime.pollTimer = setTimeout(async () => {
            HSApp.runtime.pollTimer = null;
            if (document.hidden)
                return;
            const gid = HSApp.state.gameId;
            try {
                const analysis = await HSApp.api('/games/' + gid + '/analysis');
                if (HSApp.state.gameId !== gid || HSApp.state.view !== view)
                    return;
                const prevStatus = HSApp.state.analysis ? HSApp.state.analysis.status : null;
                HSApp.state.analysis = analysis;
                const active = analysis.status === 'queued' || analysis.status === 'running';
                if (active) {
                    if (view === 'setup')
                        updateAnalysisProgress(analysis);
                    else if (prevStatus !== analysis.status)
                        paint();
                    else
                        updateProgressPill(analysis);
                    schedulePoll();
                    return;
                }
                if (analysis.status === 'done')
                    HSApp.toast('Analysis complete', 'ok');
                else
                    HSApp.toast('Analysis failed' + (analysis.error ? ': ' + analysis.error : ''), 'bad');
                try {
                    await refreshGame();
                }
                catch (err) {
                    HSApp.toast(err.message || 'Could not refresh the game', 'bad');
                }
                if (HSApp.state.gameId !== gid || HSApp.state.view !== view)
                    return;
                paint();
            }
            catch (err) {
                if (HSApp.state.gameId === gid && HSApp.state.view === view)
                    schedulePoll();
            }
        }, 1400);
    }
    HSApp.schedulePoll = schedulePoll;
    function updateProgressPill(analysis) {
        const eta = HSApp.formatEta(analysis.eta_s);
        const text = 'Analyzing' + (analysis.stage ? ' · ' + analysis.stage : '') + ' · ' + Math.round((analysis.progress || 0) * 100) + '%' + (eta ? ' · ' + eta : '');
        document.querySelectorAll('.dd-meta .dd-pill.warn, .dd-empty-note .dd-pill.warn').forEach((el) => { el.textContent = text; });
    }
    HSApp.updateProgressPill = updateProgressPill;
    function updateAnalysisProgress(analysis) {
        const card = document.querySelector('.dd-card[aria-label="Video analysis"]');
        if (!card)
            return;
        const pill = card.querySelector('[data-analysis-pill]');
        if (pill)
            pill.textContent = HSApp.ANALYSIS_LABELS[analysis.status] || analysis.status;
        const stage = card.querySelector('[data-analysis-stage]');
        const eta = HSApp.formatEta(analysis.eta_s);
        if (stage)
            stage.textContent = (analysis.stage || 'queued') + ' · ' + Math.round((analysis.progress || 0) * 100) + '%' + (eta ? ' · ' + eta : '');
        const bar = card.querySelector('[data-analysis-progress]');
        if (bar) {
            const prog = Math.max(0, Math.min(1, analysis.progress || 0));
            bar.setAttribute('aria-valuenow', String(Math.round(prog * 100)));
            const fill = bar.querySelector('i');
            if (fill)
                fill.style.transform = 'scaleX(' + prog.toFixed(3) + ')';
        }
    }
    HSApp.updateAnalysisProgress = updateAnalysisProgress;
    function gamesSummaryRows() {
        const rows = {};
        for (const g of HSApp.state.games) {
            const sm = HSApp.state.summaries[g.id];
            const [cls, label] = HSApp.gameBadge(g);
            rows[g.id] = { status: sm ? sm.status : null, cls, label, href: HSApp.gameRowHref(g) };
        }
        return rows;
    }
    // Patch only game rows whose badge/href changed; false requests a full paint on transitions or missing DOM.
    function paintGamesSummaryChanges(before) {
        const ctx = gamesIncrementalRoot();
        if (!ctx)
            return false;
        const sorted = HSApp.gamesSorted();
        const visible = new Set(sorted.slice(0, HSApp.gamesVisibleCount(sorted.length)).map((g) => g.id));
        const patches = [];
        for (const g of HSApp.state.games) {
            if (!visible.has(g.id))
                continue;
            const prev = before[g.id];
            const sm = HSApp.state.summaries[g.id];
            if (!prev || prev.status !== (sm ? sm.status : null))
                return false;
            const [cls, label] = HSApp.gameBadge(g);
            const href = HSApp.gameRowHref(g);
            if (cls === prev.cls && label === prev.label && href === prev.href)
                continue;
            const row = ctx.glist.querySelector('li.dd-growwrap[data-game-id="' + g.id + '"]');
            const link = row ? row.querySelector('a.dd-grow') : null;
            const badge = link ? link.querySelector('.dd-badge') : null;
            if (!row || !link || !badge || !badge.querySelector('i') || !badge.lastChild || badge.lastChild.nodeType !== Node.TEXT_NODE)
                return false;
            patches.push({ link, badge, cls, label, href });
        }
        for (const p of patches) {
            const cls = 'dd-badge ' + p.cls;
            if (p.badge.className !== cls)
                p.badge.className = cls;
            if (p.badge.textContent !== p.label)
                p.badge.lastChild.nodeValue = p.label;
            if (p.link.getAttribute('href') !== p.href)
                p.link.setAttribute('href', p.href);
        }
        return true;
    }
    const ACTIVE_SUMMARY_OVERVIEW_THRESHOLD = 8;
    async function refreshActiveSummaries() {
        const ids = (HSApp.state.games || []).filter((g) => {
            const sm = HSApp.state.summaries[g.id];
            return !sm || sm.status === 'queued' || sm.status === 'running';
        }).map((g) => g.id);
        if (!ids.length)
            return;
        if (ids.length >= ACTIVE_SUMMARY_OVERVIEW_THRESHOLD) {
            try {
                const overview = await HSApp.api('/games/overview');
                const summaries = overview && overview.summaries;
                if (summaries && typeof summaries === 'object') {
                    for (const g of HSApp.state.games) {
                        const sm = summaries[g.id];
                        if (sm)
                            HSApp.state.summaries[g.id] = sm;
                    }
                    return;
                }
            }
            catch (err) {
                return;
            }
        }
        await Promise.all(ids.map(async (id) => {
            try {
                const an = await HSApp.api('/games/' + id + '/analysis');
                const prev = HSApp.state.summaries[id];
                const active = an.status === 'queued' || an.status === 'running';
                if (active && prev) {
                    HSApp.state.summaries[id] = { pending: prev.pending, status: an.status, stage: an.stage, progress: an.progress, eta_s: an.eta_s, kind: an.kind, error: an.error };
                }
                else {
                    const st = await HSApp.api('/games/' + id + '/pending');
                    HSApp.state.summaries[id] = { pending: st.pending_count, status: an.status, stage: an.stage, progress: an.progress, eta_s: an.eta_s, kind: an.kind, error: an.error };
                }
            }
            catch (err) { /* keep the previous summary */ }
        }));
    }
    HSApp.refreshActiveSummaries = refreshActiveSummaries;
    async function render() {
        const seq = ++HSApp.runtime.renderSeq;
        HSApp.runtime.identitySeq += 1;
        clearTimeout(HSApp.runtime.pollTimer);
        HSApp.runtime.pollTimer = null;
        const initialRoute = HSApp.parseHash();
        HSApp.runtime.routeSeq = seq;
        HSApp.runtime.routeView = initialRoute ? initialRoute.view : (HSApp.state.view || 'games');
        HSApp.runtime.routeGameId = initialRoute ? (initialRoute.view === 'games' ? null : initialRoute.gameId) : (HSApp.state.view === 'games' ? null : HSApp.state.gameId);
        let view = HSApp.state.view || 'games';
        let gid = null;
        try {
            await loadShell();
            if (seq !== HSApp.runtime.renderSeq)
                return;
            if (!HSApp.parseHash()) {
                const want = HSApp.state.games.length ? '#/g/' + HSApp.state.games[HSApp.state.games.length - 1].id + '/review' : '#/games';
                try {
                    history.replaceState(null, '', want);
                }
                catch (err) { /* ignore */ }
            }
            const route = HSApp.parseHash() || { view: HSApp.state.view || 'games', gameId: HSApp.state.gameId };
            view = route.view || 'games';
            gid = view === 'games' ? null : route.gameId;
            if (view !== 'games' && (!gid || !HSApp.state.games.some((g) => g.id === gid))) {
                view = 'games';
                gid = null;
            }
            HSApp.runtime.routeView = view;
            HSApp.runtime.routeGameId = gid;
            if (HSApp.runtime.reviewRefreshPendingGame != null && (view !== 'review' || gid !== HSApp.runtime.reviewRefreshPendingGame)) {
                HSApp.runtime.reviewRefreshPending = false;
                HSApp.runtime.reviewRefreshPendingGame = null;
            }
            const previousGameId = HSApp.state.gameId;
            if (view !== 'games') {
                if (gid == null)
                    return;
                await loadGame(gid, view === 'setup', seq, view === 'review');
                if (seq !== HSApp.runtime.renderSeq)
                    return;
            }
            HSApp.state.view = view;
            HSApp.state.gameId = gid;
            HSApp.runtime.routeView = view;
            HSApp.runtime.routeGameId = gid;
            if (HSApp.runtime.reviewRefreshPendingGame != null && (view !== 'review' || gid !== HSApp.runtime.reviewRefreshPendingGame)) {
                HSApp.runtime.reviewRefreshPending = false;
                HSApp.runtime.reviewRefreshPendingGame = null;
            }
            const gameChanged = view !== 'games' && gid !== previousGameId;
            if (gameChanged || view !== 'review') {
                HSApp.state.editId = null;
                HSApp.state.manualOpen = false;
                HSApp.state.filters = { period: '', group: 'all', team: '', confidence: 'all', player: 'all' };
            }
            if (view !== 'games')
                HSApp.state.rosterEditId = null;
            if (gameChanged || view !== 'setup') {
                HSApp.state.cal = HSApp.blankCal();
                HSApp.state.presetsShowAll = false;
                HSApp.state.segmentsExpanded = {};
            }
            if (gameChanged || view !== 'stats')
                HSApp.state.statsExpanded = {};
            if (view === 'games') {
                HSApp.state.gamesVisible = HSApp.GAMES_PAGE_SIZE;
                HSApp.state.rosterExpanded = {};
                HSApp.state.segmentsExpanded = {};
                HSApp.state.game = null;
                HSApp.state.stats = null;
                HSApp.state.queue = [];
                HSApp.state.events = [];
                HSApp.state.analysis = null;
                HSApp.state.tracks = [];
                HSApp.state.reads = [];
                HSApp.state.identityTotal = 0;
                HSApp.state.identityError = null;
                HSApp.state.selectedId = null;
                HSApp.state.batchIds = [];
                HSApp.state.undoSteps = [];
                HSApp.runtime.undoBlocked.clear();
            }
            const want = view === 'games' ? '#/games' : '#/g/' + gid + '/' + view;
            if (location.hash !== want) {
                try {
                    history.replaceState(null, '', want);
                }
                catch (err) { /* ignore */ }
            }
            HSApp.runtime.renderedSeq = seq;
            paint();
            flushReviewRefreshPending();
        }
        catch (err) {
            if (seq !== HSApp.runtime.renderSeq)
                return;
            invalidateShell();
            if (view !== 'games' && gid != null && err && err.message === 'game ' + gid + ' not found') {
                try {
                    history.replaceState(null, '', '#/games');
                }
                catch (e) { /* ignore */ }
                return render();
            }
            const root = document.getElementById('app');
            if (root)
                root.innerHTML = HSApp.shell(view, '<div class="dd-page"><div class="dd-empty"><h1>Could not load HoopStats.</h1><p>' + HSApp.esc(err.message || String(err)) + '</p><div class="dd-emptybtns"><button type="button" class="dd-btn ink" data-act="reload">Try again</button></div></div></div>');
            HSApp.toast(err.message || 'Could not load', 'bad');
        }
    }
    HSApp.render = render;
})(HSApp || (HSApp = {}));
