#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ -f ".venv/bin/activate" ]; then
  # shellcheck disable=SC1091
  source ".venv/bin/activate"
fi

export PYTHONPATH="$(pwd)"

python -m db.database
python scripts/import_benchmark.py
python -m src.db_reconciliation
exec uvicorn api.app:app --reload --port 8000
