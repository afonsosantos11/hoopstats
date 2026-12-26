---
name: safe-editing
description: Use before editing files with exact-match edit tools, after a formatter/build, or when a handoff/plan supplies a patch snippet.
---

# Safe exact-match edits

1. Read the current file immediately before editing. For a handoff/plan snippet, treat it as stale until checked against the current file.
2. `oldString` must match the current file byte-for-byte and exactly once. Include the enclosing function/header or neighboring lines when a line repeats.
3. If the edit tool reports `Could not find oldString`, `Found N matches` or an invalid/ambiguous match: re-read the file, inspect line endings/indentation, and build a unique snippet from what is actually there. Never retry the same `oldString`.
4. If `oldString == newString`, skip the edit. After running a formatter/build/other tool that rewrites files, re-read before the next edit.
5. Prefer several small targeted edits over one large replacement; verify the final diff/tests.
