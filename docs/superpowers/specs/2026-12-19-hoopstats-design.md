# HoopStats — design

Date: 2026-12-19
Status: approved approach (assisted auto), design under review

## Intent and why

A personal app for one user: upload basketball game footage (a phone on a
tripod or a dedicated camera, filmed at different gyms and from different
positions) and get per-player and team stats out the other end without
tagging everything by hand.

The point is to be **as automatic as the footage honestly allows**. It never
guesses silently: anything the pipeline is not confident about stops in a
review queue for a one-click decision.

## Goals

- Upload one video per game (full game or a short clip) from a browser.
- Automatically calibrate the camera to the court, track players and ball,
  identify players from the roster, and detect events.
- Ask the user only about uncertain or unsupported calls, through a fast
  review screen tied to the video timeline.
- Derive per-player box score, team totals and shot chart from confirmed
  events, instantly reflecting corrections.
- State clearly, per video, which stats are automatic and which are manual
  for this footage (based on camera, hoop visibility, calibration quality).
- Be architected so smarter event models (phase 2) plug in later without
  reworking the app.

## Non-goals

- Multi-user, accounts, sharing, hosted/cloud deployment.
- Real-time or live processing.
- Fully automatic box score on arbitrary footage.
- Mobile app.
- Game clock / quarter OCR; play-by-play commentary; win probability.
- Training or labelling pipelines in v1 (only keep the data phase 2 will need).

## Anti-goals

- Showing an unconfirmed guess as a real stat.
- Failing or producing garbage on an unusual camera angle instead of saying
  what it can and cannot do for that video.
- Requiring a specific capture setup to use the app at all.

## Constraints

- Single user, local-only, offline after models are downloaded. AGPL tools
  (e.g. Ultralytics) are fine for personal use.
- Runs on the user's machine: Linux, NVIDIA RTX 4060 Laptop GPU (8 GB VRAM),
  15 GB RAM, 28 CPU threads, `uv`, Python 3.13, Node, `ffmpeg`.
- Footage varies by venue, camera position and angle; cameras are assumed
  fixed during a recording (tripod). Panning/zooming recordings are accepted
  but court-position features are flagged unreliable.
- Court sizes differ (FIBA vs NBA), default FIBA, selectable per game.

## Approaches considered

1. **Assisted auto (chosen).** Off-the-shelf tracking/detection + automatic
   calibration + shot detection + jersey-read suggestions, with confidence
   gating and a review queue; unsupported stats are one-click manual tags.
2. **Trained event models.** Train action-spotting models for passes,
   rebounds, steals, etc. More automatic for more stat types, but needs
   labelled footage, training runs and significant effort; accuracy still
   varies by camera. Kept as phase 2, plugged in behind the detector
   interface.
3. **General multimodal AI reads clips.** Rejected: inconsistent counting,
   slow and costly per game.

Phase 1 (this design) delivers approach 1; approach 2 is not built now.

## How it works

### User flow

1. **New game**: pick video file, enter two teams and rosters (a saved
   team can be picked; no external roster provider in v1), optional court
   standard.
2. **Processing** runs in the background with visible per-stage progress.
3. **Setup screen** (only what couldn't be decided automatically):
   - Camera/court calibration: auto-detected; if it fails, click court
     corners on a frame; a saved camera preset can be chosen as fallback.
   - Capability report: e.g. "hoop not in frame — shots must be tagged by
     hand", "camera moved — 2/3 point calls need review".
   - Identity: teams are assigned from uniform colour; jersey numbers
     suggest track-to-player assignments; user confirms/fixes only uncertain
     ones.
4. **Review queue**: candidates that weren't auto-confirmed, most important
   first (points first). Each shows the clip; accept, reject, reassign
   player, adjust time, or add a manual event at the current playhead.
   Period boundaries are marked manually on the timeline (Q1..Q4, OT).
5. **Stats**: player box score, team totals, shot chart, computed live from
   confirmed events. Pending events are excluded and counted visibly.

### Processing pipeline (stages, resumable, artifacts kept)

1. **Probe/normalize**: `ffmpeg` probe, constant-frame-rate proxy/
   transcode; store duration, fps, resolution.
2. **Calibration**: detect court keypoints/lines and fit a mapping from
   image to court coordinates using the game's court standard. Auto first;
   manual corners as fallback; saved as a preset keyed to venue + camera
   spot. Detect camera motion; if the camera moves, calibration-based
   outputs are marked low confidence instead of trusted.
   Output: homography + quality, in a calibration JSON artifact.
3. **Detection & tracking**: players, ball, rim/hoop; persistent track IDs
   within the game; referees/others labelled and excluded; team per track
   from uniform colour (two clusters, user-correctable). Capability flags
   computed here (hoop visible, far-side player size, tracking quality).
4. **Identity**: jersey-number reading on track crops produces per-track
   candidates with confidence. Strong unique matches auto-assign a player to
   a time range of the track; the rest go to identity review. Identity is
   assigned per **track segment** (track + time range): if a track switches
   from one player to another, it is split into segments, each with its own
   player. Auto events take their player from the segment they fall in;
   manual events carry the player explicitly.
5. **Event detectors** behind one plugin interface: each takes tracking +
   calibration artifacts and returns candidate events with confidence,
   timestamp/range, player(s) and type-specific payload.
   v1 detectors:
   - **Shot**: attempt + made/missed from ball trajectory and hoop/rim ROI;
     2 vs 3 from shooter's court position (needs reliable calibration,
     otherwise pending); shot location for the shot chart.
   - **Assist** (suggestion): pass chain before a made shot.
   - **Rebound** (suggestion): first possession after a missed shot.
   - **Minutes** (suggestion): identified track's on-court intervals.
   Manual-only in v1: free throws, steals, blocks, turnovers, fouls.
