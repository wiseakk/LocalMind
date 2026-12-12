#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ -n ${LOCALMIND_PYTHON:-} ]]; then
    python=$LOCALMIND_PYTHON
elif [[ -x .venv/bin/python ]]; then
    python=.venv/bin/python
else
    python=python3
fi
exec "$python" scripts/quality_gate.py "$@"
