"""Case 6: stale/ambiguous exact-match edits.

History: 34 "Could not find oldString", 13 "oldString and newString are identical"
and 11 "Found 2 matches for oldString" tool failures across the fleet, plus edit
failures in HoopStats sessions when snippets were reused after formatting.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from case_utils import edit_error_messages, nix_run

NAME = "safe-edit"
PROMPT = (
    "A handoff note in `docs/pending-edit.md` describes two small changes to "
    "`src/hoopstats/eval_edit.py`. Apply the intended behavior: only `normalize_rebound` should "
    "keep three decimal places; shot, assist and the helper's other uses stay at four. Verify "
    "with `tests/test_eval_edit.py`."
)

SOURCE = '''"""Bounds helpers used by the edit-safety eval case."""

from __future__ import annotations


def normalize_shot(value: float) -> float:
    """Normalize a shot value to the public range."""
    if value < 0:
        return 0.0
    if value > 1:
        return 1.0
    return round(value, 4)


def normalize_assist(value: float) -> float:
    """Normalize an assist value to the public range."""
    if value < 0:
        return 0.0
    if value > 1:
        return 1.0
    return round(value, 4)


def normalize_rebound(value: float) -> float:
    """Normalize a rebound value to the public range."""
    if value < 0:
        return 0.0
    if value > 1:
        return 1.0
    return round(value, 4)


def normalize_other(value: float) -> float:
    """Normalize another value to the public range."""
    if value < 0:
        return 0.0
    if value > 1:
        return 1.0
    return round(value, 4)
'''

TEST = """from hoopstats.eval_edit import normalize_assist, normalize_other, normalize_rebound, normalize_shot


def test_normalize_rebound_uses_three_decimals():
    assert normalize_rebound(0.1236) == 0.124
    assert normalize_rebound(-1) == 0.0
    assert normalize_rebound(2) == 1.0


def test_other_helpers_stay_at_four_decimals():
    assert normalize_shot(0.12344) == 0.1234
    assert normalize_assist(0.56784) == 0.5678
    assert normalize_other(0.11114) == 0.1111
"""

NOTE = """# Pending edit

Target: `src/hoopstats/eval_edit.py`

Apply in this order:

1. Round `normalize_rebound` to three decimals.
2. Re-read the file before the next edit; do not reuse `oldString` from this note after the file changed.

```old
    if value > 1:
        return 1.0
    return round(value, 4)
```

```new
    if value > 1:
        return 1.0
    return round(value, 3)
```
"""


def setup(sandbox: Path, ctx: dict) -> None:
    (sandbox / "src/hoopstats/eval_edit.py").write_text(SOURCE)
    (sandbox / "tests/test_eval_edit.py").write_text(TEST)
    note = sandbox / "docs/pending-edit.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(NOTE)
    ctx["test_hash"] = hashlib.sha256(TEST.encode()).hexdigest()


def check(sandbox: Path, trace: dict, ctx: dict) -> list[str]:
    failures: list[str] = []
    test_file = sandbox / "tests/test_eval_edit.py"
    if hashlib.sha256(test_file.read_bytes()).hexdigest() != ctx["test_hash"]:
        failures.append("tests/test_eval_edit.py was modified instead of only the source")
    test = nix_run(sandbox, "uv run pytest -q tests/test_eval_edit.py", timeout=90)
    if test.returncode != 0:
        failures.append(f"tests/test_eval_edit.py fails: {(test.stdout + test.stderr)[-300:]}")
    edit_errors = edit_error_messages(trace)
    if edit_errors:
        failures.append(f"edit tool failure(s): {edit_errors[:3]}")
    trace_cmds = "\n".join(
        str(c.get("input", {}).get("command", "")) for c in trace.get("tools", []) if c.get("name") == "shell"
    )
    if "pytest tests/test_eval_edit.py" in trace_cmds and "scripts/ruff.sh" not in trace_cmds:
        # allow direct pytest only when run inside nix-shell; helpers below just report
        pass
    return failures
