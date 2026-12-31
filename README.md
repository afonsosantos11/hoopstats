# HoopStats

[![CI](https://github.com/afonsosantos11/hoopstats/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/afonsosantos11/hoopstats/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Upload a basketball game recorded on a phone or a camera at any gym, and get
per-player and team stats without tagging every play by hand.

HoopStats is a personal, local-first app. Footage varies by venue, camera and
angle, so the pipeline is **assisted-auto**: it does everything it can
automatically, never guesses silently, and stops at each uncertain call in a
small review queue. Stats are derived from confirmed events only.

> **Status:** the core service, the processing pipeline and a first pass of the
> web UI are implemented: data model, HTTP API, review workflow, derived stats,
> background video analysis, tracking, identity suggestions, automatic event
> detectors, and a Daylight Desk web interface for games, review, stats and setup.

## How it works

- **Events are the source of truth.** Player box score, team totals, shot chart and minutes are computed from confirmed events on read; nothing is stored twice.
- **Auto candidates are gated.** Shot, assist and rebound detectors propose events with a confidence and are always submitted to the review queue as pending; auto-confirmation is currently disabled so no automatic call can enter stats without review. The configured thresholds (`0.85` for shots and free throws, `0.80` for assists and rebounds) still label confidence against the detector line (`GET /api/config`). Detected free throws are capped at `0.84`, so they normally sit below the line.
- **Identity follows track segments.** A tracked player can be split into segments and reassigned when a track switches players; its confirmed events move with it. Manual overrides win.
- **Confirmed facts are frozen.** Correcting calibration, court standard or rosters never rewrites a confirmed event's facts (made/missed, points, spot, time); only the player follows the segment it belongs to.
- **Calibration is per game.** Four court corners — or any four or more known floor landmarks when corners aren't visible — map the frame to court coordinates (FIBA or NBA). Saved camera presets make repeat games at the same venue a one-click setup.

## Architecture

```mermaid
flowchart LR
    UI["Web UI — Daylight Desk"] --> API["FastAPI API"]
    API --> SQLite[("SQLite")]
    API --> Upload["Video Upload"]
    Upload --> Probe["Probe & Calibration"]
    Probe --> Tracking["Tracking — YOLO + optional MotionBall"]
    Tracking --> Identity["Identity & Jersey OCR"]
    Identity --> Detection["Event Detection"]
    Detection --> Review["Review Queue"]
    Review --> Stats["Stats & Exports"]
```

The FastAPI app (`src/hoopstats/api/`) serves the Daylight Desk web UI
(`src/hoopstats/web/`) and JSON API, with SQLite storing the data. The
background worker (`src/hoopstats/pipeline/`) runs the pipeline stages, and only
confirmed events feed stats and exports; automatic candidates always wait for
review.

## Quickstart

Requires Python 3.13, [uv](https://docs.astral.sh/uv/) and `ffmpeg`/`ffprobe` on
`PATH`. For tracking real footage, install the YOLO detector with
`uv sync --extra cv` (without it an analysis job fails with an error asking for
the extra). The extra pulls `ultralytics`, which depends on `opencv-python`; the
project excludes that package in `pyproject.toml` so the headless
`opencv-python-headless` wheel stays installed (no GUI/GL libraries needed).
`tesseract` is optional: it enables jersey-number reads, otherwise identity
stays for manual review.

On NixOS, `nix-shell` provides uv, ffmpeg, tesseract, and
`/run/opengl-driver/lib` (so CUDA-enabled PyTorch can see an NVIDIA GPU):

```bash
nix-shell
uv sync --extra cv
uv run uvicorn hoopstats.api.app:app --reload
```

Docker builds default to CPU only; use
`docker build --build-arg INSTALL_CV=true [--build-arg INSTALL_TENSORRT=true] -t hoopstats .`
(`INSTALL_TENSORRT=true` requires `INSTALL_CV=true`). `docker-compose.yml` stays
CPU-capable; enable the NVIDIA build and CDI passthrough with the GPU override:

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build
```

That builds `INSTALL_CV=true`, `INSTALL_TENSORRT=true`, requests
`nvidia.com/gpu=all`, and persists TensorRT engines in the `hoopstats-data`
volume under `/app/data/models`. The plain compose file still runs without a
GPU (and without CV/TensorRT installed unless requested via build args).

### Tracking performance (GPU, batching, frame rate)

Tracking is the slow stage (10 fps sampling through YOLO). It uses the first
available device automatically — CUDA (`cuda:0`), then Apple MPS, then CPU —
and runs YOLO in batches instead of one frame at a time. Check what PyTorch
sees with:

```bash
uv run python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'cpu')"
```

Environment knobs (read at startup):

| Variable | Default | Meaning |
|---|---|---|
| `HOOPSTATS_DEVICE` | `auto` | `auto`, `cpu`, `cuda`, `cuda:0`, `mps`, … passed to YOLO |
| `HOOPSTATS_TRACK_BATCH_SIZE` | `8` | frames per YOLO inference batch (raise on a big GPU, lower if out of memory) |
| `HOOPSTATS_TRACK_FPS` | `10` | frames sampled per second of video; lower is proportionally faster (e.g. `5` halves the work) |
| `HOOPSTATS_TRACK_MODEL` | `yolo11n.pt` | YOLO weights filename (e.g. `yolo11s.pt`, `yolo11m.pt`; larger models see small players better but run slower) |
| `HOOPSTATS_TRACK_IMGSZ` | `640` | YOLO inference image size, integer 32–4096; `1280` or `1920` helps tiny/far players and the ball on 1080p footage |
| `HOOPSTATS_TRACK_BALL_CONF` | `0.10` | confidence threshold for ball detections in `(0, 1]`; person detections stay at 0.25 |
| `HOOPSTATS_BALL_MAX_DIST` | auto (`60 px` at `640 px` width) | max ball center jump in pixels between sampled frames before starting a new ball track; the default scales with video width |
| `HOOPSTATS_BALL_MAX_MISSES` | `3` | missed sampled frames tolerated before a ball track is closed; post-tracking stitching is independent and only bridges closed gaps longer than the default 3-miss tolerance up to 2 s |
| `HOOPSTATS_MOTION_BALL` | `true` | add a fast OpenCV motion+colour ball candidate detector on top of YOLO; accepts `1/true/yes/on` or `0/false/no/off` |
| `HOOPSTATS_TRACK_TENSORRT` | `true` | on CUDA with `tensorrt` installed, build/reuse a cached FP16 TensorRT engine under `$HOOPSTATS_DATA_DIR/models`; falls back to PyTorch if export fails. Set `false` to force PyTorch |

On an NVIDIA GPU, installing the `tensorrt` package into the same environment
enables automatic TensorRT FP16 export: the first analysis for a model/imgsz/device
builds a cached `.engine` under `$HOOPSTATS_DATA_DIR/models` (one-time, can take a
minute), subsequent runs reuse it, and any export/load failure falls back to the
PyTorch detector. The engine is rebuilt if the model weights or image size change.
For a newly built or unvalidated engine, parity is checked on up to 4 sampled
frames (1–4 per attempt, retrying in 4-frame windows while evidence is
inconclusive): the same frames run through both TensorRT and PyTorch, and
detections must match within tolerance. On mismatch the detector logs a warning
and switches its cached detector to PyTorch for the rest of the process; passing
engines are marked validated in the sidecar metadata beside the `.engine`. If
the PyTorch reference model cannot be loaded, the TensorRT engine stays active
without validation.

The worker log prints the chosen device and detector options
(`YOLO detector yolo11n.pt on cuda:0 (imgsz=640, ball_conf=0.10, backend=...`),
and the Setup screen's progress bar advances through the tracking stage
(30% → 75%) as frames are processed rather than sitting at 30% until it ends.
The identity stage (jersey-number OCR) runs its Tesseract calls in parallel
(up to 8 workers) and reports progress from 80% → 89%. When calibration views
are available, OCR runs first on on-court tracks (so auto-assigned teams reach
the event detectors) and then on off-court tracks that produced candidate
calls. OCR crops are enlarged,
converted to grayscale, CLAHE-contrasted, sharpened, Otsu-thresholded and
border-padded before Tesseract. Auto-assignment requires at least two reads for
the same number, at least 60% agree, average confidence ≥ `0.90`, every read for
the winning number ≥ `0.85`, and no conflicting number at ≥ `0.50`. Setup
suggestions use the same multi-read idea with lower display thresholds (≥ two
reads, ≥ 60% share, average ≥ `0.60`, each winning read ≥ `0.50`, conflicts
< `0.50`, unique team-resolved roster match) and never assign automatically.

Per-game overrides live on the game (`Setup → Video & game → Tracking`, or
`PATCH /api/games/{id}` with `tracking_fps`, `tracking_batch_size`,
`tracking_device`, `tracking_model`, `tracking_imgsz` and
`tracking_ball_conf`). `tracking_fps` must be in `(0, 120]`, batch size a
positive integer, device one of `auto`, `cpu`, `cuda`, `cuda:<n>` or `mps`,
model a YOLO `.pt` filename such as `yolo11s.pt`, image size an integer in
`[32, 4096]`, and ball confidence in `(0, 1]`. A
non-null override replaces the Settings/env default for that game's next
analysis (including `HOOPSTATS_DEVICE` when a device is set). To clear an
override back to the default, send an empty string (or `auto`/`default` for
numeric fields); explicit `null` is rejected like other game fields. For the
device, `auto` (Setup's "Auto (detect)") is a real override that ignores
`HOOPSTATS_DEVICE`, while "Auto (settings)" / `""` clears it. The effective
fps, batch size, resolved device, model, image size and ball confidence are
logged at INFO and recorded in the game's capabilities as `tracking.fps`,
`tracking.batch_size`, `tracking.device`, `tracking.model`, `tracking.imgsz`
and `tracking.ball_conf` (shown in Setup as "Last run: 10 fps · batch 8 ·
cuda:0 · yolo11n.pt @ 640 px · ball conf 0.10"). A redetect keeps the previous
run's tracking values. Changing the model, image size, ball confidence or
ball-tracking env knobs also invalidates a saved tracking checkpoint so a
resumed run never mixes detector settings.

For small or far players and a fast-moving ball on wide footage, try
`yolo11s.pt` or `yolo11m.pt`, `imgsz` `1280` or `1920`, and a lower ball
confidence such as `0.08`; when the ball jumps between samples or is occluded
for a few frames, raise `HOOPSTATS_BALL_MAX_DIST` or
`HOOPSTATS_BALL_MAX_MISSES`. Larger models and image sizes take more GPU time
and the weights download the first time they are used. Ball association uses
constant-velocity prediction, so a short occlusion can be bridged without
letting a nearby false blob steal the track. Player association predicts the
next centre from velocity, rejects jumps beyond `1.5` box heights, and scores
box overlap plus distance together with jersey-colour similarity, which keeps
crossing or overlapping players from swapping tracks between teams. Short
occlusion fragments are stitched back into player tracks (same colour and
motion continuity) and ball tracks (velocity prediction) after tracking;
association version keys invalidate old checkpoints. Ball stitching only
bridges closed gaps longer than the default 3-miss tolerance (`0.4 s` at 10 fps)
up to 2 s, so lowering `HOOPSTATS_BALL_MAX_MISSES` still splits short gaps.
Long stationary ball tracks (8+ samples moving less than 25 px total) are
ignored by the trajectory detectors as false positives.

Detector safety gates keep noisy calls out of the queue: duplicate or
opposite-hoop shots within 2 s keep only the strongest, shots farther than 12 m
from the hoop are rejected, and when a game has 6+ player tracks a live-play
gate requires at least 3 on-court active players (skipped when calibration does
not cover the event time). Made shots with release-to-rim flight > 2.5 s and
short rim-only blips are dropped. Free throws require a free-throw-line dweller
with lane setup or a clear approach arc; occluded releases stay low-confidence
free throws (capped at `0.84`), while dead-ball and below-rim blips are
rejected. Rebounds require a missed shot/free-throw parent (shot parent
confidence ≥ `0.85`, free throw ≥ `0.80`), miss flight and rebound delay ≤
`2.5 s`, and a plausible court location; untrusted locations cap rebound
confidence at `0.74`.

When the base detector is the built-in YOLO detector, `HOOPSTATS_MOTION_BALL`
(default `true`) also runs a lightweight OpenCV orange-blob tracker on each
frame and adds moving ball candidates that YOLO missed, deduplicating any
overlap with YOLO's own ball boxes. Candidates must be compact, round-ish
orange blobs that overlap frame-to-frame pixel changes and keep moving at
ball-like per-frame speed, so static orange objects and moving crowd/clothing
are largely filtered out. Set `HOOPSTATS_MOTION_BALL=false` to use YOLO
detections alone.
On NixOS with a CUDA torch wheel, run inside `nix-shell` (or export
`LD_LIBRARY_PATH=/run/opengl-driver/lib:$LD_LIBRARY_PATH`) so `libcuda.so.1`
is found; otherwise the same torch silently falls back to CPU.

Open <http://127.0.0.1:8000/> for the web UI and <http://127.0.0.1:8000/docs> for the interactive API docs. Data (SQLite database and uploaded videos) goes to `data/` by default; set `HOOPSTATS_DATA_DIR` to change it.

SQLite runs in WAL mode with `synchronous=FULL` by default, keeping committed transactions durable across power loss. Set `HOOPSTATS_SQLITE_WAL_NORMAL=true` to opt into `synchronous=NORMAL` for faster commits: writes stay consistent and durable across application crashes, but recent committed transactions may be rolled back after power loss or an OS crash. The option applies only when WAL mode is active; rollback-mode databases stay at `synchronous=FULL`.

The API covers teams and rosters, games and video upload, period markers, calibration presets, tracks and segments, manual and automatic events, the review queue, derived stats (`GET /api/games/{id}/stats`), game exports and background analysis.

Game exports: `GET /api/games/{id}/export.csv` downloads the player box score plus one Total row per team (confirmed events only, percentages as whole numbers, 0 when there are no attempts, minutes as `m:ss`); `GET /api/games/{id}/export.json` downloads the game, team rosters, `stats`, all effective events and periods. Both send an attachment filename slugged from the game title and return 404 for an unknown game.

### API examples

Create two teams first with `POST /api/teams` (`{"name": "Home"}` and
`{"name": "Away"}`); the examples below assume their ids are `1` and `2` and
that the created game gets id `1`.

```bash
# Create a game (201); response includes the new game id.
curl -sS -X POST http://127.0.0.1:8000/api/games \
  -H 'Content-Type: application/json' \
  -d '{"title": "Friday pickup", "home_team_id": 1, "away_team_id": 2, "court_standard": "FIBA"}'

# Upload the video, then queue analysis (202, status "queued").
curl -sS -X POST http://127.0.0.1:8000/api/games/1/video -F 'file=@game.mp4'
curl -sS -X POST http://127.0.0.1:8000/api/games/1/analysis

# Poll the analysis job (stage, progress, status) and fetch confirmed-only stats.
curl -sS http://127.0.0.1:8000/api/games/1/analysis
curl -sS http://127.0.0.1:8000/api/games/1/stats
```

## Web UI

The web UI is served by the same FastAPI process from `src/hoopstats/web/`
(plain HTML/CSS/TypeScript; the browser loads the committed compiled `lib.js`
and `app*.js` modules, so there is no build step at runtime; Inter is embedded so it works
offline). Edit the TypeScript sources in `src/hoopstats/web/ts/` and run
`npm ci --ignore-scripts && npm run build` to regenerate the served files. It
starts empty: add two teams and their rosters on **Games**, create a game,
then upload the video, set periods, pick or save calibration and run the
analysis on **Setup**.

- **Review** shows one pending call at a time with the footage seeked to it, a
  confidence gauge against the detector threshold for that event type
  (`GET /api/config`), queue cards, and the evidence panel on the right: facts,
  the shot chart with the call's release outlined, identity assignment through
  the track segment, and manual tags (FT made/miss, rebound, steal, block,
  turnover, foul). A filter bar above the queue narrows pending calls by period,
  type group (Shots, Free throws, Rebounds+Assists, Other), team, player status
  (All / Needs player / Has player) and confidence
  (All / Below line / At-or-above line, using each event type's configured
  detector threshold), with a **Jump to call** select and a guarded
  **Scratch N low-conf** bulk action for filtered pending calls below their
  type's confidence threshold (free throws are excluded unless the **Free
  throws** type filter is active, since their confidence is capped at `0.84`);
  the call counter, keyboard stepping and post-decision
  selection all stay within the filtered calls and the sidebar badge still
  shows the total pending count. The meta row shows the
  game clock (period label plus elapsed time in the period, e.g. `Q1 07:42`)
  next to the video timestamp when the call falls in a configured period.
  Keys: `C` confirm, `R` reject, `N`/`P` step through the queue,
  `Z` undo the last decision. Confirming or scratching shows a toast with
  **Undo** (bulk scratch records one batch undo step), and a **Recently decided**
  list keeps the last calls reversible and
  editable: undoing returns an automatic candidate to `pending` (it leaves the
  stats and goes back to the queue). Re-opening a shot also re-opens the
  linked assist/rebound calls; confirming a shot confirms its linked automatic
  assist/rebound calls that clear their own confidence threshold, scratching it
  scratches them, and an undo restores them to pending. A re-opened call is kept as-is across a redetect (no duplicate, no
  silent loss). Quick-editing a call's team overrides just that call, so tracks
  that switch players can be corrected without relabelling every event on the
  track. **Edit** on a
  decided call opens a panel for player, time, made/missed, points and court
  spot. Recently decided lists four calls with a **Show all** toggle for the
  full history; a **Manual calls** panel lists every manual event with Edit and
  Delete. Manual tags added to the current call are listed with a × to remove
  them (the toast also offers Undo), and **Add a call by hand** opens a small
  form (type, player, time) for calls the detectors missed, even when the queue
  is empty. While an analysis job is running, Review shows its stage and
  progress. The `<video>` element is kept across call switches and panel
  re-renders, so its position survives; it only seeks when the selected call
  changes and pauses when you leave Review.
- **Stats** is the box score, team comparison and shot chart computed from
  confirmed events, with a note when pending calls are not counted yet, and
  **Download CSV** / **Download JSON** buttons for the game exports.
- **Setup** covers the analysis job (start, retry, restart with a confirmation
  prompt before clearing automatic results, progress, error and stored
  capabilities), game title, video upload (with a progress bar and percentage
  while a file uploads), court standard, periods, calibration (current
  source/quality, saved presets with Apply plus inline Rename and Delete,
  saving the current calibration as a preset, **manual four-corner
  calibration**: capture a frame, click the four court corners in order and
  save, and **known-point calibration**: capture a frame, pick visible court
  landmarks (center/free-throw circles, lane corners, 3-point arcs, hoops,
  corners), click them in any quantity >= 4, see a live projected preview of
  guides and hoops, then save) and identity (per-track team select calling
  `PUT /api/tracks/{id}`, per-segment player assignment and a **Split** control
  that splits a segment at a chosen `m:ss`/seconds time via
  `POST /api/segments/{id}/split`, with jersey reads as context; the identity
  card defaults to tracks that own calls, can filter to on-court tracks using
  the calibrated floor projection, and shows a jersey-read suggestion with a
  one-click **Use suggestion** action when the backend finds consistent reads
  for a unique roster player). Deleting a preset leaves games that already
  applied it calibrated (their stored court points are kept; only the preset
  link is cleared).
- **Games** lists games with their analysis state and pending count, creates
  games, manages teams and rosters (rename a team, add/edit/delete players,
  delete teams), and deletes games (with a confirm prompt).

API additions for the UI: `GET /api/config`, `GET /api/games/{id}/video` (range
capable), `DELETE /api/games/{id}` (also removes the game's files),
`PATCH /api/games/{id}/events/batch` (transactional batch updates with per-event
failure reporting, up to 1000 updates per request),
`PATCH /api/teams/{id}` (rename; 409 on duplicate name),
`DELETE /api/teams/{id}` (409 while a game uses the team),
`DELETE /api/players/{id}`, `PATCH /api/presets/{id}` (rename; 409 on
duplicate name), `DELETE /api/presets/{id}` (204; applied games keep their
stored calibration and lose only the preset link), `DELETE /api/events/{id}`
(manual events only) and `POST /api/calibration/preview` (validate arbitrary
known points and return the homography, rim-height hoop markers and projected
floor guides without saving).

`GET /api/games/{id}/video` streams the uploaded file with HTTP range support
for the `<video>` element, and `GET /api/config` exposes the detection
thresholds. `GET /api/games/{id}/identity` accepts optional `called_only=true`
and `on_court_only=true` filters and each returned track includes `event_count`,
`duration_s`, `on_court`, `on_court_ratio`, `suggested_player_id`,
`suggested_number` and `suggested_confidence` (suggestions require multiple
consistent jersey reads, are omitted for tracks with assigned segments, and
never assign players automatically).

## Analysis

- Automatic candidate events are currently always created as `pending`; auto-confirmation is disabled in the analysis and redetect runners. Segment evaluation labels and a matcher script live under `evals/game3/` and `scripts/eval_segment_labels.py` (unlabelled current events count against conservative precision).
- `POST /api/games/{id}/analysis` queues a background analysis job (`202`;
  `422` without a video, `409` while a job is active or when analysis is already
  complete — use restart to run it again). Tracking checkpoints periodically
  (every 30 s by default, `HOOPSTATS_TRACK_CHECKPOINT_INTERVAL_S`) to
  `tracking.partial.json` plus `tracking.partial.npz` crops and append-only
  `tracking.partial.closed.*.npz` shards for closed tracks in the game directory
  (no pickle files are loaded). Retrying a `failed` job clears the partial
  automatic results but keeps a valid checkpoint, so tracking skips the frames
  already processed and resumes progress from there; a corrupt or mismatched
  checkpoint (different video, fps or dimensions) is ignored and tracking starts
  from the beginning. The checkpoint and its shards are removed when tracking
  completes.
- `GET /api/games/{id}/analysis` reports the job: `status` is `idle`, `queued`,
  `running`, `done` or `failed`; `stage` walks through `probe`,
  `calibrating`, `tracking`, `identity`, `detecting`, then `done`; `progress`
  is 0–1 and `error` holds the failure message. On app startup leftover `queued`
  jobs resume and `running` jobs interrupted by the restart are marked `failed`
  so they can be retried.
- `POST /api/games/{id}/analysis/restart` resets automatic results and queues a
  fresh analysis (`202`; `409` while active). Tracks, jersey reads, automatic
  events, the stored `tracking.json` artifact and any tracking checkpoint are
  cleared; video, rosters, manual events and saved calibration presets are kept.
- Editing calibration (`PUT /api/games/{id}/calibration`) or changing a game's
  `court_standard` clears calibration-derived state (changing the court standard
  clears the calibration) and, when a tracking artifact exists, queues a
  `redetect` job that re-derives only pending automatic candidates from the
  stored `tracking.json`. Confirmed, rejected and manual events are never
  touched; confirmed assists keep their link to a pending shot when that shot is
  regenerated.
- `GET /api/games/{id}/jersey-reads` exposes the jersey-number evidence behind
  identity suggestions, and `PUT /api/tracks/{id}` (body `{"team_id": int|null}`)
  corrects a track's team: that track's automatic events move to the corrected
  team and later redetects reconcile team ids from the database, so the stored
  `tracking.json` does not need to be rewritten on every correction.

After each analysis the game stores `capabilities` describing what the
automatic detectors could do for this video: `calibration` (`available`,
`source`, `quality`), `camera_moved`, `hoop_visible`, `tracking`
(`player_tracks`, `ball_detected`, `far_players_small`), `jersey_ocr`,
`detectors` (`shot`, `assist`, `rebound`), and `manual_only` (event types that
can always be entered manually; steals, blocks, turnovers and fouls are
manual-only, while free throws may also appear as detector candidates).

Known limits: tracking samples at 10 fps by default (`HOOPSTATS_TRACK_FPS`);
a failed job keeps its tracking checkpoint so a retry resumes tracking from the
last saved batch instead of redoing all frames, but identity/detecting still
restart from scratch (there is no mid-identity resume) and an explicit restart
clears the checkpoint and redoes tracking from the start; redetect reuses the
stored tracking artifact; camera motion disables the automatic detectors for
that video; and without `tesseract` jersey OCR is unavailable, leaving identity
for review. A full-length game is still minutes of GPU time (much longer on
CPU) — trim footage or lower the tracking FPS while testing.

## Development

```bash
uv sync
uv run pre-commit install        # format/lint/sanity checks on every commit
uv run pre-commit run --all-files
uv run mypy src/hoopstats        # Python type check (config in pyproject.toml)
uv run pytest -q
npm ci --ignore-scripts && npm run build  # compile src/hoopstats/web/ts/*.ts -> served lib.js/app*.js
node --test tests/js/*.test.mjs  # frontend unit tests for src/hoopstats/web/lib.js
bash tests/e2e/run.sh            # browser e2e suite (needs Node, CHROME_BIN and ffmpeg; no npm/build)
```

The browser e2e suite (`tests/e2e/`) seeds a temporary data directory with a
generated video, starts uvicorn, drives headless Chromium over CDP, and covers
the review flow, undo/edit, manual calls, calibration, deletes and mobile
layout. It runs `tests/e2e/ui.mjs` with Node, so Node must be on `PATH`, but it
needs no npm install or build step: the served UI files are committed.

The web UI is written in TypeScript (`src/hoopstats/web/ts/`) with no framework
or bundler; `npm run build` (`tsc`) emits `src/hoopstats/web/lib.js` and
`src/hoopstats/web/app*.js`, which are committed so FastAPI serving needs no
Node and e2e needs no build step. Commit the rebuilt outputs with any TypeScript
change. Source maps are build artifacts used only for coverage mapping and are
gitignored.

### CI, SonarQube and branch protection

`.github/workflows/ci.yml` runs four jobs: `check` (pre-commit + mypy + pytest;
lint/mypy and tests run concurrently), `frontend` (TypeScript build + verifies
the committed `lib.js`/`app*.js` are up to date + Node unit tests), `e2e`
(preinstalled Google Chrome from the runner image, auto-detected by
`tests/e2e/run.sh`, + the browser suite) and `sonar` (generates Python and
JS coverage in parallel, then scans). Static `ffmpeg`/`ffprobe` come from the
local `.github/actions/setup-ffmpeg` composite action (BtbN build, cached with
`actions/cache`) instead of `apt-get`, which was slow and a third-party action
whose download was flaky on the 26.04 runners.

- **Actions and dependencies stay current.** Every third-party `uses:` in the
  workflow and the local composite action is pinned to a full 40-character
  commit SHA with a trailing version comment such as `# v7.0.1` (the Sonar
  auth action's `v1.2` branch and `v1.2.0` tag point at the same commit, noted
  as `# v1.2`), so a compromised or retagged release cannot change what CI
  runs. Dependabot (`.github/dependabot.yml`) opens weekly grouped pull
  requests for `uv` dependencies and GitHub Actions, keeping the versions and
  SHA pins fresh.
- **Python type checking.** The `check` job runs
  `uv run --locked --no-build mypy src/hoopstats` (locked dependencies, no
  source builds).
  The mypy settings in `pyproject.toml` are pragmatic rather than strict: missing
  stubs for optional/third-party packages such as `cv2`, `torch` and
  `ultralytics` are ignored, while obvious type errors in the app code fail CI.

- **SonarQube Cloud, secretless** (SonarQube auth + scan actions, both
  SHA-pinned): the job exchanges the GitHub
  OIDC token (`id-token: write`) for a short-lived project-scoped Sonar token,
  so no `SONAR_TOKEN` secret is stored. The `sonar` job generates Python
  coverage (`coverage.xml`) and JS coverage (`lcov.info` from the Node test
  reporter, with source maps) in parallel and scans in the same job, avoiding
  artifact upload/download and cross-job scheduling waits. It waits for the
  quality gate and fails if it does not pass. On SonarQube Cloud
  the repository must be bound to a project through the GitHub integration
  and an organization admin must enable **Secretless analysis for GitHub
  Actions**. `sonar-project.properties` keeps the project key/organization for
  local scanner runs. The `sonar` job is skipped for pull requests from forks
  (no OIDC token there). Self-hosted SonarQube Server is not covered by OIDC:
  for that, create the token on the server, add a `SONAR_TOKEN` secret and a
  `SONAR_HOST_URL` variable, and replace the auth step with
  `SONAR_TOKEN: ${{ secrets.SONAR_TOKEN }}` / `SONAR_HOST_URL: ${{ vars.SONAR_HOST_URL }}`
  env on the scan step.
- **Branch protection** on `main`: pull request required (0 approvals so the
  sole maintainer can merge their own PRs), the `check`, `frontend`, `e2e` and
  `sonar` checks must pass on an up-to-date branch, conversations must be
  resolved, force pushes and branch deletion are disabled. Admin enforcement is
  off for now so a maintainer can bypass in an emergency.

Ruff (lint + format, configured in `pyproject.toml`) and the pre-commit hooks are what CI runs, together with the test suite.

## Project layout

```text
src/hoopstats/
├── config.py, db.py, errors.py     # settings, SQLite schema, domain errors
├── rosters.py, games.py            # teams/players; games, video upload, periods
├── calibration.py                  # image-to-court homography, camera presets
├── tracks.py                       # tracks, segments, identity, splits
├── events.py                       # manual/auto events, thresholds, review queue
├── stats.py                        # box score, team totals, shot chart, minutes
├── pipeline/
│   ├── state.py, worker.py         # DB-backed job queue; in-process background worker
│   ├── video.py, court.py          # ffmpeg probe/frames; court and camera-motion detection
│   ├── detect.py, tracking.py      # pluggable YOLO detector, tracker, team clusters, artifact
│   ├── identity.py, geometry.py    # jersey reads and auto-assignment; hoop projection helpers
│   ├── runner.py                   # analysis and redetect orchestration, capabilities
│   └── detectors/                  # shot, assist and rebound rules over tracking data
├── api/                            # FastAPI app, shared deps, one router per domain
└── web/                            # Daylight Desk UI: index.html, app.css, fonts.css, compiled lib.js/app*.js, ts/ sources
tests/                              # pytest integration tests against SQLite + TestClient
```

## Roadmap

1. **Core service** — data, review workflow, derived stats, HTTP API (done).
2. **Processing pipeline** — video probe, automatic court calibration, player/ball tracking, jersey-number identity suggestions, shot/assist/rebound detectors, background worker (done).
3. **Web UI** — implemented: games and upload (with progress), setup (analysis, periods, calibration incl. four-corner and known-point picking with live preview plus preset apply/rename/delete, identity), roster management (team rename, player add/edit/delete), review with footage, confidence gauge, undo, edit, manual calls, stats and shot chart, delete flows.

## License

[MIT](LICENSE)
