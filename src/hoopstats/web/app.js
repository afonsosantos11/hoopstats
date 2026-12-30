/* HoopStats web UI — browser listeners and startup. */
'use strict';
var HSApp;
(function (HSApp) {
    document.addEventListener('submit', HSApp.submitHandler);
    function lazyRosterTarget(e) {
        const target = e.target;
        return target && target.closest ? target.closest('select[data-lazy-roster]') : null;
    }
    function lazyJumpTarget(e) {
        const target = e.target;
        return target && target.closest ? target.closest('select[data-lazy-jump]') : null;
    }
    function lazyPresetTarget(e) {
        const target = e.target;
        return target && target.closest ? target.closest('select[data-lazy-preset]') : null;
    }
    function hydrateLazyRoster(e) {
        const el = lazyRosterTarget(e);
        if (el)
            HSApp.hydrateRosterSelect(el);
    }
    function hydrateLazyJump(e) {
        const el = lazyJumpTarget(e);
        if (el)
            HSApp.hydrateJumpSelect(el);
    }
    function hydrateLazyPreset(e) {
        const el = lazyPresetTarget(e);
        if (el)
            HSApp.hydratePresetSelect(el);
    }
    for (const type of ['pointerdown', 'mousedown', 'touchstart', 'focus', 'focusin']) {
        document.addEventListener(type, hydrateLazyRoster, true);
        document.addEventListener(type, hydrateLazyJump, true);
        document.addEventListener(type, hydrateLazyPreset, true);
    }
    document.addEventListener('keydown', (e) => {
        const key = e.key;
        const opensSelect = key.length === 1 || key === 'ArrowDown' || key === 'ArrowUp' || key === 'Enter' || key === 'Home' || key === 'End' || key === 'PageUp' || key === 'PageDown' || key === 'F4';
        if (!opensSelect)
            return;
        const roster = lazyRosterTarget(e);
        if (roster) {
            HSApp.hydrateRosterSelect(roster);
            return;
        }
        const jump = lazyJumpTarget(e);
        if (jump) {
            HSApp.hydrateJumpSelect(jump);
            return;
        }
        const preset = lazyPresetTarget(e);
        if (preset)
            HSApp.hydratePresetSelect(preset);
    }, true);
    document.addEventListener('click', async (e) => {
        const el = e.target.closest('[data-act]');
        if (!el)
            return;
        const act = el.dataset.act;
        if (act === 'select-call') {
            HSApp.state.selectedId = Number(el.dataset.id);
            HSApp.paintSelection();
        }
        else if (act === 'clear-filters') {
            HSApp.state.filters = { period: '', group: 'all', team: '', confidence: 'all', player: 'all' };
            HSApp.state.batchIds = [];
            HSApp.paint();
        }
        else if (act === 'bulk-reject') {
            await HSApp.bulkRejectLowConfidence();
        }
        else if (act === 'use-suggestion') {
            await HSApp.assignTrackPlayer(Number(el.dataset.track), el.dataset.player || '');
        }
        else if (act === 'decide') {
            await HSApp.decide(el.dataset.decision);
        }
        else if (act === 'toggle-batch') {
            HSApp.toggleBatch(Number(el.dataset.id));
            HSApp.paint();
        }
        else if (act === 'batch-confirm') {
            await HSApp.decideBatch('confirm');
        }
        else if (act === 'batch-reject') {
            await HSApp.decideBatch('reject');
        }
        else if (act === 'batch-clear') {
            HSApp.state.batchIds = [];
            HSApp.paint();
        }
        else if (act === 'undo-last') {
            await HSApp.undoLast();
        }
        else if (act === 'undo-step') {
            await HSApp.undoLast(Number(el.dataset.id));
        }
        else if (act === 'undo-event') {
            await HSApp.undoEvent(Number(el.dataset.id));
        }
        else if (act === 'delete-event') {
            await HSApp.deleteEvent(Number(el.dataset.id), el.dataset.confirm === '1');
        }
        else if (act === 'toggle-decided') {
            HSApp.state.showAllDecided = !HSApp.state.showAllDecided;
            if (HSApp.state.showAllDecided)
                HSApp.state.decidedLimit = HSApp.REVIEW_LIST_PAGE_SIZE;
            HSApp.paintReviewPanels(['decided']);
        }
        else if (act === 'show-more-decided') {
            HSApp.state.decidedLimit = Math.max(HSApp.REVIEW_LIST_PAGE_SIZE, HSApp.state.decidedLimit || HSApp.REVIEW_LIST_PAGE_SIZE) + HSApp.REVIEW_LIST_PAGE_SIZE;
            HSApp.paintReviewPanels(['decided']);
        }
        else if (act === 'toggle-manual') {
            HSApp.state.manualShow = !HSApp.state.manualShow;
            if (HSApp.state.manualShow)
                HSApp.state.manualLimit = HSApp.REVIEW_LIST_PAGE_SIZE;
            HSApp.paintReviewPanels(['manual']);
        }
        else if (act === 'show-more-manual') {
            HSApp.state.manualLimit = Math.max(HSApp.REVIEW_LIST_PAGE_SIZE, HSApp.state.manualLimit || HSApp.REVIEW_LIST_PAGE_SIZE) + HSApp.REVIEW_LIST_PAGE_SIZE;
            HSApp.paintReviewPanels(['manual']);
        }
        else if (act === 'edit-event') {
            HSApp.state.editId = Number(el.dataset.id);
            HSApp.state.manualOpen = false;
            HSApp.paintReviewPanels(['addcall', 'edit']);
        }
        else if (act === 'edit-close') {
            HSApp.state.editId = null;
            HSApp.paintReviewPanels(['edit']);
        }
        else if (act === 'manual') {
            await HSApp.addManual(el.dataset.kind);
        }
        else if (act === 'manual-toggle') {
            HSApp.state.manualOpen = !HSApp.state.manualOpen;
            HSApp.state.editId = null;
            HSApp.paintReviewPanels(['addcall', 'edit']);
        }
        else if (act === 'presets-toggle') {
            HSApp.state.presetsShowAll = !HSApp.state.presetsShowAll;
            HSApp.paintCalibrationCard();
        }
        else if (act === 'delete-game') {
            await HSApp.deleteGame(Number(el.dataset.id));
        }
        else if (act === 'delete-team') {
            await HSApp.deleteTeam(Number(el.dataset.id));
        }
        else if (act === 'delete-player') {
            await HSApp.deletePlayer(Number(el.dataset.id));
        }
        else if (act === 'edit-player') {
            const id = Number(el.dataset.id);
            const prev = HSApp.state.rosterEditId;
            HSApp.state.rosterEditId = id;
            if (prev != null && prev !== id)
                HSApp.paintGamesPlayerEditor(prev);
            HSApp.paintGamesPlayerEditor(id);
        }
        else if (act === 'edit-player-cancel') {
            const id = HSApp.state.rosterEditId;
            HSApp.state.rosterEditId = null;
            if (id != null)
                HSApp.paintGamesPlayerEditor(id);
            else
                HSApp.paint();
        }
        else if (act === 'roster-toggle') {
            HSApp.toggleTeamRoster(Number(el.dataset.team));
        }
        else if (act === 'games-show-more') {
            HSApp.showMoreGames();
        }
        else if (act === 'delete-preset') {
            await HSApp.deletePreset(Number(el.dataset.id));
        }
        else if (act === 'cal-open') {
            HSApp.openCal('corners');
        }
        else if (act === 'cal-open-custom') {
            HSApp.openCal('custom');
        }
        else if (act === 'cal-close') {
            HSApp.closeCal();
            HSApp.paintCalibrationEditor();
        }
        else if (act === 'cal-retake') {
            const mode = HSApp.state.cal.mode;
            HSApp.state.cal = HSApp.blankCal(true, mode);
            HSApp.paintCalibrationEditor();
        }
        else if (act === 'cal-capture') {
            const v = HSApp.$('.dd-calvid');
            if (!v || !v.videoWidth) {
                HSApp.toast('Wait for the video to load (or press play briefly), then capture again.', 'bad');
                return;
            }
            const cv = document.createElement('canvas');
            cv.width = v.videoWidth;
            cv.height = v.videoHeight;
            try {
                cv.getContext('2d').drawImage(v, 0, 0);
            }
            catch (err) {
                HSApp.toast('Could not read this frame from the video.', 'bad');
                return;
            }
            const c = HSApp.state.cal;
            c.dataUrl = cv.toDataURL('image/jpeg', 0.86);
            c.width = v.videoWidth;
            c.height = v.videoHeight;
            c.clicks = [];
            c.points = [];
            c.landmarkId = '';
            c.preview = null;
            c.previewError = null;
            c.previewLoading = false;
            c.previewSeq++;
            HSApp.paintCalibrationEditor();
        }
        else if (act === 'cal-click') {
            const c = HSApp.state.cal;
            const img = el.querySelector('img');
            if (!c.open || !img)
                return;
            if (c.mode === 'corners' && c.clicks.length >= 4)
                return;
            const r = img.getBoundingClientRect();
            const u = ((e.clientX - r.left) / r.width) * c.width;
            const v = ((e.clientY - r.top) / r.height) * c.height;
            if (u < 0 || v < 0 || u > c.width || v > c.height)
                return;
            if (c.mode === 'custom') {
                HSApp.addCustomCalPoint(u, v);
                return;
            }
            c.clicks.push({ u, v });
            HSApp.paintCalibrationIncremental();
        }
        else if (act === 'cal-undo') {
            const c = HSApp.state.cal;
            if (c.mode === 'custom') {
                const removed = c.points.pop();
                if (removed)
                    c.landmarkId = removed.landmarkId;
                void HSApp.requestCalPreview();
            }
            else {
                if (c.clicks.length)
                    c.clicks.pop();
                HSApp.paintCalibrationIncremental();
            }
        }
        else if (act === 'cal-save') {
            await HSApp.saveManualCalibration();
        }
        else if (act === 'identity-scope') {
            HSApp.state.identityCalledOnly = !HSApp.state.identityCalledOnly;
            HSApp.state.identityPage = 0;
            await HSApp.refreshIdentity();
            HSApp.paint();
        }
        else if (act === 'identity-oncourt') {
            HSApp.state.identityOnCourtOnly = !HSApp.state.identityOnCourtOnly;
            HSApp.state.identityPage = 0;
            await HSApp.refreshIdentity();
            HSApp.paint();
        }
        else if (act === 'identity-prev') {
            if (HSApp.state.identityPage > 0) {
                HSApp.state.identityPage -= 1;
                await HSApp.refreshIdentity();
                HSApp.paint();
            }
        }
        else if (act === 'identity-next') {
            if ((HSApp.state.identityPage + 1) * HSApp.IDENTITY_PAGE_SIZE < HSApp.state.identityTotal) {
                HSApp.state.identityPage += 1;
                await HSApp.refreshIdentity();
                HSApp.paint();
            }
        }
        else if (act === 'segments-toggle') {
            const trackId = Number(el.dataset.track);
            if (trackId) {
                HSApp.state.segmentsExpanded[trackId] = !HSApp.state.segmentsExpanded[trackId];
                HSApp.paint();
            }
        }
        else if (act === 'stats-toggle') {
            const teamId = Number(el.dataset.team);
            if (teamId) {
                HSApp.state.statsExpanded[teamId] = !HSApp.state.statsExpanded[teamId];
                HSApp.paint();
            }
        }
        else if (act === 'new-game-toggle') {
            HSApp.state.gamesFormOpen = !HSApp.state.gamesFormOpen;
            HSApp.paintGamesFormState();
        }
        else if (act === 'swap-teams') {
            await HSApp.swapTeams();
        }
        else if (act === 'analysis-start') {
            await HSApp.startAnalysis(false);
        }
        else if (act === 'analysis-restart') {
            await HSApp.startAnalysis(true);
        }
        else if (act === 'period-add') {
            const wrap = el.closest('form').querySelector('.dd-periods');
            const rows = wrap.querySelectorAll('.dd-prow');
            const lastEnd = rows.length ? HSApp.parseClock(rows[rows.length - 1].querySelector('[data-p="end"]').value) : Number.NaN;
            const start = Number.isFinite(lastEnd) ? lastEnd : rows.length * 600;
            const div = document.createElement('div');
            div.className = 'dd-prow';
            div.innerHTML = '<input data-p="label" aria-label="Period label" placeholder="Q' + (rows.length + 1) + '" value="Q' + (rows.length + 1) + '">' +
                '<input data-p="start" aria-label="Period start time" value="' + HSApp.fmtTime(start) + '">' +
                '<input data-p="end" aria-label="Period end time" value="' + HSApp.fmtTime(start + 600) + '">' +
                '<button type="button" class="dd-iconbtn" data-act="period-del" aria-label="Remove period">' + HSApp.icon('x') + '</button>';
            wrap.appendChild(div);
        }
        else if (act === 'period-del') {
            const row = el.closest('.dd-prow');
            const wrap = el.closest('.dd-periods');
            if (row && wrap && wrap.querySelectorAll('.dd-prow').length > 1)
                row.remove();
            else
                HSApp.toast('At least one period is required.', 'bad');
        }
        else if (act === 'reload') {
            await HSApp.render();
        }
    });
    document.addEventListener('change', async (e) => {
        const el = e.target.closest('[data-change]');
        if (!el)
            return;
        const kind = el.dataset.change;
        if (kind === 'assign-player')
            await HSApp.assignPlayer(el.value);
        else if (kind === 'track-player')
            await HSApp.assignTrackPlayer(Number(el.dataset.track), el.value);
        else if (kind === 'segment-player')
            await HSApp.assignSegment(el.dataset.segment, el.value);
        else if (kind === 'filter-period') {
            HSApp.state.filters.period = el.value;
            HSApp.state.batchIds = [];
            HSApp.paint();
        }
        else if (kind === 'filter-group') {
            HSApp.state.filters.group = el.value;
            HSApp.state.batchIds = [];
            HSApp.paint();
        }
        else if (kind === 'filter-team') {
            HSApp.state.filters.team = el.value;
            HSApp.state.batchIds = [];
            HSApp.paint();
        }
        else if (kind === 'filter-player') {
            HSApp.state.filters.player = el.value;
            HSApp.state.batchIds = [];
            HSApp.paint();
        }
        else if (kind === 'filter-confidence') {
            HSApp.state.filters.confidence = el.value;
            HSApp.state.batchIds = [];
            HSApp.paint();
        }
        else if (kind === 'jump-call') {
            if (el.hasAttribute('data-lazy-jump'))
                HSApp.hydrateJumpSelect(el);
            HSApp.state.selectedId = Number(el.value);
            HSApp.paintSelection();
        }
        else if (kind === 'cal-landmark') {
            HSApp.state.cal.landmarkId = el.value;
        }
        else if (kind === 'track-team')
            await HSApp.setTrackTeam(Number(el.dataset.track), el.value === '' ? null : Number(el.value));
        else if (kind === 'event-made')
            await HSApp.updateCallResult(Number(el.dataset.event), 'made', el.value);
        else if (kind === 'event-points')
            await HSApp.updateCallResult(Number(el.dataset.event), 'points', el.value);
        else if (kind === 'event-team')
            await HSApp.updateCallTeam(Number(el.dataset.event), el.value);
    });
    document.addEventListener('keydown', (e) => {
        if (e.metaKey || e.ctrlKey || e.altKey)
            return;
        const target = e.target;
        const calStage = target && target.closest ? target.closest('[data-act="cal-click"]') : null;
        if (calStage) {
            const c = HSApp.state.cal;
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
                HSApp.paintCalibrationIncremental();
                return;
            }
            if (key === 'Enter' || key === ' ') {
                e.preventDefault();
                c.cursor = cursor;
                if (c.mode === 'custom') {
                    HSApp.addCustomCalPoint(cursor.u * c.width, cursor.v * c.height);
                    return;
                }
                if (c.clicks.length >= 4)
                    return;
                c.clicks.push({ u: cursor.u * c.width, v: cursor.v * c.height });
                HSApp.paintCalibrationIncremental();
                return;
            }
            return;
        }
        const tag = (target && target.tagName) || '';
        const onCallControl = !!(target && target.matches &&
            target.matches('select[data-change="filter-period"], select[data-change="filter-group"], select[data-change="filter-team"], select[data-change="filter-player"], select[data-change="filter-confidence"], select[data-change="jump-call"]'));
        if (tag === 'INPUT' || tag === 'TEXTAREA' || (tag === 'SELECT' && !onCallControl) || (target && target.isContentEditable))
            return;
        if (HSApp.state.view !== 'review' || !HSApp.state.gameId)
            return;
        const key = e.key;
        if (onCallControl && /^[cCrRzZ]$/.test(key))
            return;
        if (key === 'z' || key === 'Z') {
            e.preventDefault();
            void HSApp.undoLast();
            return;
        }
        if (!HSApp.filteredQueue().length)
            return;
        if (key === 'c' || key === 'C') {
            e.preventDefault();
            void HSApp.decide('confirm');
        }
        else if (key === 'r' || key === 'R') {
            e.preventDefault();
            void HSApp.decide('reject');
        }
        else if (key === 'n' || key === 'N' || key === 'p' || key === 'P') {
            e.preventDefault();
            const q = HSApp.filteredQueue();
            if (!q.length)
                return;
            const cur = HSApp.currentPending();
            const i = q.findIndex((x) => x.id === cur.id);
            const next = key.toLowerCase() === 'n' ? (i + 1) % q.length : (i - 1 + q.length) % q.length;
            HSApp.state.selectedId = q[next].id;
            HSApp.paintSelection();
        }
    });
    window.addEventListener('hashchange', () => { void HSApp.render(); });
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) {
            clearTimeout(HSApp.runtime.pollTimer);
            HSApp.runtime.pollTimer = null;
            return;
        }
        HSApp.afterPaint();
        HSApp.flushReviewRefreshPending();
    });
    window.addEventListener('online', () => { HSApp.flushReviewRefreshPending(); });
    window.addEventListener('DOMContentLoaded', () => {
        const skip = document.querySelector('.skip-link');
        if (skip)
            skip.addEventListener('click', (e) => { e.preventDefault(); const m = document.getElementById('main'); if (m)
                m.focus(); });
        void HSApp.render();
    });
})(HSApp || (HSApp = {}));
