# 音訊／影像轉鋼琴雙手樂譜（`sheet-song-convert`）企劃書（v2）

## 1. 需求與已確認規格

| 項目 | 規格與決策 | 備註 |
| :--- | :--- | :--- |
| **主力輸入場景** | 1. **純鋼琴獨奏音訊／一般演奏影片**（`.wav`, `.mp3`, `.flac`, `.mp4`, `.mov`, `.mkv`）<br>2. **Synthesia 瀑布流鋼琴影片**（含底部琴鍵與雙色掉落音條） | 俯拍真人手部與完整流行歌伴奏分離列為後期可選擴充（Phase 4） |
| **輸出成品** | 雙手鋼琴大譜表 **`PDF` + 逐頁 `PNG` + 可編輯 `MusicXML`**（另附中繼 `MIDI`） | 由 **MuseScore CLI** 負責正式出版級排版與圖檔輸出 |
| **必備樂譜元素** | 正確**譜號**（右手高音譜號 Treble Clef + 左手低音譜號 Bass Clef）、正確**調號（Key Signature）**、明確**大／小調標示**（如譜首註記 `Key: A minor`） | 關係大小調共用相同調號，文字標示可消除歧義 |
| **明確排除元素** | **不輸出**大小聲記號（`p`/`f`/漸強漸弱）、踏板記號（`Ped.`）、圓滑連音線（`Slur`） | **保留**跨拍／跨小節延音線（`Tie`），因屬正確節奏記譜必需 |
| **硬體支援** | **GPU 優先（預設高精模式）**，同時完整**保留純 CPU 執行路徑** | 自動偵測 CUDA / MPS / CPU，並提供 CPU 快速模式 |
| **費用原則** | **100% 免費開源技術棧**，獨立執行時完全不需任何付費 API 或付費軟體 | 詳見第 5 節費用與授權盤點 |

---

## 2. 獨立程式 vs. AI Skill 整合評估

### 結論：採「CLI-First 獨立核心 + AI Skill 上層編排」雙層架構

- **模式 A（獨立程式一鍵執行）**：
  一般純鋼琴音訊、標準 Synthesia 影片可直接由單一指令 `sheet-convert run <input> -o <out>` 離線完成，**不依賴任何外部 LLM**。
- **模式 B（AI Model 呼叫 Skill）**：
  當面對不同配色／版面／裁切的 Synthesia 影片、關係大小調難分（如 C 大調 vs A 小調）、弱起拍偏移、彈性速度（rubato）或排譜出現視覺瑕疵時，由常見 AI 模型依 `SKILL.md` 呼叫底層原子工具，透過「視覺判讀影格 → 樂理裁決參數 → 檢視渲染後的樂譜 PNG 自我校對」完成閉環修正。

```mermaid
flowchart TD
    Input["輸入：純鋼琴音訊 / 演奏片 / Synthesia 影片"] --> Mode{"使用模式"}
    Mode -->|"模式 A：獨立程式 (離線 0 成本)"| CLIAuto["sheet-convert run"]
    Mode -->|"模式 B：AI Agent 呼叫 Skill"| Agent["AI 模型（讀取 SKILL.md）"]

    subgraph Core["獨立核心 CLI 原子工具層 (Python)"]
        P1["1. probe\n媒體勘查 / 抽樣影格 / 硬體偵測"]
        P2["2. extract\nffmpeg 抽音 + AMT 轉 MIDI\n(GPU: Transkun / CPU: Transkun 或 Basic Pitch)"]
        P3["3. synthesia\n鍵盤偵測 + 雙色掉落音條解析\n輸出各音符左右手標籤與視覺校正"]
        P4["4. score\nBeat This! 抓拍量化 + 大小調分析\n+ 左右手融合/DP 分軌 + MusicXML 清洗"]
        P5["5. render\nMuseScore CLI 無頭渲染 PDF/PNG\n+ 產出 qa_report.json 健康度報告"]
    end

    CLIAuto --> P1 --> P2 --> P4 --> P5
    P1 -.->|"自動偵測為 Synthesia"| P3 -.-> P4

    Agent -->|"看抽樣影格，確認影片類型與顏色/ROI"| P1
    Agent -->|"執行音訊轉錄 (+ 視需要啟動 synthesia)"| P2
    Agent -.->|"確認鍵盤對齊疊圖與左右手配色"| P3
    Agent -->|"審核候選大小調/拍號/弱起，鎖定參數"| P4
    Agent -->|"檢視渲染後的 score_page_*.png 與 qa_report"| P5
    P5 -.->|"有瑕疵 → 調參數重跑 score+render (最多 3 輪)"| Agent

    P5 --> Out["輸出：score.pdf / score_page_*.png / score.musicxml / performance.mid"]
```

