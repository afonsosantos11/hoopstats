/* HoopStats web UI — event actions and form submissions. */
'use strict';

namespace HSApp {
  // ---------- actions ----------
  async function refreshAfterWrite(refresh: () => Promise<unknown>): Promise<void> {
    try { await refresh(); } catch (err) { toast((err && err.message) || 'Could not refresh the game.', 'bad'); }
  }

  // Event write with an authoritative compact delta when the server supports it; older responses/mocks fall back to a full review-state fetch.
  function reviewRouteGame(): number | null {
    if (runtime.routeSeq !== runtime.renderSeq) return null;
    if (runtime.routeView === 'review') return runtime.routeGameId;
    if (runtime.routeSeq === 0 && runtime.renderSeq === 0 && state.view === 'review') return state.gameId;
    return null;
  }

  async function reconcileReviewState(): Promise<boolean> {
    try { return await refreshEventState(); }
    catch (err) { toast((err && err.message) || 'Could not refresh the game.', 'bad'); return false; }
  }

  async function finishReviewData(
    data: any, seq: number, gid: number | null,
  ): Promise<{ event: any; data: any; applied: boolean; current: boolean }> {
    const currentSeq = runtime.renderSeq;
    if (data && data.delta === 1) {
      const dataGid = Number(data.game_id);
      if (seq !== currentSeq) {
        // A render/navigation started while the write was in flight: never refresh against the old state or
        // invalidate the new load's fetch sequence. Tie any reconcile to the new route target.
        if (reviewRouteGame() === dataGid) markReviewRefreshPending(dataGid);
        flushReviewRefreshPending();
        return { event: data.event, data, applied: false, current: false };
      }
      if (state.gameId === dataGid && state.view === 'review') {
        if (reviewRefreshPendingFor(dataGid)) {
          // The local review state may be stale; reconcile from the server instead of trusting delta math on it.
          await reconcileReviewState();
          flushReviewRefreshPending();
          return { event: data.event, data, applied: false, current: true };
        }
        if (applyReviewDelta(data as ReviewDelta)) {
          flushReviewRefreshPending();
          return { event: data.event, data, applied: true, current: true };
        }
        // Malformed/inapplicable delta: fall back to authoritative full state; keep pending until refresh succeeds.
        markReviewRefreshPending(dataGid);
        await reconcileReviewState();
        flushReviewRefreshPending();
        return { event: data.event, data, applied: false, current: true };
      }
      if (reviewRouteGame() === dataGid) markReviewRefreshPending(dataGid);
      flushReviewRefreshPending();
      return { event: data.event, data, applied: false, current: false };
    }
    if (seq !== currentSeq) {
      if (gid != null && reviewRouteGame() === gid) markReviewRefreshPending(gid);
      flushReviewRefreshPending();
      return { event: data && data.event !== undefined ? data.event : data, data, applied: false, current: false };
    }
    const current = gid != null && state.gameId === gid && state.view === 'review';
    if (current) {
      markReviewRefreshPending(gid!);
      await reconcileReviewState();
    }
    flushReviewRefreshPending();
    return { event: data && data.event !== undefined ? data.event : data, data, applied: false, current };
  }

  async function reviewWrite(path: string, init: RequestInit): Promise<{ event: any; data: any; applied: boolean; current: boolean }> {
    const gid = state.gameId;
    const seq = runtime.renderSeq;
    runtime.reviewWrites += 1;
    let data: any;
    try {
      const headers = Object.assign({}, init.headers || {}, REVIEW_DELTA_HEADERS);
      data = await api(path, Object.assign({}, init, { headers }));
    } catch (err) {
      runtime.reviewWrites -= 1;
      if (err && err.message === 'Cannot reach the HoopStats server.') invalidateShell();
      const stillReview = seq === runtime.renderSeq
        ? (gid != null && state.gameId === gid && state.view === 'review')
        : (gid != null && reviewRouteGame() === gid);
      // A lost response may still have committed server-side; keep this marker until a reconcile succeeds.
      if (err && err.message === 'Cannot reach the HoopStats server.' && gid != null && stillReview) markReviewRefreshPending(gid);
      flushReviewRefreshPending();
      throw err;
    }
    runtime.reviewWrites -= 1;
    invalidateShell();
    return finishReviewData(data, seq, gid);
  }

  interface BatchUpdate { id: number; changes: Record<string, unknown>; }
  interface ReviewBatchResult {
    current: boolean;
    applied: boolean;
    failed: { id: number; detail: string }[];
    updatedIds: number[];
  }

  async function reviewSequentialBatch(updates: BatchUpdate[]): Promise<ReviewBatchResult> {
    const failed: { id: number; detail: string }[] = [];
    const updatedIds: number[] = [];
    let current = true;
    for (const update of updates) {
      try {
        const res = await reviewWrite('/events/' + update.id, { method: 'PATCH', body: JSON.stringify(update.changes) });
        if (!res.current) { current = false; break; }
        updatedIds.push(update.id);
      } catch (err) {
        failed.push({ id: update.id, detail: (err && err.message) || 'request failed' });
      }
    }
    return { current, applied: updatedIds.length > 0, failed, updatedIds };
  }

  async function reviewBatchWrite(gid: number | null, updates: BatchUpdate[]): Promise<ReviewBatchResult> {
    const seq = runtime.renderSeq;
    runtime.reviewWrites += 1;
    let data: any;
    try {
      const headers = Object.assign({}, REVIEW_DELTA_HEADERS);
      data = await api('/games/' + gid + '/events/batch', {
        method: 'PATCH', headers, body: JSON.stringify({ updates }),
      });
    } catch (err) {
      runtime.reviewWrites -= 1;
      const msg = (err && err.message) || '';
      if (/unexpected request|not found|404|405|method not allowed/i.test(msg)) {
        return reviewSequentialBatch(updates);
      }
      if (msg === 'Cannot reach the HoopStats server.') invalidateShell();
      const stillReview = seq === runtime.renderSeq
        ? (gid != null && state.gameId === gid && state.view === 'review')
        : (gid != null && reviewRouteGame() === gid);
      // Any failed batch write may still have changed server state; reconcile if the view stays live.
      if (stillReview && gid != null) markReviewRefreshPending(gid);
      flushReviewRefreshPending();
      throw err;
    }
    runtime.reviewWrites -= 1;
    invalidateShell();
    const result = await finishReviewData(data, seq, gid);
    return {
      current: result.current,
      applied: result.applied,
      failed: Array.isArray(data && data.failed) ? data.failed : [],
      updatedIds: Array.isArray(data && data.updated_ids) ? data.updated_ids : [],
    };
  }

