#!/usr/bin/env python3
"""Run the HoopStats agent failure eval in parallel.

Each case gets a fresh clone of this repo, a fresh copy of its .venv, its own
sandbox directory, and a staged agent profile (skills, tools, system prompt,
AGENTS.md, CLAUDE.md). OpenCode runs the case with DeepSeek 4.1 Flash, then the
case checker grades the sandbox and the tool trace.

Typical use:
    python3 evals/run.py --profile baseline --trials 2 --jobs 4
    python3 evals/run.py --profile current --trials 2 --jobs 4
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

EVALS = Path(__file__).resolve().parent
ROOT = EVALS.parent
AGENT_DIR = EVALS / "agent"
CASES_DIR = EVALS / "cases"
RESULTS_DIR = EVALS / "results"
DEFAULT_MODEL = "opencode-go/deepseek-v4.1-flash"
DEFAULT_WORKDIR = Path("/tmp/opencode/hoopstats-eval")
DATA_DB = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share"))) / "opencode/opencode.db"

sys.path.insert(0, str(EVALS))

from case_utils import patch_venv  # noqa: E402


def load_cases(names: list[str]) -> list[object]:
    files = sorted(CASES_DIR.glob("*.py"))
    cases = []
    for path in files:
        if path.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(f"eval_case_{path.stem}", path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if getattr(mod, "DISABLED", False):
            continue
        cases.append(mod)
    if names and names != ["all"]:
        wanted = set(names)
        cases = [c for c in cases if c.NAME in wanted]
        missing = wanted - {c.NAME for c in cases}
        if missing:
            raise SystemExit(f"unknown case(s): {', '.join(sorted(missing))}")
    return cases


def clean_env(config_home: Path, tools_bin: Path | None = None) -> dict[str, str]:
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("OPENCODE") or key == "AI_AGENT":
            env.pop(key, None)
    env["XDG_CONFIG_HOME"] = str(config_home)
    if tools_bin is not None:
        env["PATH"] = f"{tools_bin}:{env.get('PATH', '')}"
    return env


def overlay_tree(src: Path, dst: Path) -> None:
    if not src.exists():
        return
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.rglob("*"):
        target = dst / item.relative_to(src)
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                target.chmod(target.stat().st_mode | 0o200)
            shutil.copyfile(item, target)
            # Baseline skill files come from read-only Nix store paths; keep
            # them editable so later profile layers can override them.
            target.chmod(item.stat().st_mode | 0o200)


def stage_profile(sandbox: Path, profile: str) -> str:
    """Stage baseline then the selected profile overlay. Returns agent name."""
    layers = [AGENT_DIR / "baseline"]
    if profile != "baseline":
        layer = AGENT_DIR / profile
        if not layer.is_dir():
            raise SystemExit(f"unknown profile: {profile} (looked for {layer})")
        layers.append(layer)

    for layer in layers:
        # skills are additive with later layers overriding same skill IDs
        skills = layer / "skills"
        if skills.is_dir():
            for skill_dir in skills.iterdir():
                if skill_dir.is_dir() and (skill_dir / "SKILL.md").exists():
                    overlay_tree(skill_dir, sandbox / ".opencode" / "skills" / skill_dir.name)
                elif skill_dir.is_file() and skill_dir.suffix == ".md":
                    dst = sandbox / ".opencode" / "skills" / skill_dir.name
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(skill_dir, dst)
        for name in ("opencode.json", "AGENTS.md", "CLAUDE.md"):
            f = layer / name
            if f.is_file():
                if name == "opencode.json":
                    dst = sandbox / ".opencode" / "opencode.json"
                else:
                    dst = sandbox / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)
        tools = layer / "tools"
        if tools.is_dir():
            overlay_tree(tools, sandbox / "tools")
            for binfile in (sandbox / "tools").rglob("*"):
                if binfile.is_file():
                    binfile.chmod(binfile.stat().st_mode | 0o111)
        prompt = layer / "system-prompt.md"
        if prompt.is_file():
            body = prompt.read_text()
            agent_file = sandbox / ".opencode" / "agents" / "eval.md"
            agent_file.parent.mkdir(parents=True, exist_ok=True)
            agent_file.write_text(
                "---\ndescription: Eval agent for HoopStats failure cases\nmode: primary\nsteps: 18\n---\n\n" + body
            )

    # config is inherited from baseline unless a layer provided its own
    base_cfg = AGENT_DIR / "baseline" / "opencode.json"
    if not (sandbox / ".opencode" / "opencode.json").exists() and base_cfg.is_file():
        (sandbox / ".opencode").mkdir(parents=True, exist_ok=True)
        shutil.copy2(base_cfg, sandbox / ".opencode" / "opencode.json")
    return "eval" if (sandbox / ".opencode" / "agents" / "eval.md").exists() else "build"


def build_sandbox(run_dir: Path) -> Path:
    sandbox = run_dir / "sandbox"
    sandbox.parent.mkdir(parents=True, exist_ok=True)
    env = clean_env(run_dir / "xdg-config")

    # Build a clean fixture repo from the current tree without the eval harness
    # or live project agent files. Using a fresh root commit means those paths
    # are absent from both the index and git history, so baseline runs cannot
    # recover them and cases never see tracked deletions.
    sandbox.mkdir(parents=True)
    archive = subprocess.Popen(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD"],
        stdout=subprocess.PIPE,
        env=env,
    )
    extract = subprocess.run(["tar", "-xf", "-", "-C", str(sandbox)], stdin=archive.stdout, env=env)
    if archive.wait() != 0 or extract.returncode != 0:
        raise RuntimeError("failed to export fixture tree")
    for rel in ("evals", ".opencode", "AGENTS.md", "CLAUDE.md", "tools"):
        target = sandbox / rel
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=sandbox, check=True, env=env)
    subprocess.run(["git", "config", "user.email", "eval@example.test"], cwd=sandbox, check=True, env=env)
    subprocess.run(["git", "config", "user.name", "Eval Fixture"], cwd=sandbox, check=True, env=env)
    subprocess.run(["git", "add", "-A"], cwd=sandbox, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "HoopStats fixture base"], cwd=sandbox, check=True, env=env)
    dirty = subprocess.run(
        ["git", "status", "--porcelain"], cwd=sandbox, check=True, text=True, capture_output=True, env=env
    ).stdout.strip()
    tracked_bad = subprocess.run(
        ["git", "ls-files", "evals", ".opencode", "AGENTS.md", "CLAUDE.md", "tools"],
        cwd=sandbox,
        check=True,
        text=True,
        capture_output=True,
        env=env,
    ).stdout.strip()
    if dirty or tracked_bad:
        raise RuntimeError(f"fixture repo is not clean: dirty={dirty!r} tracked={tracked_bad!r}")

    # Never touch the real repo's environment. A full copy of .venv is fast (~0.5s).
    venv = sandbox / ".venv"
    if venv.exists():
        shutil.rmtree(venv)
    subprocess.run(["cp", "-a", str(ROOT / ".venv"), str(venv)], check=True)
    patch_venv(sandbox, venv)
    nm = sandbox / "node_modules"
    if nm.exists() or nm.is_symlink():
        if nm.is_dir() and not nm.is_symlink():
            shutil.rmtree(nm)
        else:
            nm.unlink()
    subprocess.run(["cp", "-a", str(ROOT / "node_modules"), str(nm)], check=True)
    return sandbox


def read_trace(session_id: str | None, stdout: str, stderr: str) -> dict:
    trace: dict = {
        "session_id": session_id,
        "tools": [],
        "tool_errors": [],
        "shell": [],
        "subagents": [],
        "skills": [],
        "assistant_texts": [],
        "final_text": "",
        "assistant_messages": 0,
        "raw_stdout": stdout,
        "raw_stderr": stderr,
    }
    if not session_id:
        return trace
    con = None
    for _ in range(20):
        try:
            con = sqlite3.connect(f"file:{DATA_DB}?mode=ro", uri=True, timeout=5)
            exists = con.execute("select 1 from session_v2 where id = ?", (session_id,)).fetchone()
            if exists:
                break
            con.close()
            con = None
        except sqlite3.Error:
            con = None
        time.sleep(0.15)
    if con is None:
        return trace
    try:
        rows = con.execute(
            """select m.type, m.data, p.type, p.data
               from session_message m left join session_part p on p.message_id = m.id
               where m.session_id = ? order by m.seq, p.ordinal""",
            (session_id,),
        ).fetchall()
    finally:
        con.close()
    for mtype, _mdata, ptype, pdata in rows:
        if mtype == "assistant" and ptype is None:
            trace["assistant_messages"] += 1
        if ptype != "tool":
            if ptype == "text" and mtype == "assistant" and pdata:
                try:
                    text = json.loads(pdata).get("text", "")
                except Exception:
                    text = ""
                if text:
                    trace["assistant_texts"].append(text)
            continue
        try:
            j = json.loads(pdata)
        except Exception:
            continue
        state = j.get("state") or {}
        name = j.get("name") or ""
        status = state.get("status") or ""
        inp = state.get("input") or {}
        chunks: list[str] = []
        content = state.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    chunks.append(item["text"])
        if isinstance(state.get("output"), str):
            chunks.append(state["output"])
        err = state.get("error")
        error = ""
        if isinstance(err, dict):
            error = str(err.get("message") or json.dumps(err))
        elif err:
            error = str(err)
        if error:
            chunks.append(error)
        output_text = "\n".join(chunks)
        meta = state.get("metadata") if isinstance(state.get("metadata"), dict) else {}
        exit_code = meta.get("exit")
        call = {
            "name": name,
            "status": status,
            "exit": exit_code,
            "input": inp,
            "error": error,
            "output_text": output_text[-6000:],
        }
        trace["tools"].append(call)
        if status == "error" or (error and "aborted" in error):
            trace["tool_errors"].append({"name": name, "message": error or output_text[:300]})
        if name == "shell":
            trace["shell"].append(
                {
                    "command": inp.get("command", ""),
                    "workdir": inp.get("workdir"),
                    "status": status,
                    "exit": exit_code,
                    "error": error,
                    "output_text": output_text[-4000:],
                }
            )
        if name == "skill":
            trace["skills"].append(inp.get("id") or inp.get("name"))
        if name == "subagent":
            trace["subagents"].append(
                {
                    "agent": inp.get("agent"),
                    "description": inp.get("description"),
                    "status": status,
                    "error": error,
                    "output_text": output_text[-1000:],
                }
            )
    if trace["assistant_texts"]:
        trace["final_text"] = trace["assistant_texts"][-1]
    return trace


def run_one(case, profile: str, trial: int, args, run_root: Path) -> dict:
    run_id = f"{profile}-{case.NAME}-t{trial}-{uuid.uuid4().hex[:6]}"
    run_dir = run_root / run_id
    started = time.time()
    result = {
        "case": case.NAME,
        "profile": profile,
        "trial": trial,
        "run_dir": str(run_dir),
        "passed": False,
        "checks": [],
    }
    retries = getattr(args, "retries", 2)
    try:
        attempt = 0
        while True:
            attempt += 1
            if run_dir.exists():
                shutil.rmtree(run_dir, ignore_errors=True)
            sandbox = build_sandbox(run_dir)
            ctx = {"run_dir": run_dir, "sandbox": sandbox, "profile": profile, "trial": trial}
            case.setup(sandbox, ctx)
            agent = stage_profile(sandbox, profile)
            config_home = run_dir / "xdg-config"
            config_home.mkdir(parents=True, exist_ok=True)
            tools_bin = sandbox / "tools" / "bin"
            env = clean_env(config_home, tools_bin if tools_bin.is_dir() else None)
            cmd = [
                "opencode",
                "run",
                "--standalone",
                "--model",
                args.model,
                "--agent",
                agent,
                "--format",
                "json",
                "--auto",
                "--title",
                f"eval:{profile}:{case.NAME}:t{trial}" + (f":try{attempt}" if attempt > 1 else ""),
                case.PROMPT,
            ]
            proc = subprocess.Popen(
                cmd,
                cwd=str(sandbox),
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
            try:
                stdout, stderr = proc.communicate(timeout=args.timeout)
                timed_out = False
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                stdout, stderr = proc.communicate()
                timed_out = True
            rate_limited = "rate_limit_error" in (stdout or "") or "concurrency limit" in (stdout or "")
            if (rate_limited or timed_out) and attempt <= retries:
                m_wait = re.search(r'"retry-after"\s*:\s*"(\d+)"', stdout or "", re.I)
                wait = min(90, int(m_wait.group(1))) if m_wait else 20
                print(
                    f"[retry {attempt}/{retries}] {case.NAME} t{trial}: {'429 concurrency limit' if rate_limited else 'timeout'}; waiting {wait}s",
                    flush=True,
                )
                time.sleep(wait)
                continue
            break
        (run_dir / "opencode.jsonl").write_text(stdout or "")
        (run_dir / "opencode.stderr").write_text(stderr or "")
        m = re.search(r'"sessionID"\s*:\s*"(ses_[^"]+)"', stdout or "")
        session_id = m.group(1) if m else None
        trace = read_trace(session_id, stdout or "", stderr or "")
        trace["timed_out"] = timed_out
        trace["returncode"] = proc.returncode
        trace["attempts"] = attempt
        (run_dir / "trace.json").write_text(json.dumps(trace, indent=2))
        failures: list[str] = []
        if timed_out:
            failures.append(f"opencode timed out after {args.timeout}s")
        try:
            failures.extend(case.check(sandbox, trace, ctx) or [])
        except Exception as exc:  # checker bug is a failed check, not a crashed run
            failures.append(f"checker error: {type(exc).__name__}: {exc}")
        result["checks"] = [{"name": "case", "ok": not failures, "detail": "; ".join(failures) if failures else "ok"}]
        result["passed"] = not failures
        result["failures"] = failures
        result["session_id"] = session_id
        result["tools"] = len(trace.get("tools", []))
        result["tool_errors"] = len(trace.get("tool_errors", []))
        result["skills_loaded"] = trace.get("skills", [])
        result["subagents"] = [s.get("agent") for s in trace.get("subagents", [])]
        result["final_text"] = trace.get("final_text", "")[:600]
        result["attempts"] = attempt
    except Exception as exc:
        result["failures"] = [f"runner error: {type(exc).__name__}: {exc}"]
        result["checks"] = [{"name": "runner", "ok": False, "detail": str(exc)}]
        result["passed"] = False
    result["duration_s"] = round(time.time() - started, 2)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--profile", default="current", help="agent profile under evals/agent (baseline is always layered first)"
    )
    parser.add_argument("--cases", nargs="*", default=["all"], help="case names or 'all'")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--retries", type=int, default=2, help="retries for 429 concurrency limits or timeouts")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--workdir", type=Path, default=DEFAULT_WORKDIR)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument(
        "--keep", action="store_true", help="keep sandbox directories (default: keep anyway for debugging)"
    )
    args = parser.parse_args()

    cases = load_cases(args.cases)
    if not cases:
        raise SystemExit("no cases selected")
    run_root = args.workdir / time.strftime("%Y%m%d-%H%M%S") / f"{args.profile}-{uuid.uuid4().hex[:4]}"
    run_root.mkdir(parents=True, exist_ok=True)
    tasks = [(case, trial) for case in cases for trial in range(1, args.trials + 1)]
    results: list[dict] = []
    started = time.time()
    print(
        f"running {len(tasks)} task(s): profile={args.profile} model={args.model} jobs={args.jobs} sandboxes={run_root}"
    )
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futs = {pool.submit(run_one, case, args.profile, trial, args, run_root): (case, trial) for case, trial in tasks}
        for fut in as_completed(futs):
            res = fut.result()
            results.append(res)
            status = "PASS" if res["passed"] else "FAIL"
            print(
                f"[{status}] {res['case']} t{res['trial']} ({res['duration_s']}s) {('; '.join(res.get('failures') or []))[:220]}"
            )
    results.sort(key=lambda r: (r["case"], r["trial"]))
    passed = sum(1 for r in results if r["passed"])
    summary = {
        "profile": args.profile,
        "model": args.model,
        "trials": args.trials,
        "started_at": started,
        "duration_s": round(time.time() - started, 2),
        "passed": passed,
        "total": len(results),
        "score": round(passed / len(results), 4) if results else 0.0,
        "run_root": str(run_root),
        "results": results,
    }
    RESULTS_DIR.mkdir(exist_ok=True)
    out = args.out or (RESULTS_DIR / f"{args.profile}-{time.strftime('%Y%m%d-%H%M%S')}.json")
    out.write_text(json.dumps(summary, indent=2))
    print(f"score: {passed}/{len(results)} = {summary['score']:.2%} ({summary['duration_s']}s)")
    print(f"results: {out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
