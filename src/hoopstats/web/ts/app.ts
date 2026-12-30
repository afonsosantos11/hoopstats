/* HoopStats web UI — browser listeners and startup. */
'use strict';

namespace HSApp {
  document.addEventListener('submit', submitHandler);

  function lazyRosterTarget(e: Event): HTMLSelectElement | null {
    const target = e.target as HTMLElement | null;
    return target && target.closest ? target.closest<HTMLSelectElement>('select[data-lazy-roster]') : null;
  }
  function lazyJumpTarget(e: Event): HTMLSelectElement | null {
    const target = e.target as HTMLElement | null;
    return target && target.closest ? target.closest<HTMLSelectElement>('select[data-lazy-jump]') : null;
  }
  function lazyPresetTarget(e: Event): HTMLSelectElement | null {
    const target = e.target as HTMLElement | null;
    return target && target.closest ? target.closest<HTMLSelectElement>('select[data-lazy-preset]') : null;
  }
  function hydrateLazyRoster(e: Event): void {
    const el = lazyRosterTarget(e);
    if (el) hydrateRosterSelect(el);
  }
  function hydrateLazyJump(e: Event): void {
    const el = lazyJumpTarget(e);
    if (el) hydrateJumpSelect(el);
  }
  function hydrateLazyPreset(e: Event): void {
    const el = lazyPresetTarget(e);
    if (el) hydratePresetSelect(el);
  }
  for (const type of ['pointerdown', 'mousedown', 'touchstart', 'focus', 'focusin']) {
    document.addEventListener(type, hydrateLazyRoster, true);
    document.addEventListener(type, hydrateLazyJump, true);
    document.addEventListener(type, hydrateLazyPreset, true);
  }
  document.addEventListener('keydown', (e) => {
    const key = e.key;
    const opensSelect = key.length === 1 || key === 'ArrowDown' || key === 'ArrowUp' || key === 'Enter' || key === 'Home' || key === 'End' || key === 'PageUp' || key === 'PageDown' || key === 'F4';
    if (!opensSelect) return;
    const roster = lazyRosterTarget(e);
    if (roster) { hydrateRosterSelect(roster); return; }
    const jump = lazyJumpTarget(e);
    if (jump) { hydrateJumpSelect(jump); return; }
    const preset = lazyPresetTarget(e);
    if (preset) hydratePresetSelect(preset);
  }, true);