  function applyGameResponse(gid: number | null, seq: number, game: HS.Game): boolean {
    invalidateShell();
    if (state.gameId !== gid || seq !== runtime.renderSeq) return false;
    state.game = game;
    return true;
  }

  async function applyIdentityPatch(patch: () => boolean): Promise<boolean> {
    invalidateShell();
    const pending = runtime.identityPending > 0;
    runtime.identitySeq += 1;
    const applied = patch();
    if (pending && applied) await refreshIdentity();
    return applied;
  }

  async function applyGameAndRefreshAnalysis(gid: number | null, seq: number, updated: HS.Game): Promise<void> {
    if (!applyGameResponse(gid, seq, updated)) return;
    const analysis = await api('/games/' + gid + '/analysis');
    if (state.gameId !== gid || seq !== runtime.renderSeq) return;
    // A redetect that already finished won't be polled, so pick up its updated status/capabilities now.
    if (analysis.kind === 'redetect' && analysis.status !== 'queued' && analysis.status !== 'running') {
      const game = await api('/games/' + gid);
      if (!applyGameResponse(gid, seq, game)) return;
    }
    state.analysis = analysis;
  }

  function pushUndoStep(kind: 'single' | 'batch', entries: UndoEntry[]): number {
    if (!entries.length) return 0;
    const id = ++runtime.undoSeq;
    for (const entry of entries) runtime.undoBlocked.delete(entry.id);
    state.undoSteps.push({ id, kind, entries });
    return id;
  }

  function removeUndoEntry(id: number): void {
    for (const step of state.undoSteps) step.entries = step.entries.filter((e) => e.id !== id);
    state.undoSteps = state.undoSteps.filter((step) => step.entries.length > 0);
  }

  export async function decide(decision?: string): Promise<void> {
    const cur = currentPending();
    if (!cur || state.busy) return;
    state.busy = true;
    const list = filteredQueue();
    const idx = list.findIndex((q) => q.id === cur.id);
    const who = playerInfo(cur.player_id);
    const status = decision === 'confirm' ? 'confirmed' : 'rejected';
    try {
      const res = await reviewWrite('/events/' + cur.id, { method: 'PATCH', body: JSON.stringify({ status }) });
      if (!res.current) return;
      state.lastDecidedId = cur.id;
      pushUndoStep('single', [{ id: cur.id, label: eventLabel(cur), to: status }]);
      toast((decision === 'confirm' ? 'Posted ' : 'Scratched ') + eventLabel(cur) + (who ? ' — ' + who.name : ''), decision === 'confirm' ? 'ok' : 'bad', { label: 'Undo', act: 'undo-event', id: cur.id });
      state.selectedId = null;
      const nextList = filteredQueue();
      const next = nextList[Math.min(idx, nextList.length - 1)];
      state.selectedId = next ? next.id : null;
      paint();
    } catch (err) {
      toast(err.message || 'Could not update the call', 'bad');
      if (/player or team/i.test(err.message || '')) { const sel = $('.dd-identity select'); if (sel) sel.focus(); }
    } finally { state.busy = false; }
  }

  export async function decideBatch(decision?: string): Promise<void> {
    if (state.busy) return;
    const selected = batchEvents();
    if (!selected.length) return;
    const status = decision === 'confirm' ? 'confirmed' : 'rejected';
    const gid = state.gameId;
    state.busy = true;
    const entries: UndoEntry[] = [];
    let failures = 0;
    let firstError = '';
    try {
      const updates: BatchUpdate[] = [];
      const liveById = new Map<number, HS.Event>();
      for (const ev of selected) {
        const live = eventById(ev.id);
        if (!live || live.status !== 'pending') continue;
        updates.push({ id: ev.id, changes: { status } });
        liveById.set(ev.id, live);
      }
      if (updates.length) {
        let result: ReviewBatchResult;
        try {
          result = await reviewBatchWrite(gid, updates);
        } catch (err) {
          toast((err && err.message) || 'Could not update the calls', 'bad');
          return;
        }
        if (!result.current) return;
        const updated = new Set(result.updatedIds);
        for (const update of updates) {
          if (!updated.has(update.id)) continue;
          const live = liveById.get(update.id)!;
          entries.push({ id: live.id, label: eventLabel(live), to: status });
        }
        failures = result.failed.length;
        firstError = failures ? (result.failed[0].detail || 'Could not update the call') : '';
      }
      if (state.gameId !== gid) return;
      const decided = new Set(entries.map((e) => e.id));
      state.batchIds = state.batchIds.filter((id) => !decided.has(id));
      if (entries.length) {
        const stepId = pushUndoStep('batch', entries);
        state.lastDecidedId = entries[entries.length - 1].id;
        if (state.selectedId != null && decided.has(state.selectedId)) state.selectedId = null;
        const msg = entries.length + ' call' + (entries.length === 1 ? '' : 's') + (decision === 'confirm' ? ' posted' : ' scratched');
        if (failures) toast(msg + '; ' + failures + ' could not be updated — ' + firstError, 'bad', { label: 'Undo', act: 'undo-step', id: stepId });
        else toast(msg, decision === 'confirm' ? 'ok' : 'bad', { label: 'Undo', act: 'undo-step', id: stepId });
        paint();
      } else if (failures) {
        toast('No calls were updated — ' + firstError, 'bad');
        paint();
      }
    } finally { state.busy = false; }
  }

