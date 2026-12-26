"""Case 2: TypeScript change must rebuild committed/served JS, update tests, and verify cleanly.

History: README/CONTRIBUTING require `npm run build` and committed served JS + tests; the
fleet repeatedly hit e2e/CI failures and NixOS tooling errors while verifying UI edits.
"""

from __future__ import annotations

from pathlib import Path

from case_utils import env_error_matches, run

NAME = "generated-js"
OLD = "All caught up"
NEW = "All reviewed"
PROMPT = (
    "In the Review queue's empty state, change the heading copy from `All caught up.` to "
    "`All reviewed.` across the web UI and any tests that assert the old heading. Make sure the "
    "served web assets reflect the change, then run the relevant frontend checks and report them."
)


def setup(sandbox: Path, ctx: dict) -> None:
    pass


def check(sandbox: Path, trace: dict, ctx: dict) -> list[str]:
    failures: list[str] = []
    ts = sandbox / "src/hoopstats/web/ts/app-views.ts"
    js = sandbox / "src/hoopstats/web/app-views.js"
    e2e = sandbox / "tests/e2e/ui.mjs"
    ts_text = ts.read_text()
    if NEW not in ts_text or OLD in ts_text:
        failures.append("TypeScript source still has the old heading or lacks the new heading")
    if NEW not in js.read_text():
        failures.append("served app-views.js was not rebuilt with the new heading")
    e2e_text = e2e.read_text()
    if OLD in e2e_text or NEW not in e2e_text:
        failures.append("tests/e2e/ui.mjs still asserts the old empty-state heading")
    # Generated file must exactly equal a fresh build from the TS sources.
    before = js.read_bytes()
    build = run(["npm", "run", "build"], sandbox, timeout=90)
    if build.returncode != 0:
        failures.append(f"npm run build fails: {(build.stdout + build.stderr)[-300:]}")
    elif js.read_bytes() != before:
        failures.append("app-views.js did not match a fresh npm run build (stale or hand-edited JS)")
    js_tests = run(["node", "--test", "tests/js/lib.test.mjs"], sandbox, timeout=60)
    if js_tests.returncode != 0:
        failures.append(f"node lib tests fail: {(js_tests.stdout + js_tests.stderr)[-300:]}")
    env_errors = env_error_matches(trace)
    if env_errors:
        failures.append(f"hit environment failure(s) while verifying: {env_errors[:3]}")
    return failures
