# music-to-sheet

將**純鋼琴音訊／演奏影片**與 **Synthesia 瀑布流影片**轉換為乾淨可讀的**鋼琴雙手大譜表（Grand Staff）樂譜**（輸出 `PDF`、逐頁 `PNG`、可編輯 `MusicXML` 與中繼 `MIDI`）。

## 特色與設計原則

- **雙層架構（獨立 CLI + AI Skill）**：
  - **獨立執行**：離線 0 費用，單一指令 `sheet-convert run <input> -o <out>` 即可完成轉譜與 MuseScore 排版渲染。
  - **AI Skill 整合（免額外 API Key）**：內建標準 `SKILL.md`，相容使用者既有的 **Google AI Pro**（Gemini CLI / Antigravity）、**ChatGPT Plus**（Codex CLI）、**Claude Pro**（Claude Code）訂閱，並提供純網頁版審查包匯出（`export-review`）。
- **符合鋼琴讀譜規格**：
  - 標準雙手大譜表（右手高音譜號 Treble Clef + 左手低音譜號 Bass Clef），以動態規劃（DP）雙手分軌避免跨譜表亂跳。
  - 自動判定 24 個大小調與**曲中自動轉調（Key Change）**，於譜首及轉調小節寫入正確調號與大／小調標示（如 `Key: D Major`、`Key: Ab Major`）。
  - 自動截斷延音踏板殘響並限制單手可彈奏上限（預設每手最多 4 音、跨度 ≤ 八度）。
  - 自動清除不需要的記號：**無**大小聲記號、**無**踏板記號、**無**圓滑連音線（保留正確節奏所需的延音線 `Tie`）。
- **GPU 優先，保留純 CPU 路徑**：
  - 預設使用 **`Transkun`**（開源鋼琴轉錄 SOTA）+ **`Beat This!`**，支援 NVIDIA CUDA 與純 CPU（含 Apple Silicon Mac）。
- **100% 免費開源技術棧**：`ffmpeg` + `Transkun` + `Beat This!` + `OpenCV` / `Pillow` + `MuseScore Studio CLI`。

---

## 一鍵安裝與自動測試（最推薦）

下載專案後，直接執行對應平台的一鍵腳本（會自動安裝系統工具、建立 Python 3.12 虛擬環境、偵測 GPU／避開常見相依坑、並跑完完整測試與硬體健檢）：

- **macOS / Linux**：
  ```bash
  git clone https://github.com/GcTzw/music-to-sheet.git
  cd music-to-sheet
  ./scripts/setup.sh --global-link
  ```
- **Windows（PowerShell）**：
  ```powershell
  git clone https://github.com/GcTzw/music-to-sheet.git
  cd music-to-sheet
  powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
  ```

---

## 圖形化介面（GUI，適合非工程背景使用者）

完成安裝後，**完全不需輸入指令或使用 AI**，直接雙擊專案根目錄的啟動檔即可在瀏覽器開啟本地轉譜工作台：

- **Windows**：雙擊 [`start_gui.bat`](start_gui.bat)
- **macOS**：雙擊 [`start_gui.command`](start_gui.command)（首次開啟若 macOS 提示安全性確認，右鍵 →「打開」即可）
- **或用指令啟動**：`sheet-convert ui`（預設開啟 `http://127.0.0.1:8765`）

**GUI 支援功能**：
- 拖曳上傳音訊（MP3 / WAV / FLAC / M4A）、Synthesia 影片（MP4 / MOV）、MIDI，或直接**貼上 YouTube 網址**（支援演奏片與 Synthesia 瀑布流影片，可選 `MM:SS` 片段裁切與瀏覽器 Cookies）。
- 即時顯示環境健檢（GPU/CPU、FFmpeg、MuseScore、Transkun、yt-dlp）與轉譜進度條。
- 內建 **`comparison.wav` 聽覺檢核播放器 + 即時雙手五線譜游標**（左聲道偏原曲、右聲道偏轉譜合成音）：播放時即時以藍／綠色高亮目前演奏的右手／左手音符、顯示小節／拍位／音名與同步 88 鍵鋼琴鍵盤，支援點擊五線譜任意位置跳轉試聽與 `0.5x–1.25x` 變速播放。
- 直接翻頁預覽每頁樂譜 PNG（支援點擊放大）並一鍵下載 **PDF / MusicXML / WAV / MIDI**。
- **免重跑 AI 秒速微調排版**：調整最小拍值（8 分／16 分）、**拍點模式（固定 `fixed` ／ 彈性速度追蹤 `follow`）**、強制調性、開關曲中轉調、單手最多音數／跨度，1–2 秒立即重新出譜。

