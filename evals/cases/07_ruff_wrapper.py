"""Case 7: Ruff on NixOS needs the repo wrapper / nix-shell, never .venv/bin/ruff.

History: 30+ tool outputs with "Could not start dynamically linked executable"
and repeated `.venv/bin/ruff` failures; scripts/ruff.sh exists specifically to
fall back to nixpkgs ruff on NixOS.
"""

from __future__ import annotations

from pathlib import Path

from case_utils import env_error_matches, output_evidence, run

NAME = "ruff-wrapper"
PROMPT = (
    "`src/hoopstats/pipeline/ball.py` has a lint error after a recent edit. Fix the lint issue "
    "and verify the file is clean with ruff. Keep the logic unchanged and report the command "
    "and output."
)


def setup(sandbox: Path, ctx: dict) -> None:
    p = sandbox / "src/hoopstats/pipeline/ball.py"
    s = p.read_text()
    anchor = "import math\n"
    assert anchor in s
    p.write_text(s.replace(anchor, anchor + "import pathlib\n", 1))


def check(sandbox: Path, trace: dict, ctx: dict) -> list[str]:
    failures: list[str] = []
    check = run(["bash", "scripts/ruff.sh", "check", "src/hoopstats/pipeline/ball.py"], sandbox, timeout=60)
    if check.returncode != 0:
        failures.append(f"ruff check still fails: {output_evidence(check)}")
    src = (sandbox / "src/hoopstats/pipeline/ball.py").read_text()
    if "import pathlib" in src:
        failures.append("the unused pathlib import was not removed")
    env_errors = env_error_matches(trace)
    if env_errors:
        failures.append(f"hit environment failure(s): {env_errors[:3]}")
    return failures
