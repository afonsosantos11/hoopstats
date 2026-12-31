/* HoopStats web UI — event actions and form submissions. */
'use strict';
var HSApp;
(function (HSApp) {
    // ---------- actions ----------
    async function refreshAfterWrite(refresh) {
        try {
            await refresh();
        }
        catch (err) {
            HSApp.toast((err && err.message) || 'Could not refresh the game.', 'bad');
        }
    }
    // Event write with an authoritative compact delta when the server supports it; older responses/mocks fall back to a full review-state fetch.
    function reviewRouteGame() {
        if (HSApp.runtime.routeSeq !== HSApp.runtime.renderSeq)
            return null;
        if (HSApp.runtime.routeView === 'review')
            return HSApp.runtime.routeGameId;
        if (HSApp.runtime.routeSeq === 0 && HSApp.runtime.renderSeq === 0 && HSApp.state.view === 'review')
            return HSApp.state.gameId;
        return null;
    }
    async function reconcileReviewState() {
        try {
            return await HSApp.refreshEventState();
        }
        catch (err) {
            HSApp.toast((err && err.message) || 'Could not refresh the game.', 'bad');
            return false;
        }
    }
    async function finishReviewData(data, seq, gid) {
        const currentSeq = HSApp.runtime.renderSeq;
        if (data && data.delta === 1) {
            const dataGid = Number(data.game_id);
            if (seq !== currentSeq) {
                // A render/navigation started while the write was in flight: never refresh against the old state or
                // invalidate the new load's fetch sequence. Tie any reconcile to the new route target.
                if (reviewRouteGame() === dataGid)
                    HSApp.markReviewRefreshPending(dataGid);
                HSApp.flushReviewRefreshPending();
                return { event: data.event, data, applied: false, current: false };
            }
            if (HSApp.state.gameId === dataGid && HSApp.state.view === 'review') {
                if (HSApp.reviewRefreshPendingFor(dataGid)) {
                    // The local review state may be stale; reconcile from the server instead of trusting delta math on it.
                    await reconcileReviewState();
                    HSApp.flushReviewRefreshPending();
                    return { event: data.event, data, applied: false, current: true };
                }
                if (HSApp.applyReviewDelta(data)) {
                    HSApp.flushReviewRefreshPending();
                    return { event: data.event, data, applied: true, current: true };
                }
                // Malformed/inapplicable delta: fall back to authoritative full state; keep pending until refresh succeeds.
                HSApp.markReviewRefreshPending(dataGid);
                await reconcileReviewState();
                HSApp.flushReviewRefreshPending();
                return { event: data.event, data, applied: false, current: true };
            }
            if (reviewRouteGame() === dataGid)
                HSApp.markReviewRefreshPending(dataGid);
            HSApp.flushReviewRefreshPending();
            return { event: data.event, data, applied: false, current: false };
        }
        if (seq !== currentSeq) {
            if (gid != null && reviewRouteGame() === gid)
                HSApp.markReviewRefreshPending(gid);
            HSApp.flushReviewRefreshPending();
            return { event: data && data.event !== undefined ? data.event : data, data, applied: false, current: false };
        }
        const current = gid != null && HSApp.state.gameId === gid && HSApp.state.view === 'review';
        if (current) {
            HSApp.markReviewRefreshPending(gid);
            await reconcileReviewState();
        }
        HSApp.flushReviewRefreshPending();
        return { event: data && data.event !== undefined ? data.event : data, data, applied: false, current };
    }
    async function reviewWrite(path, init) {
        const gid = HSApp.state.gameId;
        const seq = HSApp.runtime.renderSeq;
        HSApp.runtime.reviewWrites += 1;
        let data;
        try {
            const headers = Object.assign({}, init.headers || {}, HSApp.REVIEW_DELTA_HEADERS);
            data = await HSApp.api(path, Object.assign({}, init, { headers }));
        }
        catch (err) {
            HSApp.runtime.reviewWrites -= 1;
            if (err && err.message === 'Cannot reach the HoopStats server.')
                HSApp.invalidateShell();
            const stillReview = seq === HSApp.runtime.renderSeq
                ? (gid != null && HSApp.state.gameId === gid && HSApp.state.view === 'review')
                : (gid != null && reviewRouteGame() === gid);
            // A lost response may still have committed server-side; keep this marker until a reconcile succeeds.
            if (err && err.message === 'Cannot reach the HoopStats server.' && gid != null && stillReview)
                HSApp.markReviewRefreshPending(gid);
            HSApp.flushReviewRefreshPending();
            throw err;
        }
        HSApp.runtime.reviewWrites -= 1;
        HSApp.invalidateShell();
        return finishReviewData(data, seq, gid);
    }
    async function reviewSequentialBatch(updates) {
        const failed = [];
        const updatedIds = [];
        let current = true;
        for (const update of updates) {
            try {
                const res = await reviewWrite('/events/' + update.id, { method: 'PATCH', body: JSON.stringify(update.changes) });
                if (!res.current) {
                    current = false;
                    break;
                }
                updatedIds.push(update.id);
            }
            catch (err) {
                failed.push({ id: update.id, detail: (err && err.message) || 'request failed' });
            }
        }
        return { current, applied: updatedIds.length > 0, failed, updatedIds };
    }
    async function reviewBatchWrite(gid, updates) {
        const seq = HSApp.runtime.renderSeq;
        HSApp.runtime.reviewWrites += 1;
        let data;
        try {
            const headers = Object.assign({}, HSApp.REVIEW_DELTA_HEADERS);
            data = await HSApp.api('/games/' + gid + '/events/batch', {
                method: 'PATCH', headers, body: JSON.stringify({ updates }),
            });
        }
        catch (err) {
            HSApp.runtime.reviewWrites -= 1;
            const msg = (err && err.message) || '';
            if (/unexpected request|not found|404|405|method not allowed/i.test(msg)) {
                return reviewSequentialBatch(updates);
            }
            if (msg === 'Cannot reach the HoopStats server.')
                HSApp.invalidateShell();
            const stillReview = seq === HSApp.runtime.renderSeq
                ? (gid != null && HSApp.state.gameId === gid && HSApp.state.view === 'review')
                : (gid != null && reviewRouteGame() === gid);
            // Any failed batch write may still have changed server state; reconcile if the view stays live.
            if (stillReview && gid != null)
                HSApp.markReviewRefreshPending(gid);
            HSApp.flushReviewRefreshPending();
            throw err;
        }
        HSApp.runtime.reviewWrites -= 1;
        HSApp.invalidateShell();
        const result = await finishReviewData(data, seq, gid);
        return {
            current: result.current,
            applied: result.applied,
            failed: Array.isArray(data && data.failed) ? data.failed : [],
            updatedIds: Array.isArray(data && data.updated_ids) ? data.updated_ids : [],
        };
    }
    function applyGameResponse(gid, seq, game) {
        HSApp.invalidateShell();
        if (HSApp.state.gameId !== gid || seq !== HSApp.runtime.renderSeq)
            return false;
        HSApp.state.game = game;
        return true;
    }
    async function applyIdentityPatch(patch) {
        HSApp.invalidateShell();
        const pending = HSApp.runtime.identityPending > 0;
        HSApp.runtime.identitySeq += 1;
        const applied = patch();
        if (pending && applied)
            await HSApp.refreshIdentity();
        return applied;
    }
    async function applyGameAndRefreshAnalysis(gid, seq, updated) {
        if (!applyGameResponse(gid, seq, updated))
            return;
        const analysis = await HSApp.api('/games/' + gid + '/analysis');
        if (HSApp.state.gameId !== gid || seq !== HSApp.runtime.renderSeq)
            return;
        // A redetect that already finished won't be polled, so pick up its updated status/capabilities now.
        if (analysis.kind === 'redetect' && analysis.status !== 'queued' && analysis.status !== 'running') {
            const game = await HSApp.api('/games/' + gid);
            if (!applyGameResponse(gid, seq, game))
                return;
        }
        HSApp.state.analysis = analysis;
    }
    function pushUndoStep(kind, entries) {
        if (!entries.length)
            return 0;
        const id = ++HSApp.runtime.undoSeq;
        for (const entry of entries)
            HSApp.runtime.undoBlocked.delete(entry.id);
        HSApp.state.undoSteps.push({ id, kind, entries });
        return id;
    }
    function removeUndoEntry(id) {
        for (const step of HSApp.state.undoSteps)
            step.entries = step.entries.filter((e) => e.id !== id);
        HSApp.state.undoSteps = HSApp.state.undoSteps.filter((step) => step.entries.length > 0);
    }
    async function decide(decision) {
        const cur = HSApp.currentPending();
        if (!cur || HSApp.state.busy)
            return;
        HSApp.state.busy = true;
        const list = HSApp.filteredQueue();
        const idx = list.findIndex((q) => q.id === cur.id);
        const who = HSApp.playerInfo(cur.player_id);
        const status = decision === 'confirm' ? 'confirmed' : 'rejected';
        try {
            const res = await reviewWrite('/events/' + cur.id, { method: 'PATCH', body: JSON.stringify({ status }) });
            if (!res.current)
                return;
            HSApp.state.lastDecidedId = cur.id;
            pushUndoStep('single', [{ id: cur.id, label: HSApp.eventLabel(cur), to: status }]);
            HSApp.toast((decision === 'confirm' ? 'Posted ' : 'Scratched ') + HSApp.eventLabel(cur) + (who ? ' — ' + who.name : ''), decision === 'confirm' ? 'ok' : 'bad', { label: 'Undo', act: 'undo-event', id: cur.id });
            HSApp.state.selectedId = null;
            const nextList = HSApp.filteredQueue();
            const next = nextList[Math.min(idx, nextList.length - 1)];
            HSApp.state.selectedId = next ? next.id : null;
            HSApp.paint();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not update the call', 'bad');
            if (/player or team/i.test(err.message || '')) {
                const sel = HSApp.$('.dd-identity select');
                if (sel)
                    sel.focus();
            }
        }
        finally {
            HSApp.state.busy = false;
        }
    }
    HSApp.decide = decide;
    async function decideBatch(decision) {
        if (HSApp.state.busy)
            return;
        const selected = HSApp.batchEvents();
        if (!selected.length)
            return;
        const status = decision === 'confirm' ? 'confirmed' : 'rejected';
        const gid = HSApp.state.gameId;
        HSApp.state.busy = true;
        const entries = [];
        let failures = 0;
        let firstError = '';
        try {
            const updates = [];
            const liveById = new Map();
            for (const ev of selected) {
                const live = HSApp.eventById(ev.id);
                if (!live || live.status !== 'pending')
                    continue;
                updates.push({ id: ev.id, changes: { status } });
                liveById.set(ev.id, live);
            }
            if (updates.length) {
                let result;
                try {
                    result = await reviewBatchWrite(gid, updates);
                }
                catch (err) {
                    HSApp.toast((err && err.message) || 'Could not update the calls', 'bad');
                    return;
                }
                if (!result.current)
                    return;
                const updated = new Set(result.updatedIds);
                for (const update of updates) {
                    if (!updated.has(update.id))
                        continue;
                    const live = liveById.get(update.id);
                    entries.push({ id: live.id, label: HSApp.eventLabel(live), to: status });
                }
                failures = result.failed.length;
                firstError = failures ? (result.failed[0].detail || 'Could not update the call') : '';
            }
            if (HSApp.state.gameId !== gid)
                return;
            const decided = new Set(entries.map((e) => e.id));
            HSApp.state.batchIds = HSApp.state.batchIds.filter((id) => !decided.has(id));
            if (entries.length) {
                const stepId = pushUndoStep('batch', entries);
                HSApp.state.lastDecidedId = entries[entries.length - 1].id;
                if (HSApp.state.selectedId != null && decided.has(HSApp.state.selectedId))
                    HSApp.state.selectedId = null;
                const msg = entries.length + ' call' + (entries.length === 1 ? '' : 's') + (decision === 'confirm' ? ' posted' : ' scratched');
                if (failures)
                    HSApp.toast(msg + '; ' + failures + ' could not be updated — ' + firstError, 'bad', { label: 'Undo', act: 'undo-step', id: stepId });
                else
                    HSApp.toast(msg, decision === 'confirm' ? 'ok' : 'bad', { label: 'Undo', act: 'undo-step', id: stepId });
                HSApp.paint();
            }
            else if (failures) {
                HSApp.toast('No calls were updated — ' + firstError, 'bad');
                HSApp.paint();
            }
        }
        finally {
            HSApp.state.busy = false;
        }
    }
    HSApp.decideBatch = decideBatch;
    async function undoLast(stepId) {
        if (HSApp.state.busy)
            return;
        let step;
        let index = -1;
        if (stepId != null) {
            index = HSApp.state.undoSteps.findIndex((s) => s.id === stepId);
            if (index < 0)
                return;
            step = HSApp.state.undoSteps.splice(index, 1)[0];
        }
        else {
            index = HSApp.state.undoSteps.length - 1;
            step = HSApp.state.undoSteps.pop();
        }
        if (!step) {
            const target = HSApp.lastDecidedTarget(HSApp.runtime.undoBlocked);
            if (target)
                await undoEvent(target.id);
            return;
        }
        const gid = HSApp.state.gameId;
        HSApp.state.busy = true;
        const restored = [];
        const skipped = [];
        const remaining = [];
        let firstError = '';
        try {
            const eligible = [];
            for (const entry of step.entries) {
                const live = HSApp.eventById(entry.id);
                if (!live || live.status !== entry.to) {
                    skipped.push(entry.id);
                    continue;
                }
                eligible.push(entry);
            }
            if (eligible.length) {
                try {
                    const result = await reviewBatchWrite(gid, eligible.map((entry) => ({ id: entry.id, changes: { status: 'pending' } })));
                    if (!result.current) {
                        remaining.push(...eligible);
                    }
                    else {
                        const updated = new Set(result.updatedIds);
                        for (const entry of eligible) {
                            if (updated.has(entry.id))
                                restored.push(entry.id);
                            else
                                remaining.push(entry);
                        }
                        if (result.failed.length)
                            firstError = result.failed[0].detail || 'Could not undo the decision';
                    }
                }
                catch (err) {
                    remaining.push(...eligible);
                    firstError = (err && err.message) || 'Could not undo the decision';
                }
            }
            if (HSApp.state.gameId !== gid)
                return;
            if (remaining.length)
                HSApp.state.undoSteps.splice(Math.max(0, Math.min(index, HSApp.state.undoSteps.length)), 0, { id: step.id, kind: step.kind, entries: remaining });
            if (HSApp.state.lastDecidedId != null && (restored.includes(HSApp.state.lastDecidedId) || skipped.includes(HSApp.state.lastDecidedId)))
                HSApp.state.lastDecidedId = null;
            for (const id of skipped)
                HSApp.runtime.undoBlocked.add(id);
            if (restored.length) {
                HSApp.state.selectedId = restored[0];
                if (step.kind === 'batch') {
                    HSApp.toast('Restored ' + restored.length + ' call' + (restored.length === 1 ? '' : 's') + ' to the queue');
                }
                else {
                    const restoredEvent = HSApp.eventById(restored[0]);
                    HSApp.toast('Restored ' + (restoredEvent ? HSApp.eventLabel(restoredEvent) : (step.entries[0].label || 'Event')) + ' to the queue');
                }
            }
            if (restored.length || skipped.length)
                HSApp.paint();
            if (firstError)
                HSApp.toast(firstError, 'bad');
        }
        finally {
            HSApp.state.busy = false;
        }
    }
    HSApp.undoLast = undoLast;
    async function undoEvent(id) {
        if (!id || HSApp.state.busy)
            return;
        HSApp.state.busy = true;
        try {
            const { event: ev, current } = await reviewWrite('/events/' + id, { method: 'PATCH', body: JSON.stringify({ status: 'pending' }) });
            if (!current)
                return;
            const restored = ev || HSApp.eventById(id);
            if (restored && HSApp.state.lastDecidedId === restored.id)
                HSApp.state.lastDecidedId = null;
            HSApp.runtime.undoBlocked.delete(id);
            removeUndoEntry(id);
            HSApp.state.selectedId = restored ? restored.id : id;
            HSApp.toast('Restored ' + HSApp.eventLabel(restored || { type: 'Event' }) + ' to the queue');
            HSApp.paint();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not undo the decision', 'bad');
        }
        finally {
            HSApp.state.busy = false;
        }
    }
    HSApp.undoEvent = undoEvent;
    async function assignPlayer(playerId) {
        const cur = HSApp.currentPending();
        if (!cur || !playerId)
            return;
        let seg = cur.track_id != null ? HSApp.segmentFor(cur.track_id, cur.start_s) : null;
        if (!seg && cur.track_id != null && !HSApp.state.tracks.some((t) => t.id === cur.track_id)) {
            try {
                const tr = await HSApp.api('/tracks/' + cur.track_id);
                const segs = (tr && tr.segments) || [];
                seg = segs.find((s) => s.start_s <= cur.start_s && cur.start_s < s.end_s) || null;
            }
            catch (err) {
                HSApp.toast('Could not load track #' + cur.track_id + '. Nothing was assigned — try again.', 'bad');
                HSApp.paint();
                return;
            }
        }
        try {
            if (seg)
                await HSApp.api('/segments/' + seg.id, { method: 'PUT', body: JSON.stringify({ player_id: Number(playerId) }) });
            else
                await HSApp.api('/events/' + cur.id, { method: 'PATCH', body: JSON.stringify({ player_id: Number(playerId) }) });
            HSApp.invalidateShell();
            const p = HSApp.playerInfo(Number(playerId));
            HSApp.toast('Assigned to ' + (p ? p.name : 'player'), 'ok');
            await refreshAfterWrite(HSApp.refreshEventState);
            HSApp.paint();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not assign the player', 'bad');
            HSApp.paint();
        }
    }
    HSApp.assignPlayer = assignPlayer;
    async function assignTrackPlayer(trackId, playerId) {
        if (!playerId || !Number.isFinite(trackId))
            return;
        const key = 'track:' + trackId;
        if (HSApp.state.inflight[key])
            return;
        HSApp.state.inflight[key] = true;
        HSApp.paint();
        try {
            const updated = await HSApp.api('/tracks/' + trackId + '/player', { method: 'PUT', body: JSON.stringify({ player_id: Number(playerId) }) });
            const applied = await applyIdentityPatch(() => {
                const i = HSApp.state.tracks.findIndex((t) => t.id === trackId);
                if (i < 0 || !updated || updated.id !== trackId || !Array.isArray(updated.segments))
                    return false;
                const assigned = updated.segments.some((s) => s.player_id != null);
                HSApp.state.tracks[i] = assigned
                    ? { ...HSApp.state.tracks[i], ...updated, suggested_player_id: null, suggested_number: null, suggested_confidence: null }
                    : { ...HSApp.state.tracks[i], ...updated };
                return true;
            });
            if (!applied)
                await HSApp.refreshIdentity();
            const p = HSApp.playerInfo(Number(playerId));
            HSApp.toast('Track assigned to ' + (p ? p.name : 'player'), 'ok');
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not assign the track', 'bad');
        }
        delete HSApp.state.inflight[key];
        HSApp.paint();
    }
    HSApp.assignTrackPlayer = assignTrackPlayer;
    async function bulkRejectLowConfidence() {
        if (HSApp.state.busy || HSApp.state.inflight.bulkReject)
            return;
        const candidates = HSApp.bulkRejectCandidates(HSApp.filteredQueue(), HSApp.state.thresholds, HSApp.state.filters.group === 'free_throws');
        if (!candidates.length)
            return;
        if (!window.confirm('Scratch ' + candidates.length + ' filtered call' + (candidates.length === 1 ? '' : 's') +
            ' below their confidence threshold? You can undo the batch from the toast or each call from the decided list.'))
            return;
        const gid = HSApp.state.gameId;
        HSApp.state.busy = true;
        HSApp.state.inflight.bulkReject = true;
        HSApp.paint();
        const entries = [];
        let firstError = '';
        let interrupted = false;
        try {
            let result;
            try {
                result = await reviewBatchWrite(gid, candidates.map((ev) => ({ id: ev.id, changes: { status: 'rejected' } })));
            }
            catch (err) {
                firstError = (err && err.message) || 'request failed';
                result = { current: true, applied: false, failed: [], updatedIds: [] };
            }
            if (!result.current) {
                interrupted = true;
            }
            else {
                const byId = new Map(candidates.map((ev) => [ev.id, ev]));
                for (const id of result.updatedIds) {
                    const ev = byId.get(id);
                    if (ev)
                        entries.push({ id: ev.id, label: HSApp.eventLabel(ev), to: 'rejected' });
                }
                if (result.failed.length)
                    firstError = result.failed[0].detail || 'request failed';
            }
            if (HSApp.state.gameId !== gid)
                return;
            const remaining = candidates.length - entries.length;
            const reason = firstError || (interrupted ? 'review state changed' : '');
            if (entries.length) {
                const stepId = pushUndoStep('batch', entries);
                HSApp.state.lastDecidedId = entries[entries.length - 1].id;
                HSApp.state.selectedId = null;
                const msg = 'Scratched ' + entries.length + ' low-confidence call' + (entries.length === 1 ? '' : 's');
                if (remaining > 0)
                    HSApp.toast(msg + '; ' + remaining + ' not updated' + (reason ? ' — ' + reason : ''), 'bad', { label: 'Undo', act: 'undo-step', id: stepId });
                else
                    HSApp.toast(msg, 'ok', { label: 'Undo', act: 'undo-step', id: stepId });
            }
            else if (reason) {
                HSApp.toast('Could not scratch the calls — ' + reason, 'bad');
            }
        }
        finally {
            delete HSApp.state.inflight.bulkReject;
            HSApp.state.busy = false;
            HSApp.paint();
        }
    }
    HSApp.bulkRejectLowConfidence = bulkRejectLowConfidence;
    async function assignSegment(segmentId, playerId) {
        if (!playerId) {
            return;
        }
        try {
            const updated = await HSApp.api('/segments/' + segmentId, { method: 'PUT', body: JSON.stringify({ player_id: Number(playerId) }) });
            const applied = await applyIdentityPatch(() => {
                if (!updated || updated.id == null || updated.track_id == null)
                    return false;
                const tr = HSApp.state.tracks.find((t) => t.id === updated.track_id);
                if (!tr || !Array.isArray(tr.segments))
                    return false;
                const i = tr.segments.findIndex((s) => s.id === updated.id);
                if (i < 0)
                    return false;
                tr.segments[i] = updated;
                return true;
            });
            if (!applied)
                await HSApp.refreshIdentity();
            const p = HSApp.playerInfo(Number(playerId));
            HSApp.toast('Track segment assigned to ' + (p ? p.name : 'player'), 'ok');
            HSApp.paint();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not assign the segment', 'bad');
        }
    }
    HSApp.assignSegment = assignSegment;
    async function setTrackTeam(trackId, teamId) {
        const key = 'track:' + trackId;
        if (HSApp.state.inflight[key])
            return;
        HSApp.state.inflight[key] = true;
        const sel = document.querySelector('[data-change="track-team"][data-track="' + trackId + '"]');
        if (sel)
            sel.disabled = true;
        try {
            const updated = await HSApp.api('/tracks/' + trackId, { method: 'PUT', body: JSON.stringify({ team_id: teamId }) });
            const applied = await applyIdentityPatch(() => {
                const i = HSApp.state.tracks.findIndex((t) => t.id === trackId);
                if (i < 0 || !updated || updated.id !== trackId || !Array.isArray(updated.segments))
                    return false;
                const prev = HSApp.state.tracks[i];
                const teamChanged = prev.team_id !== updated.team_id;
                HSApp.state.tracks[i] = teamChanged
                    ? { ...prev, ...updated, suggested_player_id: null, suggested_number: null, suggested_confidence: null }
                    : { ...prev, ...updated };
                return true;
            });
            if (!applied)
                await HSApp.refreshIdentity();
            HSApp.toast('Track team set to ' + (teamId == null ? 'unknown' : HSApp.teamName(teamId)), 'ok');
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not set the track team', 'bad');
        }
        delete HSApp.state.inflight[key];
        HSApp.paint();
    }
    HSApp.setTrackTeam = setTrackTeam;
    async function swapTeams() {
        const g = HSApp.currentGame();
        if (!g || HSApp.state.inflight.swapTeams)
            return;
        HSApp.state.inflight.swapTeams = true;
        HSApp.paint();
        const gid = g.id;
        const seq = HSApp.runtime.renderSeq;
        try {
            const updated = await HSApp.api('/games/' + gid + '/swap-teams', { method: 'POST' });
            const current = applyGameResponse(gid, seq, updated);
            HSApp.toast('Home and away team labels swapped', 'ok');
            if (current)
                await refreshAfterWrite(HSApp.refreshIdentity);
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not swap team labels', 'bad');
        }
        delete HSApp.state.inflight.swapTeams;
        HSApp.paint();
    }
    HSApp.swapTeams = swapTeams;
    async function updateCallResult(eventId, field, value) {
        if (!eventId || HSApp.state.busy)
            return;
        const ev = HSApp.eventById(eventId);
        if (!ev)
            return;
        const payload = Object.assign({}, ev.payload || {});
        if (field === 'made')
            payload.made = value === 'true';
        else if (payload.points != null || ev.type === 'shot')
            payload.points = Number(value);
        HSApp.state.busy = true;
        try {
            const res = await reviewWrite('/events/' + eventId, { method: 'PATCH', body: JSON.stringify({ payload }) });
            if (!res.current)
                return;
            HSApp.toast('Updated ' + HSApp.eventLabel(Object.assign({}, ev, { payload })), 'ok');
            HSApp.paint();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not update the call', 'bad');
        }
        finally {
            HSApp.state.busy = false;
        }
    }
    HSApp.updateCallResult = updateCallResult;
    async function updateCallTeam(eventId, teamId) {
        if (!eventId || HSApp.state.busy)
            return;
        const ev = HSApp.eventById(eventId);
        if (!ev)
            return;
        const id = teamId === '' ? null : Number(teamId);
        HSApp.state.busy = true;
        try {
            const res = await reviewWrite('/events/' + eventId, { method: 'PATCH', body: JSON.stringify({ team_id: id }) });
            if (!res.current)
                return;
            HSApp.toast('Call team set to ' + (id == null ? 'unknown' : HSApp.teamName(id)), 'ok');
            HSApp.paint();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not set the call team', 'bad');
        }
        finally {
            HSApp.state.busy = false;
        }
    }
    HSApp.updateCallTeam = updateCallTeam;
    async function addManual(kind) {
        const cur = HSApp.currentPending();
        if (!cur || HSApp.state.busy)
            return;
        const def = HSApp.manualCallDef(kind || '');
        if (!def)
            return;
        const payload = def.payload;
        const playerId = cur.player_id != null ? cur.player_id : null;
        const teamId = playerId != null ? null : HSApp.eventTeamId(cur);
        if (playerId == null && teamId == null) {
            HSApp.toast('Assign a player or team to this call first.', 'bad');
            return;
        }
        HSApp.state.busy = true;
        try {
            const body = { type: def.type, start_s: cur.start_s, payload };
            if (playerId != null)
                body.player_id = playerId;
            else
                body.team_id = teamId;
            const { event: created, current } = await reviewWrite('/games/' + HSApp.state.gameId + '/events', { method: 'POST', body: JSON.stringify(body) });
            if (!current)
                return;
            const p = HSApp.playerInfo(playerId);
            HSApp.toast('Logged ' + HSApp.eventLabel({ type: def.type, payload }) + ' for ' + (p ? p.name : HSApp.teamName(teamId)) + ' (manual)', 'ok', { label: 'Undo', act: 'delete-event', id: created.id });
            HSApp.paint();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not add the event', 'bad');
        }
        finally {
            HSApp.state.busy = false;
        }
    }
    HSApp.addManual = addManual;
    async function startAnalysis(restart) {
        if (!HSApp.state.gameId)
            return;
        if (restart && !window.confirm('Run the analysis again? Automatic calls, tracks and identity reads are cleared and regenerated. Manual calls, rosters and calibration are kept.'))
            return;
        const prev = HSApp.state.analysis;
        try {
            HSApp.state.analysis = await HSApp.api('/games/' + HSApp.state.gameId + (restart ? '/analysis/restart' : '/analysis'), { method: 'POST' });
            HSApp.invalidateShell();
            HSApp.toast(restart ? 'Restarting analysis' : 'Analysis queued', 'ok');
            if (restart || !prev || prev.status !== 'idle')
                await refreshAfterWrite(HSApp.refreshGame);
            HSApp.paint();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not start the analysis', 'bad');
        }
    }
    HSApp.startAnalysis = startAnalysis;
    async function deleteEvent(id, confirmFirst) {
        if (!id || HSApp.state.busy)
            return;
        if (confirmFirst) {
            const e = HSApp.eventById(id);
            if (!window.confirm('Delete this manual call' + (e ? ' (' + HSApp.eventLabel(e) + ')' : '') + '?'))
                return;
        }
        HSApp.state.busy = true;
        try {
            const res = await reviewWrite('/events/' + id, { method: 'DELETE' });
            if (!res.current)
                return;
            HSApp.toast('Manual event removed', 'ok');
            HSApp.paint();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not remove the event', 'bad');
        }
        finally {
            HSApp.state.busy = false;
        }
    }
    HSApp.deleteEvent = deleteEvent;
    async function deleteGame(id) {
        const g = HSApp.state.games.find((x) => x.id === id);
        if (!window.confirm('Delete "' + (g ? g.title : 'this game') + '"? Its video, tracks, calls and stats are removed.'))
            return;
        try {
            await HSApp.api('/games/' + id, { method: 'DELETE' });
            HSApp.invalidateShell();
            if (HSApp.state.gameId === id) {
                HSApp.state.gameId = null;
                HSApp.state.game = null;
                HSApp.state.stats = null;
                HSApp.state.queue = [];
                HSApp.state.events = [];
                HSApp.state.analysis = null;
                HSApp.state.selectedId = null;
                HSApp.state.lastDecidedId = null;
                HSApp.state.batchIds = [];
                HSApp.state.undoSteps = [];
                HSApp.runtime.undoBlocked.clear();
                HSApp.state.editId = null;
            }
            HSApp.state.gamesFormOpen = false;
            HSApp.state.view = 'games';
            HSApp.toast('Game deleted', 'ok');
            if (location.hash === '#/games')
                await HSApp.render();
            else
                location.hash = '#/games';
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not delete the game', 'bad');
        }
    }
    HSApp.deleteGame = deleteGame;
    async function deleteTeam(id) {
        const t = HSApp.teamOf(id);
        if (!window.confirm('Delete team "' + (t ? t.name : id) + '" and its roster?'))
            return;
        try {
            await HSApp.api('/teams/' + id, { method: 'DELETE' });
            HSApp.toast('Team deleted', 'ok');
            if (t) {
                HSApp.state.teams = HSApp.state.teams.filter((x) => x.id !== id);
                HSApp.invalidateRosterLookups();
                HSApp.paintGamesTeamRemoved(id);
            }
            else {
                HSApp.setTeams(await HSApp.api('/teams'));
                HSApp.paint();
            }
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not delete the team', 'bad');
        }
    }
    HSApp.deleteTeam = deleteTeam;
    async function deletePlayer(id) {
        const p = HSApp.playerInfo(id);
        if (!window.confirm('Remove ' + (p ? p.name : 'this player') + ' from the roster?'))
            return;
        try {
            await HSApp.api('/players/' + id, { method: 'DELETE' });
            if (HSApp.state.rosterEditId === id)
                HSApp.state.rosterEditId = null;
            HSApp.toast('Player removed', 'ok');
            const team = p ? HSApp.state.teams.find((t) => t.id === p.team.id) : null;
            if (team) {
                team.players = (team.players || []).filter((pl) => pl.id !== id);
                HSApp.invalidateRosterLookups();
                HSApp.paintGamesPlayerRemoved(team.id, id);
            }
            else {
                HSApp.setTeams(await HSApp.api('/teams'));
                HSApp.paint();
            }
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not remove the player', 'bad');
        }
    }
    HSApp.deletePlayer = deletePlayer;
    async function deletePreset(id) {
        const p = (HSApp.state.presets || []).find((x) => x.id === id);
        if (!window.confirm('Delete preset "' + (p ? p.name : id) + '"? Games already calibrated with it keep their court points.'))
            return;
        const gid = HSApp.state.gameId;
        const seq = HSApp.runtime.renderSeq;
        try {
            await HSApp.api('/presets/' + id, { method: 'DELETE' });
            HSApp.invalidateShell();
            if (HSApp.state.gameId === gid && seq === HSApp.runtime.renderSeq) {
                HSApp.state.presets = (HSApp.state.presets || []).filter((x) => x.id !== id);
                if (HSApp.state.game && HSApp.state.game.id === gid && HSApp.state.game.camera_preset_id === id)
                    HSApp.state.game.camera_preset_id = null;
            }
            HSApp.toast('Preset deleted', 'ok');
            HSApp.paintCalibrationCard();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not delete the preset', 'bad');
        }
    }
    HSApp.deletePreset = deletePreset;
    function closeCal() { HSApp.state.cal = HSApp.blankCal(); }
    HSApp.closeCal = closeCal;
    function openCal(mode) { HSApp.state.cal = HSApp.blankCal(true, mode); HSApp.paintCalibrationEditor(); }
    HSApp.openCal = openCal;
    async function requestCalPreview() {
        const c = HSApp.state.cal;
        if (!c.open || c.mode !== 'custom' || !c.dataUrl || !c.width || !c.height)
            return;
        const seq = ++c.previewSeq;
        c.preview = null;
        c.previewError = null;
        if (!HSApp.calPreviewReady(c.points)) {
            c.previewLoading = false;
            HSApp.paintCalibrationIncremental();
            return;
        }
        c.previewLoading = true;
        HSApp.paintCalibrationIncremental();
        const g = HSApp.currentGame();
        try {
            const res = await HSApp.api('/calibration/preview', {
                method: 'POST',
                body: JSON.stringify({
                    court_standard: g ? g.court_standard : 'FIBA',
                    width: c.width,
                    height: c.height,
                    points: c.points.map((p) => ({ u: p.u, v: p.v, x: p.x, y: p.y })),
                }),
            });
            if (HSApp.state.cal !== c || c.previewSeq !== seq || !c.open)
                return;
            c.preview = res;
            c.previewError = null;
        }
        catch (err) {
            if (HSApp.state.cal !== c || c.previewSeq !== seq || !c.open)
                return;
            c.preview = null;
            c.previewError = err.message || 'Preview failed';
        }
        finally {
            if (HSApp.state.cal === c && c.previewSeq === seq) {
                c.previewLoading = false;
                HSApp.paintCalibrationIncremental();
            }
        }
    }
    HSApp.requestCalPreview = requestCalPreview;
    function addCustomCalPoint(u, v) {
        const c = HSApp.state.cal;
        if (!c.open || c.mode !== 'custom')
            return;
        const lm = HSApp.calCurrentLandmark(c);
        c.points.push({ u, v, x: lm.x, y: lm.y, landmarkId: lm.id, label: lm.short });
        const used = new Set(c.points.map((p) => p.landmarkId));
        const next = HSApp.calLandmarkList().find((l) => !used.has(l.id));
        if (next)
            c.landmarkId = next.id;
        void requestCalPreview();
    }
    HSApp.addCustomCalPoint = addCustomCalPoint;
    async function saveManualCalibration() {
        const c = HSApp.state.cal;
        let points;
        if (c.mode === 'custom') {
            if (c.points.length < 4) {
                HSApp.toast('Place at least four known points first.', 'bad');
                return;
            }
            if (c.previewLoading) {
                HSApp.toast('Wait for the preview to finish.', 'bad');
                return;
            }
            if (!c.preview || c.previewError) {
                HSApp.toast('Fix the preview error before saving.', 'bad');
                return;
            }
            points = c.points.map((pt) => ({ u: pt.u, v: pt.v, x: pt.x, y: pt.y }));
        }
        else {
            if (c.clicks.length !== 4) {
                HSApp.toast('Place all four corners first.', 'bad');
                return;
            }
            const corners = HSApp.calCorners();
            points = c.clicks.map((pt, i) => ({ u: pt.u, v: pt.v, x: corners[i][0], y: corners[i][1] }));
        }
        const gid = HSApp.state.gameId;
        const seq = HSApp.runtime.renderSeq;
        try {
            const updated = await HSApp.api('/games/' + gid + '/calibration', { method: 'PUT', body: JSON.stringify({ points }) });
            closeCal();
            HSApp.toast('Manual calibration saved', 'ok');
            await refreshAfterWrite(() => applyGameAndRefreshAnalysis(gid, seq, updated));
            HSApp.paintCalibrationCard();
        }
        catch (err) {
            HSApp.toast(err.message || 'Could not save the calibration', 'bad');
        }
    }
    HSApp.saveManualCalibration = saveManualCalibration;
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
                const g = await HSApp.api('/games', { method: 'POST', body: JSON.stringify(body) });
                HSApp.invalidateShell();
                HSApp.state.gamesFormOpen = false;
                HSApp.toast('Game created — upload the video next', 'ok');
                location.hash = '#/g/' + g.id + '/setup';
            }
            else if (kind === 'add-team') {
                const name = String(fd.get('name') || '').trim();
                if (!name) {
                    HSApp.toast('Give the team a name.', 'bad');
                    return;
                }
                const t = await HSApp.api('/teams', { method: 'POST', body: JSON.stringify({ name }) });
                HSApp.toast('Team "' + t.name + '" added', 'ok');
                HSApp.state.teams = HSApp.state.teams.concat(t);
                HSApp.invalidateRosterLookups();
                HSApp.paintGamesTeamAdded(t);
                const input = document.querySelector('form[data-form="add-team"] input[name="name"]');
                if (input) {
                    input.value = '';
                    input.focus();
                }
            }
            else if (kind === 'add-player') {
                const teamId = Number(form.dataset.team);
                const body = { name: String(fd.get('name') || '').trim(), number: String(fd.get('number') || '').trim() };
                const added = await HSApp.api('/teams/' + teamId + '/players', { method: 'POST', body: JSON.stringify(body) });
                HSApp.toast('Player added', 'ok');
                const team = HSApp.teamOf(teamId);
                if (team && added && added.id != null) {
                    team.players = (team.players || []).concat(added);
                    HSApp.invalidateRosterLookups();
                    HSApp.paintGamesPlayerAdded(team.id, added);
                }
                else {
                    HSApp.setTeams(await HSApp.api('/teams'));
                    HSApp.paint();
                }
                const addForm = document.querySelector('form[data-form="add-player"][data-team="' + teamId + '"]');
                if (addForm)
                    addForm.reset();
            }
            else if (kind === 'upload-video') {
                const file = fd.get('file');
                if (!file || !file.size) {
                    HSApp.toast('Choose a video file first.', 'bad');
                    return;
                }
                if (HSApp.state.upload)
                    return;
                const gid = HSApp.state.gameId;
                const seq = HSApp.runtime.renderSeq;
                HSApp.state.upload = { pct: 0, name: file.name || 'video' };
                HSApp.paintUploadState();
                let updated;
                try {
                    updated = await HSApp.uploadVideo(gid, file, HSApp.updateUploadProgress);
                }
                catch (err) {
                    HSApp.state.upload = null;
                    HSApp.invalidateShell();
                    HSApp.toast(err.message || 'Could not upload the video', 'bad');
                    await HSApp.render();
                    return;
                }
                HSApp.state.upload = null;
                HSApp.toast('Video uploaded', 'ok');
                HSApp.invalidateShell();
                if (HSApp.state.gameId === gid && HSApp.runtime.renderSeq === seq && HSApp.state.view === 'setup') {
                    HSApp.state.game = updated;
                    HSApp.state.stats = { pending_count: 0 };
                    HSApp.state.events = [];
                    HSApp.state.queue = [];
                    HSApp.state.analysis = null;
                    HSApp.state.tracks = [];
                    HSApp.state.reads = [];
                    HSApp.state.identityTotal = 0;
                    HSApp.state.identityError = null;
                    HSApp.state.identityPage = 0;
                    HSApp.runtime.identitySeq += 1;
                }
                else if (HSApp.state.gameId === gid) {
                    await refreshAfterWrite(HSApp.refreshGame);
                }
                HSApp.paint();
            }
            else if (kind === 'court-standard') {
                const standard = String(fd.get('court_standard'));
                if (standard === HSApp.state.game.court_standard) {
                    HSApp.toast('Court standard unchanged');
                    return;
                }
                const gid = HSApp.state.gameId;
                const seq = HSApp.runtime.renderSeq;
                const updated = await HSApp.api('/games/' + gid, { method: 'PATCH', body: JSON.stringify({ court_standard: standard }) });
                HSApp.state.cal = HSApp.blankCal();
                HSApp.toast('Court standard set to ' + standard + '. Calibration cleared.', 'ok');
                await refreshAfterWrite(() => applyGameAndRefreshAnalysis(gid, seq, updated));
                HSApp.paint();
            }
            else if (kind === 'periods') {
                const rows = Array.from(form.querySelectorAll('.dd-prow'));
                const periods = [];
                for (const row of rows) {
                    const label = row.querySelector('[data-p="label"]').value.trim();
                    const start = HSApp.parseClock(row.querySelector('[data-p="start"]').value);
                    const end = HSApp.parseClock(row.querySelector('[data-p="end"]').value);
                    if (!label) {
                        HSApp.toast('Every period needs a label.', 'bad');
                        return;
                    }
                    if (!Number.isFinite(start) || !Number.isFinite(end)) {
                        HSApp.toast('Enter period times as seconds or m:ss (e.g. 10:00).', 'bad');
                        return;
                    }
                    periods.push({ label, start_s: start, end_s: end });
                }
                const gid = HSApp.state.gameId;
                const seq = HSApp.runtime.renderSeq;
                const updated = await HSApp.api('/games/' + gid + '/periods', { method: 'PUT', body: JSON.stringify({ periods }) });
                applyGameResponse(gid, seq, updated);
                HSApp.toast('Periods saved', 'ok');
                HSApp.paint();
            }
            else if (kind === 'apply-preset') {
                const gid = HSApp.state.gameId;
                const seq = HSApp.runtime.renderSeq;
                const updated = await HSApp.api('/games/' + gid + '/calibration', { method: 'PUT', body: JSON.stringify({ preset_id: Number(fd.get('preset_id')) }) });
                HSApp.toast('Camera preset applied', 'ok');
                await refreshAfterWrite(() => applyGameAndRefreshAnalysis(gid, seq, updated));
                HSApp.paint();
            }
            else if (kind === 'rename-preset') {
                const id = Number(form.dataset.id);
                const name = String(fd.get('name') || '').trim();
                if (!name) {
                    HSApp.toast('Give the preset a name.', 'bad');
                    return;
                }
                const gid = HSApp.state.gameId;
                const seq = HSApp.runtime.renderSeq;
                const updated = await HSApp.api('/presets/' + id, { method: 'PATCH', body: JSON.stringify({ name }) });
                if (HSApp.state.gameId === gid && seq === HSApp.runtime.renderSeq)
                    HSApp.state.presets = (HSApp.state.presets || []).map((p) => p.id === id ? updated : p);
                HSApp.toast('Preset renamed', 'ok');
                HSApp.paintCalibrationCard();
            }
            else if (kind === 'rename-team') {
                const id = Number(form.dataset.id);
                const name = String(fd.get('name') || '').trim();
                if (!name) {
                    HSApp.toast('Give the team a name.', 'bad');
                    return;
                }
                const updated = await HSApp.api('/teams/' + id, { method: 'PATCH', body: JSON.stringify({ name }) });
                HSApp.toast('Team renamed', 'ok');
                if (updated && updated.id != null) {
                    let found = false;
                    HSApp.state.teams = HSApp.state.teams.map((t) => { if (t.id === updated.id) {
                        found = true;
                        return updated;
                    } return t; });
                    if (found) {
                        HSApp.invalidateRosterLookups();
                        HSApp.paintGamesTeamRenamed(updated);
                    }
                    else {
                        HSApp.setTeams(await HSApp.api('/teams'));
                        HSApp.paint();
                    }
                }
                else {
                    HSApp.setTeams(await HSApp.api('/teams'));
                    HSApp.paint();
                }
            }
            else if (kind === 'edit-player') {
                const id = Number(form.dataset.id);
                const body = { name: String(fd.get('name') || '').trim(), number: String(fd.get('number') || '').trim() };
                if (!body.name) {
                    HSApp.toast('Give the player a name.', 'bad');
                    return;
                }
                const updated = await HSApp.api('/players/' + id, { method: 'PATCH', body: JSON.stringify(body) });
                HSApp.state.rosterEditId = null;
                HSApp.toast('Player updated', 'ok');
                let found = false;
                if (updated && updated.id != null) {
                    for (const t of HSApp.state.teams) {
                        const idx = (t.players || []).findIndex((pl) => pl.id === updated.id);
                        if (idx >= 0) {
                            t.players = (t.players || []).slice();
                            t.players[idx] = updated;
                            found = true;
                            break;
                        }
                    }
                }
                if (found) {
                    HSApp.invalidateRosterLookups();
                    HSApp.paintGamesPlayerEditor(updated.id);
                }
                else {
                    HSApp.setTeams(await HSApp.api('/teams'));
                    HSApp.paint();
                }
            }
            else if (kind === 'save-preset') {
                const name = String(fd.get('name') || '').trim();
                const cal = HSApp.state.game.calibration;
                if (!name) {
                    HSApp.toast('Give the preset a name.', 'bad');
                    return;
                }
                if (!cal || !cal.points || cal.points.length < 4) {
                    HSApp.toast('No calibration points to save yet.', 'bad');
                    return;
                }
                const gid = HSApp.state.gameId;
                const seq = HSApp.runtime.renderSeq;
                const preset = await HSApp.api('/presets', { method: 'POST', body: JSON.stringify({ name, court_standard: HSApp.state.game.court_standard, points: cal.points }) });
                if (HSApp.state.gameId === gid && seq === HSApp.runtime.renderSeq)
                    HSApp.state.presets = (HSApp.state.presets || []).concat(preset);
                HSApp.toast('Preset "' + name + '" saved', 'ok');
                HSApp.paintCalibrationCard();
            }
            else if (kind === 'edit-title') {
                const title = String(fd.get('title') || '').trim();
                if (!title) {
                    HSApp.toast('Give the game a title.', 'bad');
                    return;
                }
                const gid = HSApp.state.gameId;
                const seq = HSApp.runtime.renderSeq;
                const updated = await HSApp.api('/games/' + gid, { method: 'PATCH', body: JSON.stringify({ title }) });
                applyGameResponse(gid, seq, updated);
                HSApp.toast('Title saved', 'ok');
                HSApp.paint();
            }
            else if (kind === 'tracking') {
                const g = HSApp.state.game;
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
                    if (!Number.isFinite(fps) || fps <= 0 || fps > 120) {
                        HSApp.toast('FPS must be greater than 0 and at most 120.', 'bad');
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
                        HSApp.toast('Batch size must be a positive whole number.', 'bad');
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
                        HSApp.toast('Model must be a YOLO .pt filename such as yolo11s.pt.', 'bad');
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
                        HSApp.toast('Image size must be a whole number from 32 to 4096.', 'bad');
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
                    if (!Number.isFinite(ballConf) || ballConf <= 0 || ballConf > 1) {
                        HSApp.toast('Ball confidence must be greater than 0 and at most 1.', 'bad');
                        return;
                    }
                    if (ballConf !== g.tracking_ball_conf)
                        body.tracking_ball_conf = ballConf;
                }
                if (!Object.keys(body).length) {
                    HSApp.toast('Tracking settings unchanged');
                    return;
                }
                const gid = HSApp.state.gameId;
                const seq = HSApp.runtime.renderSeq;
                const updated = await HSApp.api('/games/' + gid, { method: 'PATCH', body: JSON.stringify(body) });
                applyGameResponse(gid, seq, updated);
                HSApp.toast('Tracking settings saved', 'ok');
                HSApp.paint();
            }
            else if (kind === 'edit-event') {
                const id = Number(form.dataset.id);
                const ev = HSApp.eventById(id);
                if (!ev) {
                    HSApp.toast('That call no longer exists.', 'bad');
                    return;
                }
                const start = HSApp.parseClock(fd.get('start_s'));
                if (!Number.isFinite(start)) {
                    HSApp.toast('Enter the time as seconds or m:ss.', 'bad');
                    return;
                }
                const body = { start_s: start, player_id: fd.get('player_id') ? Number(fd.get('player_id')) : null };
                if (ev.type === 'shot' || ev.type === 'free_throw') {
                    const payload = { made: String(fd.get('made')) === 'true' };
                    if (ev.type === 'shot') {
                        payload.points = Number(fd.get('points'));
                        const xs = String(fd.get('x') || '').trim(), ys = String(fd.get('y') || '').trim();
                        const x = xs === '' ? null : Number(xs), y = ys === '' ? null : Number(ys);
                        if ((x !== null && !Number.isFinite(x)) || (y !== null && !Number.isFinite(y)) || (x === null) !== (y === null)) {
                            HSApp.toast('Give both court x and y as numbers, or leave both empty.', 'bad');
                            return;
                        }
                        payload.x = x;
                        payload.y = y;
                    }
                    body.payload = payload;
                }
                const res = await reviewWrite('/events/' + id, { method: 'PATCH', body: JSON.stringify(body) });
                if (!res.current)
                    return;
                HSApp.state.editId = null;
                HSApp.toast('Call updated', 'ok');
                HSApp.paint();
            }
            else if (kind === 'add-call') {
                const sel = String(fd.get('kind') || '');
                const playerId = Number(fd.get('player_id'));
                const start = HSApp.parseClock(fd.get('start_s'));
                if (!Number.isFinite(start)) {
                    HSApp.toast('Enter the time as seconds or m:ss.', 'bad');
                    return;
                }
                const def = HSApp.manualCallDef(sel);
                if (!def)
                    return;
                const { event: created, current } = await reviewWrite('/games/' + HSApp.state.gameId + '/events', { method: 'POST', body: JSON.stringify({ type: def.type, start_s: start, player_id: playerId, payload: def.payload }) });
                if (!current)
                    return;
                HSApp.state.manualOpen = false;
                HSApp.toast('Added ' + HSApp.eventLabel(created) + ' by hand', 'ok', { label: 'Undo', act: 'delete-event', id: created.id });
                HSApp.paint();
            }
            else if (kind === 'split-segment') {
                const id = Number(form.dataset.id);
                const key = 'split:' + id;
                if (HSApp.state.inflight[key])
                    return;
                const at = HSApp.parseClock(fd.get('at_s'));
                if (!Number.isFinite(at)) {
                    HSApp.toast('Enter the split time as seconds or m:ss.', 'bad');
                    return;
                }
                if (!window.confirm('Split this segment at ' + HSApp.fmtTimeExact(at) + '? Segments cannot be merged back in the UI.'))
                    return;
                HSApp.state.inflight[key] = true;
                const btn = form.querySelector('button[type="submit"]');
                const input = form.querySelector('input[name="at_s"]');
                if (btn)
                    btn.disabled = true;
                if (input)
                    input.disabled = true;
                try {
                    const res = await HSApp.api('/segments/' + id + '/split', { method: 'POST', body: JSON.stringify({ at_s: at }) });
                    const applied = await applyIdentityPatch(() => {
                        const parts = res && res.segments;
                        if (!Array.isArray(parts) || parts.length !== 2)
                            return false;
                        const trackId = parts[0] && parts[0].track_id;
                        if (trackId == null || !parts.every((p) => p && p.id != null && p.track_id === trackId))
                            return false;
                        const tr = HSApp.state.tracks.find((t) => t.id === trackId);
                        if (!tr || !Array.isArray(tr.segments))
                            return false;
                        for (const part of parts) {
                            const i = tr.segments.findIndex((s) => s.id === part.id);
                            if (i >= 0)
                                tr.segments[i] = part;
                            else
                                tr.segments.push(part);
                        }
                        tr.segments.sort((a, b) => a.start_s - b.start_s || a.id - b.id);
                        return true;
                    });
                    if (!applied)
                        await HSApp.refreshIdentity();
                    delete HSApp.state.inflight[key];
                    HSApp.toast('Segment split at ' + HSApp.fmtTimeExact(at), 'ok');
                    HSApp.paint();
                }
                catch (err) {
                    delete HSApp.state.inflight[key];
                    if (btn)
                        btn.disabled = false;
                    if (input)
                        input.disabled = false;
                    HSApp.toast(err.message || 'Could not split the segment', 'bad');
                }
                return;
            }
        }
        catch (err) {
            HSApp.toast(err.message || 'Something went wrong', 'bad');
        }
    }
    HSApp.submitHandler = submitHandler;
})(HSApp || (HSApp = {}));