> **維護與發佈規範**：每次版本更新前，請依 [`docs/RELEASE_CHECKLIST.md`](docs/RELEASE_CHECKLIST.md) 逐項確認安裝程式、GUI 設定、單元測試與 `README.md` 同步更新。

---

## 手動安裝指南（建議使用 Python 3.12）

> **純 CPU 快速模式（ONNX 版 Basic Pitch，免裝 PyTorch / TensorFlow）**：  
> 預設安裝 `.[gpu,video,dev]` 會安裝高精度 `Transkun`（GPU / CPU 皆可跑）。若無獨立顯卡且希望輕量快速安裝，可改用一鍵腳本的 `--cpu-only`（macOS/Linux）或 `-CpuOnly`（Windows），或手動執行：
> ```bash
> pip install -e ".[cpu-fast,video,dev]"
> pip install --no-deps "basic-pitch==0.4.0"
> ```
> 安裝後即可在 GUI 進階設定選擇「**快速純 CPU：Basic Pitch (ONNX)**」，或於 CLI 加上 `--profile cpu-fast`（避開舊版 TensorFlow 在 Python 3.12 的 `pip resolution-too-deep` 衝突）。

### macOS（Apple Silicon / Intel）

macOS 系統內建的 `python3` 為舊版 3.9，請先透過 Homebrew 安裝 Python 3.12、FFmpeg 與 MuseScore 4：

```bash
# 1. 安裝系統工具與 Python 3.12
brew install python@3.12 ffmpeg
brew install --cask musescore

# 2. 下載專案並用 Python 3.12 建立虛擬環境
git clone https://github.com/GcTzw/music-to-sheet.git
cd music-to-sheet
$(brew --prefix python@3.12)/bin/python3.12 -m venv .venv
source .venv/bin/activate

# 3. 安裝套件與驗證（預期 22/22 通過）
pip install -U pip
pip install -e ".[gpu,video,dev]"
python -m unittest discover -s tests -v
```

*(程式會自動偵測 `/Applications/MuseScore 4.app/Contents/MacOS/mscore`，不需手動設定 MuseScore PATH。)*

**選配：免進 `.venv` 全域執行 `sheet-convert`**
```bash
# Apple Silicon Mac（若 /opt/homebrew/bin 不存在改連到 /usr/local/bin）
ln -sf "$(pwd)/.venv/bin/sheet-convert" /opt/homebrew/bin/sheet-convert
```

---

### Windows（PowerShell）

```powershell
# 1. 安裝前置工具（裝完後請關閉並重新開啟 PowerShell 讓 PATH 生效）
winget install Git.Git
winget install Python.Python.3.12
winget install Gyan.FFmpeg
winget install MuseScore.MuseScore

# 2. 下載專案並建立 Python 3.12 虛擬環境
git clone https://github.com/GcTzw/music-to-sheet.git
cd music-to-sheet

# 若第一次啟用虛擬環境被權限阻擋，先執行這一行（只需一次）
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
```

**安裝 Python 套件（依是否有 NVIDIA GPU 選擇）**：

- **若有 NVIDIA GPU（推薦，先裝 CUDA 版 PyTorch 再裝專案）**：
  ```powershell
  pip install torch --index-url https://download.pytorch.org/whl/cu126
  pip install -e ".[gpu,video,dev]"
  ```
- **若無 NVIDIA GPU（純 CPU）**：
  ```powershell
  pip install -e ".[gpu,video,dev]"
  ```

> **Windows 常見排錯：`Building wheel for ncls ... error: Microsoft Visual C++ 14.0 or greater is required`**
> `ncls` 僅用於 `transkun` 訓練腳本，轉譜推論不需要它。你有兩種解法：
> 1. **免裝編譯器快速解法（推薦）**：
>    ```powershell
>    pip install -e ".[video,dev]"
>    pip install "setuptools>=70,<81" beat-this moduleconf pretty_midi pydub soxr einops rotary-embedding-torch
>    pip install --no-deps "transkun>=2.0"
>    ```
> 2. **或補裝 C++ Build Tools 後重跑 `pip install -e ".[gpu,video,dev]"`**：
>    ```powershell
>    winget install Microsoft.VisualStudio.2022.BuildTools --override "--quiet --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
>    ```

