/* HoopStats web UI — Daylight Desk, wired to the local FastAPI backend.
   TypeScript source; compiled to app.js by `npm run build`.
   Routes: #/games and #/g/{id}/{review|stats|setup}. */
(function () {
    'use strict';
    // Pure helpers live in lib.js so Node unit tests can cover them (tests/js).
    const { esc, fmtTime, fmtTimeExact, parseClock, fmtMin, pct, gameClock, eventLabel, courtDims, courtSVG, manualCallDef } = window.HS_LIB;
    const $ = (sel, root) => (root || document).querySelector(sel);
    const IDENTITY_PAGE_SIZE = 50;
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
    function fmtDate(iso) {
        if (!iso)
            return '';
        const d = new Date(String(iso).replace(' ', 'T') + (/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? '' : 'Z'));
        if (isNaN(d.getTime()))
            return String(iso);
        return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
    }
    const state = {
        teams: [], games: [], thresholds: {}, view: 'games', gameId: null,
        game: null, stats: null, queue: [], events: [], analysis: null,
        tracks: [], reads: [], presets: [], selectedId: null, lastDecidedId: null,
        gamesFormOpen: false, busy: false, editId: null, manualOpen: false, summaries: {},
        showAllDecided: false, manualShow: false, rosterEditId: null, upload: null,
        filters: { period: '', group: 'all', team: '' },
        inflight: {},
        videoEl: null, videoKey: null, videoSeekKey: null,
        cal: { open: false, dataUrl: null, width: 0, height: 0, clicks: [] },
        identityPage: 0,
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
        }
        catch (err) {
            throw new Error('Cannot reach the HoopStats server.');
        }
        const text = await res.text();
        let data = null;
        if (text) {
            try {
                data = JSON.parse(text);
            }
            catch (err) {
                data = text;
            }
        }
        if (!res.ok) {
            let detail = data && data.detail ? data.detail : (res.status + ' ' + (res.statusText || 'request failed'));
            if (typeof detail !== 'string')
                detail = JSON.stringify(detail);
            throw new Error(detail);
        }
        return data;
    }
    function uploadVideo(gameId, file, onProgress) {
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open('POST', '/api/games/' + gameId + '/video');
            xhr.upload.onprogress = (e) => { if (e.lengthComputable && e.total > 0)
                onProgress(e.loaded / e.total); };
            xhr.onload = () => {
                let data = null;
                if (xhr.responseText) {
                    try {
                        data = JSON.parse(xhr.responseText);
                    }
                    catch (err) {
                        data = xhr.responseText;
                    }
                }
                if (xhr.status >= 200 && xhr.status < 300) {
                    resolve(data);
                    return;
                }
                let detail = data && data.detail ? data.detail : (xhr.status + ' ' + (xhr.statusText || 'request failed'));
                if (typeof detail !== 'string')
                    detail = JSON.stringify(detail);
                reject(new Error(detail));
            };
            xhr.onerror = () => reject(new Error('Cannot reach the HoopStats server.'));
            xhr.onabort = () => reject(new Error('Upload cancelled.'));
            const fd = new FormData();
            fd.append('file', file);
            xhr.send(fd);
        });
    }
    function updateUploadProgress(frac) {
        const pct = Math.max(0, Math.min(1, frac));
        if (state.upload)
            state.upload.pct = pct;
        const box = document.querySelector('.dd-upload');
        if (!box)
            return;
        const n = Math.round(pct * 100);
        box.setAttribute('aria-valuenow', String(n));
        const fill = box.querySelector('.dd-prog i');
        if (fill)
            fill.style.transform = 'scaleX(' + pct.toFixed(3) + ')';
        const label = box.querySelector('[data-upload-pct]');
        if (label)
            label.textContent = n + '%';
    }
    function toast(msg, kind, action) {
        const root = document.getElementById('toast-root');
        if (!root)
            return;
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
            if (action.id != null)
                btn.dataset.id = String(action.id);
            btn.textContent = action.label || 'Undo';
            el.appendChild(btn);
        }
        root.appendChild(el);
        while (root.children.length > 3)
            root.removeChild(root.firstChild);
        const life = action ? 6000 : 3000;
        setTimeout(() => el.classList.add('out'), life);
        setTimeout(() => { if (el.parentNode)
            el.parentNode.removeChild(el); }, life + 400);
    }
    // ---------- lookups ----------
    function teamOf(id) { return state.teams.find((t) => t.id === id) || null; }
    function teamName(id) { const t = teamOf(id); return t ? t.name : (id == null ? '—' : 'Team ' + id); }
    function playerInfo(id) {
        if (id == null)
            return null;
        for (const t of state.teams) {
            const p = (t.players || []).find((pl) => pl.id === id);
            if (p)
                return Object.assign({}, p, { team: t });
        }
        return null;
    }
    function currentGame() { return state.game && state.game.id === state.gameId ? state.game : null; }
    function gameSideTeam(game, side) { return teamOf(side === 'home' ? game.home_team_id : game.away_team_id); }
    function eventTeamId(ev) {
        if (ev.player_id != null) {
            const p = playerInfo(ev.player_id);
            if (p)
                return p.team.id;
        }
        return ev.team_id != null ? ev.team_id : null;
    }
    function eventSide(ev) {
        const g = currentGame();
        return g && eventTeamId(ev) === g.home_team_id ? 'home' : 'away';
    }
    function callGroup(q) {
        if (q.type === 'shot')
            return 'shots';
        if (q.type === 'free_throw')
            return 'free_throws';
        if (q.type === 'rebound' || q.type === 'assist')
            return 'boards_ast';
        return 'other';
    }
    function matchesFilters(q) {
        const f = state.filters;
        if (f.period && q.period !== f.period)
            return false;
        if (f.group !== 'all' && callGroup(q) !== f.group)
            return false;
        if (f.team !== '' && String(eventTeamId(q)) !== String(f.team))
            return false;
        return true;
    }
    function filteredQueue() {
        return (state.queue || []).filter(matchesFilters);
    }
    function currentPending() {
        const q = filteredQueue();
        if (!q.length)
            return null;
        let cur = q.find((e) => e.id === state.selectedId);
        if (!cur) {
            cur = q[0];
            state.selectedId = cur.id;
        }
        return cur;
    }
    function segmentFor(trackId, t) {
        const tr = state.tracks.find((x) => x.id === trackId);
        if (!tr)
            return null;
        const segs = tr.segments || [];
        return segs.find((s) => s.start_s <= t && t < s.end_s) || segs[segs.length - 1] || null;
    }
    function rosterOptions(selectedId) {
        const g = currentGame();
        if (!g)
            return '';
        const parts = [];
        for (const side of ['home', 'away']) {
            const t = gameSideTeam(g, side);
            if (!t)
                continue;
            parts.push('<optgroup label="' + esc(t.name) + '">' + (t.players || []).map((p) => '<option value="' + p.id + '"' + (p.id === selectedId ? ' selected' : '') + '>#' + esc(p.number) + ' ' + esc(p.name) + '</option>').join('') + '</optgroup>');
        }
        return parts.join('');
    }
    function hoopDistance(x, y) {
        const d = courtDims((currentGame() || {}).court_standard);
        const hoops = [[d.hoopOff, d.W / 2], [d.L - d.hoopOff, d.W / 2]];
        return Math.min.apply(null, hoops.map((h) => Math.hypot(x - h[0], y - h[1])));
    }
    function shotPayload(ev) {
        if (!ev || ev.type !== 'shot')
            return null;
        const p = ev.payload || {};
        if (typeof p.x !== 'number' || typeof p.y !== 'number')
            return null;
        return { x: p.x, y: p.y, made: !!p.made, points: p.points, team: eventSide(ev) };
    }
    function focusFor(ev) {
        if (!ev)
            return null;
        if (ev.type === 'shot')
            return shotPayload(ev);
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
            if (e)
                return e;
        }
        return decidedCalls()[0] || null;
    }
    function decidedList() {
        const all = decidedCalls();
        if (!all.length)
            return '';
        const list = state.showAllDecided ? all : all.slice(0, 4);
        const head = '<div class="dd-decidedhead"><span class="dd-decidedlbl">' + (state.showAllDecided ? 'All decided calls' : 'Recently decided') + ' · ' + all.length + '</span>' +
            (all.length > 4 ? '<button type="button" class="dd-textbtn dd-decidedtoggle" data-act="toggle-decided">' + (state.showAllDecided ? 'Show recent' : 'Show all ' + all.length) + '</button>' : '') + '</div>';
        return '<div class="dd-decided' + (state.showAllDecided ? ' all' : '') + '" aria-label="Decided calls">' + head + '<div class="dd-decidedrows">' +
            list.map((e) => {
                const p = playerInfo(e.player_id);
                const who = p ? p.name : teamName(eventTeamId(e));
                return '<span class="dd-decideditem"><span class="dd-decidedtxt">' + esc(eventLabel(e)) + ' · ' + esc(who) +
                    ' <em class="' + (e.status === 'confirmed' ? 'posted' : 'scratched') + '">' + (e.status === 'confirmed' ? 'Posted' : 'Scratched') + '</em></span>' +
                    '<span class="dd-decidedbtns"><button type="button" class="dd-btn line small" data-act="edit-event" data-id="' + e.id + '" aria-label="Edit ' + esc(eventLabel(e)) + ' by ' + esc(who) + '">Edit</button>' +
                    '<button type="button" class="dd-btn line small" data-act="undo-event" data-id="' + e.id + '" aria-label="Undo ' + esc(eventLabel(e)) + ' by ' + esc(who) + '">Undo</button></span></span>';
            }).join('') + '</div></div>';
    }
    function manualList() {
        const all = (state.events || []).filter((e) => e.source === 'manual').sort((a, b) => a.start_s - b.start_s || a.id - b.id);
        if (!all.length)
            return '';
        const head = '<div class="dd-decidedhead"><span class="dd-decidedlbl">Manual calls · ' + all.length + '</span>' +
            '<button type="button" class="dd-textbtn dd-decidedtoggle" data-act="toggle-manual" aria-expanded="' + (state.manualShow ? 'true' : 'false') + '">' + (state.manualShow ? 'Hide' : 'Show') + '</button></div>';
        if (!state.manualShow)
            return '<div class="dd-decided dd-manuallist" aria-label="Manual calls">' + head + '</div>';
        return '<div class="dd-decided dd-manuallist all" aria-label="Manual calls">' + head + '<div class="dd-decidedrows">' +
            all.map((e) => {
                const p = playerInfo(e.player_id);
                const who = p ? p.name : teamName(eventTeamId(e));
                return '<span class="dd-decideditem"><span class="dd-decidedtxt"><span class="dd-qtime">' + fmtTime(e.start_s) + '</span> ' + esc(eventLabel(e)) + ' · ' + esc(who) + '</span>' +
                    '<span class="dd-decidedbtns"><button type="button" class="dd-btn line small" data-act="edit-event" data-id="' + e.id + '" aria-label="Edit manual ' + esc(eventLabel(e)) + ' by ' + esc(who) + '">Edit</button>' +
                    '<button type="button" class="dd-btn line small dd-dangerline" data-act="delete-event" data-confirm="1" data-id="' + e.id + '" aria-label="Delete manual ' + esc(eventLabel(e)) + ' by ' + esc(who) + '">Delete</button></span></span>';
            }).join('') + '</div></div>';
    }
    // ---------- edit a decided call ----------
    function editPanel() {
        const ev = state.editId != null ? (state.events || []).find((e) => e.id === state.editId) : null;
        if (!ev) {
            state.editId = null;
            return '';
        }
        const p = ev.payload || {};
        const who = playerInfo(ev.player_id);
        const playerField = ev.source === 'manual'
            ? '<label class="dd-field"><span>Player</span><select name="player_id" required>' + rosterOptions(ev.player_id) + '</select></label>'
            : '<label class="dd-field"><span>Player</span><select name="player_id"><option value="">Track segment default</option>' + rosterOptions(ev.player_id) + '</select></label>';
        let fields = '';
        if (ev.type === 'shot') {
            fields = '<label class="dd-field"><span>Result</span><select name="made"><option value="true"' + (p.made ? ' selected' : '') + '>Made</option><option value="false"' + (!p.made ? ' selected' : '') + '>Missed</option></select></label>' +
                '<label class="dd-field"><span>Points</span><select name="points"><option value="2"' + (p.points === 2 ? ' selected' : '') + '>2</option><option value="3"' + (p.points === 3 ? ' selected' : '') + '>3</option></select></label>' +
                '<label class="dd-field"><span>Court x (m)</span><input name="x" inputmode="decimal" value="' + (typeof p.x === 'number' ? p.x : '') + '" placeholder="optional"></label>' +
                '<label class="dd-field"><span>Court y (m)</span><input name="y" inputmode="decimal" value="' + (typeof p.y === 'number' ? p.y : '') + '" placeholder="optional"></label>';
        }
        else if (ev.type === 'free_throw') {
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
    const MANUAL_CALLS = [
        ['shot_2_made', '2PT made'], ['shot_2_miss', '2PT missed'], ['shot_3_made', '3PT made'], ['shot_3_miss', '3PT missed'],
        ['ft_made', 'Free throw made'], ['ft_miss', 'Free throw missed'], ['rebound', 'Rebound'], ['assist', 'Assist'],
        ['steal', 'Steal'], ['block', 'Block'], ['turnover', 'Turnover'], ['foul', 'Foul'],
    ];
    function manualCall(type, payload) {
        if (type === 'shot')
            return { type, payload };
        if (type === 'free_throw')
            return { type, payload };
        return { type, payload: {} };
    }
    function manualAddForm() {
        if (!state.manualOpen)
            return '';
        const opts = MANUAL_CALLS.map(([v, l]) => '<option value="' + v + '">' + l + '</option>').join('');
        return '<section class="dd-card dd-addcall" aria-label="Add a call by hand">' +
            '<div class="dd-cardhead"><h2>Add a call by hand</h2><span>For calls the detectors missed</span></div>' +
            '<form class="dd-form" data-form="add-call">' +
            '<div class="dd-formrow">' +
            '<label class="dd-field"><span>Call</span><select name="kind">' + opts + '</select></label>' +
            '<label class="dd-field"><span>Player</span><select name="player_id" required>' + rosterOptions(null) + '</select></label>' +
            '<label class="dd-field"><span>Time in video (m:ss)</span><input name="start_s" value="0:00" required></label>' +
            '</div>' +
            '<div class="dd-checkrow"><button class="dd-btn ink small" type="submit">' + icon('plus') + 'Add call</button>' +
            '<button type="button" class="dd-btn line small" data-act="manual-toggle">Cancel</button></div>' +
            '</form></section>';
    }
    // ---------- manual calibration on a video frame ----------
    function calCorners() {
        const d = courtDims((currentGame() || {}).court_standard);
        return [[0, 0], [d.L, 0], [d.L, d.W], [0, d.W]];
    }
    function calCornerNames() {
        const g = currentGame();
        const d = courtDims(g ? g.court_standard : 'FIBA');
        const f = (n) => String(Number(n.toFixed(2)));
        return ['Baseline left (0, 0)', 'Baseline right (' + f(d.L) + ', 0)', 'Far right (' + f(d.L) + ', ' + f(d.W) + ')', 'Far left (0, ' + f(d.W) + ')'];
    }
    function calibrationEditor() {
        const c = state.cal || {};
        if (!c.open)
            return '';
        if (!c.dataUrl) {
            return '<div class="dd-caleditor"><p class="dd-calhint">Scrub the video below to a frame where the whole court is visible (or leave it at the start if the frame is clear), then capture it.</p>' +
                '<video class="dd-calvid" controls preload="metadata" playsinline src="/api/games/' + state.gameId + '/video" aria-label="Game video for picking a calibration frame"></video>' +
                '<div class="dd-checkrow"><button type="button" class="dd-btn ink small" data-act="cal-capture">Capture this frame</button>' +
                '<button type="button" class="dd-btn line small" data-act="cal-close">Cancel</button></div></div>';
        }
        const names = calCornerNames();
        const corners = calCorners();
        const marks = c.clicks.map((pt, i) => '<span class="dd-calpt" style="left:' + ((pt.u / c.width) * 100).toFixed(2) + '%;top:' + ((pt.v / c.height) * 100).toFixed(2) + '%"><b>' + (i + 1) + '</b></span>').join('');
        const cursor = c.cursor ? '<span class="dd-calcur" style="left:' + (c.cursor.u * 100).toFixed(2) + '%;top:' + (c.cursor.v * 100).toFixed(2) + '%" aria-hidden="true"></span>' : '';
        let hint;
        if (c.clicks.length < 4) {
            const nx = corners[c.clicks.length];
            hint = 'Click corner ' + (c.clicks.length + 1) + ' of 4: <strong>' + esc(names[c.clicks.length]) + '</strong> — that is court (' + nx[0] + ' m, ' + nx[1] + ' m).';
        }
        else {
            hint = 'All four corners placed. Saving re-derives pending calls when tracking data exists; confirmed and scratched calls stay as they are.';
        }
        return '<div class="dd-caleditor">' +
            '<p class="dd-calhint">' + hint + '</p>' +
            '<div class="dd-calstage" data-act="cal-click" data-focus-key="cal-stage" role="button" tabindex="0" aria-label="Captured frame. Click, or use arrow keys and Enter, to place the next court corner.">' +
            '<img src="' + c.dataUrl + '" alt="Captured video frame for manual court calibration" draggable="false" width="' + c.width + '" height="' + c.height + '">' + marks + cursor + '</div>' +
            '<ol class="dd-calcornerlist">' + names.map((n, i) => '<li' + (i < c.clicks.length ? ' class="done"' : '') + '><b>' + (i + 1) + '</b> ' + esc(n) + '</li>').join('') + '</ol>' +
            '<div class="dd-checkrow">' +
            '<button type="button" class="dd-btn ink small" data-act="cal-save"' + (c.clicks.length === 4 ? '' : ' disabled') + '>Save calibration</button>' +
            '<button type="button" class="dd-btn line small" data-act="cal-undo"' + (c.clicks.length ? '' : ' disabled') + '>Undo point</button>' +
            '<button type="button" class="dd-btn line small" data-act="cal-retake">Retake frame</button>' +
            '<button type="button" class="dd-btn line small" data-act="cal-close">Cancel</button>' +
            '</div></div>';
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
        if (state.gameId !== id) {
            state.selectedId = null;
            state.lastDecidedId = null;
            state.identityPage = 0;
            state.filters = { period: '', group: 'all', team: '' };
        }
        state.gameId = id;
        state.game = game;
        state.stats = stats;
        state.queue = queue || [];
        state.events = events || [];
        state.analysis = analysis;
        state.tracks = tracks || [];
        state.reads = reads || [];
        state.presets = presets || [];
    }
    async function refreshGame() {
        const id = state.gameId;
        if (!id)
            return;
        const [game, stats, queue, events, tracks, reads, analysis, presets] = await Promise.all([
            api('/games/' + id), api('/games/' + id + '/stats'), api('/games/' + id + '/review'), api('/games/' + id + '/events'),
            api('/games/' + id + '/tracks'), api('/games/' + id + '/jersey-reads'), api('/games/' + id + '/analysis'), api('/presets'),
        ]);
        state.game = game;
        state.stats = stats;
        state.queue = queue || [];
        state.events = events || [];
        state.tracks = tracks || [];
        state.reads = reads || [];
        state.analysis = analysis;
        state.presets = presets || [];
    }
    function parseHash() {
        const h = String(location.hash || '').replace(/^#/, '');
        const m = /^\/g\/(\d+)\/(review|stats|setup)$/.exec(h);
        if (m)
            return { gameId: Number(m[1]), view: m[2] };
        if (h === '/games')
            return { gameId: null, view: 'games' };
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
        if (view === 'games')
            return '#/games';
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
    function filterBar(cur) {
        const g = currentGame();
        if (!g)
            return '';
        const f = state.filters;
        const periods = [];
        for (const p of (g.periods || []))
            if (p && p.label && !periods.includes(p.label))
                periods.push(p.label);
        for (const q of state.queue)
            if (q.period && !periods.includes(q.period))
                periods.push(q.period);
        const periodOpts = '<option value="">All periods</option>' + periods.map((label) => '<option value="' + esc(label) + '"' + (f.period === label ? ' selected' : '') + '>' + esc(label) + '</option>').join('');
        const groups = [['all', 'All'], ['shots', 'Shots'], ['free_throws', 'Free throws'], ['boards_ast', 'Rebounds+Assists'], ['other', 'Other']];
        const groupOpts = groups.map(([v, l]) => '<option value="' + v + '"' + (f.group === v ? ' selected' : '') + '>' + l + '</option>').join('');
        const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
        const teamOpts = '<option value="">All</option>' + [home, away].filter(Boolean).map((t) => '<option value="' + t.id + '"' + (String(f.team) === String(t.id) ? ' selected' : '') + '>' + esc(t.name) + '</option>').join('');
        const visible = filteredQueue();
        const jump = visible.length ? '<label class="dd-jump"><span>Jump to call</span><select class="dd-select" data-change="jump-call" data-focus-key="jump-call" aria-label="Jump to call">' +
            visible.map((q) => {
                const p = playerInfo(q.player_id);
                const who = p ? p.name : teamName(eventTeamId(q));
                return '<option value="' + q.id + '"' + (cur && q.id === cur.id ? ' selected' : '') + '>' +
                    esc(fmtTime(q.start_s) + ' · ' + eventLabel(q) + ' · ' + who) + '</option>';
            }).join('') + '</select></label>' : '';
        return '<div class="dd-filters" role="group" aria-label="Filter pending calls">' +
            '<label class="dd-filter"><span>Period</span><select class="dd-select" data-change="filter-period" data-focus-key="filter-period" aria-label="Filter by period">' + periodOpts + '</select></label>' +
            '<label class="dd-filter"><span>Type</span><select class="dd-select" data-change="filter-group" data-focus-key="filter-group" aria-label="Filter by call type">' + groupOpts + '</select></label>' +
            '<label class="dd-filter"><span>Team</span><select class="dd-select" data-change="filter-team" data-focus-key="filter-team" aria-label="Filter by team">' + teamOpts + '</select></label>' +
            jump + '</div>';
    }
    function queueRow(cur) {
        const visible = filteredQueue();
        if (!visible.length)
            return '';
        return '<div class="dd-queue" aria-label="Open calls">' + visible.map((q) => {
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
        if (cur.period)
            facts.push('Period ' + cur.period);
        const shot = shotPayload(cur);
        if (shot)
            facts.push(hoopDistance(shot.x, shot.y).toFixed(2) + ' m from the hoop');
        else if (focus)
            facts.push('Linked shot ' + hoopDistance(focus.x, focus.y).toFixed(2) + ' m from the hoop');
        if (cur.detector)
            facts.push('Detector ' + cur.detector + (cur.detector_version ? ' v' + cur.detector_version : ''));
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
        }
        else {
            note = 'Waiting in the review queue.';
        }
        const factsHtml = facts.map((f) => '<li>' + icon('check') + '<span>' + esc(f) + '</span></li>').join('');
        const visible = filteredQueue();
        const idx = visible.findIndex((q) => q.id === cur.id) + 1;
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
        const manualHere = (state.events || []).filter((e) => e.source === 'manual' && Math.abs(e.start_s - cur.start_s) < 0.01 &&
            (cur.player_id != null ? e.player_id === cur.player_id : (e.team_id != null && eventTeamId(cur) != null && e.team_id === eventTeamId(cur))));
        const logged = manualHere.length ? '<div class="dd-logged">' + manualHere.map((e) => '<span class="dd-manualtag">' + esc(eventLabel(e)) + '<button type="button" data-act="delete-event" data-confirm="1" data-id="' + e.id + '" aria-label="Remove manual ' + esc(eventLabel(e)) + '">×</button></span>').join('') + '</div>' : '';
        const manualKinds = [['ft_made', 'FT made'], ['ft_miss', 'FT miss'], ['rebound', 'Rebound'], ['steal', 'Steal'], ['block', 'Block'], ['turnover', 'Turnover'], ['foul', 'Foul']];
        const canManual = !!p || (eventTeamId(cur) != null);
        const tags = manualKinds.map(([k, label]) => '<button type="button" class="dd-tag" data-act="manual" data-kind="' + k + '"' + (canManual ? '' : ' disabled') + ' aria-label="Add ' + esc(label) + (p ? ' for ' + esc(p.name) : '') + '">' + esc(label) + '<span aria-hidden="true">+</span></button>').join('');
        const side = '<aside class="dd-evidence" aria-label="Call details">' +
            '<div class="dd-sidehead"><h2><i class="dd-sdot" aria-hidden="true"></i>Details</h2><span>Call ' + idx + ' of ' + visible.length + '</span></div>' +
            '<div class="dd-sidesec"><div class="dd-sechead"><h3>Why it surfaced</h3><span>' + (cur.detector ? esc(cur.detector + (cur.detector_version ? ' v' + cur.detector_version : '')) : 'review queue') + '</span></div>' +
            '<ul class="dd-facts">' + factsHtml + '</ul><p class="dd-note">' + note + '</p>' + linked + '</div>' +
            '<div class="dd-sidesec"><div class="dd-sechead"><h3>Shot location</h3><span>' + (focus ? 'Outlined spot is this release' : 'No release point') + '</span></div>' +
            '<div class="dd-court">' + courtSVG({ shots: state.stats ? state.stats.shots : [], focus: focus, standard: g.court_standard, homeTeamId: g.home_team_id, label: focus ? 'Shot chart with this release outlined' : 'Shot chart of confirmed shots' }) + '</div>' +
            '<p class="dd-courtcap">' + (focus ? 'Filled dots are makes, rings are misses. The outlined spot is where this call was projected.' : 'Confirmed shots so far. This call has no court spot.') + '</p></div>' +
            identity +
            '<div class="dd-sidesec"><div class="dd-sechead"><h3>Add by hand' + (p ? ' <span>for ' + esc(p.name) + '</span>' : '') + '</h3></div>' +
            (canManual ? '' : '<p class="dd-note">Assign a player or team first.</p>') + logged +
            '<div class="dd-tags">' + tags + '</div></div>' +
            '</aside>';
        return { side: side, gauge: gauge };
    }
    function reviewView() {
        const g = currentGame();
        if (!g)
            return '<div class="dd-page"><div class="dd-empty"><h1>No game selected.</h1><p>Create a game and upload a video to start reviewing calls.</p><div class="dd-emptybtns"><a class="dd-btn ink" href="#/games">Open games</a></div></div></div>';
        const an = state.analysis;
        const anActive = an && (an.status === 'queued' || an.status === 'running');
        const anNote = anActive ? '<p class="dd-empty-note"><span class="dd-pill warn">Analyzing' + (an.stage ? ' · ' + esc(an.stage) : '') + ' · ' + Math.round((an.progress || 0) * 100) + '%</span> New calls will appear here as the detectors finish.</p>' : '';
        const cur = currentPending();
        if (!cur) {
            if (state.queue.length) {
                return '<div class="dd-flow">' + filterBar(null) +
                    '<section class="dd-empty"><h1>No calls match these filters</h1><p>Try another period, type or team, or clear the filters to see every pending call.</p>' +
                    '<div class="dd-emptybtns"><button type="button" class="dd-btn ink" data-act="clear-filters">Clear filters</button></div>' + anNote + '</section>' +
                    manualAddForm() + editPanel() + decidedList() + manualList() +
                    '</div>';
            }
            return '<div class="dd-flow">' +
                '<section class="dd-empty"><span class="dd-emptyic" aria-hidden="true">' + icon('check') + '</span>' +
                '<h1>All caught up.</h1><p>Every pending call for ' + esc(g.title) + ' has been posted or scratched, and the box score already reflects each decision.</p>' +
                '<div class="dd-emptybtns"><a class="dd-btn ink" href="#/g/' + g.id + '/stats">Open box score</a><a class="dd-btn line" href="#/g/' + g.id + '/setup">Setup</a>' +
                '<button type="button" class="dd-btn line" data-act="manual-toggle">' + icon('plus') + 'Add a call by hand</button><a class="dd-btn line" href="#/games">All games</a></div>' +
                anNote + '</section>' +
                manualAddForm() + editPanel() + decidedList() + manualList() +
                '</div>';
        }
        const visible = filteredQueue();
        const p = playerInfo(cur.player_id);
        const team = teamOf(eventTeamId(cur));
        const idx = visible.findIndex((q) => q.id === cur.id) + 1;
        const stats = state.stats || { pending_count: state.queue.length, teams: {} };
        const scoreHome = stats.teams && stats.teams.home ? stats.teams.home.pts : 0;
        const scoreAway = stats.teams && stats.teams.away ? stats.teams.away.pts : 0;
        const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
        const ev = reviewEvidence(cur);
        const title = eventLabel(cur) + (p ? ' <span>by ' + esc(p.name) + '</span>' : (team ? ' <span>· ' + esc(team.name) + '</span>' : ' <span>· player needed</span>'));
        const sub = p ? esc(team ? team.name : '') + ' · #' + esc(p.number) : (team ? esc(team.name) + ' · player unassigned' : 'Team not assigned yet');
        const clock = fmtTime(cur.start_s);
        const gclock = gameClock(cur.start_s, cur.period, g.periods);
        const gclockHtml = gclock ? '<span class="dd-metasep" aria-hidden="true"></span><span class="dd-gclock" aria-label="Game clock ' + esc(gclock) + '">' + esc(gclock) + '</span>' : '';
        let frame;
        if (g.video_path) {
            frame = '<span class="dd-fchip">' + clock + '</span>';
        }
        else {
            frame = '<div class="dd-novideo">' + icon('film') + '<b>No video uploaded</b><span>Upload the game film on the Setup screen to review calls against the footage.</span><a href="#/g/' + g.id + '/setup">Open Setup</a></div>';
        }
        return '<div class="dd-desk">' +
            '<div class="dd-left">' +
            '<div class="dd-meta"><span class="dd-metaplain"><span>' + clock + '</span>' + gclockHtml + '<span class="dd-metasep" aria-hidden="true"></span><span>Call ' + idx + ' of ' + visible.length + '</span></span>' +
            (anActive ? '<span class="dd-pill warn">Analyzing' + (an.stage ? ' · ' + esc(an.stage) : '') + ' · ' + Math.round((an.progress || 0) * 100) + '%</span>' : '') +
            '<span class="dd-metascore" aria-label="Score: ' + esc(home ? home.name : 'Home') + ' ' + scoreHome + ', ' + esc(away ? away.name : 'Away') + ' ' + scoreAway + '">' + esc((home ? home.name : 'Home').slice(0, 3).toUpperCase()) + ' <b>' + scoreHome + '</b><i>–</i><b>' + scoreAway + '</b> ' + esc((away ? away.name : 'Away').slice(0, 3).toUpperCase()) + '</span></div>' +
            '<h1 class="dd-title">' + title + '</h1>' +
            '<p class="dd-sub">' + sub + '</p>' +
            '<div class="dd-frame"' + (g.video_path ? ' data-video-host' : '') + '>' + frame + '</div>' +
            '<div class="dd-callrow">' + ev.gauge +
            '<div class="dd-actions">' +
            '<button type="button" class="dd-btn line" data-act="decide" data-decision="reject">' + icon('x') + 'Scratch</button>' +
            '<button type="button" class="dd-btn ink" data-act="decide" data-decision="confirm">' + icon('check') + 'Confirm</button>' +
            '</div>' +
            '</div>' +
            filterBar(cur) + queueRow(cur) +
            decidedList() + manualList() +
            '<p class="dd-keys"><kbd>C</kbd> confirm · <kbd>R</kbd> reject · <kbd>N</kbd>/<kbd>P</kbd> step · <kbd>Z</kbd> undo<button type="button" class="dd-textbtn dd-addcallbtn" data-act="manual-toggle">' + icon('plus') + 'Add a call by hand</button></p>' +
            manualAddForm() + editPanel() +
            '</div>' + ev.side +
            '</div>';
    }
    // ---------- stats view ----------
    function statsView() {
        const g = currentGame();
        const st = state.stats;
        if (!g || !st)
            return '<div class="dd-page"><h1 class="dd-sr">Stats</h1><p class="dd-emptyline">No stats yet.</p></div>';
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
            const t = teamOf(teamId);
            const tot = st.teams[side];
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
            '<div class="dd-pageactions">' +
            (pend ? '<a class="dd-btn ink small" href="#/g/' + g.id + '/review">Review ' + pend + ' open</a>' : '<a class="dd-btn line small" href="#/g/' + g.id + '/review">Back to review</a>') +
            '<a class="dd-btn line small" href="/api/games/' + g.id + '/export.csv" download>Download CSV</a>' +
            '<a class="dd-btn line small" href="/api/games/' + g.id + '/export.json" download>Download JSON</a>' +
            '</div></div>' +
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
            '<div class="dd-chart">' + courtSVG({ shots: st.shots, standard: g.court_standard, homeTeamId: g.home_team_id, label: 'Shot chart: ' + homeName + ' versus ' + awayName }) + '</div>' +
            '<p class="dd-legend"><span><i class="dot home"></i>' + esc(homeName) + '</span><span><i class="dot away"></i>' + esc(awayName) + '</span><span><i class="ring"></i>Miss</span></p></section>' +
            '<section class="dd-card" aria-label="Team comparison"><div class="dd-cardhead"><h2>Team comparison</h2><span>' + esc(homeName) + ' vs ' + esc(awayName) + '</span></div>' +
            '<div class="dd-splits">' + spl + '</div>' +
            (pend ? '<p class="dd-pending">' + pend + ' pending call' + (pend === 1 ? ' is' : 's are') + ' not in these numbers yet. <a class="dd-textbtn" href="#/g/' + g.id + '/review">Review now</a></p>' : '') +
            '</section>' +
            '</div>' +
            '</div></div>';
    }
    // ---------- setup view ----------
    const ANALYSIS_LABELS = { idle: 'Not started', queued: 'Queued', running: 'Running', done: 'Complete', failed: 'Failed' };
    function analysisCard() {
        const g = currentGame();
        const a = state.analysis || { status: 'idle' };
        const active = a.status === 'queued' || a.status === 'running';
        const cls = a.status === 'done' ? 'ok' : a.status === 'failed' ? 'bad' : active ? 'warn' : '';
        const prog = active || a.status === 'done' ? Math.max(0, Math.min(1, a.status === 'done' ? 1 : (a.progress || 0))) : 0;
        const caps = g.capabilities && Object.keys(g.capabilities).length ? g.capabilities : null;
        let capsHtml = '';
        if (caps) {
            const items = [];
            if (caps.calibration)
                items.push(['Calibration', (caps.calibration.source || 'none') + (typeof caps.calibration.quality === 'number' ? ' · quality ' + caps.calibration.quality.toFixed(2) : '')]);
            if (typeof caps.camera_moved === 'boolean')
                items.push(['Camera', caps.camera_moved ? 'Moved during film — auto detectors disabled' : 'Static']);
            if (typeof caps.hoop_visible === 'boolean')
                items.push(['Hoops', caps.hoop_visible ? 'Visible' : 'Not detected']);
            if (caps.tracking)
                items.push(['Tracking', caps.tracking.player_tracks + ' player tracks · ball ' + (caps.tracking.ball_detected ? 'tracked' : 'not tracked') + (caps.tracking.far_players_small ? ' · far players small' : '')]);
            if (caps.jersey_ocr !== undefined)
                items.push(['Jersey OCR', caps.jersey_ocr ? 'Available' : 'Unavailable']);
            if (caps.detectors)
                items.push(['Detectors', Object.keys(caps.detectors).filter((k) => caps.detectors[k]).join(', ') || 'none']);
            if (caps.manual_only && caps.manual_only.length)
                items.push(['Always by hand', caps.manual_only.map((t) => t.replace('_', ' ')).join(', ')]);
            capsHtml = '<ul class="dd-caps">' + items.map(([k, v]) => '<li><b>' + esc(k) + '</b><span>' + esc(v) + '</span></li>').join('') + '</ul>';
        }
        const tr = caps && caps.tracking;
        let lastRun = '';
        if (tr && (tr.fps != null || tr.batch_size != null || tr.device != null || tr.model != null || tr.imgsz != null || tr.ball_conf != null)) {
            const parts = [];
            if (tr.fps != null)
                parts.push(tr.fps + ' fps');
            if (tr.batch_size != null)
                parts.push('batch ' + tr.batch_size);
            if (tr.device != null)
                parts.push(String(tr.device));
            if (tr.model != null)
                parts.push(String(tr.model) + (tr.imgsz != null ? ' @ ' + tr.imgsz + ' px' : ''));
            else if (tr.imgsz != null)
                parts.push(tr.imgsz + ' px');
            if (tr.ball_conf != null)
                parts.push('ball conf ' + Number(tr.ball_conf).toFixed(2));
            lastRun = '<p class="dd-formnote dd-lastrun">Last run: ' + esc(parts.join(' · ')) + '</p>';
        }
        let action;
        if (active)
            action = '<button type="button" class="dd-btn ink small" disabled>Analyzing…</button>';
        else if (!g.video_path)
            action = '<span class="dd-formnote">Upload a video below, then start the analysis.</span>';
        else if (a.status === 'done')
            action = '<button type="button" class="dd-btn line small" data-act="analysis-restart">' + icon('refresh') + 'Run analysis again</button>';
        else
            action = '<button type="button" class="dd-btn ink small" data-act="analysis-start">' + icon('play') + (a.status === 'failed' ? 'Retry analysis' : 'Start analysis') + '</button>';
        return '<section class="dd-card" aria-label="Video analysis">' +
            '<div class="dd-cardhead"><h2>Analysis</h2><span>' + esc(a.kind === 'redetect' ? 'Re-derive from tracking' : 'Tracking, identity, detection') + '</span></div>' +
            '<div class="dd-cardbody"><div class="dd-runstate"><span class="dd-pill ' + cls + '" data-analysis-pill>' + esc(ANALYSIS_LABELS[a.status] || a.status) + '</span>' +
            (active ? '<span class="dd-formnote" data-analysis-stage>' + esc(a.stage || 'queued') + ' · ' + Math.round((a.progress || 0) * 100) + '%</span>' : '') + '</div>' +
            (prog ? '<div class="dd-prog" data-analysis-progress role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + Math.round(prog * 100) + '"><i style="transform:scaleX(' + prog.toFixed(3) + ')"></i></div>' : '') +
            (a.error ? '<p class="dd-anaerr">' + esc(a.error) + '</p>' : '') +
            '</div>' + capsHtml + lastRun +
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
        const up = state.upload;
        const stdOptions = ['FIBA', 'NBA'].map((s) => '<option value="' + s + '"' + (g.court_standard === s ? ' selected' : '') + '>' + s + (s === 'FIBA' ? ' · 28 × 15 m' : ' · 28.65 × 15.24 m') + '</option>').join('');
        const pOptions = ['FIBA', 'NBA'].map((s) => '<option value="' + s + '"' + (g.court_standard === s ? ' selected' : '') + '>' + (s === 'FIBA' ? 'FIBA' : 'NBA') + '</option>').join('');
        const trackFps = g.tracking_fps != null ? String(g.tracking_fps) : '';
        const trackBatch = g.tracking_batch_size != null ? String(g.tracking_batch_size) : '';
        const trackDev = g.tracking_device || '';
        const trackModel = g.tracking_model || '';
        const trackImgsz = g.tracking_imgsz != null ? String(g.tracking_imgsz) : '';
        const trackBallConf = g.tracking_ball_conf != null ? String(g.tracking_ball_conf) : '';
        const devChoices = [['', 'Auto (settings)'], ['auto', 'Auto (detect)'], ['cpu', 'CPU'], ['cuda:0', 'CUDA 0'], ['mps', 'MPS']];
        if (trackDev && !devChoices.some(([v]) => v === trackDev))
            devChoices.push([trackDev, trackDev]);
        const devOptions = devChoices.map(([v, label]) => '<option value="' + esc(v) + '"' + (trackDev === v ? ' selected' : '') + '>' + esc(label) + '</option>').join('');
        return '<section class="dd-card" aria-label="Video and periods">' +
            '<div class="dd-cardhead"><h2>Video &amp; game</h2><span>' + (g.duration_s ? fmtTime(g.duration_s) + ' · ' + g.fps + ' fps' : 'No video metadata yet') + '</span></div>' +
            '<div class="dd-cardbody">' +
            '<form class="dd-inline" data-form="edit-title" style="margin-bottom:10px">' +
            '<input type="text" name="title" value="' + esc(g.title) + '" aria-label="Game title" required style="flex:1 1 200px">' +
            '<button class="dd-btn line small" type="submit">Save title</button>' +
            '</form>' +
            '<p><strong>' + (fileName ? esc(fileName) : 'No video uploaded') + '</strong>' + (fileName && g.duration_s ? ' · ' + fmtTime(g.duration_s) : '') + '</p>' +
            '<form class="dd-inline" data-form="upload-video" style="margin-top:8px">' +
            '<input class="dd-file" type="file" name="file" accept="video/*" required aria-label="Video file"' + (up ? ' disabled' : '') + '>' +
            '<button class="dd-btn line small" type="submit"' + (up ? ' disabled' : '') + '>' + icon('upload') + (up ? 'Uploading…' : fileName ? 'Replace video' : 'Upload video') + '</button>' +
            '</form>' +
            (up
                ? '<div class="dd-upload" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + Math.round(up.pct * 100) + '" aria-label="Video upload progress">' +
                    '<div class="dd-prog"><i style="transform:scaleX(' + up.pct.toFixed(3) + ')"></i></div>' +
                    '<span class="dd-formnote">Uploading ' + esc(up.name) + ' · <b data-upload-pct>' + Math.round(up.pct * 100) + '%</b></span></div>'
                : '') +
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
            '<h3 class="dd-subhead">Tracking</h3>' +
            '<form class="dd-inline" data-form="tracking" aria-label="Tracking settings">' +
            '<input type="number" name="tracking_fps" step="any" placeholder="FPS default" aria-label="Tracking frames per second" value="' + esc(trackFps) + '">' +
            '<input type="number" name="tracking_batch_size" step="1" min="1" placeholder="Batch default" aria-label="Tracking batch size" value="' + esc(trackBatch) + '">' +
            '<select name="tracking_device" class="dd-select" aria-label="Tracking device">' + devOptions + '</select>' +
            '<input type="text" name="tracking_model" placeholder="Model default" aria-label="YOLO model" value="' + esc(trackModel) + '">' +
            '<input type="number" name="tracking_imgsz" step="1" min="32" max="4096" placeholder="Image size" aria-label="YOLO image size" value="' + esc(trackImgsz) + '">' +
            '<input type="number" name="tracking_ball_conf" step="0.01" min="0.01" max="1" placeholder="Ball conf" aria-label="Ball confidence threshold" value="' + esc(trackBallConf) + '">' +
            '<button class="dd-btn line small" type="submit">Save tracking</button>' +
            '</form>' +
            '<p class="dd-formnote" style="margin-top:6px">Per-game overrides for the next analysis run. Leave a field empty and device on Auto to use the server defaults. For small or far players try model yolo11s.pt or yolo11m.pt, image size 1280 or 1920, and ball confidence 0.08.</p>' +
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
            : '<div class="dd-inline"><button type="button" class="dd-btn line small" disabled>Apply preset</button></div>' +
                '<p class="dd-formnote">No saved presets for a ' + esc(g.court_standard) + ' court yet.</p>';
        const presetRows = presets.map((p) => '<div class="dd-presetrow" data-preset-id="' + p.id + '">' +
            '<form class="dd-inline dd-presetrename" data-form="rename-preset" data-id="' + p.id + '">' +
            '<input type="text" name="name" value="' + esc(p.name) + '" aria-label="Rename preset ' + esc(p.name) + '" required>' +
            '<button class="dd-btn line small" type="submit">Save</button>' +
            '</form>' +
            '<button type="button" class="dd-btn line small danger" data-act="delete-preset" data-id="' + p.id + '" aria-label="Delete preset ' + esc(p.name) + '">Delete</button>' +
            '</div>').join('');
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
            '<h3 class="dd-subhead">Manual calibration</h3>' +
            (g.video_path
                ? '<div class="dd-checkrow"><button type="button" class="dd-btn line small" data-act="cal-open">' + icon('court') + 'Pick 4 corners on a frame</button>' +
                    '<span class="dd-formnote">Capture a video frame and click the four court corners.</span></div>'
                : '<p class="dd-formnote">Upload a video first to calibrate from a frame.</p>') +
            calibrationEditor() +
            '<h3 class="dd-subhead">Saved presets · ' + esc(g.court_standard) + '</h3>' + presetForm +
            (presetRows ? '<div class="dd-presetlist" aria-label="Saved preset list">' + presetRows + '</div>' : '') + saveForm +
            '</div></section>';
    }
    function identityCard() {
        const g = currentGame();
        const playerTracks = state.tracks.filter((t) => t.kind === 'player');
        const readsBy = {};
        for (const r of state.reads)
            (readsBy[r.track_id] = readsBy[r.track_id] || []).push(r);
        const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
        const teamOptions = (selectedId) => '<option value=""' + (selectedId == null ? ' selected' : '') + '>Team unknown</option>' +
            [home, away].filter(Boolean).map((tm) => '<option value="' + tm.id + '"' + (selectedId === tm.id ? ' selected' : '') + '>' + esc(tm.name) + '</option>').join('');
        const n = playerTracks.length;
        const pages = Math.max(1, Math.ceil(n / IDENTITY_PAGE_SIZE));
        const page = Math.min(Math.max(0, state.identityPage), pages - 1);
        const first = page * IDENTITY_PAGE_SIZE;
        const pageTracks = playerTracks.slice(first, first + IDENTITY_PAGE_SIZE);
        let body;
        let pager = '';
        if (!n) {
            body = '<p class="dd-emptyline">No player tracks yet. Run the analysis to create tracks, then assign the ones without a confident identity.</p>';
        }
        else {
            if (pages > 1) {
                pager = '<div class="dd-checkrow dd-identitypager" style="margin-bottom:8px">' +
                    '<button type="button" class="dd-btn line small" data-act="identity-prev"' + (page === 0 ? ' disabled' : '') + '>Previous</button>' +
                    '<span class="dd-formnote">Tracks ' + (first + 1) + '–' + Math.min(n, first + IDENTITY_PAGE_SIZE) + ' of ' + n + '</span>' +
                    '<button type="button" class="dd-btn line small" data-act="identity-next"' + (page >= pages - 1 ? ' disabled' : '') + '>Next</button></div>';
            }
            body = pageTracks.map((t) => {
                const reads = (readsBy[t.id] || []).slice(0, 3);
                const readText = reads.length ? ' · jersey reads ' + reads.map((r) => '#' + esc(r.number) + ' (' + r.confidence.toFixed(2) + ')').join(', ') : '';
                const head = '<div class="dd-trackhead"><b>Track #' + t.id + '</b>' +
                    '<select class="dd-select" data-change="track-team" data-track="' + t.id + '"' + (state.inflight['track:' + t.id] ? ' disabled' : '') + ' aria-label="Team for track ' + t.id + '">' + teamOptions(t.team_id) + '</select></div>';
                const segs = t.segments.map((s) => {
                    const mid = (Number(s.start_s) + Number(s.end_s)) / 2;
                    const midText = fmtTimeExact(mid);
                    const splitting = !!state.inflight['split:' + s.id];
                    return '<div class="dd-segrow">' +
                        '<div class="dd-segmain"><b>' + fmtTime(s.start_s) + '–' + fmtTime(s.end_s) + '</b><small>Track #' + t.id + ' · ' + esc(t.team_id != null ? teamName(t.team_id) : 'team unknown') + readText + '</small></div>' +
                        '<select class="dd-select" data-change="segment-player" data-segment="' + s.id + '" aria-label="Player for track ' + t.id + ' from ' + fmtTime(s.start_s) + ' to ' + fmtTime(s.end_s) + '">' +
                        '<option value="">Unassigned</option>' + rosterOptions(s.player_id) + '</select>' +
                        '<form class="dd-splitform" data-form="split-segment" data-id="' + s.id + '">' +
                        '<input name="at_s" value="' + midText + '"' + (splitting ? ' disabled' : '') + ' aria-label="Split time for track ' + t.id + ' segment ' + fmtTime(s.start_s) + ' to ' + fmtTime(s.end_s) + '" placeholder="m:ss" required>' +
                        '<button type="submit" class="dd-btn line small"' + (splitting ? ' disabled' : '') + '>Split</button></form></div>';
                }).join('');
                return head + segs;
            }).join('');
        }
        return '<section class="dd-card" aria-label="Player identity">' +
            '<div class="dd-cardhead"><h2>Identity</h2><span>' + n + ' player track' + (n === 1 ? '' : 's') + (pages > 1 ? ' · page ' + (page + 1) + ' of ' + pages : '') + '</span></div>' +
            '<div class="dd-cardbody">' + pager + body + '</div>' +
            '<div class="dd-cardfoot"><span class="dd-formnote">Assigning a segment links every automatic call on that stretch of video to the player; confirmed events move with it.</span></div>' +
            '</section>';
    }
    function setupView() {
        const g = currentGame();
        if (!g)
            return '<div class="dd-page"><h1 class="dd-sr">Setup</h1><p class="dd-emptyline">No game selected.</p></div>';
        const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
        const pend = state.stats ? state.stats.pending_count : 0;
        return '<div class="dd-page">' +
            '<div class="dd-pagehead"><div><h1>Setup</h1><p>' + esc(g.title) + ' · ' + esc(g.court_standard) + ' court' + (g.title !== (home ? home.name : 'Home') + ' vs ' + (away ? away.name : 'Away') ? ' · ' + esc(home ? home.name : 'Home') + ' vs ' + esc(away ? away.name : 'Away') : '') + '</p></div>' +
            '<a class="dd-btn line small" href="#/g/' + g.id + '/review">Back to review' + (pend ? ' · ' + pend + ' open' : '') + '</a></div>' +
            '<div class="dd-setup">' +
            '<div class="dd-setupcol">' + analysisCard() + videoCard() + '</div>' +
            '<div class="dd-setupcol">' + calibrationCard() + identityCard() + '</div>' +
            '</div></div>';
    }
    // ---------- games view ----------
    function gameBadge(g) {
        const sm = state.summaries[g.id];
        if (sm) {
            if (sm.status === 'queued' || sm.status === 'running')
                return ['processing', 'Analyzing' + (sm.progress ? ' · ' + Math.round(sm.progress * 100) + '%' : '')];
            if (sm.status === 'failed')
                return ['failed', 'Analysis failed'];
            if (sm.status === 'done')
                return ['ready', sm.pending ? 'Ready · ' + sm.pending + ' pending' : 'Ready to review'];
            if (sm.status === 'idle') {
                if (g.status === 'ready' || sm.pending > 0)
                    return ['ready', sm.pending ? 'Ready · ' + sm.pending + ' pending' : 'Ready to review'];
                return g.video_path ? ['setup', 'Video uploaded — analysis not run'] : ['setup', 'Setup needed'];
            }
        }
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
            const sm = state.summaries[g.id];
            const ready = (sm && (sm.status === 'done' || sm.pending > 0)) || g.status === 'ready' || g.status === 'processing';
            const href = '#/g/' + g.id + (ready ? '/review' : '/setup');
            return '<li class="dd-growwrap"><a class="dd-grow" href="' + href + '">' +
                '<span class="dd-gthumb ph" aria-hidden="true">' + icon('film') + '</span>' +
                '<span class="dd-gmain"><h3>' + esc(g.title) + '</h3><p>' + esc(home ? home.name : 'Home') + ' vs ' + esc(away ? away.name : 'Away') + ' · ' + esc(fmtDate(g.created_at)) + ' · ' + esc(g.court_standard) + '</p>' +
                '<span class="dd-badge ' + cls + '"><i></i>' + label + '</span></span>' +
                '<span class="dd-arrow" aria-hidden="true">' + icon('right') + '</span></a>' +
                '<button type="button" class="dd-iconbtn dd-del" data-act="delete-game" data-id="' + g.id + '" aria-label="Delete game ' + esc(g.title) + '">' + icon('x') + '</button></li>';
        }).join('') : '<li><div class="dd-gempty"><b>No games yet.</b><span>Add two teams and their rosters on the right, then create a game and upload your footage.</span></div></li>';
        const teams = state.teams.map((t) => {
            const side = currentGame() ? (t.id === currentGame().home_team_id ? 'home' : t.id === currentGame().away_team_id ? 'away' : '') : '';
            const players = (t.players || []).map((p) => {
                if (state.rosterEditId === p.id) {
                    return '<form class="dd-inline dd-playeredit" data-form="edit-player" data-id="' + p.id + '">' +
                        '<input type="text" name="number" value="' + esc(p.number) + '" aria-label="Jersey number for ' + esc(p.name) + '" required style="flex:0 0 54px;width:54px">' +
                        '<input type="text" name="name" value="' + esc(p.name) + '" aria-label="Player name for ' + esc(p.name) + '" required>' +
                        '<button class="dd-btn line small" type="submit">Save</button>' +
                        '<button class="dd-btn line small" type="button" data-act="edit-player-cancel">Cancel</button>' +
                        '</form>';
                }
                return '<span><b>#' + esc(p.number) + '</b> ' + esc(p.name) +
                    '<button type="button" class="dd-chipx dd-chipedit" data-act="edit-player" data-id="' + p.id + '" aria-label="Edit ' + esc(p.name) + '">Edit</button>' +
                    '<button type="button" class="dd-chipx" data-act="delete-player" data-id="' + p.id + '" aria-label="Remove ' + esc(p.name) + ' from ' + esc(t.name) + '">×</button></span>';
            }).join('');
            return '<div class="dd-teamblock">' +
                '<div class="dd-teamname' + (side ? ' ' + side : '') + '"><i aria-hidden="true"></i>' + esc(t.name) + '<small>' + (t.players || []).length + ' player' + ((t.players || []).length === 1 ? '' : 's') + '</small>' +
                '<button type="button" class="dd-iconbtn dd-del" data-act="delete-team" data-id="' + t.id + '" aria-label="Delete team ' + esc(t.name) + '">' + icon('x') + '</button></div>' +
                '<form class="dd-inline dd-teamrename" data-form="rename-team" data-id="' + t.id + '">' +
                '<input type="text" name="name" value="' + esc(t.name) + '" aria-label="Rename team ' + esc(t.name) + '" required>' +
                '<button class="dd-btn line small" type="submit">Rename</button>' +
                '</form>' +
                '<div class="dd-rosterc">' + (players || '<span class="none">No players yet</span>') + '</div>' +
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
        if (!root)
            return;
        const active = document.activeElement;
        const focusKey = active && root.contains(active) && active.dataset ? active.dataset.focusKey || null : null;
        const oldVideo = root.querySelector('video.dd-video');
        if (oldVideo)
            state.videoEl = oldVideo;
        const gidKey = state.gameId == null ? null : String(state.gameId);
        if (state.videoEl && state.videoKey !== gidKey) {
            try {
                state.videoEl.pause();
            }
            catch (err) { /* ignore */ }
            state.videoEl = null;
            state.videoKey = null;
            state.videoSeekKey = null;
        }
        if (state.videoEl && state.view !== 'review') {
            try {
                state.videoEl.pause();
            }
            catch (err) { /* ignore */ }
        }
        let content;
        if (state.view === 'games')
            content = gamesView();
        else if (state.view === 'stats')
            content = statsView();
        else if (state.view === 'setup')
            content = setupView();
        else
            content = reviewView();
        root.innerHTML = shell(state.view, content);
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
    function afterPaint() {
        if (state.view === 'games') {
            const running = state.games.some((g) => { const sm = state.summaries[g.id]; return sm && (sm.status === 'queued' || sm.status === 'running'); });
            if (running)
                pollTimer = setTimeout(async () => { if (state.view !== 'games')
                    return; await loadSummaries(); if (state.view === 'games')
                    paint(); }, 2000);
            return;
        }
        if (state.view === 'setup') {
            schedulePoll();
            return;
        }
        if (state.view !== 'review')
            return;
        const g = currentGame();
        const host = $('.dd-frame[data-video-host]');
        if (host && g && g.video_path) {
            const gidKey = String(g.id);
            let v = state.videoEl;
            if (!v || state.videoKey !== gidKey) {
                v = document.createElement('video');
                v.className = 'dd-video';
                v.controls = true;
                v.preload = 'metadata';
                v.playsInline = true;
                v.setAttribute('aria-label', 'Game footage');
                v.src = '/api/games/' + g.id + '/video';
                state.videoEl = v;
                state.videoKey = gidKey;
                state.videoSeekKey = null;
            }
            if (v.parentNode !== host)
                host.insertBefore(v, host.firstChild);
            const cur = currentPending();
            if (cur) {
                const key = gidKey + ':' + cur.id;
                if (state.videoSeekKey !== key) {
                    state.videoSeekKey = key;
                    const t = Number(cur.start_s) || 0;
                    const seek = () => {
                        try {
                            v.currentTime = Math.min(t + 0.01, Math.max(0, (isFinite(v.duration) ? v.duration : t + 1) - 0.05));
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
    function schedulePoll() {
        clearTimeout(pollTimer);
        const a = state.analysis;
        const view = state.view;
        if ((view !== 'setup' && view !== 'review') || !a || (a.status !== 'queued' && a.status !== 'running'))
            return;
        pollTimer = setTimeout(async () => {
            const gid = state.gameId;
            try {
                const [analysis, game, stats, queue, events] = await Promise.all([
                    api('/games/' + gid + '/analysis'), api('/games/' + gid), api('/games/' + gid + '/stats'),
                    api('/games/' + gid + '/review'), api('/games/' + gid + '/events'),
                ]);
                if (state.gameId !== gid || state.view !== view)
                    return;
                const prevStatus = state.analysis ? state.analysis.status : null;
                const prevPending = state.stats ? state.stats.pending_count : null;
                state.analysis = analysis;
                state.game = game;
                state.stats = stats;
                state.queue = queue || [];
                state.events = events || [];
                const active = analysis.status === 'queued' || analysis.status === 'running';
                if (active) {
                    if (view === 'setup')
                        updateAnalysisProgress(analysis);
                    else if (prevStatus !== analysis.status || prevPending !== state.stats.pending_count)
                        paint();
                    else
                        updateProgressPill(analysis);
                    schedulePoll();
                    return;
                }
                if (analysis.status === 'done')
                    toast('Analysis complete', 'ok');
                else
                    toast('Analysis failed' + (analysis.error ? ': ' + analysis.error : ''), 'bad');
                await refreshGame();
                await render();
            }
            catch (err) {
                schedulePoll();
            }
        }, 1400);
    }
    function updateProgressPill(analysis) {
        const text = 'Analyzing' + (analysis.stage ? ' · ' + analysis.stage : '') + ' · ' + Math.round((analysis.progress || 0) * 100) + '%';
        document.querySelectorAll('.dd-meta .dd-pill.warn, .dd-empty-note .dd-pill.warn').forEach((el) => { el.textContent = text; });
    }
    function updateAnalysisProgress(analysis) {
        const card = document.querySelector('.dd-card[aria-label="Video analysis"]');
        if (!card)
            return;
        const pill = card.querySelector('[data-analysis-pill]');
        if (pill)
            pill.textContent = ANALYSIS_LABELS[analysis.status] || analysis.status;
        const stage = card.querySelector('[data-analysis-stage]');
        if (stage)
            stage.textContent = (analysis.stage || 'queued') + ' · ' + Math.round((analysis.progress || 0) * 100) + '%';
        const bar = card.querySelector('[data-analysis-progress]');
        if (bar) {
            const prog = Math.max(0, Math.min(1, analysis.progress || 0));
            bar.setAttribute('aria-valuenow', String(Math.round(prog * 100)));
            const fill = bar.querySelector('i');
            if (fill)
                fill.style.transform = 'scaleX(' + prog.toFixed(3) + ')';
        }
    }
    async function loadSummaries() {
        const out = {};
        await Promise.all((state.games || []).map(async (g) => {
            try {
                const [st, an] = await Promise.all([api('/games/' + g.id + '/stats'), api('/games/' + g.id + '/analysis')]);
                out[g.id] = { pending: st.pending_count, status: an.status, stage: an.stage, progress: an.progress };
            }
            catch (err) {
                out[g.id] = null;
            }
        }));
        state.summaries = out;
    }
    async function render() {
        const seq = ++renderSeq;
        clearTimeout(pollTimer);
        const route = parseHash() || { view: state.view || 'games', gameId: state.gameId };
        let view = route.view || 'games';
        let gid = view === 'games' ? null : route.gameId;
        const previousGameId = state.gameId;
        try {
            await loadShell();
            if (seq !== renderSeq)
                return;
            if (view !== 'games') {
                if (!gid || !state.games.some((g) => g.id === gid)) {
                    view = 'games';
                    gid = null;
                }
                else {
                    await loadGame(gid);
                }
            }
            if (view === 'games')
                await loadSummaries();
            if (seq !== renderSeq)
                return;
            state.view = view;
            state.gameId = gid;
            const gameChanged = view !== 'games' && gid !== previousGameId;
            if (gameChanged || view !== 'review') {
                state.editId = null;
                state.manualOpen = false;
                state.filters = { period: '', group: 'all', team: '' };
            }
            if (view !== 'games')
                state.rosterEditId = null;
            if (gameChanged || view !== 'setup')
                state.cal = { open: false, dataUrl: null, width: 0, height: 0, clicks: [] };
            if (view === 'games') {
                state.game = null;
                state.stats = null;
                state.queue = [];
                state.events = [];
                state.analysis = null;
                state.tracks = [];
                state.reads = [];
                state.selectedId = null;
            }
            const want = view === 'games' ? '#/games' : '#/g/' + gid + '/' + view;
            if (location.hash !== want) {
                try {
                    history.replaceState(null, '', want);
                }
                catch (err) { /* ignore */ }
            }
            paint();
        }
        catch (err) {
            if (seq !== renderSeq)
                return;
            const root = document.getElementById('app');
            if (root)
                root.innerHTML = shell(view, '<div class="dd-page"><div class="dd-empty"><h1>Could not load HoopStats.</h1><p>' + esc(err.message || String(err)) + '</p><div class="dd-emptybtns"><button type="button" class="dd-btn ink" data-act="reload">Try again</button></div></div></div>');
            toast(err.message || 'Could not load', 'bad');
        }
    }
    // ---------- actions ----------
    async function decide(decision) {
        const cur = currentPending();
        if (!cur || state.busy)
            return;
        state.busy = true;
        const list = filteredQueue();
        const idx = list.findIndex((q) => q.id === cur.id);
        const who = playerInfo(cur.player_id);
        try {
            await api('/events/' + cur.id, { method: 'PATCH', body: JSON.stringify({ status: decision === 'confirm' ? 'confirmed' : 'rejected' }) });
            state.lastDecidedId = cur.id;
            toast((decision === 'confirm' ? 'Posted ' : 'Scratched ') + eventLabel(cur) + (who ? ' — ' + who.name : ''), decision === 'confirm' ? 'ok' : 'bad', { label: 'Undo', act: 'undo-event', id: cur.id });
            state.selectedId = null;
            await refreshGame();
            const nextList = filteredQueue();
            const next = nextList[Math.min(idx, nextList.length - 1)];
            state.selectedId = next ? next.id : null;
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not update the call', 'bad');
            if (/player or team/i.test(err.message || '')) {
                const sel = $('.dd-identity select');
                if (sel)
                    sel.focus();
            }
        }
        finally {
            state.busy = false;
        }
    }
    async function undoEvent(id) {
        if (!id || state.busy)
            return;
        state.busy = true;
        try {
            const ev = await api('/events/' + id, { method: 'PATCH', body: JSON.stringify({ status: 'pending' }) });
            if (state.lastDecidedId === ev.id)
                state.lastDecidedId = null;
            state.selectedId = ev.id;
            toast('Restored ' + eventLabel(ev) + ' to the queue');
            await refreshGame();
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not undo the decision', 'bad');
        }
        finally {
            state.busy = false;
        }
    }
    async function assignPlayer(playerId) {
        const cur = currentPending();
        if (!cur || !playerId)
            return;
        const seg = cur.track_id != null ? segmentFor(cur.track_id, cur.start_s) : null;
        try {
            if (seg)
                await api('/segments/' + seg.id, { method: 'PUT', body: JSON.stringify({ player_id: Number(playerId) }) });
            else
                await api('/events/' + cur.id, { method: 'PATCH', body: JSON.stringify({ player_id: Number(playerId) }) });
            const p = playerInfo(Number(playerId));
            toast('Assigned to ' + (p ? p.name : 'player'), 'ok');
            await refreshGame();
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not assign the player', 'bad');
        }
    }
    async function assignSegment(segmentId, playerId) {
        if (!playerId) {
            return;
        }
        try {
            await api('/segments/' + segmentId, { method: 'PUT', body: JSON.stringify({ player_id: Number(playerId) }) });
            const p = playerInfo(Number(playerId));
            toast('Track segment assigned to ' + (p ? p.name : 'player'), 'ok');
            await refreshGame();
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not assign the segment', 'bad');
        }
    }
    async function setTrackTeam(trackId, teamId) {
        const key = 'track:' + trackId;
        if (state.inflight[key])
            return;
        state.inflight[key] = true;
        const sel = document.querySelector('[data-change="track-team"][data-track="' + trackId + '"]');
        if (sel)
            sel.disabled = true;
        try {
            await api('/tracks/' + trackId, { method: 'PUT', body: JSON.stringify({ team_id: teamId }) });
            toast('Track team set to ' + (teamId == null ? 'unknown' : teamName(teamId)), 'ok');
            await refreshGame();
        }
        catch (err) {
            toast(err.message || 'Could not set the track team', 'bad');
        }
        delete state.inflight[key];
        await render();
    }
    async function addManual(kind) {
        const cur = currentPending();
        if (!cur || state.busy)
            return;
        const map = { ft_made: ['free_throw', { made: true }], ft_miss: ['free_throw', { made: false }], rebound: ['rebound', {}], steal: ['steal', {}], block: ['block', {}], turnover: ['turnover', {}], foul: ['foul', {}] };
        const def = map[kind];
        if (!def)
            return;
        const playerId = cur.player_id != null ? cur.player_id : null;
        const teamId = playerId != null ? null : eventTeamId(cur);
        if (playerId == null && teamId == null) {
            toast('Assign a player or team to this call first.', 'bad');
            return;
        }
        state.busy = true;
        try {
            const body = { type: def[0], start_s: cur.start_s, payload: def[1] };
            if (playerId != null)
                body.player_id = playerId;
            else
                body.team_id = teamId;
            const created = await api('/games/' + state.gameId + '/events', { method: 'POST', body: JSON.stringify(body) });
            const p = playerInfo(playerId);
            toast('Logged ' + eventLabel({ type: def[0], payload: def[1] }) + ' for ' + (p ? p.name : teamName(teamId)) + ' (manual)', 'ok', { label: 'Undo', act: 'delete-event', id: created.id });
            await refreshGame();
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not add the event', 'bad');
        }
        finally {
            state.busy = false;
        }
    }
    async function startAnalysis(restart) {
        if (!state.gameId)
            return;
        if (restart && !window.confirm('Run the analysis again? Automatic calls, tracks and identity reads are cleared and regenerated. Manual calls, rosters and calibration are kept.'))
            return;
        try {
            state.analysis = await api('/games/' + state.gameId + (restart ? '/analysis/restart' : '/analysis'), { method: 'POST' });
            toast(restart ? 'Restarting analysis' : 'Analysis queued', 'ok');
            await refreshGame();
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not start the analysis', 'bad');
        }
    }
    async function deleteEvent(id, confirmFirst) {
        if (!id || state.busy)
            return;
        if (confirmFirst) {
            const e = (state.events || []).find((x) => x.id === id);
            if (!window.confirm('Delete this manual call' + (e ? ' (' + eventLabel(e) + ')' : '') + '?'))
                return;
        }
        state.busy = true;
        try {
            await api('/events/' + id, { method: 'DELETE' });
            toast('Manual event removed', 'ok');
            await refreshGame();
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not remove the event', 'bad');
        }
        finally {
            state.busy = false;
        }
    }
    async function deleteGame(id) {
        const g = state.games.find((x) => x.id === id);
        if (!window.confirm('Delete "' + (g ? g.title : 'this game') + '"? Its video, tracks, calls and stats are removed.'))
            return;
        try {
            await api('/games/' + id, { method: 'DELETE' });
            if (state.gameId === id) {
                state.gameId = null;
                state.game = null;
                state.stats = null;
                state.queue = [];
                state.events = [];
                state.analysis = null;
                state.selectedId = null;
                state.lastDecidedId = null;
                state.editId = null;
            }
            state.gamesFormOpen = false;
            state.view = 'games';
            if (location.hash !== '#/games')
                location.hash = '#/games';
            toast('Game deleted', 'ok');
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not delete the game', 'bad');
        }
    }
    async function deleteTeam(id) {
        const t = teamOf(id);
        if (!window.confirm('Delete team "' + (t ? t.name : id) + '" and its roster?'))
            return;
        try {
            await api('/teams/' + id, { method: 'DELETE' });
            toast('Team deleted', 'ok');
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not delete the team', 'bad');
        }
    }
    async function deletePlayer(id) {
        const p = playerInfo(id);
        if (!window.confirm('Remove ' + (p ? p.name : 'this player') + ' from the roster?'))
            return;
        try {
            await api('/players/' + id, { method: 'DELETE' });
            if (state.rosterEditId === id)
                state.rosterEditId = null;
            toast('Player removed', 'ok');
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not remove the player', 'bad');
        }
    }
    async function deletePreset(id) {
        const p = (state.presets || []).find((x) => x.id === id);
        if (!window.confirm('Delete preset "' + (p ? p.name : id) + '"? Games already calibrated with it keep their court points.'))
            return;
        try {
            await api('/presets/' + id, { method: 'DELETE' });
            toast('Preset deleted', 'ok');
            await refreshGame();
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not delete the preset', 'bad');
        }
    }
    function closeCal() { state.cal = { open: false, dataUrl: null, width: 0, height: 0, clicks: [] }; }
    async function saveManualCalibration() {
        const c = state.cal;
        if (!c || c.clicks.length !== 4) {
            toast('Place all four corners first.', 'bad');
            return;
        }
        const corners = calCorners();
        const points = c.clicks.map((pt, i) => ({ u: pt.u, v: pt.v, x: corners[i][0], y: corners[i][1] }));
        try {
            await api('/games/' + state.gameId + '/calibration', { method: 'PUT', body: JSON.stringify({ points }) });
            closeCal();
            toast('Manual calibration saved', 'ok');
            await refreshGame();
            await render();
        }
        catch (err) {
            toast(err.message || 'Could not save the calibration', 'bad');
        }
    }
    async function submitHandler(e) {
        const form = e.target.closest('form[data-form]');
        if (!form)
            return;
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
            }
            else if (kind === 'add-team') {
                const name = String(fd.get('name') || '').trim();
                if (!name)
                    return;
                const t = await api('/teams', { method: 'POST', body: JSON.stringify({ name }) });
                toast('Team "' + t.name + '" added', 'ok');
                await render();
                const input = document.querySelector('form[data-form="add-team"] input[name="name"]');
                if (input)
                    input.focus();
            }
            else if (kind === 'add-player') {
                const teamId = form.dataset.team;
                const body = { name: String(fd.get('name') || '').trim(), number: String(fd.get('number') || '').trim() };
                await api('/teams/' + teamId + '/players', { method: 'POST', body: JSON.stringify(body) });
                toast('Player added', 'ok');
                await render();
            }
            else if (kind === 'upload-video') {
                const file = fd.get('file');
                if (!file || !file.size) {
                    toast('Choose a video file first.', 'bad');
                    return;
                }
                if (state.upload)
                    return;
                const gid = state.gameId;
                state.upload = { pct: 0, name: file.name || 'video' };
                await render();
                try {
                    await uploadVideo(gid, file, updateUploadProgress);
                }
                catch (err) {
                    state.upload = null;
                    toast(err.message || 'Could not upload the video', 'bad');
                    await render();
                    return;
                }
                state.upload = null;
                toast('Video uploaded', 'ok');
                if (state.gameId === gid)
                    await refreshGame();
                await render();
            }
            else if (kind === 'court-standard') {
                const standard = String(fd.get('court_standard'));
                if (standard === state.game.court_standard) {
                    toast('Court standard unchanged');
                    return;
                }
                await api('/games/' + state.gameId, { method: 'PATCH', body: JSON.stringify({ court_standard: standard }) });
                toast('Court standard set to ' + standard + '. Calibration cleared.', 'ok');
                await refreshGame();
                await render();
            }
            else if (kind === 'periods') {
                const rows = Array.from(form.querySelectorAll('.dd-prow'));
                const periods = [];
                for (const row of rows) {
                    const label = row.querySelector('[data-p="label"]').value.trim();
                    const start = parseClock(row.querySelector('[data-p="start"]').value);
                    const end = parseClock(row.querySelector('[data-p="end"]').value);
                    if (!label) {
                        toast('Every period needs a label.', 'bad');
                        return;
                    }
                    if (!isFinite(start) || !isFinite(end)) {
                        toast('Enter period times as seconds or m:ss (e.g. 10:00).', 'bad');
                        return;
                    }
                    periods.push({ label, start_s: start, end_s: end });
                }
                await api('/games/' + state.gameId + '/periods', { method: 'PUT', body: JSON.stringify({ periods }) });
                toast('Periods saved', 'ok');
                await refreshGame();
                await render();
            }
            else if (kind === 'apply-preset') {
                await api('/games/' + state.gameId + '/calibration', { method: 'PUT', body: JSON.stringify({ preset_id: Number(fd.get('preset_id')) }) });
                toast('Camera preset applied', 'ok');
                await refreshGame();
                await render();
            }
            else if (kind === 'rename-preset') {
                const id = Number(form.dataset.id);
                const name = String(fd.get('name') || '').trim();
                if (!name) {
                    toast('Give the preset a name.', 'bad');
                    return;
                }
                await api('/presets/' + id, { method: 'PATCH', body: JSON.stringify({ name }) });
                toast('Preset renamed', 'ok');
                await refreshGame();
                await render();
            }
            else if (kind === 'rename-team') {
                const id = Number(form.dataset.id);
                const name = String(fd.get('name') || '').trim();
                if (!name) {
                    toast('Give the team a name.', 'bad');
                    return;
                }
                await api('/teams/' + id, { method: 'PATCH', body: JSON.stringify({ name }) });
                toast('Team renamed', 'ok');
                await render();
            }
            else if (kind === 'edit-player') {
                const id = Number(form.dataset.id);
                const body = { name: String(fd.get('name') || '').trim(), number: String(fd.get('number') || '').trim() };
                if (!body.name) {
                    toast('Give the player a name.', 'bad');
                    return;
                }
                await api('/players/' + id, { method: 'PATCH', body: JSON.stringify(body) });
                state.rosterEditId = null;
                toast('Player updated', 'ok');
                await render();
            }
            else if (kind === 'save-preset') {
                const name = String(fd.get('name') || '').trim();
                const cal = state.game.calibration;
                if (!name) {
                    toast('Give the preset a name.', 'bad');
                    return;
                }
                if (!cal || !cal.points || cal.points.length < 4) {
                    toast('No calibration points to save yet.', 'bad');
                    return;
                }
                await api('/presets', { method: 'POST', body: JSON.stringify({ name, court_standard: state.game.court_standard, points: cal.points }) });
                toast('Preset "' + name + '" saved', 'ok');
                await refreshGame();
                await render();
            }
            else if (kind === 'edit-title') {
                const title = String(fd.get('title') || '').trim();
                if (!title) {
                    toast('Give the game a title.', 'bad');
                    return;
                }
                await api('/games/' + state.gameId, { method: 'PATCH', body: JSON.stringify({ title }) });
                toast('Title saved', 'ok');
                await refreshGame();
                await render();
            }
            else if (kind === 'tracking') {
                const g = state.game;
                const fpsRaw = String(fd.get('tracking_fps') || '').trim();
                const batchRaw = String(fd.get('tracking_batch_size') || '').trim();
                const dev = String(fd.get('tracking_device') || '');
                const modelRaw = String(fd.get('tracking_model') || '').trim();
                const imgszRaw = String(fd.get('tracking_imgsz') || '').trim();
                const ballConfRaw = String(fd.get('tracking_ball_conf') || '').trim();
                const body = {};
                if (fpsRaw === '') {
                    if (g.tracking_fps != null)
                        body.tracking_fps = '';
                }
                else {
                    const fps = Number(fpsRaw);
                    if (!isFinite(fps) || fps <= 0 || fps > 120) {
                        toast('FPS must be greater than 0 and at most 120.', 'bad');
                        return;
                    }
                    if (fps !== g.tracking_fps)
                        body.tracking_fps = fps;
                }
                if (batchRaw === '') {
                    if (g.tracking_batch_size != null)
                        body.tracking_batch_size = '';
                }
                else {
                    const batch = Number(batchRaw);
                    if (!Number.isInteger(batch) || batch < 1) {
                        toast('Batch size must be a positive whole number.', 'bad');
                        return;
                    }
                    if (batch !== g.tracking_batch_size)
                        body.tracking_batch_size = batch;
                }
                if (dev === '') {
                    if (g.tracking_device != null)
                        body.tracking_device = '';
                }
                else if (dev !== g.tracking_device) {
                    body.tracking_device = dev;
                }
                if (modelRaw === '') {
                    if (g.tracking_model != null)
                        body.tracking_model = '';
                }
                else {
                    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.pt$/.test(modelRaw)) {
                        toast('Model must be a YOLO .pt filename such as yolo11s.pt.', 'bad');
                        return;
                    }
                    if (modelRaw !== g.tracking_model)
                        body.tracking_model = modelRaw;
                }
                if (imgszRaw === '') {
                    if (g.tracking_imgsz != null)
                        body.tracking_imgsz = '';
                }
                else {
                    const imgsz = Number(imgszRaw);
                    if (!Number.isInteger(imgsz) || imgsz < 32 || imgsz > 4096) {
                        toast('Image size must be a whole number from 32 to 4096.', 'bad');
                        return;
                    }
                    if (imgsz !== g.tracking_imgsz)
                        body.tracking_imgsz = imgsz;
                }
                if (ballConfRaw === '') {
                    if (g.tracking_ball_conf != null)
                        body.tracking_ball_conf = '';
                }
                else {
                    const ballConf = Number(ballConfRaw);
                    if (!isFinite(ballConf) || ballConf <= 0 || ballConf > 1) {
                        toast('Ball confidence must be greater than 0 and at most 1.', 'bad');
                        return;
                    }
                    if (ballConf !== g.tracking_ball_conf)
                        body.tracking_ball_conf = ballConf;
                }
                if (!Object.keys(body).length) {
                    toast('Tracking settings unchanged');
                    return;
                }
                await api('/games/' + state.gameId, { method: 'PATCH', body: JSON.stringify(body) });
                toast('Tracking settings saved', 'ok');
                await refreshGame();
                await render();
            }
            else if (kind === 'edit-event') {
                const id = Number(form.dataset.id);
                const ev = (state.events || []).find((x) => x.id === id);
                if (!ev) {
                    toast('That call no longer exists.', 'bad');
                    return;
                }
                const start = parseClock(fd.get('start_s'));
                if (!isFinite(start)) {
                    toast('Enter the time as seconds or m:ss.', 'bad');
                    return;
                }
                const body = { start_s: start, player_id: fd.get('player_id') ? Number(fd.get('player_id')) : null };
                if (ev.type === 'shot' || ev.type === 'free_throw') {
                    const payload = { made: String(fd.get('made')) === 'true' };
                    if (ev.type === 'shot') {
                        payload.points = Number(fd.get('points'));
                        const xs = String(fd.get('x') || '').trim(), ys = String(fd.get('y') || '').trim();
                        const x = xs === '' ? null : Number(xs), y = ys === '' ? null : Number(ys);
                        if ((x !== null && !isFinite(x)) || (y !== null && !isFinite(y)) || (x === null) !== (y === null)) {
                            toast('Give both court x and y as numbers, or leave both empty.', 'bad');
                            return;
                        }
                        payload.x = x;
                        payload.y = y;
                    }
                    body.payload = payload;
                }
                await api('/events/' + id, { method: 'PATCH', body: JSON.stringify(body) });
                state.editId = null;
                toast('Call updated', 'ok');
                await refreshGame();
                await render();
            }
            else if (kind === 'add-call') {
                const sel = String(fd.get('kind') || '');
                const playerId = Number(fd.get('player_id'));
                const start = parseClock(fd.get('start_s'));
                if (!isFinite(start)) {
                    toast('Enter the time as seconds or m:ss.', 'bad');
                    return;
                }
                const def = manualCallDef(sel);
                if (!def)
                    return;
                const created = await api('/games/' + state.gameId + '/events', { method: 'POST', body: JSON.stringify({ type: def.type, start_s: start, player_id: playerId, payload: def.payload }) });
                state.manualOpen = false;
                toast('Added ' + eventLabel(created) + ' by hand', 'ok', { label: 'Undo', act: 'delete-event', id: created.id });
                await refreshGame();
                await render();
            }
            else if (kind === 'split-segment') {
                const id = Number(form.dataset.id);
                const key = 'split:' + id;
                if (state.inflight[key])
                    return;
                const at = parseClock(fd.get('at_s'));
                if (!isFinite(at)) {
                    toast('Enter the split time as seconds or m:ss.', 'bad');
                    return;
                }
                if (!window.confirm('Split this segment at ' + fmtTimeExact(at) + '? Segments cannot be merged back in the UI.'))
                    return;
                state.inflight[key] = true;
                const btn = form.querySelector('button[type="submit"]');
                const input = form.querySelector('input[name="at_s"]');
                if (btn)
                    btn.disabled = true;
                if (input)
                    input.disabled = true;
                try {
                    await api('/segments/' + id + '/split', { method: 'POST', body: JSON.stringify({ at_s: at }) });
                    delete state.inflight[key];
                    toast('Segment split at ' + fmtTimeExact(at), 'ok');
                    await refreshGame();
                    await render();
                }
                catch (err) {
                    delete state.inflight[key];
                    if (btn)
                        btn.disabled = false;
                    if (input)
                        input.disabled = false;
                    toast(err.message || 'Could not split the segment', 'bad');
                }
                return;
            }
        }
        catch (err) {
            toast(err.message || 'Something went wrong', 'bad');
        }
    }
    document.addEventListener('submit', submitHandler);
    document.addEventListener('click', async (e) => {
        const el = e.target.closest('[data-act]');
        if (!el)
            return;
        const act = el.dataset.act;
        if (act === 'select-call') {
            state.selectedId = Number(el.dataset.id);
            await render();
        }
        else if (act === 'clear-filters') {
            state.filters = { period: '', group: 'all', team: '' };
            await render();
        }
        else if (act === 'decide') {
            await decide(el.dataset.decision);
        }
        else if (act === 'undo-event') {
            await undoEvent(Number(el.dataset.id));
        }
        else if (act === 'delete-event') {
            await deleteEvent(Number(el.dataset.id), el.dataset.confirm === '1');
        }
        else if (act === 'toggle-decided') {
            state.showAllDecided = !state.showAllDecided;
            await render();
        }
        else if (act === 'toggle-manual') {
            state.manualShow = !state.manualShow;
            await render();
        }
        else if (act === 'edit-event') {
            state.editId = Number(el.dataset.id);
            state.manualOpen = false;
            await render();
        }
        else if (act === 'edit-close') {
            state.editId = null;
            await render();
        }
        else if (act === 'manual') {
            await addManual(el.dataset.kind);
        }
        else if (act === 'manual-toggle') {
            state.manualOpen = !state.manualOpen;
            state.editId = null;
            await render();
        }
        else if (act === 'delete-game') {
            await deleteGame(Number(el.dataset.id));
        }
        else if (act === 'delete-team') {
            await deleteTeam(Number(el.dataset.id));
        }
        else if (act === 'delete-player') {
            await deletePlayer(Number(el.dataset.id));
        }
        else if (act === 'edit-player') {
            state.rosterEditId = Number(el.dataset.id);
            await render();
        }
        else if (act === 'edit-player-cancel') {
            state.rosterEditId = null;
            await render();
        }
        else if (act === 'delete-preset') {
            await deletePreset(Number(el.dataset.id));
        }
        else if (act === 'cal-open') {
            state.cal = { open: true, dataUrl: null, width: 0, height: 0, clicks: [] };
            await render();
        }
        else if (act === 'cal-close') {
            closeCal();
            await render();
        }
        else if (act === 'cal-retake') {
            state.cal = { open: true, dataUrl: null, width: 0, height: 0, clicks: [] };
            await render();
        }
        else if (act === 'cal-capture') {
            const v = $('.dd-calvid');
            if (!v || !v.videoWidth) {
                toast('Wait for the video to load (or press play briefly), then capture again.', 'bad');
                return;
            }
            const cv = document.createElement('canvas');
            cv.width = v.videoWidth;
            cv.height = v.videoHeight;
            try {
                cv.getContext('2d').drawImage(v, 0, 0);
            }
            catch (err) {
                toast('Could not read this frame from the video.', 'bad');
                return;
            }
            state.cal.dataUrl = cv.toDataURL('image/jpeg', 0.86);
            state.cal.width = v.videoWidth;
            state.cal.height = v.videoHeight;
            state.cal.clicks = [];
            await render();
        }
        else if (act === 'cal-click') {
            const c = state.cal;
            const img = el.querySelector('img');
            if (!c.open || !img || c.clicks.length >= 4)
                return;
            const r = img.getBoundingClientRect();
            const u = ((e.clientX - r.left) / r.width) * c.width;
            const v = ((e.clientY - r.top) / r.height) * c.height;
            if (u < 0 || v < 0 || u > c.width || v > c.height)
                return;
            c.clicks.push({ u, v });
            await render();
        }
        else if (act === 'cal-undo') {
            if (state.cal.clicks.length)
                state.cal.clicks.pop();
            await render();
        }
        else if (act === 'cal-save') {
            await saveManualCalibration();
        }
        else if (act === 'identity-prev') {
            if (state.identityPage > 0) {
                state.identityPage -= 1;
                await render();
            }
        }
        else if (act === 'identity-next') {
            const n = state.tracks.filter((t) => t.kind === 'player').length;
            if ((state.identityPage + 1) * IDENTITY_PAGE_SIZE < n) {
                state.identityPage += 1;
                await render();
            }
        }
        else if (act === 'new-game-toggle') {
            state.gamesFormOpen = !state.gamesFormOpen;
            await render();
        }
        else if (act === 'analysis-start') {
            await startAnalysis(false);
        }
        else if (act === 'analysis-restart') {
            await startAnalysis(true);
        }
        else if (act === 'period-add') {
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
        }
        else if (act === 'period-del') {
            const row = el.closest('.dd-prow');
            const wrap = el.closest('.dd-periods');
            if (row && wrap && wrap.querySelectorAll('.dd-prow').length > 1)
                row.remove();
            else
                toast('At least one period is required.', 'bad');
        }
        else if (act === 'reload') {
            await render();
        }
    });
    document.addEventListener('change', async (e) => {
        const el = e.target.closest('[data-change]');
        if (!el)
            return;
        const kind = el.dataset.change;
        if (kind === 'assign-player')
            await assignPlayer(el.value);
        else if (kind === 'segment-player')
            await assignSegment(el.dataset.segment, el.value);
        else if (kind === 'filter-period') {
            state.filters.period = el.value;
            await render();
        }
        else if (kind === 'filter-group') {
            state.filters.group = el.value;
            await render();
        }
        else if (kind === 'filter-team') {
            state.filters.team = el.value;
            await render();
        }
        else if (kind === 'jump-call') {
            state.selectedId = Number(el.value);
            await render();
        }
        else if (kind === 'track-team')
            await setTrackTeam(Number(el.dataset.track), el.value === '' ? null : Number(el.value));
    });
    document.addEventListener('keydown', (e) => {
        if (e.metaKey || e.ctrlKey || e.altKey)
            return;
        const target = e.target;
        const calStage = target && target.closest ? target.closest('[data-act="cal-click"]') : null;
        if (calStage) {
            const c = state.cal;
            if (!c.open || !c.width || !c.height)
                return;
            const step = e.shiftKey ? 0.05 : 0.01;
            const cursor = c.cursor || { u: 0.5, v: 0.5 };
            const key = e.key;
            if (key === 'ArrowLeft' || key === 'ArrowRight' || key === 'ArrowUp' || key === 'ArrowDown') {
                e.preventDefault();
                if (key === 'ArrowLeft')
                    cursor.u = Math.max(0, cursor.u - step);
                else if (key === 'ArrowRight')
                    cursor.u = Math.min(1, cursor.u + step);
                else if (key === 'ArrowUp')
                    cursor.v = Math.max(0, cursor.v - step);
                else
                    cursor.v = Math.min(1, cursor.v + step);
                c.cursor = cursor;
                paint();
                return;
            }
            if (key === 'Enter' || key === ' ') {
                e.preventDefault();
                if (c.clicks.length >= 4)
                    return;
                c.cursor = cursor;
                c.clicks.push({ u: cursor.u * c.width, v: cursor.v * c.height });
                paint();
                return;
            }
            return;
        }
        const tag = (target && target.tagName) || '';
        const onCallControl = !!(target && target.matches &&
            target.matches('select[data-change="filter-period"], select[data-change="filter-group"], select[data-change="filter-team"], select[data-change="jump-call"]'));
        if (tag === 'INPUT' || tag === 'TEXTAREA' || (tag === 'SELECT' && !onCallControl) || (target && target.isContentEditable))
            return;
        if (state.view !== 'review' || !state.gameId)
            return;
        const key = e.key;
        if (key === 'z' || key === 'Z') {
            e.preventDefault();
            const target = lastDecidedTarget();
            if (target)
                undoEvent(target.id);
            return;
        }
        if (!filteredQueue().length)
            return;
        if (key === 'c' || key === 'C') {
            e.preventDefault();
            decide('confirm');
        }
        else if (key === 'r' || key === 'R') {
            e.preventDefault();
            decide('reject');
        }
        else if (key === 'n' || key === 'N' || key === 'p' || key === 'P') {
            e.preventDefault();
            const q = filteredQueue();
            if (!q.length)
                return;
            const cur = currentPending();
            const i = q.findIndex((x) => x.id === cur.id);
            const next = key.toLowerCase() === 'n' ? (i + 1) % q.length : (i - 1 + q.length) % q.length;
            state.selectedId = q[next].id;
            render();
        }
    });
    window.addEventListener('hashchange', () => render());
    window.addEventListener('DOMContentLoaded', async () => {
        const skip = document.querySelector('.skip-link');
        if (skip)
            skip.addEventListener('click', (e) => { e.preventDefault(); const m = document.getElementById('main'); if (m)
                m.focus(); });
        try {
            await loadShell();
        }
        catch (err) {
            const root = document.getElementById('app');
            if (root)
                root.innerHTML = '<div class="dd"><main id="main" class="dd-main"><div class="dd-page"><div class="dd-empty"><h1>Could not load HoopStats.</h1><p>' + esc(err.message || String(err)) + '</p></div></div></main></div>';
            return;
        }
        if (!parseHash()) {
            const want = state.games.length ? '#/g/' + state.games[state.games.length - 1].id + '/review' : '#/games';
            try {
                history.replaceState(null, '', want);
            }
            catch (err) { /* ignore */ }
        }
        render();
    });
})();