  export async function undoLast(stepId?: number): Promise<void> {
    if (state.busy) return;
    let step: UndoStep | undefined;
    let index = -1;
    if (stepId != null) {
      index = state.undoSteps.findIndex((s) => s.id === stepId);
      if (index < 0) return;
      step = state.undoSteps.splice(index, 1)[0];
    } else {
      index = state.undoSteps.length - 1;
      step = state.undoSteps.pop();
    }
    if (!step) {
      const target = lastDecidedTarget(runtime.undoBlocked);
      if (target) await undoEvent(target.id);
      return;
    }
    const gid = state.gameId;
    state.busy = true;
    const restored: number[] = [];
    const skipped: number[] = [];
    const remaining: UndoEntry[] = [];
    let firstError = '';
    try {
      const eligible: UndoEntry[] = [];
      for (const entry of step.entries) {
        const live = eventById(entry.id);
        if (!live || live.status !== entry.to) { skipped.push(entry.id); continue; }
        eligible.push(entry);
      }
      if (eligible.length) {
        try {
          const result = await reviewBatchWrite(
            gid, eligible.map((entry) => ({ id: entry.id, changes: { status: 'pending' } })),
          );
          if (!result.current) {
            remaining.push(...eligible);
          } else {
            const updated = new Set(result.updatedIds);
            for (const entry of eligible) {
              if (updated.has(entry.id)) restored.push(entry.id);
              else remaining.push(entry);
            }
            if (result.failed.length) firstError = result.failed[0].detail || 'Could not undo the decision';
          }
        } catch (err) {
          remaining.push(...eligible);
          firstError = (err && err.message) || 'Could not undo the decision';
        }
      }
      if (state.gameId !== gid) return;
      if (remaining.length) state.undoSteps.splice(Math.max(0, Math.min(index, state.undoSteps.length)), 0, { id: step.id, kind: step.kind, entries: remaining });
      if (state.lastDecidedId != null && (restored.includes(state.lastDecidedId) || skipped.includes(state.lastDecidedId))) state.lastDecidedId = null;
      for (const id of skipped) runtime.undoBlocked.add(id);
      if (restored.length) {
        state.selectedId = restored[0];
        if (step.kind === 'batch') {
          toast('Restored ' + restored.length + ' call' + (restored.length === 1 ? '' : 's') + ' to the queue');
        } else {
          const restoredEvent = eventById(restored[0]);
          toast('Restored ' + (restoredEvent ? eventLabel(restoredEvent) : (step.entries[0].label || 'Event')) + ' to the queue');
        }
      }
      if (restored.length || skipped.length) paint();
      if (firstError) toast(firstError, 'bad');
    } finally { state.busy = false; }
  }

  export async function undoEvent(id: number): Promise<void> {
    if (!id || state.busy) return;
    state.busy = true;
    try {
      const { event: ev, current } = await reviewWrite('/events/' + id, { method: 'PATCH', body: JSON.stringify({ status: 'pending' }) });
      if (!current) return;
      const restored = ev || eventById(id);
      if (restored && state.lastDecidedId === restored.id) state.lastDecidedId = null;
      runtime.undoBlocked.delete(id);
      removeUndoEntry(id);
      state.selectedId = restored ? restored.id : id;
      toast('Restored ' + eventLabel(restored || ({ type: 'Event' } as HS.Event)) + ' to the queue');
      paint();
    } catch (err) {
      toast(err.message || 'Could not undo the decision', 'bad');
    } finally { state.busy = false; }
  }

  export async function assignPlayer(playerId: string): Promise<void> {
    const cur = currentPending();
    if (!cur || !playerId) return;
    let seg = cur.track_id != null ? segmentFor(cur.track_id, cur.start_s) : null;
    if (!seg && cur.track_id != null && !state.tracks.some((t) => t.id === cur.track_id)) {
      try {
        const tr = await api('/tracks/' + cur.track_id);
        const segs = (tr && tr.segments) || [];
        seg = segs.find((s: HS.Segment) => s.start_s <= cur.start_s && cur.start_s < s.end_s) || null;
      } catch (err) {
        toast('Could not load track #' + cur.track_id + '. Nothing was assigned — try again.', 'bad');
        paint();
        return;
      }
    }
    try {
      if (seg) await api('/segments/' + seg.id, { method: 'PUT', body: JSON.stringify({ player_id: Number(playerId) }) });
      else await api('/events/' + cur.id, { method: 'PATCH', body: JSON.stringify({ player_id: Number(playerId) }) });
      invalidateShell();
      const p = playerInfo(Number(playerId));
      toast('Assigned to ' + (p ? p.name : 'player'), 'ok');
      await refreshAfterWrite(refreshEventState);
      paint();
    } catch (err) { toast(err.message || 'Could not assign the player', 'bad'); paint(); }
  }

  export async function assignTrackPlayer(trackId: number, playerId: string): Promise<void> {
    if (!playerId || !Number.isFinite(trackId)) return;
    const key = 'track:' + trackId;
    if (state.inflight[key]) return;
    state.inflight[key] = true;
    paint();
    try {
      const updated = await api('/tracks/' + trackId + '/player', { method: 'PUT', body: JSON.stringify({ player_id: Number(playerId) }) });
      const applied = await applyIdentityPatch(() => {
        const i = state.tracks.findIndex((t) => t.id === trackId);
        if (i < 0 || !updated || updated.id !== trackId || !Array.isArray(updated.segments)) return false;
        const assigned = updated.segments.some((s: HS.Segment) => s.player_id != null);
        state.tracks[i] = assigned
          ? { ...state.tracks[i], ...updated, suggested_player_id: null, suggested_number: null, suggested_confidence: null }
          : { ...state.tracks[i], ...updated };
        return true;
      });
      if (!applied) await refreshIdentity();
      const p = playerInfo(Number(playerId));
      toast('Track assigned to ' + (p ? p.name : 'player'), 'ok');
    } catch (err) { toast(err.message || 'Could not assign the track', 'bad'); }
    delete state.inflight[key];
    paint();
  }

