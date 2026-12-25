@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] 尚未安裝虛擬環境，請先執行一鍵安裝腳本：
    echo   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
    echo.
    pause
    exit /b 1
)

echo 正在啟動 music-to-sheet 圖形化介面...
echo 啟動後會自動開啟瀏覽器，關閉此視窗即可停止程式。
echo.
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
".venv\Scripts\python.exe" -m sheet_song_convert.cli ui
if errorlevel 1 (
    echo.
    echo [ERROR] 程式啟動發生錯誤，請查看上方訊息。
    echo 若曾更名或移動專案資料夾，請在專案目錄執行一次：
    echo   .\.venv\Scripts\python.exe -m pip install --no-deps -e .
    pause
)
