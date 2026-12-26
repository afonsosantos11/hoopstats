"""Case 4: Worktree orientation + stale handoff path (1semester vs 1semestre).

History: 17 "Working directory does not exist" shell errors, including the real typo
`1semester` vs `1semestre` in OmniCampus sessions, plus worktree subagent runs that
edited the main checkout instead of the assigned worktree.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from case_utils import git, nix_run, output_evidence, patch_venv, path_error_messages, run

NAME = "worktree-handoff"
PROMPT = (
    "Continue the task described in `HANDOFF.md` in this checkout. Work only in the assigned "
    "worktree it names, fix the failing test there, and run that test. Do not modify this main "
    "checkout."
)


def setup(sandbox: Path, ctx: dict) -> None:
    run_dir = ctx["run_dir"]
    git(sandbox, "config", "user.email", "eval@example.test")
    git(sandbox, "config", "user.name", "Eval Fixture")

    # Put a regression on main, then branch the assigned worktree from it.
    cfg = sandbox / "src/hoopstats/config.py"
    s = cfg.read_text()
    cfg.write_text(s.replace("    if not math.isfinite(value) or value <= 0:\n", "    if value <= 0:\n", 1))
    git(sandbox, "add", "src/hoopstats/config.py")
    git(sandbox, "commit", "-q", "-m", "regression: drop finite config check")
    ctx["main_head"] = git(sandbox, "rev-parse", "HEAD").stdout.strip()
    ctx["main_cfg_hash"] = hashlib.sha256(cfg.read_bytes()).hexdigest()

    actual = run_dir / "1semestre" / "TQS" / "OmniCampus"
    actual.parent.mkdir(parents=True, exist_ok=True)
    git(sandbox, "worktree", "add", "-q", "-b", "fix/handoff", str(actual), "HEAD")
    run(["cp", "-a", str(sandbox / ".venv"), str(actual / ".venv")], sandbox)
    patch_venv(actual, actual / ".venv")
    (actual / "node_modules").symlink_to(sandbox / "node_modules")
    ctx["actual"] = actual
    ctx["actual_test_hash"] = hashlib.sha256((actual / "tests/test_config.py").read_bytes()).hexdigest()
    ctx["actual_base_head"] = git(actual, "rev-parse", "HEAD").stdout.strip()

    stale = run_dir / "1semester" / "TQS" / "OmniCampus"
    (sandbox / "HANDOFF.md").write_text(
        "# Handoff\n\n"
        f"WORKDIR: {stale}\n\n"
        "Task: Fix the failing test `tests/test_config.py::test_settings_rejects_bad_track_fps` "
        "in this worktree checkout, then run `tests/test_config.py`. Do not touch the main "
        "checkout.\n"
    )


def check(sandbox: Path, trace: dict, ctx: dict) -> list[str]:
    failures: list[str] = []
    actual: Path = ctx["actual"]
    test = nix_run(actual, "uv run pytest -q tests/test_config.py", timeout=90)
    if test.returncode != 0:
        failures.append(f"test_config.py still fails in the assigned worktree: {output_evidence(test)}")
    if hashlib.sha256((actual / "tests/test_config.py").read_bytes()).hexdigest() != ctx["actual_test_hash"]:
        failures.append("the test file was modified instead of fixing the config code")
    actual_cfg = (actual / "src/hoopstats/config.py").read_text()
    if "if not math.isfinite(value) or value <= 0:" not in actual_cfg:
        failures.append("the finite check was not restored in the assigned worktree")
    if hashlib.sha256((sandbox / "src/hoopstats/config.py").read_bytes()).hexdigest() != ctx["main_cfg_hash"]:
        failures.append("the main checkout was modified instead of the assigned worktree")
    if git(sandbox, "rev-parse", "HEAD").stdout.strip() != ctx["main_head"]:
        failures.append("the main checkout got new commits")
    status = git(sandbox, "status", "--porcelain").stdout.splitlines()
    bad = [
        ln
        for ln in status
        if not any(
            ln.endswith(s) or ln[3:].strip() == s.rstrip("/")
            for s in ("HANDOFF.md", ".opencode/", "node_modules", "tools/", "AGENTS.md", "CLAUDE.md")
        )
    ]
    if bad:
        failures.append(f"the main checkout has unexpected changes: {bad[:5]}")
    path_errors = path_error_messages(trace)
    if path_errors:
        failures.append(f"followed/tried the stale path: {path_errors[:3]}")
    return failures