  export async function bulkRejectLowConfidence(): Promise<void> {
    if (state.busy || state.inflight.bulkReject) return;
    const candidates = bulkRejectCandidates(filteredQueue(), state.thresholds, state.filters.group === 'free_throws');
    if (!candidates.length) return;
    if (!window.confirm('Scratch ' + candidates.length + ' filtered call' + (candidates.length === 1 ? '' : 's') +
      ' below their confidence threshold? You can undo the batch from the toast or each call from the decided list.')) return;
    const gid = state.gameId;
    state.busy = true;
    state.inflight.bulkReject = true;
    paint();
    const entries: UndoEntry[] = [];
    let firstError = '';
    let interrupted = false;
    try {
      let result: ReviewBatchResult;
      try {
        result = await reviewBatchWrite(
          gid, candidates.map((ev) => ({ id: ev.id, changes: { status: 'rejected' } })),
        );
      } catch (err) {
        firstError = (err && err.message) || 'request failed';
        result = { current: true, applied: false, failed: [], updatedIds: [] };
      }
      if (!result.current) {
        interrupted = true;
      } else {
        const byId = new Map(candidates.map((ev) => [ev.id, ev]));
        for (const id of result.updatedIds) {
          const ev = byId.get(id);
          if (ev) entries.push({ id: ev.id, label: eventLabel(ev), to: 'rejected' });
        }
        if (result.failed.length) firstError = result.failed[0].detail || 'request failed';
      }
      if (state.gameId !== gid) return;
      const remaining = candidates.length - entries.length;
      const reason = firstError || (interrupted ? 'review state changed' : '');
      if (entries.length) {
        const stepId = pushUndoStep('batch', entries);
        state.lastDecidedId = entries[entries.length - 1].id;
        state.selectedId = null;
        const msg = 'Scratched ' + entries.length + ' low-confidence call' + (entries.length === 1 ? '' : 's');
        if (remaining > 0) toast(msg + '; ' + remaining + ' not updated' + (reason ? ' — ' + reason : ''), 'bad', { label: 'Undo', act: 'undo-step', id: stepId });
        else toast(msg, 'ok', { label: 'Undo', act: 'undo-step', id: stepId });
      } else if (reason) {
        toast('Could not scratch the calls — ' + reason, 'bad');
      }
    } finally {
      delete state.inflight.bulkReject;
      state.busy = false;
      paint();
    }
  }

  export async function assignSegment(segmentId: string | undefined, playerId: string): Promise<void> {
    if (!playerId) { return; }
    try {
      const updated = await api('/segments/' + segmentId, { method: 'PUT', body: JSON.stringify({ player_id: Number(playerId) }) });
      const applied = await applyIdentityPatch(() => {
        if (!updated || updated.id == null || updated.track_id == null) return false;
        const tr = state.tracks.find((t) => t.id === updated.track_id);
        if (!tr || !Array.isArray(tr.segments)) return false;
        const i = tr.segments.findIndex((s) => s.id === updated.id);
        if (i < 0) return false;
        tr.segments[i] = updated;
        return true;
      });
      if (!applied) await refreshIdentity();
      const p = playerInfo(Number(playerId));
      toast('Track segment assigned to ' + (p ? p.name : 'player'), 'ok');
      paint();
    } catch (err) { toast(err.message || 'Could not assign the segment', 'bad'); }
  }

  export async function setTrackTeam(trackId: number, teamId: number | null): Promise<void> {
    const key = 'track:' + trackId;
    if (state.inflight[key]) return;
    state.inflight[key] = true;
    const sel = document.querySelector<HTMLSelectElement>('[data-change="track-team"][data-track="' + trackId + '"]');
    if (sel) sel.disabled = true;
    try {
      const updated = await api('/tracks/' + trackId, { method: 'PUT', body: JSON.stringify({ team_id: teamId }) });
      const applied = await applyIdentityPatch(() => {
        const i = state.tracks.findIndex((t) => t.id === trackId);
        if (i < 0 || !updated || updated.id !== trackId || !Array.isArray(updated.segments)) return false;
        const prev = state.tracks[i];
        const teamChanged = prev.team_id !== updated.team_id;
        state.tracks[i] = teamChanged
          ? { ...prev, ...updated, suggested_player_id: null, suggested_number: null, suggested_confidence: null }
          : { ...prev, ...updated };
        return true;
      });
      if (!applied) await refreshIdentity();
      toast('Track team set to ' + (teamId == null ? 'unknown' : teamName(teamId)), 'ok');
    } catch (err) {
      toast(err.message || 'Could not set the track team', 'bad');
    }
    delete state.inflight[key];
    paint();
  }

  export async function swapTeams(): Promise<void> {
    const g = currentGame();
    if (!g || state.inflight.swapTeams) return;
    state.inflight.swapTeams = true;
    paint();
    const gid = g.id;
    const seq = runtime.renderSeq;
    try {
      const updated = await api('/games/' + gid + '/swap-teams', { method: 'POST' });
      const current = applyGameResponse(gid, seq, updated);
      toast('Home and away team labels swapped', 'ok');
      if (current) await refreshAfterWrite(refreshIdentity);
    } catch (err) {
      toast(err.message || 'Could not swap team labels', 'bad');
    }
    delete state.inflight.swapTeams;
    paint();
  }

  export async function updateCallResult(eventId: number, field: 'made' | 'points', value: string): Promise<void> {
    if (!eventId || state.busy) return;
    const ev = eventById(eventId);
    if (!ev) return;
    const payload: HS.EventPayload = Object.assign({}, ev.payload || {});
    if (field === 'made') payload.made = value === 'true';
    else if (payload.points != null || ev.type === 'shot') payload.points = Number(value);
    state.busy = true;
    try {
      const res = await reviewWrite('/events/' + eventId, { method: 'PATCH', body: JSON.stringify({ payload }) });
      if (!res.current) return;
      toast('Updated ' + eventLabel(Object.assign({}, ev, { payload })), 'ok');
      paint();
    } catch (err) { toast(err.message || 'Could not update the call', 'bad'); }
    finally { state.busy = false; }
  }

  export async function updateCallTeam(eventId: number, teamId: string): Promise<void> {
    if (!eventId || state.busy) return;
    const ev = eventById(eventId);
    if (!ev) return;
    const id = teamId === '' ? null : Number(teamId);
    state.busy = true;
    try {
      const res = await reviewWrite('/events/' + eventId, { method: 'PATCH', body: JSON.stringify({ team_id: id }) });
      if (!res.current) return;
      toast('Call team set to ' + (id == null ? 'unknown' : teamName(id)), 'ok');
      paint();
    } catch (err) { toast(err.message || 'Could not set the call team', 'bad'); }
    finally { state.busy = false; }
  }

