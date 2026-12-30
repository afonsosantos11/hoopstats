// Shared shapes for the HoopStats web UI. Mirrors the JSON returned by the FastAPI routes
// (see src/hoopstats/*.py); only the fields the UI reads are typed here.

declare const module: { exports?: unknown } | undefined;

declare namespace HS {
  type CourtStandard = 'FIBA' | 'NBA';
  type View = 'games' | 'review' | 'stats' | 'setup';
  type Side = 'home' | 'away';

  interface Player {
    id: number;
    team_id: number;
    name: string;
    number: string;
  }

  interface PlayerInfo extends Player {
    team: Team;
  }

  interface Team {
    id: number;
    name: string;
    players: Player[];
  }

  interface Period {
    label: string;
    start_s: number;
    end_s: number;
  }

  interface CalibrationPoint {
    u: number;
    v: number;
    x: number;
    y: number;
  }

  interface Calibration {
    source: string;
    points: CalibrationPoint[];
    homography: number[][];
    preset_id: number | null;
    quality?: number;
  }

  interface Capabilities {
    calibration?: { available?: boolean; source?: string; quality?: number };
    camera_moved?: boolean;
    hoop_visible?: boolean;
    tracking?: {
      player_tracks: number;
      ball_detected: boolean;
      far_players_small?: boolean;
      fps?: number | null;
      batch_size?: number | null;
      device?: string | null;
      model?: string | null;
      imgsz?: number | null;
      ball_conf?: number | null;
    };
    jersey_ocr?: boolean;
    detectors?: Record<string, boolean>;
    manual_only?: string[];
  }

  interface Game {
    id: number;
    title: string;
    home_team_id: number;
    away_team_id: number;
    court_standard: CourtStandard;
    video_path: string | null;
    duration_s: number | null;
    fps: number | null;
    status: string;
    capabilities: Capabilities;
    periods: Period[];
    calibration: Calibration | null;
    camera_preset_id: number | null;
    tracking_fps: number | null;
    tracking_batch_size: number | null;
    tracking_device: string | null;
    tracking_model: string | null;
    tracking_imgsz: number | null;
    tracking_ball_conf: number | null;
    swap_teams: boolean;
    created_at: string;
  }

  interface EventPayload {
    made?: boolean;
    points?: number;
    x?: number | null;
    y?: number | null;
  }

  interface Event {
    id: number;
    game_id: number;
    type: string;
    status: string;
    source: string;
    confidence: number | null;
    detector: string | null;
    detector_version: string | null;
    track_id: number | null;
    player_id: number | null;
    team_id: number | null;
    start_s: number;
    end_s: number | null;
    payload: EventPayload;
    related_event_id: number | null;
    period: string | null;
    decided_at: string | null;
    reopened_at: string | null;
  }

  interface Shot {
    x: number;
    y: number;
    made: boolean;
    team_id?: number | null;
    event_id?: number;
    player_id?: number | null;
    points?: number;
    start_s?: number;
  }

  interface StatLine {
    pts: number;
    fgm: number;
    fga: number;
    tpm: number;
    tpa: number;
    ftm: number;
    fta: number;
    reb: number;
    ast: number;
    stl: number;
    blk: number;
    tov: number;
    pf: number;
  }

  interface PlayerStats extends StatLine {
    player_id: number;
    name: string;
    number: string;
    team_id: number;
    minutes: number;
  }

  interface TeamStats extends StatLine {
    team_id: number;
    name: string;
  }

  interface Stats {
    players: PlayerStats[];
    teams: Record<Side, TeamStats>;
    shots: Shot[];
    pending_count: number;
  }

  interface Analysis {
    game_id: number;
    kind: string | null;
    stage: string | null;
    status: string;
    progress: number;
    eta_s?: number | null;
    error: string | null;
    updated_at: string | null;
  }

  interface Segment {
    id: number;
    track_id: number;
    start_s: number;
    end_s: number;
    player_id: number | null;
  }

