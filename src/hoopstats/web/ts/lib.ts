/* HoopStats web UI — pure helpers shared by the browser app and Node unit tests (tests/js).
   TypeScript source; compiled to lib.js by `npm run build`. */
(function (root: typeof globalThis & { HS_LIB?: HS.Lib }) {
  'use strict';

  const esc = (s: unknown): string => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' } as Record<string, string>)[c]);
  const pad2 = (n: number): string => String(n).padStart(2, '0');

  const DATE_OPTS: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short', year: 'numeric' };
  const dateCache = new Map<string, string>();
  function fmtDate(iso: string | null | undefined): string {
    if (!iso) return '';
    const key = String(iso);
    const cached = dateCache.get(key);
    if (cached !== undefined) return cached;
    const d = new Date(key.replace(' ', 'T') + (/(?:[zZ]|[+-]\d\d:?\d\d)$/.test(key) ? '' : 'Z'));
    let out: string;
    if (Number.isNaN(d.getTime())) out = key;
    else out = d.toLocaleDateString(undefined, DATE_OPTS);
    if (dateCache.size >= 1000) dateCache.clear();
    dateCache.set(key, out);
    return out;
  }

  function fmtTime(sec: unknown): string {
    if (sec == null || sec === '' || !isFinite(Number(sec))) return '—';
    const s = Math.max(0, Math.floor(Number(sec)));
    return pad2(Math.floor(s / 60)) + ':' + pad2(s % 60);
  }
  function parseClock(value: unknown): number {
    const text = String(value == null ? '' : value).trim();
    if (/^\d+(\.\d+)?$/.test(text)) return Number(text);
    const m = /^(\d+):([0-5]?\d(?:\.\d+)?)$/.exec(text);
    return m ? Number(m[1]) * 60 + Number(m[2]) : NaN;
  }
  function fmtTimeExact(sec: unknown): string {
    if (sec == null || sec === '' || !isFinite(Number(sec))) return '';
    const ms = Math.max(0, Math.round(Number(sec) * 1000));
    const total = Math.floor(ms / 1000);
    const frac = ms % 1000;
    const mins = Math.floor(total / 60);
    const secs = total % 60;
    if (!frac) return pad2(mins) + ':' + pad2(secs);
    return pad2(mins) + ':' + pad2(secs) + '.' + String(frac).padStart(3, '0').replace(/0+$/, '');
  }
  function fmtMin(mins: unknown): string {
    const s = Math.round((Number(mins) || 0) * 60);
    return Math.floor(s / 60) + ':' + pad2(s % 60);
  }
  function formatEta(etaS: unknown): string {
    if (etaS == null || etaS === '' || typeof etaS === 'boolean') return '';
    const raw = Number(etaS);
    if (!Number.isFinite(raw) || raw <= 0) return '';
    const total = Math.max(1, Math.round(raw));
    if (total < 60) return '~' + total + 's left';
    if (total < 3600) {
      const mins = Math.floor(total / 60);
      const secs = total % 60;
      return '~' + mins + 'm' + (secs ? ' ' + secs + 's' : '') + ' left';
    }
    const hours = Math.floor(total / 3600);
    const mins = Math.floor((total % 3600) / 60);
    return '~' + hours + 'h' + (mins ? ' ' + mins + 'm' : '') + ' left';
  }
  function pct(made: number, att: number): number { return att ? Math.round((made / att) * 100) : 0; }
  function gameClock(startS: unknown, period: string | null | undefined, periods: HS.Period[] | null | undefined): string {
    if (!period || !Array.isArray(periods)) return '';
    if (startS == null || startS === '' || typeof startS === 'boolean') return '';
    const t = Number(startS);
    if (!Number.isFinite(t)) return '';
    const p = periods.find((x) => x && x.label === period && Number.isFinite(Number(x.start_s)) && Number.isFinite(Number(x.end_s))
      && Number(x.start_s) <= t && t < Number(x.end_s));
    if (!p) return '';
    return String(p.label) + ' ' + fmtTime(t - Number(p.start_s));
  }

  const LABELS: Record<string, string> = {
    rebound: 'Rebound', assist: 'Assist', steal: 'Steal', block: 'Block', turnover: 'Turnover', foul: 'Foul',
  };
  function eventLabel(ev: { type?: string; payload?: HS.EventPayload } | null | undefined): string {
    const p = (ev && ev.payload) || {};
    const type = ev && ev.type;
    if (type === 'shot') return (p.points === 3 ? '3PT' : '2PT') + ' ' + (p.made ? 'made' : 'missed');
    if (type === 'free_throw') return 'Free throw ' + (p.made ? 'made' : 'missed');
    if (LABELS[type as string]) return LABELS[type as string];
    return String(type || 'Event');
  }
  function reviewQueue(events: HS.Event[]): HS.Event[] {
    const importance = (e: HS.Event): number => e.type === 'shot' ? ((e.payload || {}).points || 0) : e.type === 'free_throw' ? 1 : 0;
    return (events || []).filter((e) => e.status === 'pending')
      .sort((a, b) => (importance(b) - importance(a)) || (a.start_s - b.start_s) || (a.id - b.id));
  }
  function decidedOrder(a: { decided_at?: string | null; id: number }, b: { decided_at?: string | null; id: number }): number {
    return String(b.decided_at || '').localeCompare(String(a.decided_at || '')) || b.id - a.id;
  }
  const AUTO_CONFIRM_THRESHOLD = 0.85;
  function matchesConfidenceFilter(confidence: number | null | undefined, band: string | null | undefined): boolean {
    if (!band || band === 'all') return true;
    const high = typeof confidence === 'number' && Number.isFinite(confidence) && confidence >= AUTO_CONFIRM_THRESHOLD;
    if (band === 'high') return high;
    if (band === 'low') return !high;
    return true;
  }
  function matchesPlayerFilter(playerId: number | null | undefined, status: string | null | undefined): boolean {
    if (!status || status === 'all') return true;
    if (status === 'needs') return playerId == null;
    if (status === 'has') return playerId != null;
    return true;
  }
  function bulkRejectCandidates(events: HS.Event[] | null | undefined): HS.Event[] {
    return (events || []).filter((e) => !!e && e.status === 'pending' &&
      typeof e.confidence === 'number' && Number.isFinite(e.confidence) && e.confidence < AUTO_CONFIRM_THRESHOLD);
  }
  function suggestPlayerFromReads(reads: HS.JerseyRead[] | null | undefined, teams: HS.Team[] | null | undefined, teamId: number | null): HS.Player | null {
    let top: HS.JerseyRead | null = null;
    let topConf = -Infinity;
    for (const r of reads || []) {
      const conf = Number(r && r.confidence);
      if (!r || r.number == null || !Number.isFinite(conf) || conf <= topConf) continue;
      top = r;
      topConf = conf;
    }
    if (!top) return null;
    const number = String(top.number);
    const seen = new Set<number>();
    let matches: HS.Player[] = [];
    for (const team of teams || []) {
      for (const p of (team && team.players) || []) {
        if (String(p.number) !== number || seen.has(p.id)) continue;
        seen.add(p.id);
        matches.push(p);
      }
    }
    if (matches.length > 1 && teamId != null) matches = matches.filter((p) => p.team_id === teamId);
    return matches.length === 1 ? matches[0] : null;
  }
  function recentDecided(events: HS.Event[] | null | undefined, limit: number, includeAll?: boolean): { total: number; rows: HS.Event[] } {
    const src = events || [];
    if (includeAll) {
      const rows = src.filter((e) => e.source === 'auto' && e.status !== 'pending').sort(decidedOrder);
      return { total: rows.length, rows };
    }
    const rows: HS.Event[] = [];
    let total = 0;
    for (const e of src) {
      if (e.source !== 'auto' || e.status === 'pending') continue;
      total++;
      let i = rows.length;
      while (i > 0 && decidedOrder(e, rows[i - 1]) < 0) i--;
      if (i < limit) {
        rows.splice(i, 0, e);
        if (rows.length > limit) rows.pop();
      }
    }
    return { total, rows };
  }

  function courtDims(standard?: string): HS.CourtDims {
    return standard === 'NBA'
      ? { L: 28.65, W: 15.24, paintL: 5.79, paintW: 4.88, ftR: 1.8288, arcR: 7.24, corner: 0.91, hoopOff: 1.6 }
      : { L: 28, W: 15, paintL: 5.8, paintW: 4.9, ftR: 1.8, arcR: 6.75, corner: 0.9, hoopOff: 1.575 };
  }

  function courtFocusSVG(focus?: HS.CourtFocus | null): string {
    const S = 10;
    if (!focus || !isFinite(focus.x) || !isFinite(focus.y)) return '';
    const fx = (focus.x * S).toFixed(1), fy = (focus.y * S).toFixed(1);
    return '<g class="shot-focus"><circle class="focus-halo" cx="' + fx + '" cy="' + fy + '" r="11"/>' +
      (focus.made
        ? '<circle class="focus-dot ' + (focus.team === 'away' ? 'away' : 'home') + '" cx="' + fx + '" cy="' + fy + '" r="4.6"/>'
        : '<circle class="focus-miss" cx="' + fx + '" cy="' + fy + '" r="4.2"/>') + '</g>';
  }

  function courtSVG(opts?: HS.CourtSVGOptions): string {
    const o = opts || {};
    const d = courtDims(o.standard);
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
    const shots = (o.shots || []).filter((s) => s && typeof s.x === 'number' && typeof s.y === 'number' && Number.isFinite(s.x) && Number.isFinite(s.y)).map((s) => {
      const team = s.team_id == null ? 'neutral' : s.team_id === o.homeTeamId ? 'home' : 'away';
      const cx = (s.x * S).toFixed(1), cy = (s.y * S).toFixed(1);
      return s.made
        ? '<circle class="shot made ' + team + '" cx="' + cx + '" cy="' + cy + '" r="4.2"/>'
        : '<circle class="shot miss ' + team + '" cx="' + cx + '" cy="' + cy + '" r="3.9"/>';
    }).join('');
    const focus = courtFocusSVG(o.focus);
    return '<svg class="court-svg" viewBox="-5 -5 ' + (L + 10) + ' ' + (W + 10) + '" role="img" aria-label="' +
      esc(o.label || 'Shot chart on a court') + '">' +
      '<rect class="cl-floor" x="-5" y="-5" width="' + (L + 10) + '" height="' + (W + 10) + '"/>' +
      '<g class="cl">' + lines + '</g><g class="shots">' + shots + '</g>' + focus + '</svg>';
  }

  function calLandmarks(standard?: string): HS.CalLandmark[] {
    const d = courtDims(standard);
    const L = d.L, W = d.W, half = W / 2, pl = d.paintL, py = d.paintW / 2;
    const f = (n: number): string => String(Number(n.toFixed(2)));
    const pt = (id: string, name: string, short: string, x: number, y: number): HS.CalLandmark =>
      ({ id, label: name + ' (' + f(x) + ', ' + f(y) + ')', short, x, y });
    return [
      pt('corner-0-0', 'Baseline left', 'BL', 0, 0),
      pt('corner-L-0', 'Baseline right', 'BR', L, 0),
      pt('corner-L-W', 'Far right', 'FR', L, W),
      pt('corner-0-W', 'Far left', 'FL', 0, W),
      pt('center', 'Center circle center', 'Center', L / 2, half),
      pt('center-circle-left', 'Center circle left edge', 'Center-L', L / 2 - d.ftR, half),
      pt('center-circle-right', 'Center circle right edge', 'Center-R', L / 2 + d.ftR, half),
      pt('center-circle-far', 'Center circle far edge', 'Center-far', L / 2, half + d.ftR),
      pt('center-circle-near', 'Center circle near edge', 'Center-near', L / 2, half - d.ftR),
      pt('ft-left', 'Left free-throw line center', 'FT-L', pl, half),
      pt('ft-right', 'Right free-throw line center', 'FT-R', L - pl, half),
      pt('lane-left-top', 'Left lane corner, far side', 'Lane L-far', 0, half - py),
      pt('lane-left-bottom', 'Left lane corner, near side', 'Lane L-near', 0, half + py),
      pt('lane-ft-left-top', 'Left free-throw corner, far side', 'FTL L-far', pl, half - py),
      pt('lane-ft-left-bottom', 'Left free-throw corner, near side', 'FTL L-near', pl, half + py),
      pt('lane-right-top', 'Right lane corner, far side', 'Lane R-far', L, half - py),
      pt('lane-right-bottom', 'Right lane corner, near side', 'Lane R-near', L, half + py),
      pt('lane-ft-right-top', 'Right free-throw corner, far side', 'FTL R-far', L - pl, half - py),
      pt('lane-ft-right-bottom', 'Right free-throw corner, near side', 'FTL R-near', L - pl, half + py),
      pt('arc-left', 'Left 3-point arc apex', 'Arc-L', d.hoopOff + d.arcR, half),
      pt('arc-right', 'Right 3-point arc apex', 'Arc-R', L - d.hoopOff - d.arcR, half),
      pt('hoop-left', 'Left hoop center', 'Hoop-L', d.hoopOff, half),
      pt('hoop-right', 'Right hoop center', 'Hoop-R', L - d.hoopOff, half),
      pt('mid-top', 'Midcourt boundary, far side', 'Mid-far', L / 2, 0),
      pt('mid-bottom', 'Midcourt boundary, near side', 'Mid-near', L / 2, W),
    ];
  }

  function calPreviewReady(points: unknown[] | null | undefined): boolean {
    return Array.isArray(points) && points.length >= 4;
  }
  function calPreviewStatus(c: HS.CalPreviewStatusInput): string {
    const n = c.points.length;
    const pv = c.preview;
    if (c.previewError && calPreviewReady(c.points)) return 'Preview: ' + c.previewError;
    if (pv) {
      const hoops = (pv.hoops || []).length;
      const guides = (pv.guides || []).length;
      return 'Preview: ' + hoops + ' hoop' + (hoops === 1 ? '' : 's') + ' · ' + guides + ' guide' + (guides === 1 ? '' : 's');
    }
    if (c.previewLoading) return 'Preview: updating…';
    if (!calPreviewReady(c.points)) {
      const left = 4 - n;
      return 'Preview: place ' + left + ' more point' + (left === 1 ? '' : 's') + ' to project the court.';
    }
    return 'Preview: waiting for the server.';
  }

  const MANUAL_DEFS: Record<string, [string, Record<string, unknown>]> = {
    shot_2_made: ['shot', { made: true, points: 2 }], shot_2_miss: ['shot', { made: false, points: 2 }],
    shot_3_made: ['shot', { made: true, points: 3 }], shot_3_miss: ['shot', { made: false, points: 3 }],
    ft_made: ['free_throw', { made: true }], ft_miss: ['free_throw', { made: false }],
    rebound: ['rebound', {}], assist: ['assist', {}], steal: ['steal', {}], block: ['block', {}], turnover: ['turnover', {}], foul: ['foul', {}],
  };
  function manualCallDef(sel: string): HS.ManualCallDef | null {
    const def = MANUAL_DEFS[sel];
    return def ? { type: def[0], payload: Object.assign({}, def[1]) } : null;
  }
  function rosterOption(player: HS.Player, selected?: boolean): string {
    return '<option value="' + player.id + '"' + (selected ? ' selected' : '') + '>#' + esc(player.number) + ' ' + esc(player.name) + '</option>';
  }
  function lazyRosterSelectHtml(placeholder: string, selected?: HS.Player | null): string {
    return '<option value="">' + esc(placeholder) + '</option>' + (selected ? rosterOption(selected, true) : '');
  }

  interface RosterTeamEntry { team: HS.Team; index: number }
  interface RosterPlayerEntry {
    team: HS.Team;
    teamIndex: number;
    player: HS.Player;
    index: number;
    playersRef: HS.Player[];
    info?: HS.PlayerInfo;
  }
  interface RosterTeamSnapshot extends RosterTeamEntry { playersRef: HS.Player[] | null; playersLen: number }

  function createRosterLookup(): HS.RosterLookup {
    let version = 0;
    let syncedVersion = -1;
    let teamsRef: HS.Team[] | null = null;
    let teamsLen = -1;
    let teamsById = new Map<unknown, RosterTeamEntry>();
    let playersById = new Map<unknown, RosterPlayerEntry>();
    let snapshots: RosterTeamSnapshot[] = [];
    const playersOf = (team: HS.Team): HS.Player[] | null => team.players || null;
    const notANumber = (id: unknown): boolean => typeof id === 'number' && id !== id;

    function rebuild(teams: HS.Team[]): void {
      syncedVersion = version;
      teamsRef = teams;
      teamsLen = teams.length;
      teamsById = new Map();
      playersById = new Map();
      snapshots = new Array(teams.length);
      for (let i = 0; i < teams.length; i++) {
        const team = teams[i];
        const playersRef = playersOf(team);
        const players = playersRef || [];
        snapshots[i] = { team, index: i, playersRef, playersLen: players.length };
        if (!teamsById.has(team.id)) teamsById.set(team.id, { team, index: i });
        if (!playersRef) continue;
        for (let j = 0; j < players.length; j++) {
          const player = players[j];
          if (!playersById.has(player.id)) {
            playersById.set(player.id, { team, teamIndex: i, player, index: j, playersRef });
          }
        }
      }
    }

    function sync(teams: HS.Team[] | null | undefined): HS.Team[] {
      const list = teams || [];
      if (list !== teamsRef || syncedVersion !== version || list.length !== teamsLen) rebuild(list);
      return list;
    }

    function snapshotsChanged(teams: HS.Team[]): boolean {
      if (teams.length !== snapshots.length) return true;
      for (let i = 0; i < teams.length; i++) {
        const team = teams[i];
        const snap = snapshots[i];
        const playersRef = playersOf(team);
        if (!snap || snap.team !== team || snap.playersRef !== playersRef ||
          snap.playersLen !== (playersRef ? playersRef.length : 0)) return true;
      }
      return false;
    }

    function teamStillValid(teams: HS.Team[], entry: RosterTeamEntry): boolean {
      return teams[entry.index] === entry.team;
    }

    function playerStillValid(teams: HS.Team[], entry: RosterPlayerEntry): boolean {
      return teams[entry.teamIndex] === entry.team &&
        entry.team.players === entry.playersRef &&
        entry.playersRef[entry.index] === entry.player;
    }

    function teamOf(teams: HS.Team[], id: number | null | undefined): HS.Team | null {
      const list = sync(teams);
      if (notANumber(id)) return null;
      let entry = teamsById.get(id);
      if (entry) {
        if (!teamStillValid(list, entry)) {
          rebuild(list);
          entry = teamsById.get(id);
        }
      } else if (snapshotsChanged(list)) {
        rebuild(list);
        entry = teamsById.get(id);
      }
      return entry ? entry.team : null;
    }

    function playerInfo(teams: HS.Team[], id: number | null | undefined): HS.PlayerInfo | null {
      if (id == null || notANumber(id)) return null;
      const list = sync(teams);
      let entry = playersById.get(id);
      if (entry) {
        if (!playerStillValid(list, entry)) {
          rebuild(list);
          entry = playersById.get(id);
        }
      } else if (snapshotsChanged(list)) {
        rebuild(list);
        entry = playersById.get(id);
      }
      if (!entry) return null;
      if (!entry.info) entry.info = Object.assign({}, entry.player, { team: entry.team });
      return entry.info;
    }

    return { invalidate: () => { version += 1; }, teamOf, playerInfo };
  }

  const api: HS.Lib = { createRosterLookup, esc, pad2, fmtTime, fmtTimeExact, parseClock, fmtMin, formatEta, pct, gameClock, fmtDate, eventLabel, reviewQueue, matchesConfidenceFilter, matchesPlayerFilter, bulkRejectCandidates, suggestPlayerFromReads, recentDecided, courtDims, courtFocusSVG, courtSVG, calLandmarks, calPreviewReady, calPreviewStatus, manualCallDef, MANUAL_DEFS, rosterOption, lazyRosterSelectHtml };
  root.HS_LIB = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
