#!/usr/bin/env bash
# Install or link the sheet-song-convert AI Skill for common subscription CLI agents:
# - Google AI Pro (Gemini CLI / Antigravity)
# - ChatGPT Plus (OpenAI Codex CLI)
# - Claude Pro (Claude Code)
#
# Usage:
#   ./scripts/install-skill.sh [--target all|gemini|codex|claude|project] [--copy] [--dest <custom_dir>]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
SKILL_SRC="${REPO_ROOT}/skills/sheet-song-convert"

TARGET="all"
MODE="symlink"
CUSTOM_DEST=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target)
      TARGET="${2:-all}"
      shift 2
      ;;
    --copy)
      MODE="copy"
      shift
      ;;
    --dest)
      CUSTOM_DEST="${2:-}"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 [--target all|gemini|codex|claude|project] [--copy] [--dest <custom_dir>]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if [[ ! -f "${SKILL_SRC}/SKILL.md" ]]; then
  echo "Error: Skill source not found at ${SKILL_SRC}/SKILL.md" >&2
  exit 1
fi

install_to() {
  local dest_parent="$1"
  local dest="${dest_parent}/sheet-song-convert"
  mkdir -p "${dest_parent}"
  rm -rf "${dest}"
  if [[ "${MODE}" == "copy" ]]; then
    cp -R "${SKILL_SRC}" "${dest}"
    echo "Copied skill -> ${dest}"
  else
    ln -s "${SKILL_SRC}" "${dest}"
    echo "Linked skill -> ${dest}"
  fi
}

if [[ -n "${CUSTOM_DEST}" ]]; then
  install_to "${CUSTOM_DEST}"
  exit 0
fi

case "${TARGET}" in
  gemini)
    install_to "${HOME}/.gemini/skills"
    ;;
  codex)
    install_to "${HOME}/.codex/skills"
    ;;
  claude)
    install_to "${HOME}/.claude/skills"
    ;;
  project)
    install_to "${REPO_ROOT}/.agents/skills"
    ;;
  all)
    install_to "${HOME}/.gemini/skills"
    install_to "${HOME}/.codex/skills"
    install_to "${HOME}/.claude/skills"
    install_to "${REPO_ROOT}/.agents/skills"
    ;;
  *)
    echo "Unsupported --target: ${TARGET} (expected all|gemini|codex|claude|project)" >&2
    exit 1
    ;;
esac