---

## 3. 核心技術管線細節（針對兩大主力場景設計）

### 3.1 場景一：純鋼琴獨奏音訊／一般演奏影片
1. **前處理**：`ffmpeg` 抽取音軌並轉為標準 WAV（44.1kHz）。
2. **Audio → Performance MIDI（AMT）**：
   - **GPU 預設（`--profile accurate`）**：使用 **`Transkun`**（Neural Semi-CRF + Transformer，開源鋼琴轉譜 SOTA），可選切換 `piano_transcription_inference`（ByteDance）。
   - **純 CPU 支援**：
     - 預設仍可跑 `Transkun`（CPU 模式，適合短曲或追求精度時，速度較慢但精度無損）。
     - 提供 `--profile cpu-fast` 切換為 Spotify **`Basic Pitch`**，在無 GPU 筆電或一般容器上可數秒內完成轉錄。
3. **節拍、拍號與量化**：
   - 使用 **`Beat This!`**（CPJKU）從音訊預測 beat 與 downbeat 時間點（支援 GPU 與 CPU），推算 BPM、拍號（4/4、3/4、6/8 等）與可能的弱起拍（pickup）。
   - 依相鄰 beat 區間做**彈性節拍對齊量化**（而非死板單一 BPM 網格），對真人彈奏微幅快慢更具容錯。
4. **大／小調判定與音高拼寫**：
   - 結合 **Krumhansl-Schmuckler 音高時長分佈** + **開頭與結尾低音／和弦權重** + **和聲小調升導音偵測**（區分關係大小調，如 C 大調 vs A 小調）。
   - 輸出前 3 名候選調性與樂理證據至 `analysis.json`；依最終選定調性正確拼寫升降記號（Pitch Spelling）。
5. **雙手分軌（純音訊路徑）**：
   - 使用**動態規劃（Dynamic Programming / Viterbi）**最佳化每個音符分配到右手或左手：同時考量「單手同時音跨度懲罰（> 八度～十度）」、「旋律線與伴奏聲部連貫性」及「手部移動最小距離」，避免固定分割點切斷旋律。

### 3.2 場景二：Synthesia 瀑布流影片（影像 + 音訊雙模態融合）
Synthesia 影片同時具備音訊與視覺訊號，是本工具的一大亮點：
1. **鍵盤幾何偵測（OpenCV）**：
   - 自動定位底部虛擬鋼琴鍵盤區域（ROI），辨識白鍵邊界與黑鍵群組（2+3 排列模式），精準建立「畫面 X 座標 ↔ 88 鍵 MIDI 音高（A0–C8）」的對應表。
   - 輸出 `keyboard_debug.png` 疊圖，方便獨立檢查或讓 AI 一眼驗證對齊是否正確。
2. **雙色掉落音條追蹤**：
   - 在鍵盤上緣取樣線偵測亮起／掉落的色塊，對非背景色進行 HSV 色彩分群（通常兩大主色即代表左手／右手；亦支援手動或由 AI 指定色碼對應）。
   - 取得視覺事件清單 `(t_start, t_end, midi_pitch, hand_label)`。
3. **音訊與視覺融合（Audio-Visual Fusion）**：
   - **有音軌時（推薦主流程）**：以音訊 AMT 的精準時間與音高為主幹，將視覺偵測到的 `(pitch, time_window)` 配對並**直接賦予 `hand_label`（左／右手）**，徹底解決純音訊分軌困難；並可過濾視覺鍵盤上完全未按下的音訊泛音雜訊。
   - **無音軌或音質極差時（純視覺備援）**：直接以視覺音條的起訖時間建構 MIDI，再進後續量化與排譜。

### 3.3 樂譜建構、元素清洗與 MuseScore 渲染
1. **MusicXML 建構與規格清洗（`music21`）**：
   - 建立標準鋼琴大譜表：`Part 1`（`TrebleClef` 高音譜號）與 `Part 2`（`BassClef` 低音譜號），包覆於 `StaffGroup`（大括號）。
   - 寫入正確的 `KeySignature`，並在譜首（例如副標題或左上方記號）明確印出大小調文字（如 `Key: G Major` / `Key: E Minor`）。
   - **強制清除不需要的記號**：刪除所有 `Dynamic`、`DynamicWedge`、`PedalMark`、`Slur`，並移除無意義的演奏細碎雜音（如短於門檻的幽靈音符），僅保留必要節奏延音線（`Tie`）。