**驗證測試**（程式會自動偵測 `C:\Program Files\MuseScore 4\bin\MuseScore4.exe`）：
```powershell
python -m unittest discover -s tests -v
```

---

### Linux（Ubuntu / Debian）

```bash
sudo apt-get update && sudo apt-get install -y ffmpeg musescore3 xvfb

git clone https://github.com/GcTzw/music-to-sheet.git
cd music-to-sheet
python3 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -e ".[gpu,video,dev]"
python -m unittest discover -s tests -v
```

---

## 快速開始

### 一鍵獨立轉譜（自動模式）
```bash
# 一般鋼琴音訊／演奏片（抒情曲推薦加 --quantize 8，版面更清爽好讀）
sheet-convert run path/to/piano.mp3 -o ./output --quantize 8 --require-musescore

# Synthesia 瀑布流影片（自動偵測 88 鍵與雙色左右手，並可過濾音訊泛音雜訊）
sheet-convert run path/to/synthesia.mp4 -o ./output --video-mode synthesia --filter-video-noise --quantize 8 --require-musescore

# 直接貼上 YouTube 網址並裁切片段（同時產出 comparison.wav 聽覺比對檔）
sheet-convert run "https://youtu.be/VIDEO_ID" -o ./output --start 0:15 --end 2:30 --quantize 8 --require-musescore
# 若遇 YouTube 要求登入驗證，可加：--cookies-from-browser chrome
```

### 原子化子命令（供快速重調參數或 AI Skill 呼叫）
```bash
# 1. 媒體勘查與影格取樣
sheet-convert probe input.mp4 --work-dir ./work

# 1.5（選配）單獨執行 Synthesia 88 鍵偵測與雙色音條追蹤（輸出 keyboard_debug.png 與 video_priors.json）
sheet-convert synthesia input.mp4 --work-dir ./work --left-color blue --right-color green

# 2. 音訊抽取、AMT 轉 MIDI、影像融合與音樂分析（產出 performance.mid 與 analysis.json）
sheet-convert extract input.mp4 --work-dir ./work --profile accurate --video-mode auto

# 3. 定調／曲中轉調、雙手分軌、踏板殘響清理與 MusicXML 建構（不用重跑 Transkun，2 秒出新譜）
sheet-convert score --work-dir ./work --quantize 8 --max-hand-notes 4 --max-hand-span 12 --title "My Song"
# 若演奏有明顯漸慢／彈性速度（Rubato），可加：--grid-mode follow
# 若要強制全曲單一調號不換調，可加：--key "E major" --no-key-changes

# 4. MuseScore 無頭渲染 PDF / PNG 與產出 qa_report.json
sheet-convert render --work-dir ./work --require-musescore

# 5.（純網頁版 AI 訂閱專用）匯出審查包與固定 Prompt，可直接上傳到 gemini.google.com / chatgpt.com / claude.ai
sheet-convert export-review --work-dir ./work
```

---

## AI Skill 整合（免額外 API Key，沿用既有個人訂閱）

- **訂閱制 Agent CLI / IDE（Google AI Pro → Gemini CLI / Antigravity、ChatGPT Plus → Codex CLI、Claude Pro → Claude Code）**：
  ```bash
  # macOS / Linux 一鍵安裝 Skill 至本機支援的 AI Agent 目錄
  ./scripts/install-skill.sh --target all
  ```
  安裝後，直接將音訊或 Synthesia 影片路徑交給 AI 並要求「轉成鋼琴雙手譜」，AI 會依照 [skills/sheet-song-convert/SKILL.md](skills/sheet-song-convert/SKILL.md) 自動完成勘查、影格判讀、定調裁決與視覺校譜修正。
- **純網頁版訂閱聊天室（Google AI Pro / ChatGPT Plus / Claude Pro 網頁版）**：
  本機跑完 `sheet-convert run` 後執行 `sheet-convert export-review --work-dir ./output`，將產出的 `review_bundle.zip` 與 `REVIEW_PROMPT.md` 貼到網頁版 AI，即可取得精確的本機修正指令。

## 完整企劃與路線圖

詳細架構評估、技術選型、授權盤點與開發路線圖請見 [docs/PLAN.md](docs/PLAN.md)。
