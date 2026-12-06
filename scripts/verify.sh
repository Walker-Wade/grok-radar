#!/usr/bin/env bash
# Copy the tree without git and run the privacy scan, tests, and offline example.
# Elapsed time is printed with millisecond precision and must stay under 5 minutes.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
START="$(python3 -c 'import time; print(f"{time.time():.6f}")')"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
tar -C "$ROOT" \
  --exclude .git \
  --exclude '__pycache__' \
  --exclude .grok-radar \
  --exclude .venv \
  --exclude venv \
  -cf - . | tar -C "$TMP" -xf -
(
  cd "$TMP"
  test ! -e .git
  python3 scripts/privacy_scan.py --repo .
  export PYTHONPATH=src
  python3 -m unittest discover -s tests
  env -i PATH="$PATH" HOME="${HOME:-/tmp}" bash examples/offline.sh --json >/dev/null
)
END="$(python3 -c 'import time; print(f"{time.time():.6f}")')"
python3 -c 'import sys
elapsed = float(sys.argv[2]) - float(sys.argv[1])
if elapsed >= 300:
    raise SystemExit(f"verify exceeded 5 minutes ({elapsed:.3f}s)")
print(f"verify: ok in {elapsed:.3f}s")' "$START" "$END"