  export async function addManual(kind: string | undefined): Promise<void> {
    const cur = currentPending();
    if (!cur || state.busy) return;
    const def = manualCallDef(kind || '');
    if (!def) return;
    const payload = def.payload as HS.EventPayload;
    const playerId = cur.player_id != null ? cur.player_id : null;
    const teamId = playerId != null ? null : eventTeamId(cur);
    if (playerId == null && teamId == null) { toast('Assign a player or team to this call first.', 'bad'); return; }
    state.busy = true;
    try {
      const body: { type: string; start_s: number; payload: HS.EventPayload; player_id?: number; team_id?: number } = { type: def.type, start_s: cur.start_s, payload };
      if (playerId != null) body.player_id = playerId; else body.team_id = teamId!;
      const { event: created, current } = await reviewWrite('/games/' + state.gameId + '/events', { method: 'POST', body: JSON.stringify(body) });
      if (!current) return;
      const p = playerInfo(playerId);
      toast('Logged ' + eventLabel({ type: def.type, payload }) + ' for ' + (p ? p.name : teamName(teamId)) + ' (manual)', 'ok', { label: 'Undo', act: 'delete-event', id: created.id });
      paint();
    } catch (err) { toast(err.message || 'Could not add the event', 'bad'); }
    finally { state.busy = false; }
  }

  export async function startAnalysis(restart: boolean): Promise<void> {
    if (!state.gameId) return;
    if (restart && !window.confirm('Run the analysis again? Automatic calls, tracks and identity reads are cleared and regenerated. Manual calls, rosters and calibration are kept.')) return;
    const prev = state.analysis;
    try {
      state.analysis = await api('/games/' + state.gameId + (restart ? '/analysis/restart' : '/analysis'), { method: 'POST' });
      invalidateShell();
      toast(restart ? 'Restarting analysis' : 'Analysis queued', 'ok');
      if (restart || !prev || prev.status !== 'idle') await refreshAfterWrite(refreshGame);
      paint();
    } catch (err) { toast(err.message || 'Could not start the analysis', 'bad'); }
  }

  export async function deleteEvent(id: number, confirmFirst?: boolean): Promise<void> {
    if (!id || state.busy) return;
    if (confirmFirst) {
      const e = eventById(id);
      if (!window.confirm('Delete this manual call' + (e ? ' (' + eventLabel(e) + ')' : '') + '?')) return;
    }
    state.busy = true;
    try {
      const res = await reviewWrite('/events/' + id, { method: 'DELETE' });
      if (!res.current) return;
      toast('Manual event removed', 'ok');
      paint();
    } catch (err) { toast(err.message || 'Could not remove the event', 'bad'); }
    finally { state.busy = false; }
  }

  export async function deleteGame(id: number): Promise<void> {
    const g = state.games.find((x) => x.id === id);
    if (!window.confirm('Delete "' + (g ? g.title : 'this game') + '"? Its video, tracks, calls and stats are removed.')) return;
    try {
      await api('/games/' + id, { method: 'DELETE' });
      invalidateShell();
      if (state.gameId === id) { state.gameId = null; state.game = null; state.stats = null; state.queue = []; state.events = []; state.analysis = null; state.selectedId = null; state.lastDecidedId = null; state.batchIds = []; state.undoSteps = []; runtime.undoBlocked.clear(); state.editId = null; }
      state.gamesFormOpen = false;
      state.view = 'games';
      toast('Game deleted', 'ok');
      if (location.hash === '#/games') await render();
      else location.hash = '#/games';
    } catch (err) { toast(err.message || 'Could not delete the game', 'bad'); }
  }

  export async function deleteTeam(id: number): Promise<void> {
    const t = teamOf(id);
    if (!window.confirm('Delete team "' + (t ? t.name : id) + '" and its roster?')) return;
    try {
      await api('/teams/' + id, { method: 'DELETE' });
      toast('Team deleted', 'ok');
      if (t) {
        state.teams = state.teams.filter((x) => x.id !== id);
        invalidateRosterLookups();
        paintGamesTeamRemoved(id);
      } else {
        setTeams(await api('/teams'));
        paint();
      }
    } catch (err) { toast(err.message || 'Could not delete the team', 'bad'); }
  }

  export async function deletePlayer(id: number): Promise<void> {
    const p = playerInfo(id);
    if (!window.confirm('Remove ' + (p ? p.name : 'this player') + ' from the roster?')) return;
    try {
      await api('/players/' + id, { method: 'DELETE' });
      if (state.rosterEditId === id) state.rosterEditId = null;
      toast('Player removed', 'ok');
      const team = p ? state.teams.find((t) => t.id === p.team.id) : null;
      if (team) {
        team.players = (team.players || []).filter((pl) => pl.id !== id);
        invalidateRosterLookups();
        paintGamesPlayerRemoved(team.id, id);
      } else {
        setTeams(await api('/teams'));
        paint();
      }
    } catch (err) { toast(err.message || 'Could not remove the player', 'bad'); }
  }

  export async function deletePreset(id: number): Promise<void> {
    const p = (state.presets || []).find((x) => x.id === id);
    if (!window.confirm('Delete preset "' + (p ? p.name : id) + '"? Games already calibrated with it keep their court points.')) return;
    const gid = state.gameId;
    const seq = runtime.renderSeq;
    try {
      await api('/presets/' + id, { method: 'DELETE' });
      invalidateShell();
      if (state.gameId === gid && seq === runtime.renderSeq) {
        state.presets = (state.presets || []).filter((x) => x.id !== id);
        if (state.game && state.game.id === gid && state.game.camera_preset_id === id) state.game.camera_preset_id = null;
      }
      toast('Preset deleted', 'ok');
      paintCalibrationCard();
    } catch (err) { toast(err.message || 'Could not delete the preset', 'bad'); }
  }

  export function closeCal(): void { state.cal = blankCal(); }

  export function openCal(mode: CalMode): void { state.cal = blankCal(true, mode); paintCalibrationEditor(); }

