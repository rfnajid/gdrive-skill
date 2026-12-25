#!/usr/bin/env bash
set -euo pipefail

# Installs or symlinks the google-drive skill into one or more AI CLI tools (macOS/Linux).
# Usage:
#   ./scripts/install.sh [--targets auto|all|agents,antigravity,gemini,claude,codex,copilot,cursor,windsurf,opencode]
#                        [--mode link|copy] [--source <dir>] [--skip-setup] [--force]

SKILL_NAME="google-drive"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
SOURCE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd -P)"
TARGETS="auto"
MODE="link"
SKIP_SETUP=0
FORCE=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --targets) TARGETS="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    --source) SOURCE_DIR="$(cd "$2" && pwd -P)"; shift 2 ;;
    --skip-setup) SKIP_SETUP=1; shift ;;
    --force) FORCE=1; shift ;;
    -h|--help)
      sed -n '3,8p' "$0"
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

tool_base() {
  case "$1" in
    agents)      echo "${HOME}/.agents" ;;
    antigravity) echo "${HOME}/.gemini/config" ;;
    gemini)      echo "${HOME}/.gemini" ;;
    claude)      echo "${HOME}/.claude" ;;
    codex)       echo "${HOME}/.codex" ;;
    copilot)     echo "${HOME}/.copilot" ;;
    cursor)      echo "${HOME}/.cursor" ;;
    windsurf)    echo "${HOME}/.codeium/windsurf" ;;
    opencode)    echo "${HOME}/.config/opencode" ;;
    *) echo "Unknown target: $1" >&2; exit 2 ;;
  esac
}

ALL_TOOLS="agents antigravity gemini claude codex copilot cursor windsurf opencode"
SELECTED=""

if [ "${TARGETS}" = "all" ]; then
  SELECTED="${ALL_TOOLS}"
elif [ "${TARGETS}" = "auto" ]; then
  SELECTED="agents"
  for t in ${ALL_TOOLS}; do
    [ "${t}" = "agents" ] && continue
    if [ -d "$(tool_base "${t}")" ]; then
      SELECTED="${SELECTED} ${t}"
    fi
  done
else
  SELECTED="$(echo "${TARGETS}" | tr ',' ' ')"
fi

if [ "${SKIP_SETUP}" -eq 0 ] && [ "${MODE}" = "link" ] && [ ! -x "${SOURCE_DIR}/.venv/bin/python" ]; then
  echo "Bootstrapping .venv in ${SOURCE_DIR} ..."
  bash "${SOURCE_DIR}/scripts/setup.sh"
fi

for tool in ${SELECTED}; do
  BASE="$(tool_base "${tool}")"
  SKILLS_ROOT="${BASE}/skills"
  DEST="${SKILLS_ROOT}/${SKILL_NAME}"

  if [ -e "${DEST}" ] && [ "$(cd "${DEST}" && pwd -P)" = "${SOURCE_DIR}" ]; then
    echo "[OK]   ${tool} -> ${DEST} (already canonical source)"
    continue
  fi

  mkdir -p "${SKILLS_ROOT}"

  if [ -L "${DEST}" ]; then
    rm "${DEST}"
  elif [ -e "${DEST}" ]; then
    if [ "${FORCE}" -eq 1 ]; then
      rm -rf "${DEST}"
    else
      echo "[SKIP] ${tool} -> ${DEST} already exists (re-run with --force to replace)"
      continue
    fi
  fi

  if [ "${MODE}" = "link" ]; then
    ln -s "${SOURCE_DIR}" "${DEST}"
    echo "[LINK] ${tool} -> ${DEST} => ${SOURCE_DIR}"
  else
    mkdir -p "${DEST}"
    cp -R "${SOURCE_DIR}/SKILL.md" "${SOURCE_DIR}/requirements.txt" "${SOURCE_DIR}/README.md" \
          "${SOURCE_DIR}/scripts" "${SOURCE_DIR}/references" "${SOURCE_DIR}/resources" "${DEST}/"
    if [ "${SKIP_SETUP}" -eq 0 ]; then
      bash "${DEST}/scripts/setup.sh"
    fi
    echo "[COPY] ${tool} -> ${DEST}"
  fi
done

echo ""
echo "Installed google-drive skill for: ${SELECTED}"
