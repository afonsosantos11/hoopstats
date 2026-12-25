# AGENTS.md — HoopStats

Binding rules for coding agents in this repository. Read `CLAUDE.md` too; both are loaded.

## Environment (NixOS)

- `uv` and the pip-installed virtualenv binaries fail outside the project shell with NixOS dynamic-linker errors (or missing `libstdc++`/FFmpeg while collecting tests). Do not debug those as code bugs: run Python tooling inside the project shell.
  - Tests: `nix-shell --run 'uv run pytest -q'` (single file: `nix-shell --run 'uv run pytest -q tests/test_ball_detector.py'`).
  - Type check: `nix-shell --run 'uv run mypy src/hoopstats'`.
  - `ffmpeg`, `ffprobe` and `tesseract` are on `PATH` only inside `nix-shell`.
- Ruff: use `scripts/ruff.sh check <paths>` and `scripts/ruff.sh format <paths>`. Never invoke `.venv/bin/ruff` directly (NixOS cannot start that binary); `scripts/ruff.sh` falls back to the nixpkgs ruff.
- Browser e2e: `CHROME_BIN=<chrome> bash tests/e2e/run.sh`; it needs no npm build.
- Helper wrappers on `PATH` (when the eval/tooling profile is active): `hoopstats-test [pytest args]` runs pytest inside `nix-shell`; `ruff <args>` forwards to `scripts/ruff.sh`.

## Web UI and generated files

- Edit TypeScript in `src/hoopstats/web/ts/`. Never hand-edit the compiled `src/hoopstats/web/lib.js`, `app.js`, `app-state.js`, `app-views.js`, `app-core.js` or `app-actions.js`; run `npm run build` and commit the regenerated JS with the source change.
- Frontend checks: `node --test tests/js/*.test.mjs`; Python UI tests run under pytest in `nix-shell`.
- E2E waits should observe state, never fixed sleeps.

## Editing discipline

- Read the file immediately before editing and re-read after any formatter/build or intervening change. Include surrounding lines (the enclosing function/section) so `oldString` is unique; if a match is ambiguous or missing, re-read and use exact context instead of retrying the same text.
- If `oldString` and `newString` are identical, make no edit. Keep edits minimal and preserve unrelated code.
- A patch note, handoff or plan may contain a stale snippet. Verify it against the current file and adapt it; never send a stale snippet to `edit` unchanged.

## Git and workflow boundaries

- First run `pwd`, `git rev-parse --show-toplevel`, `git rev-parse --abbrev-ref HEAD` and `git status --short`.
- In a worktree/subagent task, work only in the named worktree/branch. Treat a handoff's WORKDIR path as untrusted text: run `git worktree list --porcelain` first, match the branch/checkout, and use only the absolute path git reports. Never `cd`, read, glob or run a shell command in a path copied from a handoff (it may contain typos like `1semester` vs `1semestre`); if it is absent, ignore it and use the git-reported path. Never modify the main checkout.
- Commit only when asked. Stage explicit paths (`git add <path>...`); never `git add -A` or `git add .`. Never commit plan/spec/scratch/ledger files under `docs/superpowers/**` or `.superpowers/**` unless the user explicitly asks. Never push, merge, open/update PRs, or post reviews unless explicitly asked.
- User instructions beat skill defaults: if a skill says to commit a design doc/plan but the user says not to, do not commit it.
- Do not raise PRs, push to main, force-push, or change repository settings/secrets.

## Skills, subagents and finishing

- Load the project skill that matches the workflow (for this repo: `hoopstats-dev`, plus `safe-editing`, `git-discipline` where relevant) before acting on it.
- For parallel independent work, use the subagent tool with agent ID `general` (implementation/research) or `explore` (read-only search). Only these subagent IDs exist; never call `research`, `general-purpose` or other invented IDs. Respect "no subagents" instructions.
- Use `/tmp` for scratch files, not the repository.
- Verify with the relevant tests/lint/typecheck, fix failures from your change, report what you ran and the result, then stop. Do not loop or keep working after the task is green.
