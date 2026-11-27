#!/usr/bin/env bash
# Shell launcher for Modular Remote Deployment CLI
set -e

PYTHON_CMD="python3"
if ! command -v python3 &>/dev/null; then
    PYTHON_CMD="python"
fi

if [ -f ".venv/bin/python" ]; then
    PYTHON_CMD=".venv/bin/python"
fi

exec "$PYTHON_CMD" -m deploy "$@"

