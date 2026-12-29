import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS teams (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS players (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  number TEXT NOT NULL,
  UNIQUE (team_id, number)
);
CREATE TABLE IF NOT EXISTS camera_presets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  court_standard TEXT NOT NULL,
  points_json TEXT NOT NULL,
  homography_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS games (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  home_team_id INTEGER NOT NULL REFERENCES teams(id),
  away_team_id INTEGER NOT NULL REFERENCES teams(id),
  court_standard TEXT NOT NULL DEFAULT 'FIBA',
  video_path TEXT,
  duration_s REAL,
  fps REAL,
  tracking_fps REAL,
  tracking_batch_size INTEGER,
  tracking_device TEXT,
  tracking_model TEXT,
  tracking_imgsz INTEGER,
  tracking_ball_conf REAL,
  swap_teams INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'created',
  capabilities_json TEXT NOT NULL DEFAULT '{}',
  periods_json TEXT NOT NULL DEFAULT '[]',
  calibration_json TEXT,
  camera_preset_id INTEGER REFERENCES camera_presets(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_games_home_team ON games(home_team_id);
CREATE INDEX IF NOT EXISTS idx_games_away_team ON games(away_team_id);
CREATE INDEX IF NOT EXISTS idx_games_camera_preset ON games(camera_preset_id);
CREATE TABLE IF NOT EXISTS tracks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS track_segments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
  start_s REAL NOT NULL,
  end_s REAL NOT NULL,
  player_id INTEGER REFERENCES players(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  status TEXT NOT NULL,
  source TEXT NOT NULL,
  confidence REAL,
  detector TEXT,
  detector_version TEXT,
  track_id INTEGER REFERENCES tracks(id) ON DELETE SET NULL,
  player_id INTEGER REFERENCES players(id) ON DELETE SET NULL,
  team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL,
  start_s REAL NOT NULL,
  end_s REAL,
  payload_json TEXT NOT NULL,
  related_event_id INTEGER REFERENCES events(id) ON DELETE SET NULL,
  team_override INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  decided_at TEXT,
  reopened_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_game ON events(game_id, status);
CREATE INDEX IF NOT EXISTS idx_events_pending_game ON events(status, game_id) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_events_track ON events(track_id);
CREATE INDEX IF NOT EXISTS idx_events_player ON events(player_id);
CREATE INDEX IF NOT EXISTS idx_events_team ON events(team_id);
CREATE TABLE IF NOT EXISTS processing (
  game_id INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  stage TEXT,
  status TEXT NOT NULL,
  progress REAL NOT NULL DEFAULT 0,
  eta_s REAL,
  error TEXT,
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_processing_status ON processing(status, updated_at, game_id);
CREATE TABLE IF NOT EXISTS jersey_reads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
  number TEXT NOT NULL,
  confidence REAL NOT NULL,
  at_s REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tracks_game ON tracks(game_id);
CREATE INDEX IF NOT EXISTS idx_tracks_game_kind ON tracks(game_id, kind, id);
CREATE INDEX IF NOT EXISTS idx_tracks_team ON tracks(team_id);
CREATE INDEX IF NOT EXISTS idx_track_segments_track ON track_segments(track_id, start_s, end_s);
CREATE INDEX IF NOT EXISTS idx_track_segments_player ON track_segments(player_id);
CREATE INDEX IF NOT EXISTS idx_jersey_reads_track_at ON jersey_reads(track_id, at_s, id);
-- idx_jersey_reads_track_at supersedes idx_jersey_reads_track (same leading track_id).
DROP INDEX IF EXISTS idx_jersey_reads_track;
"""


def _ensure_event_fk_columns(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'events'").fetchone() is None:
        return
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(events)")}
    for column, decl in (
        ("track_id", "INTEGER REFERENCES tracks(id) ON DELETE SET NULL"),
        ("player_id", "INTEGER REFERENCES players(id) ON DELETE SET NULL"),
        ("team_id", "INTEGER REFERENCES teams(id) ON DELETE SET NULL"),
    ):
        if column not in cols:
            conn.execute(f"ALTER TABLE events ADD COLUMN {column} {decl}")


def _initialize(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    _ensure_event_fk_columns(conn)
    conn.executescript(SCHEMA)
    processing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(processing)")}
    if "eta_s" not in processing_cols:
        conn.execute("ALTER TABLE processing ADD COLUMN eta_s REAL")
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(events)")}
    if "related_event_id" not in cols:
        conn.execute("ALTER TABLE events ADD COLUMN related_event_id INTEGER REFERENCES events(id) ON DELETE SET NULL")
    if "reopened_at" not in cols:
        conn.execute("ALTER TABLE events ADD COLUMN reopened_at TEXT")
    if "team_override" not in cols:
        conn.execute("ALTER TABLE events ADD COLUMN team_override INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_related ON events(related_event_id)")
    game_cols = {row["name"] for row in conn.execute("PRAGMA table_info(games)")}
    for column, decl in (
        ("tracking_fps", "REAL"),
        ("tracking_batch_size", "INTEGER"),
        ("tracking_device", "TEXT"),
        ("tracking_model", "TEXT"),
        ("tracking_imgsz", "INTEGER"),
        ("tracking_ball_conf", "REAL"),
        ("swap_teams", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if column not in game_cols:
            conn.execute(f"ALTER TABLE games ADD COLUMN {column} {decl}")
    conn.commit()


def init_db(data_dir: Path) -> None:
    conn = open_db(data_dir)
    conn.close()


def open_db(data_dir: Path, *, initialize: bool = True, wal_normal: bool = False) -> sqlite3.Connection:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(data_dir / "hoopstats.db", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if initialize:
        _initialize(conn)
    if wal_normal:
        mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        if mode == "wal":
            # WAL+NORMAL keeps app-crash durability; only power loss may roll back recent commits.
            conn.execute("PRAGMA synchronous=NORMAL")
    return conn
