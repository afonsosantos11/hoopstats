#!/usr/bin/env bash
# Run ruff with whichever binary works on this machine. On NixOS the PyPI ruff
# binary cannot start without nix-ld, so fall back to nixpkgs' ruff.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
if [ -x "$here/.venv/bin/ruff" ] && "$here/.venv/bin/ruff" --version >/dev/null 2>&1; then
  exec "$here/.venv/bin/ruff" "$@"
fi
if command -v ruff >/dev/null 2>&1 && ruff --version >/dev/null 2>&1; then
  exec ruff "$@"
fi
exec nix run --quiet nixpkgs#ruff -- "$@"
