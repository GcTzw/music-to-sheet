# Piano Score Visual & Metric QA Checklist

Use this lookup table during **Step 4 (Visual QA Loop)** whenever `qa_report.json` or visual inspection of `score_page-*.png` reveals an issue.

| Visual / Metric Symptom | Likely Cause | Parameter Fix & Re-run Command |
| :--- | :--- | :--- |
| **Many sharps/flats throughout** (`accidental_density > 0.25`) | Wrong key signature, swapped relative major/minor, or mid-song key modulation | Check `analysis.json` (`top_keys`) or ensure `--detect-key-changes` is enabled; if a single key is desired, pass `--key "<Tonic> <major\|minor>" --no-key-changes` |
| **Relative major/minor mismatch** (e.g., C major instead of A minor) | Close Krumhansl-Schmuckler correlation | Check `evidence.last_bass_pc` & `leading_tone_bonus`; override with `--key "A minor"` |
| **Unplayable 5–6 note chords or wide >1-octave chords** (`wide_span_chords > 0`) | Sustain-pedal overlap across beats or rolled chords | Re-run `score` with stricter `--max-hand-notes 3` (or `4`) and `--max-hand-span 12` |
| **Flood of 16th/32nd fragments or messy rests** (`short_note_ratio > 0.20`) | Over-fine quantization or short ghost notes from AMT | Re-run `score` with `--quantize 8 --min-note-ms 90` |
| **Barlines feel shifted / phrases land on beat 2 or 4** | Unaccounted pickup measure (anacrusis) | Re-run `score` with `--pickup-beats 1` (or `0.5`, `2`, `3`) |
| **Beats drift off-grid in later bars / false syncopation on expressive ballads** | Expressive tempo variation (rubato / ritardando) vs fixed BPM grid | Re-run `score` with `--grid-mode follow` to enable phase-locked local tempo tracking |
| **Right hand has many lower ledger lines** (`extreme_ledger_ratio > 0.15`) | Split center too low (sending bass notes to RH) | Re-run `score` with positive `--split-bias 3` (or `5`) |
| **Left hand has many upper ledger lines** | Split center too high (sending melody notes to LH) | Re-run `score` with negative `--split-bias -3` (or `-5`) |
| **Wrong hand on Synthesia crossing passages** | Misaligned keyboard ROI or swapped hand colors | Inspect `keyboard_debug.png`; re-run `synthesia` with `--keyboard-roi "y0,y1,x0,x1"` or explicit `--left-color` / `--right-color` |
| **Phantom octave overtones in Synthesia video** | Audio AMT picked up harmonics not actually pressed | Add `--filter-video-noise` when running `score` |
| **Very few notes / missing bass (`engine_used == "spectral"`)** | Offline fallback engine used without `Transkun` or `Basic Pitch` | Inform user to install `pip install -e ".[gpu]"` (Transkun) or `pip install -e ".[cpu-fast]" && pip install --no-deps "basic-pitch==0.4.0"` (ONNX pure CPU) |
| **`pdf_path` is null / no PNG pages** | `MuseScore` CLI not installed on PATH | Inform user to install MuseScore Studio (`sudo apt-get install -y musescore3 xvfb` on Ubuntu/Debian) |
