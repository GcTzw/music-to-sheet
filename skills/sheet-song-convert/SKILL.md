---
name: sheet-song-convert
description: Convert solo piano audio, performance videos, or Synthesia falling-notes videos into clean two-hand grand staff piano sheet music (PDF, PNG, MusicXML) with accurate clefs and major/minor key signatures, stripping dynamics, pedal marks, and expression slurs. Use whenever the user provides an audio/video file and wants a playable piano score.
---

# Piano Audio/Video to Two-Hand Sheet Music (`sheet-song-convert`)

Use this skill to orchestrate the local `sheet-convert` CLI tool and perform multimodal visual/music-theory verification so the output piano score is accurate, clean, and playable.

## Hard Requirements for Every Output Score
1. **Two-Hand Piano Grand Staff**: Staff 1 = Treble Clef (`G2`, Right Hand), Staff 2 = Bass Clef (`F4`, Left Hand).
2. **Accurate Key Signature + Explicit Major/Minor Label**: Both the `<key>` signature and header text (`Key: <Tonic> <Major|Minor>`) must be present and musically correct.
3. **No Expression Markings**: Output must contain **zero** dynamics (`p`/`f`/hairpins), **zero** pedal marks (`Ped.`), and **zero** expression slurs (`<slur>`). Rhythmic ties (`<tie>`) across beats/barlines MUST be preserved.
4. **Local-Only Execution (Zero Extra API Fees)**: Never call external paid APIs. Run all transcription, CV, and MuseScore rendering locally via `sheet-convert`.

---

## Standard 5-Step Workflow

Always execute these steps in order using a dedicated `--work-dir` (e.g., `./work/<song_name>`).

### Step 1: Probe Media & Classify Input
Run:
```bash
sheet-convert probe "<input_path>" --work-dir "<work_dir>"
```
**Your required actions**:
1. Inspect `probe.json`:
   - Check `hardware.device` (`cuda`/`mps`/`cpu`), `hardware.backends` (`transkun`, `basic_pitch`, `beat_this`), and `hardware.musescore`.
   - Select `--profile accurate` if GPU is available or `transkun` is installed; select `--profile cpu-fast` on CPU-only machines if `basic_pitch` is installed and the user prefers speed.
   - If `duration_sec` is long (e.g., > 5 minutes) or has talking/silence at the start, decide `--start` / `--end` trim bounds (or ask the user).
2. **If `has_video` is true**: Open and visually inspect the sampled frames in `<work_dir>/frames/frame_*.png`:
   - **Synthesia falling-notes video** (visible 88-key keyboard at the bottom with colored bars falling onto keys) → use `--video-mode synthesia`. Note the left-hand and right-hand bar colors (e.g., `--left-color blue --right-color green`).
   - **Regular performance video / static image / MV** (no bottom Synthesia keyboard) → use `--video-mode audio-only`.

### Step 2: Extract Audio, Synthesia Priors & Music Theory Analysis
Run:
```bash
# For solo piano audio or regular performance video:
sheet-convert extract "<input_path>" --work-dir "<work_dir>" --profile <accurate|cpu-fast> --video-mode audio-only

# For Synthesia falling-notes video:
sheet-convert extract "<input_path>" --work-dir "<work_dir>" --profile <accurate|cpu-fast> --video-mode synthesia [--left-color <color>] [--right-color <color>] [--filter-video-noise]
```
**Your required actions**:
1. **If Synthesia mode was used**: Open and visually inspect `<work_dir>/keyboard_debug.png`:
   - Confirm the **red rectangle** tightly covers all 88 piano keys (`A0` to `C8`) and the **yellow horizontal sampling line** sits cleanly just above the keys, with `C1`–`C8` markers aligned on C white keys.
   - If misaligned (e.g. letterbox bars or cropped keyboard), estimate pixel coordinates and re-run:
     ```bash
     sheet-convert synthesia "<input_path>" --work-dir "<work_dir>" --keyboard-roi "y_top,y_bottom,x_left,x_right" [--left-color <c>] [--right-color <c>]
     ```
2. Read `<work_dir>/analysis.json`:
   - Check `engine_used`. If `spectral` fallback was used on a real recording (and `note_count` is very low or missing bass notes), warn the user that installing `transkun` (`pip install -e '.[gpu]'`) or `basic_pitch` (`pip install -e '.[cpu-fast]'`) is strongly recommended for full accuracy.
   - Review `bpm`, `meter`, `pickup_beats`, and `top_keys`.

### Step 3: Music Theory Adjudication & Build Grand Staff MusicXML
**Your required actions before running `score`**:
- Inspect `top_keys` and `evidence` in `analysis.json`:
  - If `relative_key_ambiguous` is `true` (e.g., `C major` vs `A minor` have close scores):
    - Check `evidence.last_bass_pc` and `evidence.closing_pitch_classes` (pieces overwhelmingly end on the tonic!).
    - Check `leading_tone_bonus` (a non-zero raised-7th leading tone like `G#` in A minor strongly favors the minor key).
    - Check `accidental_ratio` (the lower accidental ratio usually indicates the true key).
  - Lock in the final `--key "<Tonic> <major|minor>"` and `--meter "<beats>/<type>"`.

Run:
```bash
sheet-convert score --work-dir "<work_dir>" \
  --key "<Tonic> <major|minor>" \
  --meter "<4/4|3/4|6/8>" \
  --quantize 16 \
  --title "<Song Title>"
```

### Step 4: Render with MuseScore & Visual QA Loop (Max 3 Iterations)
Run:
```bash
sheet-convert render --work-dir "<work_dir>"
```
**Your required actions**:
1. Read `<work_dir>/qa_report.json`.
2. **Visually inspect `<work_dir>/score_page-1.png`** (and spot-check middle/last pages if multi-page).
3. Verify every item in `references/qa-checklist.md`:
   - Grand staff has Treble (RH) + Bass (LH) clefs with brace?
   - Key signature matches the explicit `Key: <Tonic> <Major|Minor>` header?
   - Zero dynamics, zero pedal marks, zero slurs (`has_forbidden_markings == false`)?
   - No excessive accidentals, rhythmic fragmentation, shifted barlines, or cramped ledger lines?
4. **If issues are found**, adjust the corresponding CLI parameter (see `references/qa-checklist.md`), re-run `sheet-convert score ...` + `sheet-convert render --work-dir "<work_dir>"`, and re-verify. **Stop after at most 3 QA iterations.**

### Step 5: Deliver Results
Report to the user:
- Output file paths: `score.pdf`, `score_page-*.png`, `score.musicxml`, and `performance.mid`.
- Final musical parameters: **Key (Major/Minor)**, **Time Signature**, **BPM**, **Engine used**, and whether **Synthesia visual hand fusion** was applied.
- Any remaining QA warnings or sections that may benefit from minor manual touch-ups in MuseScore.