2. **MuseScore CLI 無頭渲染**：
   - 自動尋找系統內的 `mscore` / `musescore` / `musescore4` 執行檔（Linux 無頭環境自動搭配 `xvfb-run -a` 或 `QT_QPA_PLATFORM=offscreen`）。
   - 一次由 `score.musicxml` 輸出：
     - `score.pdf`（多頁可列印 PDF）
     - `score_page_1.png`, `score_page_2.png`, ...（高解析 PNG，同時供使用者預覽與 AI 視覺校對）
3. **品質檢查報告（`qa_report.json`）**：
   - 自動統計並標記潛在異常：臨時記號密度、超短碎音符比例（32/64 分音符）、小節時值完整度、左右手極端加線比例、單手超十度大跨度次數、調性第一／二名差距。

---

## 4. AI Skill 規範（對齊常見個人 AI 訂閱，免額外 API Key）

本工具的 AI Skill 設計**完全不要求使用者額外申請或付費購買開發者 API Key**，直接對接使用者既有的個人訂閱服務（**Google AI Pro**、**ChatGPT Plus**、**Claude Pro** 等），提供兩種對應使用情境：

### 4.1 兩種 AI 協作路徑（依使用者習慣自動相容）

| 使用情境 | 對應訂閱與工具 | 執行方式 | 說明 |
| :--- | :--- | :--- | :--- |
| **路徑 1：訂閱制 Agent CLI / IDE（全自動閉環，最推薦）** | • **Google AI Pro** → Gemini CLI / Antigravity<br>• **ChatGPT Plus** → OpenAI Codex CLI<br>• **Claude Pro** → Claude Code | 直接掛載本專案標準 `SKILL.md` | Agent 在本機直接呼叫 `sheet-convert` CLI、讀取影格與樂譜 PNG，全自動跑完 5 步驟校譜修正，直接消耗既有訂閱額度。 |
| **路徑 2：純網頁版訂閱聊天室（半自動審查包橋接）** | • **Google AI Pro**（gemini.google.com）<br>• **ChatGPT Plus**（chatgpt.com）<br>• **Claude Pro**（claude.ai） | 本機跑 `sheet-convert run` + `export-review` | 因網頁版沙盒無法直接操作本機 GPU 與 MuseScore，工具一鍵匯出精簡**審查包**（`score_page_1.png` + `analysis.json` + `qa_report.json` + 固定 Prompt 檔）。使用者上傳到網頁聊天室後，AI 會直接產出精確的本機修正指令，貼回終端機重跑即可。 |

- **跨平台 Skill 目錄相容**：核心規格寫於標準 `skills/sheet-song-convert/SKILL.md`（標準 YAML frontmatter + 步驟指引），並提供一鍵安裝／連結腳本（支援 `.agents/skills/`、`.gemini/skills/`、`.claude/skills/`），讓不同訂閱體系的 AI 都能零改動識別。

### 4.2 寫入 `SKILL.md` 的 AI 標準執行步驟（5 步驟閉環）

| 步驟 | AI 呼叫的 CLI 指令 | AI 必須執行的判斷與操作 |
| :--- | :--- | :--- |
| **Step 1：輸入勘查** | `sheet-convert probe <input> --work-dir <dir>` | 1. 讀取 `probe.json` 確認音軌、長度、GPU/CPU 狀態。<br>2. **若為影片**：檢視輸出的取樣影格 `frames/*.png`，判斷是一般演奏片（`audio-only`）還是瀑布流（`synthesia`）；若是瀑布流，順便辨識左右手顏色（如「藍＝左手、綠＝右手」）。 |
| **Step 2：提取與融合** | `sheet-convert extract <input> --work-dir <dir> --video-mode <mode> [--profile accurate\|cpu-fast]` | 1. 若為 `synthesia` 模式，檢視 `keyboard_debug.png` 確認 88 鍵對齊無誤（若偏移則傳入 `--keyboard-roi` 修正重跑）。<br>2. 讀取 `analysis.json` 檢視估計 BPM、拍號、弱起拍與前 3 名候選大小調。 |
| **Step 3：樂理定調與建譜** | `sheet-convert score --work-dir <dir> --key "<Key>" --meter "<Meter>" [--quantize 16] [--pickup-beats <n>]` | 1. 若前兩名候選為**關係大小調**且信心接近，依 `analysis.json` 中的結尾和弦根音、開頭低音與升導音證據做出最終裁決。<br>2. 確認 `--strip-expression` 開啟（去除大小聲、踏板、圓滑線）且譜首顯示大／小調文字。 |
| **Step 4：渲染與視覺校譜（最多 3 輪）** | `sheet-convert render --work-dir <dir>` | 1. 讀取 `qa_report.json` 並**直接檢視 `score_page_1.png`（及抽查後續頁面）**。<br>2. 檢查清單：譜號是否為高/低音大譜表？調號與大小調標示正確？無力度/踏板/圓滑線？有無過多臨時記號（換調）、過碎節奏（改 `--quantize 8`）、小節偏移（調 `--pickup-beats`）或跨譜表雜亂（調分手偏置）？<br>3. 若發現問題，調整參數重跑 Step 3 + 4，最多 3 輪。 |
| **Step 5：整理交付** | （無需額外指令） | 提供最終 `score.pdf`、`score_page_*.png`、`score.musicxml` 路徑，並回報偵測到的大小調、拍號、BPM、是否啟用影像輔助，以及任何低信心度區段提醒。 |