  document.addEventListener('click', async (e) => {
    const el = (e.target as Element).closest<HTMLElement>('[data-act]');
    if (!el) return;
    const act = el.dataset.act;
    if (act === 'select-call') {
      state.selectedId = Number(el.dataset.id);
      paintSelection();
    } else if (act === 'clear-filters') {
      state.filters = { period: '', group: 'all', team: '', confidence: 'all', player: 'all' };
      state.batchIds = [];
      paint();
    } else if (act === 'bulk-reject') {
      await bulkRejectLowConfidence();
    } else if (act === 'use-suggestion') {
      await assignTrackPlayer(Number(el.dataset.track), el.dataset.player || '');
    } else if (act === 'decide') {
      await decide(el.dataset.decision);
    } else if (act === 'toggle-batch') {
      toggleBatch(Number(el.dataset.id));
      paint();
    } else if (act === 'batch-confirm') {
      await decideBatch('confirm');
    } else if (act === 'batch-reject') {
      await decideBatch('reject');
    } else if (act === 'batch-clear') {
      state.batchIds = [];
      paint();
    } else if (act === 'undo-last') {
      await undoLast();
    } else if (act === 'undo-step') {
      await undoLast(Number(el.dataset.id));
    } else if (act === 'undo-event') {
      await undoEvent(Number(el.dataset.id));
    } else if (act === 'delete-event') {
      await deleteEvent(Number(el.dataset.id), el.dataset.confirm === '1');
    } else if (act === 'toggle-decided') {
      state.showAllDecided = !state.showAllDecided;
      if (state.showAllDecided) state.decidedLimit = REVIEW_LIST_PAGE_SIZE;
      paintReviewPanels(['decided']);
    } else if (act === 'show-more-decided') {
      state.decidedLimit = Math.max(REVIEW_LIST_PAGE_SIZE, state.decidedLimit || REVIEW_LIST_PAGE_SIZE) + REVIEW_LIST_PAGE_SIZE;
      paintReviewPanels(['decided']);
    } else if (act === 'toggle-manual') {
      state.manualShow = !state.manualShow;
      if (state.manualShow) state.manualLimit = REVIEW_LIST_PAGE_SIZE;
      paintReviewPanels(['manual']);
    } else if (act === 'show-more-manual') {
      state.manualLimit = Math.max(REVIEW_LIST_PAGE_SIZE, state.manualLimit || REVIEW_LIST_PAGE_SIZE) + REVIEW_LIST_PAGE_SIZE;
      paintReviewPanels(['manual']);
    } else if (act === 'edit-event') {
      state.editId = Number(el.dataset.id); state.manualOpen = false;
      paintReviewPanels(['addcall', 'edit']);
    } else if (act === 'edit-close') {
      state.editId = null;
      paintReviewPanels(['edit']);
    } else if (act === 'manual') {
      await addManual(el.dataset.kind);
    } else if (act === 'manual-toggle') {
      state.manualOpen = !state.manualOpen; state.editId = null;
      paintReviewPanels(['addcall', 'edit']);
    } else if (act === 'presets-toggle') {
      state.presetsShowAll = !state.presetsShowAll;
      paintCalibrationCard();
    } else if (act === 'delete-game') {
      await deleteGame(Number(el.dataset.id));
    } else if (act === 'delete-team') {
      await deleteTeam(Number(el.dataset.id));
    } else if (act === 'delete-player') {
      await deletePlayer(Number(el.dataset.id));
    } else if (act === 'edit-player') {
      const id = Number(el.dataset.id);
      const prev = state.rosterEditId;
      state.rosterEditId = id;
      if (prev != null && prev !== id) paintGamesPlayerEditor(prev);
      paintGamesPlayerEditor(id);
    } else if (act === 'edit-player-cancel') {
      const id = state.rosterEditId;
      state.rosterEditId = null;
      if (id != null) paintGamesPlayerEditor(id);
      else paint();
    } else if (act === 'roster-toggle') {
      toggleTeamRoster(Number(el.dataset.team));
    } else if (act === 'games-show-more') {
      showMoreGames();
    } else if (act === 'delete-preset') {
      await deletePreset(Number(el.dataset.id));
    } else if (act === 'cal-open') {
      openCal('corners');
    } else if (act === 'cal-open-custom') {
      openCal('custom');
    } else if (act === 'cal-close') {
      closeCal();
      paintCalibrationEditor();
    } else if (act === 'cal-retake') {
      const mode = state.cal.mode;
      state.cal = blankCal(true, mode);
      paintCalibrationEditor();
    } else if (act === 'cal-capture') {
      const v = $<HTMLVideoElement>('.dd-calvid');
      if (!v || !v.videoWidth) { toast('Wait for the video to load (or press play briefly), then capture again.', 'bad'); return; }
      const cv = document.createElement('canvas');
      cv.width = v.videoWidth; cv.height = v.videoHeight;
      try { cv.getContext('2d')!.drawImage(v, 0, 0); } catch (err) { toast('Could not read this frame from the video.', 'bad'); return; }
      const c = state.cal;
      c.dataUrl = cv.toDataURL('image/jpeg', 0.86);
      c.width = v.videoWidth; c.height = v.videoHeight;
      c.clicks = []; c.points = []; c.landmarkId = '';
      c.preview = null; c.previewError = null; c.previewLoading = false; c.previewSeq++;
      paintCalibrationEditor();
    } else if (act === 'cal-click') {
      const c = state.cal;
      const img = el.querySelector<HTMLImageElement>('img');
      if (!c.open || !img) return;
      if (c.mode === 'corners' && c.clicks.length >= 4) return;
      const r = img.getBoundingClientRect();
      const u = ((e.clientX - r.left) / r.width) * c.width;
      const v = ((e.clientY - r.top) / r.height) * c.height;
      if (u < 0 || v < 0 || u > c.width || v > c.height) return;
      if (c.mode === 'custom') { addCustomCalPoint(u, v); return; }
      c.clicks.push({ u, v });
      paintCalibrationIncremental();
    } else if (act === 'cal-undo') {
      const c = state.cal;
      if (c.mode === 'custom') {
        const removed = c.points.pop();
        if (removed) c.landmarkId = removed.landmarkId;
        void requestCalPreview();
      } else {
        if (c.clicks.length) c.clicks.pop();
        paintCalibrationIncremental();
      }
    } else if (act === 'cal-save') {
      await saveManualCalibration();
    } else if (act === 'identity-scope') {
      state.identityCalledOnly = !state.identityCalledOnly;
      state.identityPage = 0;
      await refreshIdentity();
      paint();
    } else if (act === 'identity-oncourt') {
      state.identityOnCourtOnly = !state.identityOnCourtOnly;
      state.identityPage = 0;
      await refreshIdentity();
      paint();
    } else if (act === 'identity-prev') {
      if (state.identityPage > 0) { state.identityPage -= 1; await refreshIdentity(); paint(); }
    } else if (act === 'identity-next') {
      if ((state.identityPage + 1) * IDENTITY_PAGE_SIZE < state.identityTotal) { state.identityPage += 1; await refreshIdentity(); paint(); }
    } else if (act === 'segments-toggle') {
      const trackId = Number(el.dataset.track);
      if (trackId) { state.segmentsExpanded[trackId] = !state.segmentsExpanded[trackId]; paint(); }
    } else if (act === 'stats-toggle') {
      const teamId = Number(el.dataset.team);
      if (teamId) { state.statsExpanded[teamId] = !state.statsExpanded[teamId]; paint(); }
    } else if (act === 'new-game-toggle') {
      state.gamesFormOpen = !state.gamesFormOpen;
      paintGamesFormState();
    } else if (act === 'swap-teams') {
      await swapTeams();
    } else if (act === 'analysis-start') {
      await startAnalysis(false);
    } else if (act === 'analysis-restart') {
      await startAnalysis(true);
    } else if (act === 'period-add') {
      const wrap = el.closest('form')!.querySelector('.dd-periods')!;
      const rows = wrap.querySelectorAll('.dd-prow');
      const lastEnd = rows.length ? parseClock(rows[rows.length - 1].querySelector<HTMLInputElement>('[data-p="end"]')!.value) : Number.NaN;
      const start = Number.isFinite(lastEnd) ? lastEnd : rows.length * 600;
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
    const el = (e.target as Element).closest<HTMLSelectElement>('[data-change]');
    if (!el) return;
    const kind = el.dataset.change;
    if (kind === 'assign-player') await assignPlayer(el.value);
    else if (kind === 'track-player') await assignTrackPlayer(Number(el.dataset.track), el.value);
    else if (kind === 'segment-player') await assignSegment(el.dataset.segment, el.value);
    else if (kind === 'filter-period') { state.filters.period = el.value; state.batchIds = []; paint(); }
    else if (kind === 'filter-group') { state.filters.group = el.value; state.batchIds = []; paint(); }
    else if (kind === 'filter-team') { state.filters.team = el.value; state.batchIds = []; paint(); }
    else if (kind === 'filter-player') { state.filters.player = el.value; state.batchIds = []; paint(); }
    else if (kind === 'filter-confidence') { state.filters.confidence = el.value; state.batchIds = []; paint(); }
    else if (kind === 'jump-call') { if (el.hasAttribute('data-lazy-jump')) hydrateJumpSelect(el); state.selectedId = Number(el.value); paintSelection(); }
    else if (kind === 'cal-landmark') { state.cal.landmarkId = el.value; }
    else if (kind === 'track-team') await setTrackTeam(Number(el.dataset.track), el.value === '' ? null : Number(el.value));
    else if (kind === 'event-made') await updateCallResult(Number(el.dataset.event), 'made', el.value);
    else if (kind === 'event-points') await updateCallResult(Number(el.dataset.event), 'points', el.value);
    else if (kind === 'event-team') await updateCallTeam(Number(el.dataset.event), el.value);
  });

  document.addEventListener('keydown', (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const target = e.target as HTMLElement | null;
    const calStage = target && target.closest ? target.closest<HTMLElement>('[data-act="cal-click"]') : null;
    if (calStage) {
      const c = state.cal;
      if (!c.open || !c.width || !c.height) return;
      const step = e.shiftKey ? 0.05 : 0.01;
      const cursor = c.cursor || { u: 0.5, v: 0.5 };
      const key = e.key;
      if (key === 'ArrowLeft' || key === 'ArrowRight' || key === 'ArrowUp' || key === 'ArrowDown') {
        e.preventDefault();
        if (key === 'ArrowLeft') cursor.u = Math.max(0, cursor.u - step);
        else if (key === 'ArrowRight') cursor.u = Math.min(1, cursor.u + step);
        else if (key === 'ArrowUp') cursor.v = Math.max(0, cursor.v - step);
        else cursor.v = Math.min(1, cursor.v + step);
        c.cursor = cursor;
        paintCalibrationIncremental();
        return;
      }
      if (key === 'Enter' || key === ' ') {
        e.preventDefault();
        c.cursor = cursor;
        if (c.mode === 'custom') { addCustomCalPoint(cursor.u * c.width, cursor.v * c.height); return; }
        if (c.clicks.length >= 4) return;
        c.clicks.push({ u: cursor.u * c.width, v: cursor.v * c.height });
        paintCalibrationIncremental();
        return;
      }
      return;
    }
    const tag = (target && target.tagName) || '';
    const onCallControl = !!(target && target.matches &&
      target.matches('select[data-change="filter-period"], select[data-change="filter-group"], select[data-change="filter-team"], select[data-change="filter-player"], select[data-change="filter-confidence"], select[data-change="jump-call"]'));
    if (tag === 'INPUT' || tag === 'TEXTAREA' || (tag === 'SELECT' && !onCallControl) || (target && target.isContentEditable)) return;
    if (state.view !== 'review' || !state.gameId) return;
    const key = e.key;
    if (onCallControl && /^[cCrRzZ]$/.test(key)) return;
    if (key === 'z' || key === 'Z') {
      e.preventDefault();
      void undoLast();
      return;
    }
    if (!filteredQueue().length) return;
    if (key === 'c' || key === 'C') { e.preventDefault(); void decide('confirm'); }
    else if (key === 'r' || key === 'R') { e.preventDefault(); void decide('reject'); }
    else if (key === 'n' || key === 'N' || key === 'p' || key === 'P') {
      e.preventDefault();
      const q = filteredQueue(); if (!q.length) return;
      const cur = currentPending(); const i = q.findIndex((x) => x.id === cur!.id);
      const next = key.toLowerCase() === 'n' ? (i + 1) % q.length : (i - 1 + q.length) % q.length;
      state.selectedId = q[next].id;
      paintSelection();
    }
  });

  window.addEventListener('hashchange', () => { void render(); });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      clearTimeout(runtime.pollTimer!);
      runtime.pollTimer = null;
      return;
    }
    afterPaint();
    flushReviewRefreshPending();
  });
  window.addEventListener('online', () => { flushReviewRefreshPending(); });

  window.addEventListener('DOMContentLoaded', () => {
    const skip = document.querySelector('.skip-link');
    if (skip) skip.addEventListener('click', (e) => { e.preventDefault(); const m = document.getElementById('main'); if (m) m.focus(); });
    void render();
  });
}
