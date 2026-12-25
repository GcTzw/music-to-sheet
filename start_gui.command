#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -x ".venv/bin/python" ]]; then
  echo "[ERROR] 尚未安裝虛擬環境，請先在終端機執行一鍵安裝腳本："
  echo "  bash scripts/setup.sh"
  echo ""
  read -r -p "按 Enter 鍵關閉視窗..."
  exit 1
fi

echo "正在啟動 music-to-sheet 圖形化介面..."
echo "啟動後會自動開啟瀏覽器，按 Ctrl+C 或關閉此視窗即可停止。"
echo ""
export PYTHONPATH="$(pwd)/src${PYTHONPATH:+:$PYTHONPATH}"
exec ".venv/bin/python" -m sheet_song_convert.cli ui
