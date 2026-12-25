# 版本更新與發佈檢核清單（Release & Maintenance Checklist）

> **強制規則**：本專案每一次功能新增、參數變更、Bug 修復或版本發佈（PR 合併至 `main` 前），開發者與 AI 代理都**必須**逐項核對以下四大檢核項目，確保跨平台安裝、圖形介面、自動化測試與文件永遠保持同步。

---

## 一、每版必檢四大項目

### 1. 安裝程式與啟動腳本（Installers & Launchers）
- [ ] [`pyproject.toml`](../pyproject.toml)：新增的 Python 套件、CLI 指令入口（`[project.scripts]`）或版本安全下限（CVE 修復版本）是否已正確宣告？
- [ ] [`scripts/setup.sh`](../scripts/setup.sh)（macOS / Linux 一鍵安裝）：是否同步反映新依賴、系統工具（如 `ffmpeg`、`musescore`、`yt-dlp`）、啟動腳本權限（`chmod +x`）與健檢項目？
- [ ] [`scripts/setup.ps1`](../scripts/setup.ps1)（Windows PowerShell 一鍵安裝）：是否同步反映 `winget` 工具、CUDA／免編譯 fallback 流程與新依賴？
- [ ] 跨平台雙擊啟動檔（[`start_gui.command`](../start_gui.command) / [`start_gui.bat`](../start_gui.bat)）：是否仍能正常啟動並自動開啟瀏覽器？

### 2. GUI 設定與參數同步（Web GUI）
- [ ] 新增或修改的 CLI / Pipeline 參數（例如量化細度、調性覆寫、轉調開關、單手音數／跨度限制、新輸入來源等），是否已同步補上至 Web GUI（[`src/sheet_song_convert/web/`](../src/sheet_song_convert/web/)）？
- [ ] 「快速重新排版（免重跑 AI）」面板是否涵蓋所有 `run_score` 的常用排版參數？
- [ ] 環境健檢狀態列（`/api/status`）是否正確顯示所有必要工具與裝置狀態（Python、FFmpeg、MuseScore、GPU/CPU）？
- [ ] 介面文字是否維持對**非工程背景使用者**友善（繁體中文、清楚提示與防呆錯誤訊息）？

### 3. 單元與整合測試（Unit & Integration Tests）
- [ ] 新功能或修補的 Bug 是否已補上對應的自動化測試（`tests/`）？
- [ ] 既有測試是否全部通過：`python -m unittest discover -s tests -v`（確認 0 Failures / 0 Errors）？
- [ ] 測試是否維持**跨平台相容**（Linux 無頭環境、macOS 無 PyAV 環境、Windows `cp950` / 無 bash 環境皆能安全通過）？
- [ ] 安全性檢查：新引入的外部命令呼叫是否使用 `.resolve()`、設定 `timeout` 與 `encoding="utf-8", errors="replace"`，並防範路徑穿越（Path Traversal）？

### 4. 文件同步（`README.md` 與 Skill 文件）
- [ ] [`README.md`](../README.md)：
  - 一鍵安裝與手動安裝指令是否為最新？
  - GUI 啟動方式（指令與雙擊檔）與功能截圖／說明是否已更新？
  - 測試總數、CLI 新參數與常見排錯（macOS / Windows）是否同步更新？
- [ ] AI Skill 相關文件（[`skills/sheet-song-convert/SKILL.md`](../skills/sheet-song-convert/SKILL.md)、[`references/qa-checklist.md`](../skills/sheet-song-convert/references/qa-checklist.md)）：若轉譜／排版／QA 邏輯有變動，是否已同步更新？

---

## 二、版本演進與開發路線追蹤

| 階段 | 內容 | 狀態 | 備註 |
| --- | --- | --- | --- |
| Phase 1 | 獨立鋼琴轉譜與雙手大譜表 MVP | 已完成 | `Transkun` + DP 分譜 + MusicXML + MuseScore |
| Phase 2 | Synthesia 瀑布流 88 鍵偵測與雙色影音融合 | 已完成 | 支援無聲影片 fallback |
| Phase 3 | 跨平台 AI Skill (`SKILL.md`) 與網頁審查包 (`export-review`) | 已完成 | 免額外 API Key |
| Phase 4 | Viterbi DP 曲中自動轉調 + 單手可彈和弦限制 | 已完成 | 消除延音殘響造成的 6 音不可彈和弦 |
| Hardening | CVE 資安修補 + macOS/Windows 實機相容 + 一鍵安裝腳本 | 已完成 | `scripts/setup.sh` / `setup.ps1` |
| GUI v1 | 內建輕量 Web GUI（方案 A）+ 跨平台雙擊啟動檔 | 已完成 | 零額外套件依賴，支援快速重排與譜面預覽 |
| Phase 5 | YouTube 網址直接下載 (`yt-dlp`) + `MM:SS` 裁切 + `comparison.wav` 聽覺檢核 | 已完成 | CLI 與 GUI 同步支援 |
| Phase 7 | ONNX 版 Basic Pitch（Python 3.12 純 CPU 快速模式） | 已完成 | 避開 TensorFlow 衝突，CLI / GUI / 一鍵安裝腳本同步支援 |
| Phase 8 | `follow` 彈性速度量化（Rubato 局部拍點追蹤） | 已完成 | 鎖相追蹤漸慢／彈性速度演奏，CLI / GUI 同步支援 |
| **GUI v2** | **聽覺檢核即時雙手五線譜游標 + 88 鍵鋼琴鍵盤** | **已完成** | `score_timeline.json` 60fps 同步高亮音符、點擊跳轉與變速試聽 |

---

## 三、PR 合併前快速確認範本

在每次 PR 說明中附上此確認清單：

```markdown
### Release Checklist
- [ ] 安裝程式（`pyproject.toml` / `scripts/setup.sh` / `scripts/setup.ps1` / 啟動檔）已同步
- [ ] GUI 設定與參數已同步
- [ ] 單元與整合測試全數通過（`python -m unittest discover -s tests -v`）
- [ ] `README.md`（及相關文件）已更新
```
