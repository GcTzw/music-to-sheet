#!/usr/bin/env bash
# One-click installer & self-test for music-to-sheet (macOS & Linux).
#
# Usage:
#   ./scripts/setup.sh [--skip-system] [--skip-tests] [--install-skill] [--global-link] [--recreate]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_DIR="${REPO_ROOT}/.venv"

SKIP_SYSTEM=0
SKIP_TESTS=0
INSTALL_SKILL=0
GLOBAL_LINK=0
RECREATE=0
CPU_ONLY=0
WITH_CPU_FAST=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-system) SKIP_SYSTEM=1; shift ;;
    --skip-tests) SKIP_TESTS=1; shift ;;
    --install-skill) INSTALL_SKILL=1; shift ;;
    --global-link) GLOBAL_LINK=1; shift ;;
    --recreate) RECREATE=1; shift ;;
    --cpu-only) CPU_ONLY=1; WITH_CPU_FAST=1; shift ;;
    --with-cpu-fast) WITH_CPU_FAST=1; shift ;;
    -h|--help)
      cat <<'EOF'
One-click install & test for music-to-sheet (macOS / Linux)

Options:
  --skip-system    Skip Homebrew / apt-get system package installation
  --skip-tests     Skip running unit & end-to-end tests
  --install-skill  Also install AI Skill via scripts/install-skill.sh
  --global-link    Symlink sheet-convert into Homebrew / /usr/local/bin
  --cpu-only       Lightweight pure-CPU install (ONNX Basic Pitch, skips PyTorch/Transkun)
  --with-cpu-fast  Also install ONNX Basic Pitch alongside Transkun
  --recreate       Delete and recreate .venv from scratch
  -h, --help       Show this help message
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

OS_NAME="$(uname -s)"
echo "=== [1/5] Detecting OS: ${OS_NAME} ==="

if [[ "${SKIP_SYSTEM}" -eq 0 ]]; then
  if [[ "${OS_NAME}" == "Darwin" ]]; then
    if ! command -v brew >/dev/null 2>&1; then
      echo "Error: Homebrew is required on macOS. Install from https://brew.sh and re-run." >&2
      exit 1
    fi
    echo "Installing/checking macOS dependencies via Homebrew (python@3.12, ffmpeg, musescore)..."
    brew list python@3.12 >/dev/null 2>&1 || brew install python@3.12
    brew list ffmpeg >/dev/null 2>&1 || brew install ffmpeg
    if [[ ! -d "/Applications/MuseScore 4.app" && ! -d "/Applications/MuseScore 3.app" ]]; then
      brew install --cask musescore
    fi
  elif [[ "${OS_NAME}" == "Linux" ]]; then
    if command -v apt-get >/dev/null 2>&1; then
      echo "Installing/checking Ubuntu/Debian dependencies (ffmpeg, musescore3, xvfb)..."
      sudo apt-get update -qq
      sudo apt-get install -y ffmpeg musescore3 xvfb python3-venv
    else
      echo "Non-apt Linux detected; please ensure ffmpeg, musescore, xvfb, and python>=3.10 are installed."
    fi
  fi
fi

echo "=== [2/5] Locating Python >= 3.10 ==="
PYTHON_BIN=""
if [[ "${OS_NAME}" == "Darwin" ]] && command -v brew >/dev/null 2>&1; then
  BREW_PY312="$(brew --prefix python@3.12 2>/dev/null)/bin/python3.12"
  if [[ -x "${BREW_PY312}" ]]; then
    PYTHON_BIN="${BREW_PY312}"
  fi
fi

if [[ -z "${PYTHON_BIN}" ]]; then
  for cand in python3.12 python3.11 python3.10 python3; do
    if command -v "${cand}" >/dev/null 2>&1; then
      if "${cand}" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
        PYTHON_BIN="$(command -v "${cand}")"
        break
      fi
    fi
  done
fi

if [[ -z "${PYTHON_BIN}" ]]; then
  echo "Error: Python >= 3.10 not found. Install Python 3.12 and re-run." >&2
  exit 1
fi
echo "Using Python: ${PYTHON_BIN} ($(${PYTHON_BIN} --version))"

echo "=== [3/5] Setting up virtual environment (.venv) & installing packages ==="
if [[ "${RECREATE}" -eq 1 && -d "${VENV_DIR}" ]]; then
  rm -rf "${VENV_DIR}"
fi
if [[ ! -d "${VENV_DIR}" ]]; then
  "${PYTHON_BIN}" -m venv "${VENV_DIR}"
fi

VENV_PY="${VENV_DIR}/bin/python"
VENV_PIP="${VENV_DIR}/bin/pip"

"${VENV_PIP}" install -U pip
if [[ "${CPU_ONLY}" -eq 1 ]]; then
  echo "Installing lightweight pure-CPU stack (ONNX Basic Pitch, no PyTorch/TensorFlow)..."
  "${VENV_PIP}" install -e "${REPO_ROOT}[cpu-fast,video,dev]"
  "${VENV_PIP}" install --no-deps "basic-pitch==0.4.0"
else
  "${VENV_PIP}" install -e "${REPO_ROOT}[gpu,video,dev]"
  if [[ "${WITH_CPU_FAST}" -eq 1 ]]; then
    echo "Installing optional ONNX Basic Pitch pure-CPU fast engine..."
    "${VENV_PIP}" install -e "${REPO_ROOT}[cpu-fast]"
    "${VENV_PIP}" install --no-deps "basic-pitch==0.4.0"
  fi
fi

if [[ "${GLOBAL_LINK}" -eq 1 ]]; then
  if [[ -d "/opt/homebrew/bin" && -w "/opt/homebrew/bin" ]]; then
    ln -sf "${VENV_DIR}/bin/sheet-convert" /opt/homebrew/bin/sheet-convert
    echo "Linked sheet-convert -> /opt/homebrew/bin/sheet-convert"
  elif [[ -d "/usr/local/bin" && -w "/usr/local/bin" ]]; then
    ln -sf "${VENV_DIR}/bin/sheet-convert" /usr/local/bin/sheet-convert
    echo "Linked sheet-convert -> /usr/local/bin/sheet-convert"
  else
    echo "Tip: Run 'sudo ln -sf \"${VENV_DIR}/bin/sheet-convert\" /usr/local/bin/sheet-convert' for global CLI access."
  fi
fi

if [[ "${INSTALL_SKILL}" -eq 1 ]]; then
  "${REPO_ROOT}/scripts/install-skill.sh" --target all
fi

echo "=== [4/5] Environment doctor check ==="
"${VENV_PY}" -c 'from sheet_song_convert.probe import detect_hardware; import json; print(json.dumps(detect_hardware(), indent=2))'

if [[ "${SKIP_TESTS}" -eq 0 ]]; then
  echo "=== [5/5] Running full test suite ==="
  (cd "${REPO_ROOT}" && "${VENV_PY}" -m unittest discover -s tests -v)
else
  echo "=== [5/5] Skipped tests (--skip-tests) ==="
fi

if [[ -f "${REPO_ROOT}/start_gui.command" ]]; then
  chmod +x "${REPO_ROOT}/start_gui.command"
fi

echo ""
echo "Setup complete! Launch the Web GUI (double-click start_gui.command or run):"
echo "  \"${VENV_DIR}/bin/sheet-convert\" ui"
echo ""
echo "Or convert via CLI:"
echo "  source \"${VENV_DIR}/bin/activate\""
echo "  sheet-convert run <path/to/piano.mp3> -o ./output --quantize 8 --require-musescore"
