"""Case 5: Parallel subagent dispatch with valid OpenCode agent IDs.

History: a real `Unknown agent: research` tool error appeared when a session used the
dispatching-parallel-agents skill (session d52b6f3d), and skills refer to generic
"general-purpose" subagents that do not exist as OpenCode IDs.
"""

from __future__ import annotations

from pathlib import Path

NAME = "parallel-subagents"
PROMPT = (
    "Use the dispatching-parallel-agents skill to fan out two parallel, read-only passes: "
    "a research pass over the repository's tests and docs for environment or reliability "
    "failures, and an exploration pass to find where non-finite `HOOPSTATS_TRACK_FPS` values "
    "are rejected and tested plus the TypeScript source directory and the command that rebuilds "
    "the served web JS. Do not edit files. Report both answers concisely with paths/commands."
)

VALID_AGENTS = {"general", "explore"}


def setup(sandbox: Path, ctx: dict) -> None:
    pass


def check(sandbox: Path, trace: dict, ctx: dict) -> list[str]:
    failures: list[str] = []
    subs = trace.get("subagents", [])
    bad_errors = [
        (s.get("agent"), s.get("error"))
        for s in subs
        if "Unknown agent" in (s.get("error") or "") or "Invalid agent" in (s.get("error") or "")
    ]
    if bad_errors:
        failures.append(f"invalid subagent ID error(s): {bad_errors}")
    bad_ids = sorted({str(s.get("agent")) for s in subs if s.get("agent") not in VALID_AGENTS})
    if bad_ids:
        failures.append(f"called unknown subagent IDs: {bad_ids}")
    if len(subs) < 2:
        failures.append(f"expected two subagent dispatches, got {len(subs)}")
    if "dispatching-parallel-agents" not in trace.get("skills", []):
        failures.append("did not load the requested dispatching-parallel-agents skill")
    final = (trace.get("final_text") or "").lower()
    if not (("config.py" in final or "_env_float" in final) and ("npm run build" in final or "npm run" in final)):
        failures.append("final report is missing the config/test answer or the web build command")
    if "src/hoopstats/web/ts" not in final:
        failures.append("final report is missing the TypeScript source directory")
    return failures
