#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
SKILL_DIR="$(cd "${SCRIPT_DIR}/.." && pwd -P)"

if [ -x "${SKILL_DIR}/.venv/bin/python" ]; then
  VENV_PY="${SKILL_DIR}/.venv/bin/python"
elif [ -x "${SKILL_DIR}/.venv/Scripts/python.exe" ]; then
  VENV_PY="${SKILL_DIR}/.venv/Scripts/python.exe"
else
  echo "Error: Skill virtual environment not found in ${SKILL_DIR}/.venv. Run setup.sh (or setup.ps1 on Windows) first." >&2
  exit 2
fi

exec "${VENV_PY}" "${SCRIPT_DIR}/gdrive.py" "$@"
