# sheet-song-convert

將**純鋼琴音訊／演奏影片**與 **Synthesia 瀑布流影片**轉換為乾淨可讀的**鋼琴雙手大譜表（Grand Staff）樂譜**（輸出 `PDF`、逐頁 `PNG`、可編輯 `MusicXML` 與中繼 `MIDI`）。

## 特色與設計原則

- **雙層架構（獨立 CLI + AI Skill）**：
  - **獨立執行**：離線 0 費用，單一指令 `sheet-convert run <input> -o <out>` 即可完成轉譜與 MuseScore 排版渲染。
  - **AI Skill 整合（免額外 API Key）**：內建標準 `SKILL.md`，相容使用者既有的 **Google AI Pro**（Gemini CLI / Antigravity）、**ChatGPT Plus**（Codex CLI）、**Claude Pro**（Claude Code）訂閱，由 AI 執行影格判讀、關係大小調裁決與樂譜視覺自我校對。
- **符合鋼琴讀譜規格**：
  - 標準雙手大譜表（右手高音譜號 Treble Clef + 左手低音譜號 Bass Clef）。
  - 自動判定 24 個大小調，寫入正確調號並於譜首明確標示大／小調文字（例如 `Key: A minor`）。
  - 自動清除不需要的記號：**無**大小聲記號、**無**踏板記號、**無**圓滑連音線（保留正確節奏所需的延音線 `Tie`）。
- **GPU 優先，保留純 CPU 路徑**：
  - GPU 預設使用 `Transkun`（SOTA 鋼琴轉錄模型）+ `Beat This!`。
  - 純 CPU 環境可跑 `Transkun`（高精）或 `--profile cpu-fast`（Spotify `Basic Pitch` 快速轉錄）。
- **100% 免費開源技術棧**：`ffmpeg` + `Transkun` / `Basic Pitch` + `Beat This!` + `music21` + `MuseScore Studio CLI`。

## 系統前置工具

```bash
# Ubuntu / Debian
sudo apt-get update && sudo apt-get install -y ffmpeg musescore3 xvfb
```

## 安裝

```bash
python3 -m venv .venv
source .venv/bin/activate

# 核心套件（含 MIDI → 雙手樂譜 + MuseScore 渲染 + QA 報告）
pip install -e ".[dev]"

# GPU 高精轉錄引擎（推薦有 GPU 環境）
pip install -e ".[gpu]"

# 純 CPU 快速轉錄引擎（輕量備選）
pip install -e ".[cpu-fast]"
```

## 快速開始

### 一鍵獨立轉譜（自動模式）
```bash
sheet-convert run path/to/piano.wav -o ./output
# 或指定純 CPU 快速模式
sheet-convert run path/to/piano.mp4 -o ./output --profile cpu-fast
# Synthesia 瀑布流影片（自動偵測鍵盤與雙色左右手，並可過濾音訊泛音雜訊）
sheet-convert run path/to/synthesia.mp4 -o ./output --video-mode synthesia --filter-video-noise
```

### 原子化子命令（供進階調整或 AI Skill 呼叫）
```bash
# 1. 媒體勘查與影格取樣
sheet-convert probe input.mp4 --work-dir ./work

# 1.5（選配）單獨執行 Synthesia 88 鍵偵測與雙色音條追蹤（輸出 keyboard_debug.png 與 video_priors.json）
sheet-convert synthesia input.mp4 --work-dir ./work --left-color blue --right-color green

# 2. 音訊抽取、AMT 轉 MIDI、影像融合與音樂分析（產出 performance.mid 與 analysis.json）
sheet-convert extract input.mp4 --work-dir ./work --profile accurate --video-mode auto

# 3. 定調、雙手分軌、MusicXML 建構與記號清洗
sheet-convert score --work-dir ./work --key "A minor" --meter "4/4" --quantize 16

# 4. MuseScore 無頭渲染 PDF / PNG 與產出 qa_report.json
sheet-convert render --work-dir ./work

# 5.（純網頁版 AI 訂閱專用）匯出審查包與固定 Prompt，可直接上傳到 gemini.google.com / chatgpt.com / claude.ai
sheet-convert export-review --work-dir ./work
```

## AI Skill 整合（免額外 API Key，沿用既有個人訂閱）

- **訂閱制 Agent CLI / IDE（Google AI Pro → Gemini CLI / Antigravity、ChatGPT Plus → Codex CLI、Claude Pro → Claude Code）**：
  ```bash
  # 一鍵安裝 Skill 至本機支援的 AI Agent 目錄
  ./scripts/install-skill.sh --target all
  ```
  安裝後，直接將音訊或 Synthesia 影片路徑交給 AI 並要求「轉成鋼琴雙手譜」，AI 會依照 [skills/sheet-song-convert/SKILL.md](skills/sheet-song-convert/SKILL.md) 自動完成勘查、影格判讀、定調裁決與視覺校譜修正。
- **純網頁版訂閱聊天室（Google AI Pro / ChatGPT Plus / Claude Pro 網頁版）**：
  本機跑完 `sheet-convert run` 後執行 `sheet-convert export-review --work-dir ./output`，將產出的 `review_bundle.zip` 與 `REVIEW_PROMPT.md` 貼到網頁版 AI，即可取得精確的本機修正指令。

## 完整企劃與路線圖

詳細架構評估、技術選型、授權盤點與開發路線圖請見 [docs/PLAN.md](docs/PLAN.md)。