---

## 5. 費用與開源授權盤點（全棧 100% 免費）

本企劃核心採用之所有工具、函式庫與預訓練模型**皆無需任何付費**：

| 元件 | 用途 | 費用 | 開源授權 | 備註 |
| :--- | :--- | :---: | :--- | :--- |
| **`ffmpeg`** | 影音抽軌、轉碼 | **免費** | LGPL / GPL | 外部系統 CLI 工具 |
| **`PyTorch`** | 深度學習推論（支援 CUDA / MPS / CPU） | **免費** | BSD-3 | 標準開源框架 |
| **`Transkun`** | 主力鋼琴 Audio→MIDI 模型 | **免費** | MIT | 程式碼與預訓練權重皆免費公開 |
| **`Basic Pitch`**（Spotify） | CPU 快速模式備選轉譜模型 | **免費** | Apache 2.0 | 輕量、無 GPU 也可快速推論 |
| **`Beat This!`**（CPJKU） | 節拍與小節（downbeat）偵測 | **免費** | MIT | 程式碼與權重皆為 MIT |
| **`OpenCV` / `NumPy` / `SciPy`** | Synthesia 鍵盤偵測、色塊分析與影像融合 | **免費** | Apache 2.0 / BSD | Python 標準科學運算與 CV 套件 |
| **`music21` / `pretty_midi` / `mido`** | 調性判定、DP 雙手分軌、MusicXML 建構與清洗 | **免費** | BSD / MIT | 成熟開源樂理與 MIDI 處理庫 |
| **`MuseScore`（Studio CLI）** | MusicXML → 正式鋼琴譜 PDF / PNG 渲染 | **免費** | GPLv3 | **軟體本體完全免費**（與 musescore.com 樂譜站付費會員無關）；Linux 無頭環境搭免費 `xvfb` 執行 |

> [!NOTE]
> **零額外 API 費用保證**：
> - **獨立 CLI 模式**：完全離線、0 費用。
> - **AI Skill 模式**：程式碼內**不綁定任何付費 LLM SDK 或 API Key**，直接沿用使用者既有的 **Google AI Pro / ChatGPT Plus / Claude Pro** 訂閱（透過對應 Agent CLI 全自動執行，或透過網頁版審查包協作）。
> - （註：Phase 4 進階研究模型如 `DuET` 權重為免費但限非商業 `CC BY-NC 4.0`，不納入核心預設依賴。）

---

## 6. 分階段開發路線圖（更新版）

1. **Phase 1：純鋼琴音訊／演奏片獨立 MVP**
   - 建立專案骨架、CLI 子命令（`probe` / `extract` / `score` / `render` / `run`）
   - 整合 `ffmpeg` + `Transkun`（GPU 優先／CPU 相容）+ `Basic Pitch`（`cpu-fast`）+ `Beat This!` + 大小調判定 + DP 雙手分軌 + `music21` 清洗 + `MuseScore CLI` 輸出 `PDF / PNG / MusicXML`
   - 產出 `qa_report.json` 與完整單元／整合測試
2. **Phase 2：Synthesia 瀑布流影像輔助模組**
   - 實作自動 88 鍵偵測（含 `keyboard_debug.png` 疊圖）、雙色音條追蹤、音訊-視覺融合分軌與無聲視覺備援
3. **Phase 3：跨訂閱 AI Skill 封裝與端到端閉環驗證**
   - 撰寫跨平台標準 `skills/sheet-song-convert/SKILL.md`（相容 Gemini CLI / Antigravity、Codex CLI、Claude Code）與一鍵安裝腳本
   - 實作 `export-review`（供純網頁版 Google AI Pro / ChatGPT Plus 使用者上傳校譜並取得修正指令）
   - 以實際測試音訊與 Synthesia 影片驗證獨立模式與 AI 閉環修正效果
4. **Phase 4（可選擴充）**
   - 視需求擴充：曲中轉調（Key Change）、俯拍真人手部追蹤（MediaPipe）、流行歌混音鋼琴分離（Demucs）
