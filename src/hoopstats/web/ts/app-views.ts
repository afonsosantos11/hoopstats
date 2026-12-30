/* HoopStats web UI — view rendering (shell, review, stats, setup, games). */
'use strict';

namespace HSApp {
  export function parseHash(): { gameId: number | null; view: View } | null {
    const h = String(location.hash || '').replace(/^#/, '');
    const m = /^\/g\/(\d+)\/(review|stats|setup)$/.exec(h);
    if (m) return { gameId: Number(m[1]), view: m[2] as View };
    if (h === '/games') return { gameId: null, view: 'games' };
    return null;
  }

  function teamAbbr(name: string): string {
    return name.replace(/[^A-Za-z0-9]/g, '').slice(0, 3).toUpperCase() || 'TM';
  }

  // ---------- shell ----------
  export const NAV: [View, string, string][] = [
    ['review', 'Review', 'film'],
    ['stats', 'Stats', 'chart'],
    ['setup', 'Setup', 'sliders'],
    ['games', 'Games', 'list'],
  ];
  export function navHref(view: View, gid: number | null): string {
    if (view === 'games') return '#/games';
    return gid ? '#/g/' + gid + '/' + view : '#/games';
  }
  export function shell(view: View, content: string): string {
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
  export function filterBar(cur: HS.Event | null, visible?: HS.Event[]): string {
    const g = currentGame();
    if (!g) return '';
    const f = state.filters;
    const periods: string[] = [];
    for (const p of (g.periods || [])) if (p && p.label && !periods.includes(p.label)) periods.push(p.label);
    for (const q of state.queue) if (q.period && !periods.includes(q.period)) periods.push(q.period);
    const periodOpts = '<option value="">All periods</option>' + periods.map((label) =>
      '<option value="' + esc(label) + '"' + (f.period === label ? ' selected' : '') + '>' + esc(label) + '</option>').join('');
    const groups: [string, string][] = [['all', 'All'], ['shots', 'Shots'], ['free_throws', 'Free throws'], ['boards_ast', 'Rebounds+Assists'], ['other', 'Other']];
    const groupOpts = groups.map(([v, l]) => '<option value="' + v + '"' + (f.group === v ? ' selected' : '') + '>' + l + '</option>').join('');
    const conf = f.confidence || 'all';
    const confBands: [string, string][] = [['all', 'All'], ['low', 'Below line'], ['high', 'At/above line']];
    const confOpts = confBands.map(([v, l]) => '<option value="' + v + '"' + (conf === v ? ' selected' : '') + '>' + l + '</option>').join('');
    const player = f.player || 'all';
    const playerBands: [string, string][] = [['all', 'All'], ['needs', 'Needs player'], ['has', 'Has player']];
    const playerOpts = playerBands.map(([v, l]) => '<option value="' + v + '"' + (player === v ? ' selected' : '') + '>' + l + '</option>').join('');
    const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
    const teamOpts = '<option value="">All</option>' + [home, away].filter(Boolean).map((t) =>
      '<option value="' + t!.id + '"' + (String(f.team) === String(t!.id) ? ' selected' : '') + '>' + esc(t!.name) + '</option>').join('');
    const list = visible || filteredQueue();
    const lazyJump = list.length > QUEUE_WINDOW_THRESHOLD;
    const jump = list.length ? '<label class="dd-jump"><span>Jump to call</span><select class="dd-select" data-change="jump-call" data-focus-key="jump-call" aria-label="Jump to call"' + (lazyJump ? ' data-lazy-jump="1"' : '') + '>' +
      (lazyJump ? jumpOptionHtml(cur || list[0], true) : jumpOptionsHtml(list, cur ? cur.id : null)) + '</select></label>' : '';
    const bulkCount = bulkRejectCandidates(list, state.thresholds, f.group === 'free_throws').length;
    const bulkBusy = !!state.inflight.bulkReject;
    const bulk = bulkCount ? '<button type="button" class="dd-btn line small dd-bulkreject" data-act="bulk-reject"' + (bulkBusy ? ' disabled' : '') + ' aria-label="Scratch ' + bulkCount + ' filtered calls below their confidence threshold">' +
      (bulkBusy ? 'Scratching…' : 'Scratch ' + bulkCount + ' low-conf') + '</button>' : '';
    return '<div class="dd-filters" role="group" aria-label="Filter pending calls">' +
      '<label class="dd-filter"><span>Period</span><select class="dd-select" data-change="filter-period" data-focus-key="filter-period" aria-label="Filter by period">' + periodOpts + '</select></label>' +
      '<label class="dd-filter"><span>Type</span><select class="dd-select" data-change="filter-group" data-focus-key="filter-group" aria-label="Filter by call type">' + groupOpts + '</select></label>' +
      '<label class="dd-filter"><span>Team</span><select class="dd-select" data-change="filter-team" data-focus-key="filter-team" aria-label="Filter by team">' + teamOpts + '</select></label>' +
      '<label class="dd-filter"><span>Player</span><select class="dd-select" data-change="filter-player" data-focus-key="filter-player" aria-label="Filter by player status">' + playerOpts + '</select></label>' +
      '<label class="dd-filter"><span>Confidence</span><select class="dd-select" data-change="filter-confidence" data-focus-key="filter-confidence" aria-label="Filter by confidence">' + confOpts + '</select></label>' +
      bulk + jump + '</div>';
  }

  export interface QueueParts { info: string; queue: string; window: QueueWindow; }
  function queueCardHtml(q: HS.Event, on: boolean, picked: boolean): string {
    const p = playerInfo(q.player_id);
    const who = p ? p.name : teamName(eventTeamId(q));
    const clock = fmtTime(q.start_s);
    const conf = typeof q.confidence === 'number' ? '<b>' + q.confidence.toFixed(2) + '</b>' : '';
    const label = eventLabel(q);
    return '<div class="dd-qitem' + (picked ? ' picked' : '') + '">' +
      '<button type="button" class="dd-qpick" data-act="toggle-batch" data-id="' + q.id + '" data-focus-key="batch-pick-' + q.id + '" aria-pressed="' + (picked ? 'true' : 'false') + '" aria-label="' + (picked ? 'Deselect ' : 'Select ') + esc(label) + ' at ' + clock + ' for batch action">' + (picked ? icon('check') : '') + '</button>' +
      '<button type="button" class="dd-qcard' + (on ? ' on' : '') + '" data-act="select-call" data-id="' + q.id + '"' + (on ? ' aria-current="true"' : '') + '>' +
      '<span class="dd-qtop"><span>' + clock + '</span>' + conf + '</span>' +
      '<b>' + esc(label) + '</b><small>' + esc(who) + '</small></button></div>';
  }
  export function queueParts(list: HS.Event[], cur: HS.Event | null): QueueParts {
    if (!list.length) return { info: '', queue: '', window: { start: 0, end: 0, total: 0, windowed: false } };
    const w = queueWindowRange(list, cur);
    const picked = new Set(batchEvents(list).map((e) => e.id));
    const cards = list.slice(w.start, w.end).map((q) => queueCardHtml(q, !!(cur && q.id === cur.id), picked.has(q.id))).join('');
    const info = w.windowed ? '<p class="dd-queueinfo" role="status">Showing calls ' + (w.start + 1) + '–' + w.end + ' of ' + w.total + '. Use N/P or Jump to call to reach the rest.</p>' : '';
    const attrs = w.windowed ? ' data-window-start="' + w.start + '" data-window-end="' + w.end + '"' : '';
    return { info, queue: '<div class="dd-queue" aria-label="Open calls"' + attrs + '>' + cards + '</div>', window: w };
  }
  export function batchBar(visible?: HS.Event[]): string {
    const list = visible || filteredQueue();
    const selected = list.length ? batchEvents(list) : [];
    const count = selected.length;
    const undoCount = (state.undoSteps || []).length;
    if (!list.length && !undoCount) return '';
    const actions = count
      ? '<span class="dd-batchcount" role="status">' + count + ' selected</span>' +
        '<button type="button" class="dd-btn ink small" data-act="batch-confirm">' + icon('check') + 'Confirm selected</button>' +
        '<button type="button" class="dd-btn line small" data-act="batch-reject">' + icon('x') + 'Scratch selected</button>' +
        '<button type="button" class="dd-btn line small" data-act="batch-clear">Clear</button>'
      : (list.length ? '<span class="dd-batchhint">Select calls to confirm or scratch them together.</span>' : '');
    const undo = undoCount
      ? '<button type="button" class="dd-btn line small dd-batchundo" data-act="undo-last" aria-label="Undo last decision' + (undoCount > 1 ? ' (' + undoCount + ' steps in history)' : '') + '">Undo last' + (undoCount > 1 ? ' (' + undoCount + ')' : '') + '</button>'
      : '';
    return '<div class="dd-batch" role="group" aria-label="Batch actions">' + actions + undo + '</div>';
  }
  export function queueRow(cur: HS.Event | null, visible?: HS.Event[]): string {
    const parts = queueParts(visible || filteredQueue(), cur);
    return parts.info + parts.queue;
  }

  export interface ReviewEvidenceModel {
    head: string;
    why: string;
    shotTitle: string;
    shotCap: string;
    chartLabel: string;
    focus: HS.CourtFocus | null;
    adjust: string;
    identity: string;
    add: string;
    gauge: string;
  }

  function reviewEvidenceModel(cur: HS.Event, visible?: HS.Event[]): ReviewEvidenceModel {
    const g = currentGame()!;
    const p = playerInfo(cur.player_id);
    const conf = typeof cur.confidence === 'number' ? cur.confidence : null;
    const threshold = conf != null ? Number(state.thresholds[cur.type] != null ? state.thresholds[cur.type] : 0.85) : null;
    const below = conf != null && threshold != null && conf < threshold;
    const focus = focusFor(cur);
    const facts: string[] = [];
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
        (below ? ', below the ' + threshold!.toFixed(2) + ' auto line for ' + esc(cur.type.replace('_', ' ')) + ' calls.' : '. It is still open' + (cur.player_id == null ? ' because no player is resolved yet.' : '.'));
    } else {
      note = 'Waiting in the review queue.';
    }
    const factsHtml = facts.map((f) => '<li>' + icon('check') + '<span>' + esc(f) + '</span></li>').join('');

    const list = visible || filteredQueue();
    const idx = list.findIndex((q) => q.id === cur.id) + 1;
    let gauge = '';
    if (conf != null) {
      const pctV = Math.round(conf * 100), th = Math.round(threshold! * 100), gap = Math.max(0, th - pctV);
      gauge = '<div class="dd-gaugebox">' +
        '<div class="dd-gaugelabels"><span class="dd-gaugelabel">Confidence</span><b>' + conf.toFixed(2) + '</b><span class="dd-gaugesub">' + (below ? 'below the ' + threshold!.toFixed(2) + ' auto line' : 'at or above the ' + threshold!.toFixed(2) + ' auto line') + '</span></div>' +
        '<div class="dd-gauge" role="img" aria-label="Confidence ' + conf.toFixed(2) + ' out of 1. Auto-confirm line at ' + threshold!.toFixed(2) + '">' +
          '<div class="dd-gaugetrack">' +
            '<span class="dd-gaugefill" style="width:' + pctV + '%"></span>' +
            (gap > 0 ? '<span class="dd-gaugegap" style="left:' + pctV + '%;width:' + gap + '%"></span>' : '') +
            '<span class="dd-gaugeneedle" style="left:' + th + '%"></span>' +
          '</div>' +
          '<span class="dd-gaugemark" style="left:' + th + '%">auto ' + threshold!.toFixed(2) + '</span>' +
        '</div></div>';
    }

    let adjust = '';
    if (cur.status === 'pending') {
      const payload = cur.payload || {};
      const homeT = gameSideTeam(g, 'home'), awayT = gameSideTeam(g, 'away');
      const currentTeam = eventTeamId(cur);
      const teamSel = '<label class="dd-field"><span>Team</span><select class="dd-select" data-change="event-team" data-event="' + cur.id + '" aria-label="Team for this call">' +
        '<option value=""' + (currentTeam == null ? ' selected' : '') + '>Team unknown</option>' +
        [homeT, awayT].filter(Boolean).map((t) => '<option value="' + t!.id + '"' + (currentTeam === t!.id ? ' selected' : '') + '>' + esc(t!.name) + '</option>').join('') + '</select></label>';
      let resultFields = '';
      if (cur.type === 'shot') {
        resultFields = '<label class="dd-field"><span>Result</span><select class="dd-select" data-change="event-made" data-event="' + cur.id + '" aria-label="Shot result">' +
          '<option value="true"' + (payload.made ? ' selected' : '') + '>Made</option><option value="false"' + (!payload.made ? ' selected' : '') + '>Missed</option></select></label>' +
          '<label class="dd-field"><span>Points</span><select class="dd-select" data-change="event-points" data-event="' + cur.id + '" aria-label="Shot points">' +
          '<option value="2"' + (payload.points === 2 ? ' selected' : '') + '>2</option><option value="3"' + (payload.points === 3 ? ' selected' : '') + '>3</option></select></label>';
      } else if (cur.type === 'free_throw') {
        resultFields = '<label class="dd-field"><span>Result</span><select class="dd-select" data-change="event-made" data-event="' + cur.id + '" aria-label="Free throw result">' +
          '<option value="true"' + (payload.made ? ' selected' : '') + '>Made</option><option value="false"' + (!payload.made ? ' selected' : '') + '>Missed</option></select></label>';
      }
      adjust = '<div class="dd-sidesec"><div class="dd-sechead"><h3>Fix before posting</h3><span>Quick correction</span></div>' +
        '<div class="dd-formrow">' + teamSel + resultFields + '</div></div>';
    }
    const identity = cur.player_id == null
      ? '<div class="dd-sidesec"><div class="dd-sechead"><h3>Who is this?</h3><span>Auto call without a player</span></div>' +
          '<div class="dd-identity"><select class="dd-select" data-change="assign-player" data-lazy-roster="1" aria-label="Assign a player to this call">' + lazyRosterOptions('Assign player…', null) + '</select>' +
          '<small>Assigning the track segment resolves this call and every other auto call on the same stretch of video.</small></div></div>'
      : '<div class="dd-sidesec"><div class="dd-sechead"><h3>Identity</h3><span>Resolved automatically</span></div>' +
          '<div class="dd-identity"><small>Tracked as <strong>' + esc(p ? p.name : 'player #' + cur.player_id) + '</strong>' + (cur.track_id != null ? ' on track #' + cur.track_id : '') + '. Change it on the Setup screen.</small></div></div>';

    const manualHere = (state.events || []).filter((e) => e.source === 'manual' && Math.abs(e.start_s - cur.start_s) < 0.01 &&
      (cur.player_id != null ? e.player_id === cur.player_id : (e.team_id != null && eventTeamId(cur) != null && e.team_id === eventTeamId(cur))));
    const logged = manualHere.length ? '<div class="dd-logged">' + manualHere.map((e) =>
      '<span class="dd-manualtag">' + esc(eventLabel(e)) + '<button type="button" data-act="delete-event" data-confirm="1" data-id="' + e.id + '" aria-label="Remove manual ' + esc(eventLabel(e)) + '">×</button></span>').join('') + '</div>' : '';
    const manualKinds: [string, string][] = [['ft_made', 'FT made'], ['ft_miss', 'FT miss'], ['rebound', 'Rebound'], ['steal', 'Steal'], ['block', 'Block'], ['turnover', 'Turnover'], ['foul', 'Foul']];
    const canManual = !!p || (eventTeamId(cur) != null);
    const tags = manualKinds.map(([k, label]) =>
      '<button type="button" class="dd-tag" data-act="manual" data-kind="' + k + '"' + (canManual ? '' : ' disabled') + ' aria-label="Add ' + esc(label) + (p ? ' for ' + esc(p.name) : '') + '">' + esc(label) + '<span aria-hidden="true">+</span></button>').join('');

    const head = '<div class="dd-sidehead"><h2><i class="dd-sdot" aria-hidden="true"></i>Details</h2><span>Call ' + idx + ' of ' + list.length + '</span></div>';
    const why = '<div class="dd-sidesec"><div class="dd-sechead"><h3>Why it surfaced</h3><span>' + (cur.detector ? esc(cur.detector + (cur.detector_version ? ' v' + cur.detector_version : '')) : 'review queue') + '</span></div>' +
      '<ul class="dd-facts">' + factsHtml + '</ul><p class="dd-note">' + note + '</p>' + linked + '</div>';
    const add = '<div class="dd-sidesec"><div class="dd-sechead"><h3>Add by hand' + (p ? ' <span>for ' + esc(p.name) + '</span>' : '') + '</h3></div>' +
      (canManual ? '' : '<p class="dd-note">Assign a player or team first.</p>') + logged +
      '<div class="dd-tags">' + tags + '</div></div>';

    return {
      head, why,
      shotTitle: focus ? 'Outlined spot is this release' : 'No release point',
      shotCap: focus ? 'Filled dots are makes, rings are misses. The outlined spot is where this call was projected.' : 'Confirmed shots so far. This call has no court spot.',
      chartLabel: focus ? 'Shot chart with this release outlined' : 'Shot chart of confirmed shots',
      focus, adjust, identity, add, gauge,
    };
  }

  function reviewEvidenceHtml(m: ReviewEvidenceModel): string {
    const g = currentGame()!;
    const chart = courtSVG({ shots: state.stats ? state.stats.shots : [], focus: m.focus, standard: g.court_standard, homeTeamId: g.home_team_id, label: m.chartLabel });
    return '<aside class="dd-evidence" aria-label="Call details">' + m.head + m.why +
      '<div class="dd-sidesec"><div class="dd-sechead"><h3>Shot location</h3><span>' + m.shotTitle + '</span></div>' +
        '<div class="dd-court">' + chart + '</div>' +
        '<p class="dd-courtcap">' + m.shotCap + '</p></div>' +
      m.adjust + m.identity + m.add +
    '</aside>';
  }

  export function reviewEvidence(cur: HS.Event): { side: string; gauge: string } {
    const m = reviewEvidenceModel(cur);
    return { side: reviewEvidenceHtml(m), gauge: m.gauge };
  }

  // Update the existing evidence panel in place, keeping the aside and shot-chart SVG nodes.
  export function updateReviewEvidence(side: HTMLElement, cur: HS.Event, prebuilt?: ReviewEvidenceModel): boolean {
    const m = prebuilt || reviewEvidenceModel(cur);
    const head = side.querySelector<HTMLElement>('.dd-sidehead');
    const facts = side.querySelector<HTMLElement>('.dd-facts');
    const why = facts ? facts.closest<HTMLElement>('.dd-sidesec') : null;
    const court = side.querySelector<HTMLElement>('.dd-court');
    const shot = court ? court.closest<HTMLElement>('.dd-sidesec') : null;
    const svg = court ? court.querySelector<SVGSVGElement>('.court-svg') : null;
    const identity = side.querySelector<HTMLElement>('.dd-identity');
    const add = side.querySelector<HTMLElement>('.dd-tags');
    const oldAdjust = side.querySelector<HTMLElement>('.dd-formrow');
    const adjust = oldAdjust ? oldAdjust.closest<HTMLElement>('.dd-sidesec') : null;
    const identitySec = identity ? identity.closest<HTMLElement>('.dd-sidesec') : null;
    const addSec = add ? add.closest<HTMLElement>('.dd-sidesec') : null;
    const shotTitle = shot ? shot.querySelector<HTMLElement>('.dd-sechead > span') : null;
    const courtCap = shot ? shot.querySelector<HTMLElement>('.dd-courtcap') : null;
    if (!head || !why || !court || !shot || !svg || !identitySec || !addSec || !shotTitle || !courtCap) return false;
    head.outerHTML = m.head;
    why.outerHTML = m.why;
    shotTitle.textContent = m.shotTitle;
    courtCap.textContent = m.shotCap;
    svg.setAttribute('aria-label', m.chartLabel);
    svg.querySelectorAll('.shot-focus').forEach((el) => el.remove());
    const focusHtml = courtFocusSVG(m.focus);
    if (focusHtml) svg.insertAdjacentHTML('beforeend', focusHtml);
    if (m.adjust) {
      if (adjust) adjust.outerHTML = m.adjust;
      else shot.insertAdjacentHTML('afterend', m.adjust);
    } else if (adjust) {
      adjust.remove();
    }
    identitySec.outerHTML = m.identity;
    addSec.outerHTML = m.add;
    return true;
  }

  export function reviewCallParts(cur: HS.Event, includeSide?: boolean, visible?: HS.Event[]): { meta: string; title: string; sub: string; callrow: string; side: string; clock: string; evidence: ReviewEvidenceModel } {
    const g = currentGame()!;
    const an = state.analysis;
    const anActive = an && (an.status === 'queued' || an.status === 'running');
    const anEta = anActive ? formatEta(an!.eta_s) : '';
    const list = visible || filteredQueue();
    const p = playerInfo(cur.player_id);
    const team = teamOf(eventTeamId(cur));
    const idx = list.findIndex((q) => q.id === cur.id) + 1;
    const stats: HS.Stats = state.stats || ({ pending_count: state.queue.length, teams: {} } as HS.Stats);
    const scoreHome = stats.teams && stats.teams.home ? stats.teams.home.pts : 0;
    const scoreAway = stats.teams && stats.teams.away ? stats.teams.away.pts : 0;
    const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
    const evidence = reviewEvidenceModel(cur, list);
    const title = eventLabel(cur) + (p ? ' <span>by ' + esc(p.name) + '</span>' : (team ? ' <span>· ' + esc(team.name) + '</span>' : ' <span>· player needed</span>'));
    const sub = p ? esc(team ? team.name : '') + ' · #' + esc(p.number) : (team ? esc(team.name) + ' · player unassigned' : 'Team not assigned yet');
    const clock = fmtTime(cur.start_s);
    const gclock = gameClock(cur.start_s, cur.period, g.periods);
    const gclockHtml = gclock ? '<span class="dd-metasep" aria-hidden="true"></span><span class="dd-gclock" aria-label="Game clock ' + esc(gclock) + '">' + esc(gclock) + '</span>' : '';
    const meta = '<span class="dd-metaplain"><span>' + clock + '</span>' + gclockHtml + '<span class="dd-metasep" aria-hidden="true"></span><span>Call ' + idx + ' of ' + list.length + '</span></span>' +
      (anActive ? '<span class="dd-pill warn">Analyzing' + (an!.stage ? ' · ' + esc(an!.stage) : '') + ' · ' + Math.round((an!.progress || 0) * 100) + '%' + (anEta ? ' · ' + esc(anEta) : '') + '</span>' : '') +
      '<span class="dd-metascore" aria-label="Score: ' + esc(home ? home.name : 'Home') + ' ' + scoreHome + ', ' + esc(away ? away.name : 'Away') + ' ' + scoreAway + '">' + esc(teamAbbr(home ? home.name : 'Home')) + ' <b>' + scoreHome + '</b><i>–</i><b>' + scoreAway + '</b> ' + esc(teamAbbr(away ? away.name : 'Away')) + '</span>';
    const callrow = evidence.gauge +
      '<div class="dd-actions">' +
        '<button type="button" class="dd-btn line" data-act="decide" data-decision="reject">' + icon('x') + 'Scratch</button>' +
        '<button type="button" class="dd-btn ink" data-act="decide" data-decision="confirm">' + icon('check') + 'Confirm</button>' +
      '</div>';
    return { meta, title, sub, callrow, side: includeSide === false ? '' : reviewEvidenceHtml(evidence), clock, evidence };
  }

  export function reviewView(): string {
    const g = currentGame();
    if (!g) return '<div class="dd-page"><div class="dd-empty"><h1>No game selected.</h1><p>Create a game and upload a video to start reviewing calls.</p><div class="dd-emptybtns"><a class="dd-btn ink" href="#/games">Open games</a></div></div></div>';
    const an = state.analysis;
    const anActive = an && (an.status === 'queued' || an.status === 'running');
    const anEta = anActive ? formatEta(an!.eta_s) : '';
    const anNote = anActive ? '<p class="dd-empty-note"><span class="dd-pill warn">Analyzing' + (an!.stage ? ' · ' + esc(an!.stage) : '') + ' · ' + Math.round((an!.progress || 0) * 100) + '%' + (anEta ? ' · ' + esc(anEta) : '') + '</span> New calls will appear here as the detectors finish.</p>' : '';
    const visible = filteredQueue();
    const cur = currentPending(visible);
    if (!cur) {
      if (state.queue.length) {
        return '<div class="dd-flow">' + filterBar(null, visible) + batchBar(visible) +
          '<section class="dd-empty"><h1>No calls match these filters</h1><p>Try another period, type, team, player or confidence, or clear the filters to see every pending call.</p>' +
            '<div class="dd-emptybtns"><button type="button" class="dd-btn ink" data-act="clear-filters">Clear filters</button></div>' + anNote + '</section>' +
          manualAddForm() + editPanel() + decidedList() + manualList() +
        '</div>';
      }
      return '<div class="dd-flow">' + batchBar(visible) +
        '<section class="dd-empty"><span class="dd-emptyic" aria-hidden="true">' + icon('check') + '</span>' +
          '<h1>All caught up.</h1><p>Every pending call for ' + esc(g.title) + ' has been posted or scratched, and the box score already reflects each decision.</p>' +
          '<div class="dd-emptybtns"><a class="dd-btn ink" href="#/g/' + g.id + '/stats">Open box score</a><a class="dd-btn line" href="#/g/' + g.id + '/setup">Setup</a>' +
            '<button type="button" class="dd-btn line" data-act="manual-toggle">' + icon('plus') + 'Add a call by hand</button><a class="dd-btn line" href="#/games">All games</a></div>' +
          anNote + '</section>' +
        manualAddForm() + editPanel() + decidedList() + manualList() +
      '</div>';
    }
    const parts = reviewCallParts(cur, true, visible);
    let frame;
    if (g.video_path) {
      frame = '<span class="dd-fchip">' + parts.clock + '</span>';
    } else {
      frame = '<div class="dd-novideo">' + icon('film') + '<b>No video uploaded</b><span>Upload the game film on the Setup screen to review calls against the footage.</span><a href="#/g/' + g.id + '/setup">Open Setup</a></div>';
    }
    return '<div class="dd-desk">' +
      '<div class="dd-left">' +
        '<div class="dd-meta">' + parts.meta + '</div>' +
        '<h1 class="dd-title">' + parts.title + '</h1>' +
        '<p class="dd-sub">' + parts.sub + '</p>' +
        '<div class="dd-frame"' + (g.video_path ? ' data-video-host' : '') + '>' + frame + '</div>' +
        '<div class="dd-callrow">' + parts.callrow + '</div>' +
        filterBar(cur, visible) + batchBar(visible) + queueRow(cur, visible) +
        decidedList() + manualList() +
        '<p class="dd-keys"><kbd>C</kbd> confirm · <kbd>R</kbd> reject · <kbd>N</kbd>/<kbd>P</kbd> step · <kbd>Z</kbd> undo<button type="button" class="dd-textbtn dd-addcallbtn" data-act="manual-toggle">' + icon('plus') + 'Add a call by hand</button></p>' +
        manualAddForm() + editPanel() +
      '</div>' + parts.side +
    '</div>';
  }

  // ---------- stats view ----------
  export function statsView(): string {
    const g = currentGame();
    const st = state.stats;
    if (!g || !st) return '<div class="dd-page"><h1 class="dd-sr">Stats</h1><p class="dd-emptyline">No stats yet.</p></div>';
    const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
    const homeName = home ? home.name : 'Home', awayName = away ? away.name : 'Away';
    const abbr = teamAbbr;
    const rowsFor = (teamId: number, side: HS.Side, rows: HS.PlayerStats[]): string => {
      const top = rows.reduce((m, r) => Math.max(m, r.pts), 0);
      const expanded = !!state.statsExpanded[teamId];
      const visible = expanded ? rows : rows.slice(0, STATS_TEAM_ROW_LIMIT);
      const body = visible.map((r) => '<tr>' +
        '<td><span class="dd-pl"><i class="' + side + '" aria-hidden="true">' + esc(r.number) + '</i><b>' + esc(r.name) + '</b></span></td>' +
        '<td>' + fmtMin(r.minutes) + '</td><td class="' + (r.pts === top && top > 0 ? 'lead' : '') + '">' + r.pts + '</td>' +
        '<td>' + r.fgm + '/' + r.fga + '</td><td>' + r.tpm + '/' + r.tpa + '</td><td>' + r.ftm + '/' + r.fta + '</td>' +
        '<td>' + r.reb + '</td><td>' + r.ast + '</td><td>' + r.stl + '</td><td>' + r.blk + '</td><td>' + r.tov + '</td><td>' + r.pf + '</td></tr>').join('');
      if (rows.length <= STATS_TEAM_ROW_LIMIT) return body;
      return body +
        '<tr class="dd-statsmore"><td colspan="12"><div class="dd-checkrow"><span class="dd-formnote">Showing ' + visible.length + ' of ' + rows.length + ' players</span>' +
        '<button type="button" class="dd-btn line small" data-act="stats-toggle" data-team="' + teamId + '" data-focus-key="stats-toggle-' + teamId + '" aria-expanded="' + (expanded ? 'true' : 'false') + '">' +
        (expanded ? 'Show first ' + STATS_TEAM_ROW_LIMIT : 'Show all ' + rows.length + ' players') + '</button></div></td></tr>';
    };
    const teamRow = (teamId: number, side: HS.Side): string => {
      const t = teamOf(teamId); const tot = st.teams[side];
      const rows = st.players.filter((r) => r.team_id === teamId);
      return '<tr class="dd-teamrow"><td colspan="12"><div class="dd-teamline"><span class="dd-teamtl ' + side + '"><i aria-hidden="true"></i>' + esc(t ? t.name : tot.name) + '</span>' +
        '<span class="dd-teamsum">' + tot.pts + ' pts · FG ' + tot.fgm + '/' + tot.fga + ' · REB ' + tot.reb + ' · AST ' + tot.ast + '</span></div></td></tr>' +
        (rows.length ? rowsFor(teamId, side, rows) : '<tr><td colspan="12"><span class="dd-emptyline">No players on this roster yet.</span></td></tr>');
    };
    const leader = (teamId: number, side: HS.Side): string => {
      const rows = st.players.filter((r) => r.team_id === teamId).sort((a, b) => b.pts - a.pts);
      return rows[0] && rows[0].pts > 0 ? esc(rows[0].name) + ' · ' + rows[0].pts + ' pts' : 'No confirmed scoring yet';
    };
    const spl = ([
      ['FG%', pct(st.teams.home.fgm, st.teams.home.fga), pct(st.teams.away.fgm, st.teams.away.fga), true],
      ['3PT%', pct(st.teams.home.tpm, st.teams.home.tpa), pct(st.teams.away.tpm, st.teams.away.tpa), true],
      ['Rebounds', st.teams.home.reb, st.teams.away.reb, false],
      ['Assists', st.teams.home.ast, st.teams.away.ast, false],
      ['Turnovers', st.teams.home.tov, st.teams.away.tov, false],
    ] as [string, number, number, boolean][]).map(([label, hv, av, isPct]) => {
      const max = Math.max(hv, av, 1);
      return '<div class="dd-split"><span class="dd-splitlbl">' + label + '</span><b class="dd-splitv">' + hv + (isPct ? '%' : '') + '</b>' +
        '<span class="dd-splittrack home"><i style="transform:scaleX(' + (hv / max).toFixed(3) + ')"></i></span>' +
        '<span class="dd-splittrack away"><i style="transform:scaleX(' + (av / max).toFixed(3) + ')"></i></span>' +
        '<b class="dd-splitv right">' + av + (isPct ? '%' : '') + '</b></div>';
    }).join('');
    const pend = st.pending_count || 0;
    const totalShots = st.shots.length;
    const periods = g.periods && g.periods.length ? (g.periods.length === 1 ? '1 period' : g.periods.length + ' periods') : g.court_standard + ' court';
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
  export const ANALYSIS_LABELS: Record<string, string> = { idle: 'Not started', queued: 'Queued', running: 'Running', done: 'Complete', failed: 'Failed' };
  export function analysisCard(): string {
    const g = currentGame()!;
    const a = state.analysis || ({ status: 'idle' } as HS.Analysis);
    const active = a.status === 'queued' || a.status === 'running';
    const eta = formatEta(a.eta_s);
    const cls = a.status === 'done' ? 'ok' : a.status === 'failed' ? 'bad' : active ? 'warn' : '';
    const prog = active || a.status === 'done' ? Math.max(0, Math.min(1, a.status === 'done' ? 1 : (a.progress || 0))) : 0;
    const caps = g.capabilities && Object.keys(g.capabilities).length ? g.capabilities : null;
    let capsHtml = '';
    if (caps) {
      const items: [string, string][] = [];
      if (caps.calibration) items.push(['Calibration', (caps.calibration.source || 'none') + (typeof caps.calibration.quality === 'number' ? ' · quality ' + caps.calibration.quality.toFixed(2) : '')]);
      if (typeof caps.camera_moved === 'boolean') items.push(['Camera', caps.camera_moved ? 'Moved during film — auto detectors disabled' : 'Static']);
      if (typeof caps.hoop_visible === 'boolean') items.push(['Hoops', caps.hoop_visible ? 'Visible' : 'Not detected']);
      if (caps.tracking) items.push(['Tracking', caps.tracking.player_tracks + ' player tracks · ball ' + (caps.tracking.ball_detected ? 'tracked' : 'not tracked') + (caps.tracking.far_players_small ? ' · far players small' : '')]);
      if (caps.jersey_ocr !== undefined) items.push(['Jersey OCR', caps.jersey_ocr ? 'Available' : 'Unavailable']);
      if (caps.detectors) items.push(['Detectors', Object.keys(caps.detectors).filter((k) => caps.detectors![k]).join(', ') || 'none']);
      if (caps.manual_only && caps.manual_only.length) items.push(['Manual entry', caps.manual_only.map((t) => t.replace('_', ' ')).join(', ')]);
      capsHtml = '<ul class="dd-caps">' + items.map(([k, v]) => '<li><b>' + esc(k) + '</b><span>' + esc(v) + '</span></li>').join('') + '</ul>';
    }
    const tr = caps && caps.tracking;
    let lastRun = '';
    if (tr && (tr.fps != null || tr.batch_size != null || tr.device != null || tr.model != null || tr.imgsz != null || tr.ball_conf != null)) {
      const parts = [];
      if (tr.fps != null) parts.push(tr.fps + ' fps');
      if (tr.batch_size != null) parts.push('batch ' + tr.batch_size);
      if (tr.device != null) parts.push(String(tr.device));
      if (tr.model != null) parts.push(String(tr.model) + (tr.imgsz != null ? ' @ ' + tr.imgsz + ' px' : ''));
      else if (tr.imgsz != null) parts.push(tr.imgsz + ' px');
      if (tr.ball_conf != null) parts.push('ball conf ' + Number(tr.ball_conf).toFixed(2));
      lastRun = '<p class="dd-formnote dd-lastrun">Last run: ' + esc(parts.join(' · ')) + '</p>';
    }
    let action;
    if (active) action = '<button type="button" class="dd-btn ink small" disabled>Analyzing…</button>';
    else if (!g.video_path) action = '<span class="dd-formnote">Upload a video below, then start the analysis.</span>';
    else if (a.status === 'done') action = '<button type="button" class="dd-btn line small" data-act="analysis-restart">' + icon('refresh') + 'Run analysis again</button>';
    else action = '<button type="button" class="dd-btn ink small" data-act="analysis-start">' + icon('play') + (a.status === 'failed' ? 'Retry analysis' : 'Start analysis') + '</button>';
    return '<section class="dd-card" aria-label="Video analysis">' +
      '<div class="dd-cardhead"><h2>Analysis</h2><span>' + esc(a.kind === 'redetect' ? 'Re-derive from tracking' : 'Tracking, identity, detection') + '</span></div>' +
      '<div class="dd-cardbody"><div class="dd-runstate"><span class="dd-pill ' + cls + '" data-analysis-pill>' + esc(ANALYSIS_LABELS[a.status] || a.status) + '</span>' +
        (active ? '<span class="dd-formnote" data-analysis-stage>' + esc(a.stage || 'queued') + ' · ' + Math.round((a.progress || 0) * 100) + '%' + (eta ? ' · ' + esc(eta) : '') + '</span>' : '') + '</div>' +
        (prog ? '<div class="dd-prog" data-analysis-progress role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + Math.round(prog * 100) + '"><i style="transform:scaleX(' + prog.toFixed(3) + ')"></i></div>' : '') +
        (a.error ? '<p class="dd-anaerr">' + esc(a.error) + '</p>' : '') +
      '</div>' + capsHtml + lastRun +
      '<div class="dd-cardfoot">' + action + '<span class="dd-formnote">Runs the detectors on the uploaded video and fills the review queue.</span></div>' +
    '</section>';
  }

  export function periodsDefault(): HS.Period[] {
    return [1, 2, 3, 4].map((q) => ({ label: 'Q' + q, start_s: (q - 1) * 600, end_s: q * 600 }));
  }
  export function periodRows(periods: HS.Period[]): string {
    return periods.map((p) => '<div class="dd-prow">' +
      '<input data-p="label" aria-label="Period label" placeholder="Q1" value="' + esc(p.label) + '">' +
      '<input data-p="start" aria-label="Period start time" placeholder="0:00" value="' + fmtTime(p.start_s) + '">' +
      '<input data-p="end" aria-label="Period end time" placeholder="10:00" value="' + fmtTime(p.end_s) + '">' +
      '<button type="button" class="dd-iconbtn" data-act="period-del" aria-label="Remove period">' + icon('x') + '</button></div>').join('');
  }

  export function uploadBoxHtml(up: { pct: number; name: string }): string {
    const n = Math.round(up.pct * 100);
    return '<div class="dd-upload" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + n + '" aria-label="Video upload progress">' +
      '<div class="dd-prog"><i style="transform:scaleX(' + up.pct.toFixed(3) + ')"></i></div>' +
      '<span class="dd-formnote">Uploading ' + esc(up.name) + ' · <b data-upload-pct>' + n + '%</b></span></div>';
  }
  export function uploadButtonHtml(up: { pct: number; name: string } | null, hasVideo: boolean): string {
    return icon('upload') + (up ? 'Uploading…' : hasVideo ? 'Replace video' : 'Upload video');
  }
  export function uploadFormHtml(up: { pct: number; name: string } | null, hasVideo: boolean): string {
    return '<input class="dd-file" type="file" name="file" accept="video/*" required aria-label="Video file"' + (up ? ' disabled' : '') + '>' +
      '<button class="dd-btn line small" type="submit"' + (up ? ' disabled' : '') + '>' + uploadButtonHtml(up, hasVideo) + '</button>';
  }

  export function videoCard(): string {
    const g = currentGame()!;
    const periods = g.periods && g.periods.length ? g.periods : periodsDefault();
    const fileName = g.video_path ? g.video_path.split('/').pop() : null;
    const up = state.upload;
    const stdOptions = ['FIBA', 'NBA'].map((s) => '<option value="' + s + '"' + (g.court_standard === s ? ' selected' : '') + '>' + s + (s === 'FIBA' ? ' · 28 × 15 m' : ' · 28.65 × 15.24 m') + '</option>').join('');
    const trackFps = g.tracking_fps != null ? String(g.tracking_fps) : '';
    const trackBatch = g.tracking_batch_size != null ? String(g.tracking_batch_size) : '';
    const trackDev = g.tracking_device || '';
    const trackModel = g.tracking_model || '';
    const trackImgsz = g.tracking_imgsz != null ? String(g.tracking_imgsz) : '';
    const trackBallConf = g.tracking_ball_conf != null ? String(g.tracking_ball_conf) : '';
    const devChoices = [['', 'Auto (settings)'], ['auto', 'Auto (detect)'], ['cpu', 'CPU'], ['cuda:0', 'CUDA 0'], ['mps', 'MPS']];
    if (trackDev && !devChoices.some(([v]) => v === trackDev)) devChoices.push([trackDev, trackDev]);
    const devOptions = devChoices.map(([v, label]) => '<option value="' + esc(v) + '"' + (trackDev === v ? ' selected' : '') + '>' + esc(label) + '</option>').join('');
    return '<section class="dd-card" aria-label="Video and periods">' +
      '<div class="dd-cardhead"><h2>Video &amp; game</h2><span>' + (g.duration_s ? fmtTime(g.duration_s) + ' · ' + g.fps + ' fps' : 'No video metadata yet') + '</span></div>' +
      '<div class="dd-cardbody">' +
        '<form class="dd-inline" data-form="edit-title" style="margin-bottom:10px">' +
          '<input type="text" name="title" value="' + esc(g.title) + '" aria-label="Game title" required style="flex:1 1 200px">' +
          '<button class="dd-btn line small" type="submit">Save title</button>' +
        '</form>' +
        '<p><strong>' + (fileName ? esc(fileName) : 'No video uploaded') + '</strong>' + (fileName && g.duration_s ? ' · ' + fmtTime(g.duration_s) : '') + '</p>' +
        '<form class="dd-inline" data-form="upload-video" style="margin-top:8px">' + uploadFormHtml(up, !!fileName) + '</form>' +
        (up ? uploadBoxHtml(up) : '') +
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

  export function calibrationCard(): string {
    const g = currentGame()!;
    const cal = g.calibration;
    const capsCal = g.capabilities && g.capabilities.calibration ? g.capabilities.calibration : null;
    const source = cal ? cal.source : 'none';
    const quality = cal && typeof cal.quality === 'number' ? cal.quality : (capsCal && typeof capsCal.quality === 'number' ? capsCal.quality : null);
    const labels: Record<string, string> = { none: 'Not calibrated', auto: 'Detected automatically', preset: 'Saved preset', manual: 'Manual corners' };
    const desc = source === 'auto' ? 'Detected from the footage when analysis ran.'
      : source === 'preset' ? 'Applied from a saved camera preset.'
      : source === 'manual' ? 'Set by hand for this game.'
      : 'Nothing yet — analysis detects the court automatically when it can.';
    const presets = state.presets.filter((p) => p.court_standard === g.court_standard);
    const visiblePresets = state.presetsShowAll ? presets : presets.slice(-PRESET_COLLAPSE_LIMIT);
    const lazyPreset = presets.length > PRESET_COLLAPSE_LIMIT;
    const selectedPreset = presets.find((p) => p.id === g.camera_preset_id) || presets[0];
    const presetForm = presets.length
      ? '<form class="dd-inline" data-form="apply-preset">' +
          '<select class="dd-select" name="preset_id" aria-label="Saved preset"' + (lazyPreset ? ' data-lazy-preset="1"' : '') + '>' +
            (lazyPreset
              ? '<option value="' + selectedPreset.id + '" selected>' + esc(selectedPreset.name) + '</option>'
              : presets.map((p) => '<option value="' + p.id + '"' + (g.camera_preset_id === p.id ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('')) +
          '</select>' +
          '<button class="dd-btn line small" type="submit">Apply preset</button></form>'
      : '<div class="dd-inline"><button type="button" class="dd-btn line small" disabled>Apply preset</button></div>' +
        '<p class="dd-formnote">No saved presets for a ' + esc(g.court_standard) + ' court yet.</p>';
    const presetRows = visiblePresets.map((p) =>
      '<div class="dd-presetrow" data-preset-id="' + p.id + '">' +
        '<form class="dd-inline dd-presetrename" data-form="rename-preset" data-id="' + p.id + '">' +
          '<input type="text" name="name" value="' + esc(p.name) + '" aria-label="Rename preset ' + esc(p.name) + '" required>' +
          '<button class="dd-btn line small" type="submit">Save</button>' +
        '</form>' +
        '<button type="button" class="dd-btn line small danger" data-act="delete-preset" data-id="' + p.id + '" aria-label="Delete preset ' + esc(p.name) + '">Delete</button>' +
      '</div>').join('');
    const presetMore = lazyPreset
      ? '<div class="dd-presetmore"><span class="dd-formnote">Showing ' + visiblePresets.length + ' of ' + presets.length + ' presets</span>' +
        '<button type="button" class="dd-textbtn" data-act="presets-toggle" aria-expanded="' + (state.presetsShowAll ? 'true' : 'false') + '">' +
        (state.presetsShowAll ? 'Show recent' : 'Show all ' + presets.length) + '</button></div>'
      : '';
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
            '<button type="button" class="dd-btn line small" data-act="cal-open-custom">' + icon('court') + 'Pick known points on a frame</button></div>' +
            '<p class="dd-formnote">Capture a video frame and click the four court corners, or mark any visible court landmarks for a least-squares fit with a live guide preview.</p>'
          : '<p class="dd-formnote">Upload a video first to calibrate from a frame.</p>') +
        '<div data-cal-editor>' + calibrationEditor() + '</div>' +
        '<h3 class="dd-subhead">Saved presets · ' + esc(g.court_standard) + '</h3>' + presetForm +
        (presetRows ? '<div class="dd-presetlist" aria-label="Saved preset list">' + presetRows + '</div>' : '') + presetMore + saveForm +
      '</div></section>';
  }

  export function identityCard(): string {
    const g = currentGame()!;
    const readsBy: Record<number, HS.JerseyRead[]> = {};
    for (const r of state.reads) (readsBy[r.track_id] = readsBy[r.track_id] || []).push(r);
    const home = gameSideTeam(g, 'home'), away = gameSideTeam(g, 'away');
    const teamOptions = (selectedId: number | null): string => '<option value=""' + (selectedId == null ? ' selected' : '') + '>Team unknown</option>' +
      [home, away].filter(Boolean).map((tm) => '<option value="' + tm!.id + '"' + (selectedId === tm!.id ? ' selected' : '') + '>' + esc(tm!.name) + '</option>').join('');
    const n = state.identityTotal;
    const pages = Math.max(1, Math.ceil(n / IDENTITY_PAGE_SIZE));
    const page = Math.min(Math.max(0, state.identityPage), pages - 1);
    const first = page * IDENTITY_PAGE_SIZE;
    const pageTracks = state.tracks;
    let body: string;
    let pager = '';
    if (state.identityError) {
      body = '<p class="dd-emptyline">Could not load player tracks. ' + esc(state.identityError) + '</p>';
    } else if (!n) {
      body = '<p class="dd-emptyline">' + (state.identityCalledOnly ? 'No player tracks with calls yet. Show all player tracks to assign identities ahead of review.' : 'No player tracks yet. Run the analysis to create tracks, then assign the ones without a confident identity.') + '</p>';
    } else {
      if (pages > 1) {
        pager = '<div class="dd-checkrow dd-identitypager" style="margin-bottom:8px">' +
          '<button type="button" class="dd-btn line small" data-act="identity-prev"' + (page === 0 ? ' disabled' : '') + '>Previous</button>' +
          '<span class="dd-formnote">Tracks ' + (first + 1) + '–' + Math.min(n, first + IDENTITY_PAGE_SIZE) + ' of ' + n + '</span>' +
          '<button type="button" class="dd-btn line small" data-act="identity-next"' + (page >= pages - 1 ? ' disabled' : '') + '>Next</button></div>';
      }
      body = pageTracks.map((t) => {
        const trackReads = readsBy[t.id] || [];
        const reads = trackReads.slice(0, 3);
        const readText = reads.length ? ' · jersey reads ' + reads.map((r) => '#' + esc(r.number) + ' (' + r.confidence.toFixed(2) + ')').join(', ') : '';
        const sharedPlayer = t.segments.length > 0 && t.segments.every((s) => s.player_id === t.segments[0].player_id) ? t.segments[0].player_id : null;
        const assigned = t.segments.some((s) => s.player_id != null);
        const suggested = !assigned && t.suggested_player_id != null ? playerInfo(t.suggested_player_id) : null;
        const suggestedNumber = t.suggested_number != null ? String(t.suggested_number) : (suggested ? suggested.number : '');
        const suggestHtml = suggested
          ? '<small class="dd-suggest">Suggested: ' + esc(suggested.name) + ' (#' + esc(suggestedNumber) + ')</small>' +
            '<button type="button" class="dd-btn line small dd-suggestuse" data-act="use-suggestion" data-track="' + t.id + '" data-player="' + suggested.id + '"' +
            (state.inflight['track:' + t.id] ? ' disabled' : '') +
            ' aria-label="Assign whole track ' + t.id + ' to suggested player ' + esc(suggested.name) + '">Use suggestion</button>'
          : '';
        const calls = Number(t.event_count || 0);
        const head = '<div class="dd-trackhead"><b>Track #' + t.id + '</b>' +
          '<small class="dd-trackmeta">' + calls + ' call' + (calls === 1 ? '' : 's') + ' · ' + fmtTime(Number(t.duration_s || 0)) + '</small>' +
          suggestHtml +
          '<select class="dd-select" data-change="track-team" data-track="' + t.id + '"' + (state.inflight['track:' + t.id] ? ' disabled' : '') + ' aria-label="Team for track ' + t.id + '">' + teamOptions(t.team_id) + '</select>' +
          '<select class="dd-select" data-change="track-player" data-lazy-roster="1" data-track="' + t.id + '" aria-label="Assign whole track ' + t.id + ' to player">' + lazyRosterOptions('Whole track player', sharedPlayer) + '</select></div>';
        const expandedSegments = !!state.segmentsExpanded[t.id];
        const visibleSegments = expandedSegments ? t.segments : t.segments.slice(0, SEGMENT_COLLAPSE_LIMIT);
        const segs = visibleSegments.map((s) => {
          const mid = (Number(s.start_s) + Number(s.end_s)) / 2;
          const midText = fmtTimeExact(mid);
          const splitting = !!state.inflight['split:' + s.id];
          return '<div class="dd-segrow">' +
            '<div class="dd-segmain"><b>' + fmtTime(s.start_s) + '–' + fmtTime(s.end_s) + '</b><small>Track #' + t.id + ' · ' + esc(t.team_id != null ? teamName(t.team_id) : 'team unknown') + readText + '</small></div>' +
            '<select class="dd-select" data-change="segment-player" data-lazy-roster="1" data-segment="' + s.id + '" aria-label="Player for track ' + t.id + ' from ' + fmtTime(s.start_s) + ' to ' + fmtTime(s.end_s) + '">' +
              lazyRosterOptions('Unassigned', s.player_id) + '</select>' +
            '<form class="dd-splitform" data-form="split-segment" data-id="' + s.id + '">' +
              '<input name="at_s" value="' + midText + '"' + (splitting ? ' disabled' : '') + ' aria-label="Split time for track ' + t.id + ' segment ' + fmtTime(s.start_s) + ' to ' + fmtTime(s.end_s) + '" placeholder="m:ss" required>' +
              '<button type="submit" class="dd-btn line small"' + (splitting ? ' disabled' : '') + '>Split</button></form></div>';
        }).join('');
        const segMore = t.segments.length > SEGMENT_COLLAPSE_LIMIT
          ? '<div class="dd-checkrow dd-segmore"><span class="dd-formnote">Showing ' + visibleSegments.length + ' of ' + t.segments.length + ' segments</span>' +
            '<button type="button" class="dd-btn line small" data-act="segments-toggle" data-track="' + t.id + '" data-focus-key="segments-toggle-' + t.id + '" aria-expanded="' + (expandedSegments ? 'true' : 'false') + '">' +
            (expandedSegments ? 'Show first ' + SEGMENT_COLLAPSE_LIMIT : 'Show all ' + t.segments.length) + '</button></div>'
          : '';
        return head + segs + segMore;
      }).join('');
    }
    const swapped = !!g.swap_teams;
    const scope = '<div class="dd-checkrow"><button type="button" class="dd-btn line small" data-act="identity-scope" aria-pressed="' + (state.identityCalledOnly ? 'true' : 'false') + '">' +
      (state.identityCalledOnly ? 'Showing tracks with calls' : 'Showing all player tracks') + '</button>' +
      '<button type="button" class="dd-btn line small" data-act="identity-oncourt" aria-pressed="' + (state.identityOnCourtOnly ? 'true' : 'false') + '">' +
      (state.identityOnCourtOnly ? 'On-court only' : 'Include off-court') + '</button>' +
      '<span class="dd-formnote">Filter by called tracks and by calibrated on-court foot positions.</span></div>';
    const swap = '<div class="dd-checkrow"><span class="dd-pill ' + (swapped ? 'warn' : '') + '">' + (swapped ? 'Home/away swapped' : 'Automatic jersey colours') + '</span>' +
      '<button type="button" class="dd-btn line small" data-act="swap-teams"' + (state.inflight.swapTeams ? ' disabled' : '') + '>' + icon('refresh') + 'Swap home/away teams</button></div>' +
      '<p class="dd-formnote" style="margin-bottom:8px">' + (swapped ? 'Home team is currently assigned to the opposite colour cluster. ' : '') + 'Use this if automatic jersey-colour clustering put players on the wrong team.</p>';
    return '<section class="dd-card" aria-label="Player identity">' +
      '<div class="dd-cardhead"><h2>Identity</h2><span>' + n + ' player track' + (n === 1 ? '' : 's') + (state.identityCalledOnly ? ' with calls' : '') + (pages > 1 ? ' · page ' + (page + 1) + ' of ' + pages : '') + '</span></div>' +
      (state.identityOnCourtOnly && pageTracks.length > 0 && pageTracks.every((t) => t.on_court == null)
        ? '<p class="dd-formnote" role="status">On-court filtering is unavailable for this game (missing tracking artifact or calibration), so all matching tracks are shown.</p>'
        : '') +
      '<div class="dd-cardbody">' + scope + swap + pager + body + '</div>' +
      '<div class="dd-cardfoot"><span class="dd-formnote">Assigning a segment links every automatic call on that stretch of video to the player; confirmed events move with it.</span></div>' +
    '</section>';
  }

  export function setupView(): string {
    const g = currentGame();
    if (!g) return '<div class="dd-page"><h1 class="dd-sr">Setup</h1><p class="dd-emptyline">No game selected.</p></div>';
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
  export function gameBadge(g: HS.Game): [string, string] {
    const sm = state.summaries[g.id];
    if (sm) {
      if (sm.status === 'queued' || sm.status === 'running') {
        const eta = formatEta(sm.eta_s);
        return ['processing', 'Analyzing' + (sm.progress ? ' · ' + Math.round(sm.progress * 100) + '%' : '') + (eta ? ' · ' + eta : '')];
      }
      if (sm.status === 'failed') return ['failed', 'Analysis failed'];
      if (sm.status === 'done') return ['ready', sm.pending ? 'Ready · ' + sm.pending + ' pending' : 'Ready to review'];
      if (sm.status === 'idle') {
        if (g.status === 'ready' || sm.pending > 0) return ['ready', sm.pending ? 'Ready · ' + sm.pending + ' pending' : 'Ready to review'];
        return g.video_path ? ['setup', 'Video uploaded — analysis not run'] : ['setup', 'Setup needed'];
      }
    }
    const map: Record<string, [string, string]> = {
      created: ['setup', 'Setup needed'],
      uploaded: ['setup', 'Video uploaded'],
      processing: ['processing', 'Analyzing'],
      ready: ['ready', 'Ready to review'],
      failed: ['failed', 'Analysis failed'],
    };
    return map[g.status] || ['setup', g.status];
  }
  export function newGameSelectOptions(away: boolean): string {
    return state.teams.map((t, i) => '<option value="' + t.id + '"' + (away && i === 1 ? ' selected' : '') + '>' + esc(t.name) + '</option>').join('');
  }
  export function newGameForm(): string {
    if (state.teams.length < 2) {
      return '<form class="dd-form dd-newgame" data-form="new-game"><p class="dd-formnote">Add at least two teams first, then create a game here.</p>' +
        '<div><button class="dd-btn line small" type="button" data-act="new-game-toggle">Close</button></div></form>';
    }
    return '<form class="dd-form dd-newgame" data-form="new-game">' +
      '<label class="dd-field"><span>Game title</span><input name="title" required placeholder="e.g. Harbor City vs Northside" autocomplete="off"></label>' +
      '<div class="dd-formrow">' +
        '<label class="dd-field"><span>Home team</span><select name="home" required>' + newGameSelectOptions(false) + '</select></label>' +
        '<label class="dd-field"><span>Away team</span><select name="away" required>' + newGameSelectOptions(true) + '</select></label>' +
        '<label class="dd-field"><span>Court</span><select name="court"><option value="FIBA">FIBA · 28 × 15 m</option><option value="NBA">NBA · 28.65 × 15.24 m</option></select></label>' +
      '</div>' +
      '<div class="dd-checkrow"><button class="dd-btn ink small" type="submit">' + icon('plus') + 'Create game</button>' +
        '<button class="dd-btn line small" type="button" data-act="new-game-toggle">Cancel</button></div>' +
      '<p class="dd-formnote">Next you\'ll upload the video, set periods and start the analysis on the Setup screen.</p>' +
    '</form>';
  }
  export function gameRowLine(g: HS.Game): string {
    const home = teamOf(g.home_team_id), away = teamOf(g.away_team_id);
    return '<p>' + esc(home ? home.name : 'Home') + ' vs ' + esc(away ? away.name : 'Away') + ' · ' + esc(fmtDate(g.created_at)) + ' · ' + esc(g.court_standard) + '</p>';
  }
  export function gameRowHref(g: HS.Game): string {
    const sm = state.summaries[g.id];
    const ready = (sm && (sm.status === 'done' || sm.pending > 0)) || g.status === 'ready' || g.status === 'processing';
    return '#/g/' + g.id + (ready ? '/review' : '/setup');
  }
  export function gameRow(g: HS.Game): string {
    const [cls, label] = gameBadge(g);
    const href = gameRowHref(g);
    return '<li class="dd-growwrap" data-game-id="' + g.id + '"><a class="dd-grow" href="' + href + '">' +
      '<span class="dd-gthumb ph" aria-hidden="true">' + icon('film') + '</span>' +
      '<span class="dd-gmain"><h3>' + esc(g.title) + '</h3>' + gameRowLine(g) +
      '<span class="dd-badge ' + cls + '"><i></i>' + label + '</span></span>' +
      '<span class="dd-arrow" aria-hidden="true">' + icon('right') + '</span></a>' +
      '<button type="button" class="dd-iconbtn dd-del" data-act="delete-game" data-id="' + g.id + '" aria-label="Delete game ' + esc(g.title) + '">' + icon('x') + '</button></li>';
  }
  export function playerChipHtml(p: HS.Player, t: HS.Team): string {
    return '<span data-player-id="' + p.id + '"><b>#' + esc(p.number) + '</b> ' + esc(p.name) +
      '<button type="button" class="dd-chipx dd-chipedit" data-act="edit-player" data-id="' + p.id + '" aria-label="Edit ' + esc(p.name) + '">Edit</button>' +
      '<button type="button" class="dd-chipx" data-act="delete-player" data-id="' + p.id + '" aria-label="Remove ' + esc(p.name) + ' from ' + esc(t.name) + '">×</button></span>';
  }
  export function playerEditFormHtml(p: HS.Player): string {
    return '<form class="dd-inline dd-playeredit" data-form="edit-player" data-id="' + p.id + '">' +
      '<input type="text" name="number" value="' + esc(p.number) + '" aria-label="Jersey number for ' + esc(p.name) + '" required style="flex:0 0 54px;width:54px">' +
      '<input type="text" name="name" value="' + esc(p.name) + '" aria-label="Player name for ' + esc(p.name) + '" required>' +
      '<button class="dd-btn line small" type="submit">Save</button>' +
      '<button class="dd-btn line small" type="button" data-act="edit-player-cancel">Cancel</button>' +
    '</form>';
  }
  export function teamPlayersLabel(t: HS.Team): string {
    const n = (t.players || []).length;
    return n + ' player' + (n === 1 ? '' : 's');
  }
  export function isRosterExpanded(t: HS.Team): boolean {
    const players = t.players || [];
    if (players.length <= ROSTER_COLLAPSE_LIMIT) return true;
    if (state.rosterExpanded[t.id]) return true;
    return state.rosterEditId != null && players.some((p) => p.id === state.rosterEditId);
  }
  export function teamRosterHtml(t: HS.Team): string {
    const list = t.players || [];
    const playersHtml = () => list.map((p) => {
      if (state.rosterEditId === p.id) return playerEditFormHtml(p);
      return playerChipHtml(p, t);
    }).join('');
    if (list.length <= ROSTER_COLLAPSE_LIMIT) {
      return '<div class="dd-rosterc">' + (playersHtml() || '<span class="none">No players yet</span>') + '</div>';
    }
    const label = teamPlayersLabel(t);
    const toggle = (expanded: boolean) =>
      '<button type="button" class="dd-textbtn dd-rosterbtn" data-act="roster-toggle" data-team="' + t.id + '" data-focus-key="roster-toggle-' + t.id + '" aria-expanded="' + (expanded ? 'true' : 'false') + '" aria-label="' + (expanded ? 'Hide' : 'Show') + ' roster for ' + esc(t.name) + ' (' + label + ')">' + (expanded ? 'Hide roster' : 'Show roster') + '</button>';
    if (!isRosterExpanded(t)) {
      return '<div class="dd-rosterc dd-rostercollapsed">' +
        '<span class="none">' + label + ' ·</span>' + toggle(false) +
      '</div>';
    }
    return '<div class="dd-rosterc" data-roster-expanded="1">' + toggle(true) + playersHtml() + '</div>';
  }
  export function teamBlockHtml(t: HS.Team): string {
    return '<div class="dd-teamblock" data-team-id="' + t.id + '">' +
      '<div class="dd-teamname"><i aria-hidden="true"></i>' + esc(t.name) + '<small>' + teamPlayersLabel(t) + '</small>' +
        '<button type="button" class="dd-iconbtn dd-del" data-act="delete-team" data-id="' + t.id + '" aria-label="Delete team ' + esc(t.name) + '">' + icon('x') + '</button></div>' +
      '<form class="dd-inline dd-teamrename" data-form="rename-team" data-id="' + t.id + '">' +
        '<input type="text" name="name" value="' + esc(t.name) + '" aria-label="Rename team ' + esc(t.name) + '" required>' +
        '<button class="dd-btn line small" type="submit">Rename</button>' +
      '</form>' +
      teamRosterHtml(t) +
      '<form class="dd-inline" data-form="add-player" data-team="' + t.id + '">' +
        '<input type="text" name="name" placeholder="Player name" aria-label="Player name for ' + esc(t.name) + '" required>' +
        '<input type="text" name="number" placeholder="#" aria-label="Jersey number for ' + esc(t.name) + '" required style="flex:0 0 64px;width:64px">' +
        '<button class="dd-btn line small" type="submit">Add player</button>' +
      '</form></div>';
  }
  export function teamsEmptyHtml(): string {
    return '<p class="dd-emptyline" style="padding:6px 16px 4px">No teams yet. Add one below to get started.</p>';
  }
  export function gamesSorted(): HS.Game[] {
    return state.games.slice().sort((a, b) => b.id - a.id);
  }
  export function gamesVisibleCount(total: number): number {
    if (total <= GAMES_PAGE_SIZE) return total;
    const limit = Number.isFinite(state.gamesVisible) ? Math.floor(state.gamesVisible) : GAMES_PAGE_SIZE;
    return Math.min(total, Math.max(GAMES_PAGE_SIZE, limit));
  }
  export function gamesMoreHtml(total: number, shown: number): string {
    if (total <= GAMES_PAGE_SIZE) return '';
    const remaining = total - shown;
    if (remaining <= 0) {
      return '<div class="dd-cardfoot dd-gmore" data-games-more aria-live="polite"><span class="dd-formnote">Showing all ' + total + ' games</span></div>';
    }
    return '<div class="dd-cardfoot dd-gmore" data-games-more aria-live="polite">' +
      '<span class="dd-formnote">Showing ' + shown + ' of ' + total + ' games · ' + remaining + ' remaining</span>' +
      '<button type="button" class="dd-btn line small" data-act="games-show-more" data-focus-key="games-show-more" aria-label="Show 50 more games (' + remaining + ' remaining)">Show 50 more</button></div>';
  }
  export function gamesView(): string {
    const games = gamesSorted();
    const shown = gamesVisibleCount(games.length);
    const visible = games.slice(0, shown);
    const list = games.length ? visible.map(gameRow).join('') : '<li><div class="dd-gempty"><b>No games yet.</b><span>Add two teams and their rosters on the right, then create a game and upload your footage.</span></div></li>';
    const teams = state.teams.map(teamBlockHtml).join('');
    return '<div class="dd-page">' +
      '<div class="dd-pagehead"><div><h1>Games</h1><p>Upload a game, let HoopStats propose the calls, then review the ones it wasn\'t sure about.</p></div>' +
        '<button type="button" class="dd-btn ink small" data-act="new-game-toggle">' + icon('plus') + 'Add a game</button></div>' +
      '<div class="dd-games">' +
        '<section class="dd-card" aria-label="Your games"><div class="dd-cardhead"><h2>Your games</h2><span>' + games.length + ' game' + (games.length === 1 ? '' : 's') + '</span></div>' +
          (state.gamesFormOpen ? newGameForm() : '') +
          '<ul class="dd-glist">' + list + '</ul>' + gamesMoreHtml(games.length, shown) + '</section>' +
        '<div class="dd-gamesside"><section class="dd-card" aria-label="Teams and rosters"><div class="dd-cardhead"><h2>Teams &amp; rosters</h2><span>' + state.teams.length + ' team' + (state.teams.length === 1 ? '' : 's') + '</span></div>' +
          (teams || teamsEmptyHtml()) +
          '<form class="dd-form" data-form="add-team">' +
            '<label class="dd-field"><span>New team</span><input name="name" placeholder="Team name" required autocomplete="off"></label>' +
            '<div><button class="dd-btn line small" type="submit">Add team</button></div>' +
          '</form></section></div>' +
      '</div></div>';
  }
}
