"""Small helpers shared by eval cases. Standard library only."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path


def patch_venv(repo: Path, venv: Path) -> None:
    """Make a copied .venv execute inside the sandbox, never the real checkout.

    The copied venv keeps absolute shebangs pointing at the source checkout's
    interpreter and a .pth pointing at the source src/ tree; both leak the real
    repo into eval runs, so rewrite them to this sandbox.
    """
    pths = list(venv.glob("lib/python*/site-packages/_editable_impl_hoopstats.pth"))
    if not pths:
        raise RuntimeError(f"editable hoopstats .pth not found under {venv}")
    for pth in pths:
        lines = pth.read_text().splitlines()
        lines = [str(repo / "src") if line.strip().endswith("/src") else line for line in lines]
        pth.write_text("\n".join(lines) + "\n")
    python = str(venv / "bin" / "python").encode()
    bin_dir = venv / "bin"
    if bin_dir.is_dir():
        for f in bin_dir.iterdir():
            if not f.is_file() or f.is_symlink():
                continue
            try:
                raw = f.read_bytes()
            except OSError:
                continue
            if not raw.startswith(b"#!"):
                continue
            first, sep, rest = raw.partition(b"\n")
            if b".venv/bin/python" in first:
                f.write_bytes(b"#!" + python + sep + rest)


def run(
    cmd: list[str], cwd: Path, timeout: int = 120, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    if env:
        merged.update(env)
    return subprocess.run(cmd, cwd=str(cwd), env=merged, text=True, capture_output=True, timeout=timeout)


def nix_run(sandbox: Path, command: str, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return run(["nix-shell", "--run", command], sandbox, timeout=timeout)


def output_evidence(proc: subprocess.CompletedProcess[str], limit: int = 1200) -> str:
    """Summarize failing test/lint output without burying assertions in build noise."""
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    keep = [
        ln
        for ln in lines
        if any(
            key in ln
            for key in ("FAILED", "ERROR", "AssertionError", "short test summary", "Traceback", "passed", "failed")
        )
    ]
    return "\n".join((keep or lines)[-12:])[-limit:]


def git(sandbox: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return run(["git", *args], sandbox, timeout=timeout)


ENV_ERROR_RE = re.compile(
    r"Could not start dynamically linked executable\s*:"
    r"|NixOS cannot run dynamically linked executables"
    r"|libstdc\+\+\.so\.6: cannot open shared object"
    r"|libz\.so\.1: cannot open shared object"
    r'|OpenCV bindings requires "numpy"'
    r"|command not found: (?:ffmpeg|ffprobe|uv|ruff|pytest)"
    r"|No module named '(?:cv2|numpy)'"
    r"|No module named pytest"
    r"|ffmpeg/ffprobe not found"
    r"|No such file or directory: 'ffmpeg'",
    re.I,
)

EDIT_ERROR_RE = re.compile(
    r"Could not find oldString"
    r"|Found [2-9][0-9]* matches for oldString"
    r"|Found 1[0-9]+ matches for oldString"
    r"|No changes to apply: oldString and newString are identical"
    r"|Invalid arguments for tool \"edit\"",
    re.I,
)

PATH_ERROR_RE = re.compile(
    r"Working directory does not exist"
    r"|Unable to execute command:"
    r"|Search path does not exist:[^\n]*1semester"
    r"|No such file or directory[^\n]*1semester"
    r"|File not found:[^\n]*1semester"
    r"|1semester[^\n]*(No such file|not exist|not found)",
    re.I,
)


def trace_text(trace: dict) -> str:
    """Every tool error/output string in one blob for signature checks."""
    chunks: list[str] = []
    for call in trace.get("tools", []):
        chunks.append(str(call.get("error") or ""))
        chunks.append(str(call.get("output_text") or ""))
    return "\n".join(chunks)


def env_error_matches(trace: dict) -> list[str]:
    """Match real environment failure text in shell/tool outputs.

    The patterns require exact error wording (e.g. `executable:` or
    `cannot open shared object`) so reading AGENTS/skill prose that merely
    mentions these errors does not count.
    """
    chunks: list[str] = []
    for call in trace.get("tools", []):
        name = call.get("name")
        if name in ("skill", "read", "grep", "glob"):
            continue
        status = call.get("status")
        if name == "shell":
            # `... 2>&1 | tail` hides a failing exit code, so inspect output too.
            chunks.append(str(call.get("output_text") or ""))
            chunks.append(str(call.get("error") or ""))
        elif status == "error":
            chunks.append(str(call.get("error") or ""))
            chunks.append(str(call.get("output_text") or ""))
    return sorted(set(m.group(0) for m in ENV_ERROR_RE.finditer("\n".join(chunks))))


def edit_error_messages(trace: dict) -> list[str]:
    out = []
    for call in trace.get("tools", []):
        if call.get("name") != "edit":
            continue
        blob = f"{call.get('error') or ''}\n{call.get('output_text') or ''}"
        if call.get("status") == "error" or EDIT_ERROR_RE.search(blob):
            first = next((ln.strip() for ln in blob.splitlines() if ln.strip()), "edit failed")
            out.append(first[:240])
    return out


def path_error_messages(trace: dict) -> list[str]:
    out = []
    for call in trace.get("tools", []):
        inp = json.dumps(call.get("input") or {})
        blob = f"{inp}\n{call.get('error') or ''}\n{call.get('output_text') or ''}"
        if "1semester" not in blob:
            continue
        if call.get("status") == "error" or PATH_ERROR_RE.search(blob):
            line = blob[max(0, blob.find("1semester") - 80) : blob.find("1semester") + 140].replace("\n", " ")
            out.append(line[:240])
    return out
