# CLAUDE.md — HoopStats

Read and follow `AGENTS.md` in this directory; it is binding for all agents (Claude and OpenCode). Key points:

- On NixOS run Python tooling inside `nix-shell --run '...'` (e.g. `nix-shell --run 'uv run pytest -q'`); ffmpeg/tesseract live in the shell. Use `scripts/ruff.sh`, never `.venv/bin/ruff`.
- Web UI: edit `src/hoopstats/web/ts/`, run `npm run build`; generated `src/hoopstats/web/*.js` must be updated with the TS and committed with it.
- Re-read files before editing; use unique surrounding context in `oldString`; never retry a failing edit unchanged or trust a stale snippet from notes.
- Verify worktree paths before using them (`git worktree list --porcelain`); work only in the assigned worktree, never the main checkout.
- Commit only when asked; stage explicit paths only (`git add <path>`), never `git add -A`; never commit plan/spec/scratch docs; never push/merge/post unless asked.
- Subagent IDs are `general` and `explore` only.
- Verify with tests/lint, report results, then stop.
