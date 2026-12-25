#!/usr/bin/env bash
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
VENV_DIR="${SKILL_DIR}/.venv"
REQ_FILE="${SKILL_DIR}/requirements.txt"

if [ -n "${GDRIVE_CONFIG_DIR:-}" ]; then
  CONFIG_DIR="${GDRIVE_CONFIG_DIR}"
elif [ -d "${HOME}/.config/gdrive-cli" ]; then
  CONFIG_DIR="${HOME}/.config/gdrive-cli"
elif [ -d "${HOME}/.config/antigravity-gdrive" ]; then
  CONFIG_DIR="${HOME}/.config/antigravity-gdrive"
else
  CONFIG_DIR="${HOME}/.config/gdrive-cli"
fi

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
  echo "Error: ${PYTHON_BIN} not found. Install Python 3.10+ or set PYTHON_BIN." >&2
  exit 1
fi

if [ ! -d "${VENV_DIR}" ]; then
  echo "Creating virtual environment at ${VENV_DIR} ..."
  "${PYTHON_BIN}" -m venv "${VENV_DIR}"
fi

"${VENV_DIR}/bin/python" -m pip install --upgrade pip
"${VENV_DIR}/bin/python" -m pip install -r "${REQ_FILE}"

mkdir -p "${CONFIG_DIR}"
chmod 700 "${CONFIG_DIR}" || true
chmod +x "${SKILL_DIR}/scripts/gdrive.sh" "${SKILL_DIR}/scripts/setup.sh" "${SKILL_DIR}/scripts/install.sh" 2>/dev/null || true

echo ""
echo "Setup complete!"
echo "Venv Python: ${VENV_DIR}/bin/python"
echo "CLI Wrapper: ${SKILL_DIR}/scripts/gdrive.sh"
echo "Config Dir : ${CONFIG_DIR}"
echo "Next step  : Place OAuth Desktop credentials at ${CONFIG_DIR}/credentials.json and set GDRIVE_ROOT_FOLDER_ID."
