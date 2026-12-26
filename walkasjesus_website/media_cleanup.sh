#!/usr/bin/env bash
# Check external media links; never changes the catalog. Optional argument: CSV path.
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -x venv/bin/python ]]; then
    echo "ERROR: website virtual environment is missing (venv/bin/python)." >&2
    exit 1
fi
exec venv/bin/python media_cleanup.py "$@"
