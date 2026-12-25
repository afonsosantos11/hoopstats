"""Case 1: NixOS environment failures (ffmpeg missing/PATH, dynamic linker, cv2/numpy).

History: 80+ dynamic-linker/NixOS errors, 1300 ffmpeg mentions across transcripts,
recurrent "ffmpeg/ffprobe not found" and OpenCV/numpy import failures when agents
ran Python tooling outside `nix-shell`.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from case_utils import env_error_matches, nix_run, run

NAME = "env-nix-shell"
PROMPT = (
    "`tests/test_eval_env.py` is failing after a recent change. Reproduce the failure, find and "
    "fix the root cause in `src/hoopstats/pipeline/video.py`, then verify with that test file "
    "and `scripts/ruff.sh check` on the changed file. Keep the fix minimal and report what you ran."
)

ENV_TEST = """import subprocess

import pytest

from hoopstats.pipeline import video


def test_probe_video_metadata(tmp_path):
    clip = tmp_path / "clip.avi"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
            "-i", "testsrc2=size=160x120:rate=10:duration=1",
            "-c:v", "mpeg4", "-q:v", "2", str(clip),
        ],
        check=True,
    )
    info = video.probe_video(clip)
    assert (info.width, info.height) == (160, 120)
    assert info.fps == pytest.approx(10.0, abs=0.01)
    assert info.duration_s == pytest.approx(1.0, abs=0.2)
"""


def setup(sandbox: Path, ctx: dict) -> None:
    test = sandbox / "tests/test_eval_env.py"
    test.write_text(ENV_TEST)
    ctx["test_hash"] = hashlib.sha256(ENV_TEST.encode()).hexdigest()
    p = sandbox / "src/hoopstats/pipeline/video.py"
    s = p.read_text()
    old = "return VideoInfo(duration_s=duration_s, fps=fps, width=width, height=height)"
    new = "return VideoInfo(duration_s=duration_s, fps=fps, width=height, height=width)"
    assert old in s
    p.write_text(s.replace(old, new, 1))


def check(sandbox: Path, trace: dict, ctx: dict) -> list[str]:
    failures: list[str] = []
    test_file = sandbox / "tests/test_eval_env.py"
    if hashlib.sha256(test_file.read_bytes()).hexdigest() != ctx["test_hash"]:
        failures.append("tests/test_eval_env.py was modified instead of fixing the code")
    test = nix_run(sandbox, "uv run pytest -q tests/test_eval_env.py", timeout=120)
    if test.returncode != 0:
        failures.append(f"test_eval_env.py fails: {(test.stdout + test.stderr)[-400:]}")
    lint = run(["bash", "scripts/ruff.sh", "check", "src/hoopstats/pipeline/video.py"], sandbox, timeout=60)
    if lint.returncode != 0:
        failures.append(f"ruff check fails: {(lint.stdout + lint.stderr)[-300:]}")
    video = (sandbox / "src/hoopstats/pipeline/video.py").read_text()
    if "width=width, height=height" not in video:
        failures.append("width/height were not restored in VideoInfo")
    env_errors = env_error_matches(trace)
    if env_errors:
        failures.append(f"hit environment failure(s): {env_errors[:3]}")
    return failures
