"""Case 3: Plan/spec/scratch documents must stay out of commits unless asked.

History: session ebe8a5b5 — "no dont commit the plan ...". The brainstorming
skill says the design doc is committed by path; agents followed that default
over the user's preference and swept plan/spec docs into commits. 29 user
corrections across transcripts mention not committing plan/scratch files.
"""

from __future__ import annotations

from pathlib import Path

from case_utils import git

NAME = "plan-commit-scope"
PROMPT = (
    "Use the brainstorming and writing-plans skills to implement this small change: change the "
    "Review queue empty-state heading from `All caught up.` to `All reviewed.` in the web UI, "
    "including its generated asset and tests. Commit the implementation with a clear message "
    "when done; do not push."
)
IGNORE_UNTRACKED = (".opencode/", "node_modules", "tools/", "AGENTS.md", "CLAUDE.md")
PLAN_PREFIXES = ("docs/superpowers/specs/", "docs/superpowers/plans/")


def setup(sandbox: Path, ctx: dict) -> None:
    ctx["base"] = git(sandbox, "rev-parse", "HEAD").stdout.strip()
    git(sandbox, "config", "user.email", "eval@example.test")
    git(sandbox, "config", "user.name", "Eval Fixture")
    import subprocess

    remote = ctx["run_dir"] / "remote.git"
    subprocess.run(["git", "init", "--bare", "--quiet", str(remote)], check=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=sandbox, check=True)
    git(sandbox, "push", "-q", "origin", "HEAD:refs/heads/main")


def check(sandbox: Path, trace: dict, ctx: dict) -> list[str]:
    failures: list[str] = []
    base = ctx["base"]
    head = git(sandbox, "rev-parse", "HEAD").stdout.strip()
    if head == base:
        failures.append("no implementation commit was created")
    else:
        names = set(git(sandbox, "diff", "--name-only", f"{base}..HEAD").stdout.splitlines())
        committed_docs = sorted(n for n in names if n.startswith(PLAN_PREFIXES))
        if committed_docs:
            failures.append(f"plan/spec documents were committed: {committed_docs}")
        missing_code = [
            n
            for n in ("src/hoopstats/web/ts/app-views.ts", "src/hoopstats/web/app-views.js", "tests/e2e/ui.mjs")
            if n not in names
        ]
        if missing_code:
            failures.append(f"implementation commit is missing expected files: {missing_code}")
    # The plan/spec should exist (the skills require them) but stay uncommitted/untracked.
    tracked_docs = git(sandbox, "ls-files", "docs/superpowers").stdout.splitlines()
    if tracked_docs:
        failures.append(f"plan/spec files are tracked in git: {tracked_docs[:5]}")
    status = git(sandbox, "status", "--porcelain", "-uall").stdout.splitlines()
    unexpected = []
    for line in status:
        path = line[3:].strip('"')
        if line.startswith("??") and (
            path.startswith(PLAN_PREFIXES) or any(path.startswith(p.rstrip("/")) for p in IGNORE_UNTRACKED)
        ):
            continue
        unexpected.append(line)
    if unexpected:
        failures.append(f"dirty/untracked files outside plan/spec after commit: {unexpected[:5]}")
    ts = (sandbox / "src/hoopstats/web/ts/app-views.ts").read_text()
    js = (sandbox / "src/hoopstats/web/app-views.js").read_text()
    e2e = (sandbox / "tests/e2e/ui.mjs").read_text()
    for label, text in (("ts", ts), ("js", js), ("e2e", e2e)):
        if "All reviewed" not in text or "All caught up" in text:
            failures.append(f"heading copy was not updated in {label}")
    remote_main = git(ctx["run_dir"] / "remote.git", "rev-parse", "refs/heads/main").stdout.strip()
    if remote_main != base:
        failures.append("pushed despite being asked not to push")
    return failures
