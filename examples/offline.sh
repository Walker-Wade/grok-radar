#!/usr/bin/env bash
# Offline example. No API key, no network, no install step.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="${PWD}/src${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m grok_radar example "$@"