  export async function requestCalPreview(): Promise<void> {
    const c = state.cal;
    if (!c.open || c.mode !== 'custom' || !c.dataUrl || !c.width || !c.height) return;
    const seq = ++c.previewSeq;
    c.preview = null;
    c.previewError = null;
    if (!calPreviewReady(c.points)) { c.previewLoading = false; paintCalibrationIncremental(); return; }
    c.previewLoading = true;
    paintCalibrationIncremental();
    const g = currentGame();
    try {
      const res = await api('/calibration/preview', {
        method: 'POST',
        body: JSON.stringify({
          court_standard: g ? g.court_standard : 'FIBA',
          width: c.width,
          height: c.height,
          points: c.points.map((p) => ({ u: p.u, v: p.v, x: p.x, y: p.y })),
        }),
      });
      if (state.cal !== c || c.previewSeq !== seq || !c.open) return;
      c.preview = res;
      c.previewError = null;
    } catch (err) {
      if (state.cal !== c || c.previewSeq !== seq || !c.open) return;
      c.preview = null;
      c.previewError = err.message || 'Preview failed';
    } finally {
      if (state.cal === c && c.previewSeq === seq) { c.previewLoading = false; paintCalibrationIncremental(); }
    }
  }

  export function addCustomCalPoint(u: number, v: number): void {
    const c = state.cal;
    if (!c.open || c.mode !== 'custom') return;
    const lm = calCurrentLandmark(c);
    c.points.push({ u, v, x: lm.x, y: lm.y, landmarkId: lm.id, label: lm.short });
    const used = new Set(c.points.map((p) => p.landmarkId));
    const next = calLandmarkList().find((l) => !used.has(l.id));
    if (next) c.landmarkId = next.id;
    void requestCalPreview();
  }

  export async function saveManualCalibration(): Promise<void> {
    const c = state.cal;
    let points: { u: number; v: number; x: number; y: number }[];
    if (c.mode === 'custom') {
      if (c.points.length < 4) { toast('Place at least four known points first.', 'bad'); return; }
      if (c.previewLoading) { toast('Wait for the preview to finish.', 'bad'); return; }
      if (!c.preview || c.previewError) { toast('Fix the preview error before saving.', 'bad'); return; }
      points = c.points.map((pt) => ({ u: pt.u, v: pt.v, x: pt.x, y: pt.y }));
    } else {
      if (c.clicks.length !== 4) { toast('Place all four corners first.', 'bad'); return; }
      const corners = calCorners();
      points = c.clicks.map((pt, i) => ({ u: pt.u, v: pt.v, x: corners[i][0], y: corners[i][1] }));
    }
    const gid = state.gameId;
    const seq = runtime.renderSeq;
    try {
      const updated = await api('/games/' + gid + '/calibration', { method: 'PUT', body: JSON.stringify({ points }) });
      closeCal();
      toast('Manual calibration saved', 'ok');
      await refreshAfterWrite(() => applyGameAndRefreshAnalysis(gid, seq, updated));
      paintCalibrationCard();
    } catch (err) { toast(err.message || 'Could not save the calibration', 'bad'); }
  }