6. **Confirmation/arbitration**: detector candidates above the
   auto-confirm confidence threshold become `confirmed`; the rest become
   `pending` and enter the review queue. Thresholds live in config.
7. **Stats derivation**: always computed from `confirmed` events; never
   stored as independent numbers.

### Corrections, reprocessing and frozen values

- **Confirmed means frozen**: for a confirmed event, its facts (made/missed,
  points, court location, time, player chosen for a manual event) do not
  change when calibration, court standard or rosters are edited later. The
  player of an auto event is the exception: it follows its track segment's
  identity, so reassigning a segment moves all confirmed events in it.
- **Calibration or court-standard edits** re-derive calibration-dependent
  fields and regenerate all `pending` auto candidates from stored tracking
  artifacts (no video re-analysis). `confirmed`, `rejected` and manual
  events are never touched.
- **No partial tracking re-run in v1.** "Start analysis over" is an explicit,
  destructive action: clears auto candidate events, tracking/identity
  assignments and calibration auto-detection, keeps the video, rosters,
  manual events and saved camera presets, and runs the pipeline fresh.
  Everything else is either the initial run or a pending-only re-derivation.

### Data model (shape, not final schema)

- `Team`, `Player` — reusable roster (name, number, team).
- `Game` — title, video path, duration/fps, court standard, camera preset,
  capability flags, period markers, processing status.
- `CameraPreset` — named calibration (points/homography) for a venue and
  camera spot.
- `Track` — game-scoped tracked object (player/ball/referee/other), team
  candidate, time ranges. Per-frame data lives in compact files (e.g.
  parquet/npz), not in the DB.
- `TrackSegment` — time range of a track with an assigned player (or
  unassigned) and jersey-read evidence.
- `Event` — game, type, player/team, period, video start/end time, status
  (`pending` / `confirmed` / `rejected`), source (`auto` / `manual`),
  confidence, detector + model version, type-specific payload (e.g. shot:
  made, points, court location), links to related events (assist → shot).
- Artifacts on disk per game: video, calibration JSON, tracking data,
  events are in SQLite (WAL).

### Interfaces

- **Backend**: Python 3.13, FastAPI, SQLite, local filesystem storage under
  one data directory. One in-process background worker handles games
  sequentially on the GPU; stages are resumable.
- **Detector plugin interface**: register by event type, receive artifacts,
  return candidate events. Phase 2 models implement the same interface.
- **HTTP API**: games (create/upload/status), setup (calibration frame +
  submit/choose preset, roster/identity, capabilities), events (list,
  confirm/reject/reassign/edit, manual create), stats (box score, team
  totals, shot chart).
- **UI**: local browser SPA (suggested React + Vite, served by the backend).
  Screens: games list/upload, processing, setup, review (video player with
  event markers, keyboard shortcuts, one-click tag types), stats (box score,
  team totals, shot chart). No authentication.

### Phase 2 readiness

- All event models sit behind the detector interface.
- Confirmed events, review decisions, tracking and calibration artifacts
  are persisted in a form that can later be exported as training data.
- No training, labelling UI or dataset export tooling in v1.

## Success criteria

- Typical static-tripod full game runs end to end unattended up to review,
  with an accurate capability report.
- Box score sums always equal team totals; pending events never count.
- Every automatic event carries confidence and source; below-threshold
  candidates are always pending.
- When auto calibration fails, manual corners unblock the pipeline; saved
  presets can be reused.
- Recomputing after calibration edits, and "start analysis over", preserve
  all confirmed, rejected and manual events (start over resets auto results
  and identity assignments only).
- Reviewing one full game takes minutes, not an hour.

## Known risks and limits

- Jersey reading on small/far/back-facing players will be weak; occlusions
  cause track switches. Expect identity review on every game.
- Auto court calibration will fail on some angles/lighting; manual fallback
  and presets are the answer.
- Camera movement (pan/zoom) limits court-mapped features to approximate.
- Low-angle sideline footage shrinks far-side players; some events will be
  manual on those games.

## Left to the builder

Repo layout, exact model choices, DB schema and migration approach, API
shapes, UI component design, default thresholds, test strategy, model
download/version management, and GPU memory handling.