  interface Track {
    id: number;
    game_id: number;
    kind: string;
    team_id: number | null;
    event_count?: number;
    duration_s?: number;
    on_court?: boolean | null;
    on_court_ratio?: number | null;
    suggested_player_id?: number | null;
    suggested_number?: string | null;
    suggested_confidence?: number | null;
    segments: Segment[];
  }

  interface Preset {
    id: number;
    name: string;
    court_standard: CourtStandard;
    points: CalibrationPoint[];
    homography: number[][];
  }

  interface JerseyRead {
    id: number;
    track_id: number;
    number: string;
    confidence: number;
    at_s: number;
  }

  interface Summary {
    pending: number;
    status: string;
    stage?: string | null;
    progress?: number;
    eta_s?: number | null;
    kind?: string | null;
    error?: string | null;
  }

  interface ManualCallDef {
    type: string;
    payload: Record<string, unknown>;
  }

  interface CourtDims {
    L: number;
    W: number;
    paintL: number;
    paintW: number;
    ftR: number;
    arcR: number;
    corner: number;
    hoopOff: number;
  }

  interface CalLandmark {
    id: string;
    label: string;
    short: string;
    x: number;
    y: number;
  }

  interface CalPreview {
    homography: number[][];
    hoops: { side: string; u: number; v: number; radius_px: number }[];
    guides: { name: string; points: number[][] }[];
  }

  interface CalPreviewStatusInput {
    points: unknown[];
    preview: CalPreview | null;
    previewError: string | null;
    previewLoading: boolean;
  }

  interface CourtFocus {
    x: number;
    y: number;
    made?: boolean;
    team?: string;
  }

  interface CourtSVGOptions {
    standard?: string;
    homeTeamId?: number | null;
    label?: string;
    shots?: Shot[];
    focus?: CourtFocus | null;
  }

  interface RosterLookup {
    invalidate(): void;
    teamOf(teams: Team[], id: number | null | undefined): Team | null;
    playerInfo(teams: Team[], id: number | null | undefined): PlayerInfo | null;
  }

  interface Lib {
    createRosterLookup(): RosterLookup;
    esc(s: unknown): string;
    pad2(n: number): string;
    fmtTime(sec: unknown): string;
    fmtTimeExact(sec: unknown): string;
    parseClock(value: unknown): number;
    fmtMin(mins: unknown): string;
    formatEta(etaS: unknown): string;
    pct(made: number, att: number): number;
    gameClock(startS: unknown, period: string | null | undefined, periods: Period[] | null | undefined): string;
    fmtDate(iso: string | null | undefined): string;
    eventLabel(ev: { type?: string; payload?: EventPayload } | null | undefined): string;
    reviewQueue(events: Event[]): Event[];
    confidenceThreshold(type: string | null | undefined, thresholds: Record<string, number> | null | undefined): number;
    matchesConfidenceFilter(confidence: number | null | undefined, band: string | null | undefined, threshold?: number | null): boolean;
    matchesPlayerFilter(playerId: number | null | undefined, status: string | null | undefined): boolean;
    bulkRejectCandidates(events: Event[] | null | undefined, thresholds?: Record<string, number> | null, includeFreeThrows?: boolean): Event[];
    recentDecided(events: Event[] | null | undefined, limit: number, includeAll?: boolean): { total: number; rows: Event[] };
    courtDims(standard?: string): CourtDims;
    courtFocusSVG(focus?: CourtFocus | null): string;
    courtSVG(opts?: CourtSVGOptions): string;
    calLandmarks(standard?: string): CalLandmark[];
    calPreviewReady(points: unknown[] | null | undefined): boolean;
    calPreviewStatus(c: CalPreviewStatusInput): string;
    manualCallDef(sel: string): ManualCallDef | null;
    MANUAL_DEFS: Record<string, [string, Record<string, unknown>]>;
    rosterOption(player: Player, selected?: boolean): string;
    lazyRosterSelectHtml(placeholder: string, selected?: Player | null): string;
  }
}

interface Window {
  HS_LIB: HS.Lib;
}