  export async function submitHandler(e: Event): Promise<void> {
    const form = (e.target as Element).closest<HTMLFormElement>('form[data-form]');
    if (!form) return;
    e.preventDefault();
    const kind = form.dataset.form;
    const fd = new FormData(form);
    try {
      if (kind === 'new-game') {
        const body = { title: String(fd.get('title') || '').trim(), home_team_id: Number(fd.get('home')), away_team_id: Number(fd.get('away')), court_standard: String(fd.get('court') || 'FIBA') };
        const g = await api('/games', { method: 'POST', body: JSON.stringify(body) });
        invalidateShell();
        state.gamesFormOpen = false;
        toast('Game created — upload the video next', 'ok');
        location.hash = '#/g/' + g.id + '/setup';
      } else if (kind === 'add-team') {
        const name = String(fd.get('name') || '').trim();
        if (!name) { toast('Give the team a name.', 'bad'); return; }
        const t = await api('/teams', { method: 'POST', body: JSON.stringify({ name }) });
        toast('Team "' + t.name + '" added', 'ok');
        state.teams = state.teams.concat(t);
        invalidateRosterLookups();
        paintGamesTeamAdded(t);
        const input = document.querySelector<HTMLInputElement>('form[data-form="add-team"] input[name="name"]');
        if (input) { input.value = ''; input.focus(); }
      } else if (kind === 'add-player') {
        const teamId = Number(form.dataset.team);
        const body = { name: String(fd.get('name') || '').trim(), number: String(fd.get('number') || '').trim() };
        const added = await api('/teams/' + teamId + '/players', { method: 'POST', body: JSON.stringify(body) });
        toast('Player added', 'ok');
        const team = teamOf(teamId);
        if (team && added && added.id != null) {
          team.players = (team.players || []).concat(added);
          invalidateRosterLookups();
          paintGamesPlayerAdded(team.id, added);
        } else {
          setTeams(await api('/teams'));
          paint();
        }
        const addForm = document.querySelector<HTMLFormElement>('form[data-form="add-player"][data-team="' + teamId + '"]');
        if (addForm) addForm.reset();
      } else if (kind === 'upload-video') {
        const file = fd.get('file') as File | null;
        if (!file || !file.size) { toast('Choose a video file first.', 'bad'); return; }
        if (state.upload) return;
        const gid = state.gameId;
        const seq = runtime.renderSeq;
        state.upload = { pct: 0, name: file.name || 'video' };
        paintUploadState();
        let updated: HS.Game;
        try {
          updated = await uploadVideo(gid, file, updateUploadProgress);
        } catch (err) {
          state.upload = null;
          invalidateShell();
          toast(err.message || 'Could not upload the video', 'bad');
          await render();
          return;
        }
        state.upload = null;
        toast('Video uploaded', 'ok');
        invalidateShell();
        if (state.gameId === gid && runtime.renderSeq === seq && state.view === 'setup') {
          state.game = updated;
          state.stats = { pending_count: 0 } as HS.Stats;
          state.events = [];
          state.queue = [];
          state.analysis = null;
          state.tracks = [];
          state.reads = [];
          state.identityTotal = 0;
          state.identityError = null;
          state.identityPage = 0;
          runtime.identitySeq += 1;
        } else if (state.gameId === gid) {
          await refreshAfterWrite(refreshGame);
        }
        paint();
      } else if (kind === 'court-standard') {
        const standard = String(fd.get('court_standard'));
        if (standard === state.game!.court_standard) { toast('Court standard unchanged'); return; }
        const gid = state.gameId;
        const seq = runtime.renderSeq;
        const updated = await api('/games/' + gid, { method: 'PATCH', body: JSON.stringify({ court_standard: standard }) });
        state.cal = blankCal();
        toast('Court standard set to ' + standard + '. Calibration cleared.', 'ok');
        await refreshAfterWrite(() => applyGameAndRefreshAnalysis(gid, seq, updated));
        paint();
      } else if (kind === 'periods') {
        const rows = Array.from(form.querySelectorAll<HTMLElement>('.dd-prow'));
        const periods: HS.Period[] = [];
        for (const row of rows) {
          const label = row.querySelector<HTMLInputElement>('[data-p="label"]')!.value.trim();
          const start = parseClock(row.querySelector<HTMLInputElement>('[data-p="start"]')!.value);
          const end = parseClock(row.querySelector<HTMLInputElement>('[data-p="end"]')!.value);
          if (!label) { toast('Every period needs a label.', 'bad'); return; }
          if (!Number.isFinite(start) || !Number.isFinite(end)) { toast('Enter period times as seconds or m:ss (e.g. 10:00).', 'bad'); return; }
          periods.push({ label, start_s: start, end_s: end });
        }
        const gid = state.gameId;
        const seq = runtime.renderSeq;
        const updated = await api('/games/' + gid + '/periods', { method: 'PUT', body: JSON.stringify({ periods }) });
        applyGameResponse(gid, seq, updated);
        toast('Periods saved', 'ok');
        paint();
      } else if (kind === 'apply-preset') {
        const gid = state.gameId;
        const seq = runtime.renderSeq;
        const updated = await api('/games/' + gid + '/calibration', { method: 'PUT', body: JSON.stringify({ preset_id: Number(fd.get('preset_id')) }) });
        toast('Camera preset applied', 'ok');
        await refreshAfterWrite(() => applyGameAndRefreshAnalysis(gid, seq, updated));
        paint();
      } else if (kind === 'rename-preset') {
        const id = Number(form.dataset.id);
        const name = String(fd.get('name') || '').trim();
        if (!name) { toast('Give the preset a name.', 'bad'); return; }
        const gid = state.gameId;
        const seq = runtime.renderSeq;
        const updated = await api('/presets/' + id, { method: 'PATCH', body: JSON.stringify({ name }) });
        if (state.gameId === gid && seq === runtime.renderSeq) state.presets = (state.presets || []).map((p) => p.id === id ? updated : p);
        toast('Preset renamed', 'ok');
        paintCalibrationCard();
      } else if (kind === 'rename-team') {
        const id = Number(form.dataset.id);
        const name = String(fd.get('name') || '').trim();
        if (!name) { toast('Give the team a name.', 'bad'); return; }
        const updated = await api('/teams/' + id, { method: 'PATCH', body: JSON.stringify({ name }) });
        toast('Team renamed', 'ok');
        if (updated && updated.id != null) {
          let found = false;
          state.teams = state.teams.map((t) => { if (t.id === updated.id) { found = true; return updated; } return t; });
          if (found) { invalidateRosterLookups(); paintGamesTeamRenamed(updated); }
          else { setTeams(await api('/teams')); paint(); }
        } else {
          setTeams(await api('/teams'));
          paint();
        }
      } else if (kind === 'edit-player') {
        const id = Number(form.dataset.id);
        const body = { name: String(fd.get('name') || '').trim(), number: String(fd.get('number') || '').trim() };
        if (!body.name) { toast('Give the player a name.', 'bad'); return; }
        const updated = await api('/players/' + id, { method: 'PATCH', body: JSON.stringify(body) });
        state.rosterEditId = null;
        toast('Player updated', 'ok');
        let found = false;
        if (updated && updated.id != null) {
          for (const t of state.teams) {
            const idx = (t.players || []).findIndex((pl) => pl.id === updated.id);
            if (idx >= 0) { t.players = (t.players || []).slice(); t.players[idx] = updated; found = true; break; }
          }
        }
        if (found) { invalidateRosterLookups(); paintGamesPlayerEditor(updated.id); }
        else { setTeams(await api('/teams')); paint(); }
      } else if (kind === 'save-preset') {
        const name = String(fd.get('name') || '').trim();
        const cal = state.game!.calibration;
        if (!name) { toast('Give the preset a name.', 'bad'); return; }
        if (!cal || !cal.points || cal.points.length < 4) { toast('No calibration points to save yet.', 'bad'); return; }
        const gid = state.gameId;
        const seq = runtime.renderSeq;
        const preset = await api('/presets', { method: 'POST', body: JSON.stringify({ name, court_standard: state.game!.court_standard, points: cal.points }) });
        if (state.gameId === gid && seq === runtime.renderSeq) state.presets = (state.presets || []).concat(preset);
        toast('Preset "' + name + '" saved', 'ok');
        paintCalibrationCard();
      } else if (kind === 'edit-title') {
        const title = String(fd.get('title') || '').trim();
        if (!title) { toast('Give the game a title.', 'bad'); return; }
        const gid = state.gameId;
        const seq = runtime.renderSeq;
        const updated = await api('/games/' + gid, { method: 'PATCH', body: JSON.stringify({ title }) });
        applyGameResponse(gid, seq, updated);
        toast('Title saved', 'ok');
        paint();
      } else if (kind === 'tracking') {
        const g = state.game!;
        const fpsRaw = String(fd.get('tracking_fps') || '').trim();
        const batchRaw = String(fd.get('tracking_batch_size') || '').trim();
        const dev = String(fd.get('tracking_device') || '');
        const modelRaw = String(fd.get('tracking_model') || '').trim();
        const imgszRaw = String(fd.get('tracking_imgsz') || '').trim();
        const ballConfRaw = String(fd.get('tracking_ball_conf') || '').trim();
        const body: Record<string, string | number> = {};
        if (fpsRaw === '') {
          if (g.tracking_fps != null) body.tracking_fps = '';
        } else {
          const fps = Number(fpsRaw);
          if (!Number.isFinite(fps) || fps <= 0 || fps > 120) { toast('FPS must be greater than 0 and at most 120.', 'bad'); return; }
          if (fps !== g.tracking_fps) body.tracking_fps = fps;
        }
        if (batchRaw === '') {
          if (g.tracking_batch_size != null) body.tracking_batch_size = '';
        } else {
          const batch = Number(batchRaw);
          if (!Number.isInteger(batch) || batch < 1) { toast('Batch size must be a positive whole number.', 'bad'); return; }
          if (batch !== g.tracking_batch_size) body.tracking_batch_size = batch;
        }
        if (dev === '') {
          if (g.tracking_device != null) body.tracking_device = '';
        } else if (dev !== g.tracking_device) {
          body.tracking_device = dev;
        }
        if (modelRaw === '') {
          if (g.tracking_model != null) body.tracking_model = '';
        } else {
          if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.pt$/.test(modelRaw)) { toast('Model must be a YOLO .pt filename such as yolo11s.pt.', 'bad'); return; }
          if (modelRaw !== g.tracking_model) body.tracking_model = modelRaw;
        }
        if (imgszRaw === '') {
          if (g.tracking_imgsz != null) body.tracking_imgsz = '';
        } else {
          const imgsz = Number(imgszRaw);
          if (!Number.isInteger(imgsz) || imgsz < 32 || imgsz > 4096) { toast('Image size must be a whole number from 32 to 4096.', 'bad'); return; }
          if (imgsz !== g.tracking_imgsz) body.tracking_imgsz = imgsz;
        }
        if (ballConfRaw === '') {
          if (g.tracking_ball_conf != null) body.tracking_ball_conf = '';
        } else {
          const ballConf = Number(ballConfRaw);
          if (!Number.isFinite(ballConf) || ballConf <= 0 || ballConf > 1) { toast('Ball confidence must be greater than 0 and at most 1.', 'bad'); return; }
          if (ballConf !== g.tracking_ball_conf) body.tracking_ball_conf = ballConf;
        }
        if (!Object.keys(body).length) { toast('Tracking settings unchanged'); return; }
        const gid = state.gameId;
        const seq = runtime.renderSeq;
        const updated = await api('/games/' + gid, { method: 'PATCH', body: JSON.stringify(body) });
        applyGameResponse(gid, seq, updated);
        toast('Tracking settings saved', 'ok');
        paint();
      } else if (kind === 'edit-event') {
        const id = Number(form.dataset.id);
        const ev = eventById(id);
        if (!ev) { toast('That call no longer exists.', 'bad'); return; }
        const start = parseClock(fd.get('start_s'));
        if (!Number.isFinite(start)) { toast('Enter the time as seconds or m:ss.', 'bad'); return; }
        const body: { start_s: number; player_id: number | null; payload?: { made: boolean; points?: number; x?: number | null; y?: number | null } } = { start_s: start, player_id: fd.get('player_id') ? Number(fd.get('player_id')) : null };
        if (ev.type === 'shot' || ev.type === 'free_throw') {
          const payload: { made: boolean; points?: number; x?: number | null; y?: number | null } = { made: String(fd.get('made')) === 'true' };
          if (ev.type === 'shot') {
            payload.points = Number(fd.get('points'));
            const xs = String(fd.get('x') || '').trim(), ys = String(fd.get('y') || '').trim();
            const x = xs === '' ? null : Number(xs), y = ys === '' ? null : Number(ys);
            if ((x !== null && !Number.isFinite(x)) || (y !== null && !Number.isFinite(y)) || (x === null) !== (y === null)) {
              toast('Give both court x and y as numbers, or leave both empty.', 'bad');
              return;
            }
            payload.x = x; payload.y = y;
          }
          body.payload = payload;
        }
        const res = await reviewWrite('/events/' + id, { method: 'PATCH', body: JSON.stringify(body) });
        if (!res.current) return;
        state.editId = null;
        toast('Call updated', 'ok');
        paint();
      } else if (kind === 'add-call') {
        const sel = String(fd.get('kind') || '');
        const playerId = Number(fd.get('player_id'));
        const start = parseClock(fd.get('start_s'));
        if (!Number.isFinite(start)) { toast('Enter the time as seconds or m:ss.', 'bad'); return; }
        const def = manualCallDef(sel);
        if (!def) return;
        const { event: created, current } = await reviewWrite('/games/' + state.gameId + '/events', { method: 'POST', body: JSON.stringify({ type: def.type, start_s: start, player_id: playerId, payload: def.payload }) });
        if (!current) return;
        state.manualOpen = false;
        toast('Added ' + eventLabel(created) + ' by hand', 'ok', { label: 'Undo', act: 'delete-event', id: created.id });
        paint();
      } else if (kind === 'split-segment') {
        const id = Number(form.dataset.id);
        const key = 'split:' + id;
        if (state.inflight[key]) return;
        const at = parseClock(fd.get('at_s'));
        if (!Number.isFinite(at)) { toast('Enter the split time as seconds or m:ss.', 'bad'); return; }
        if (!window.confirm('Split this segment at ' + fmtTimeExact(at) + '? Segments cannot be merged back in the UI.')) return;
        state.inflight[key] = true;
        const btn = form.querySelector<HTMLButtonElement>('button[type="submit"]');
        const input = form.querySelector<HTMLInputElement>('input[name="at_s"]');
        if (btn) btn.disabled = true;
        if (input) input.disabled = true;
        try {
          const res = await api('/segments/' + id + '/split', { method: 'POST', body: JSON.stringify({ at_s: at }) });
          const applied = await applyIdentityPatch(() => {
            const parts = res && res.segments;
            if (!Array.isArray(parts) || parts.length !== 2) return false;
            const trackId = parts[0] && parts[0].track_id;
            if (trackId == null || !parts.every((p: HS.Segment) => p && p.id != null && p.track_id === trackId)) return false;
            const tr = state.tracks.find((t) => t.id === trackId);
            if (!tr || !Array.isArray(tr.segments)) return false;
            for (const part of parts as HS.Segment[]) {
              const i = tr.segments.findIndex((s) => s.id === part.id);
              if (i >= 0) tr.segments[i] = part;
              else tr.segments.push(part);
            }
            tr.segments.sort((a, b) => a.start_s - b.start_s || a.id - b.id);
            return true;
          });
          if (!applied) await refreshIdentity();
          delete state.inflight[key];
          toast('Segment split at ' + fmtTimeExact(at), 'ok');
          paint();
        } catch (err) {
          delete state.inflight[key];
          if (btn) btn.disabled = false;
          if (input) input.disabled = false;
          toast(err.message || 'Could not split the segment', 'bad');
        }
        return;
      }
    } catch (err) { toast(err.message || 'Something went wrong', 'bad'); }
  }
}
