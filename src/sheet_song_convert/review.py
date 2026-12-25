"""Export a compact review bundle for web-based personal AI subscriptions.

Supports users on Google AI Pro (gemini.google.com), ChatGPT Plus (chatgpt.com),
and Claude Pro (claude.ai) without requiring any developer API keys.
"""

from __future__ import annotations

import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import load_json


@dataclass
class ReviewBundleResult:
    """Paths produced by `sheet-convert export-review`."""

    bundle_dir: str
    prompt_path: str
    zip_path: str | None
    included_files: list[str]


def _build_review_prompt(
    work_dir: Path,
    analysis: dict[str, Any],
    qa_report: dict[str, Any],
    included_files: list[str],
) -> str:
    top_keys = analysis.get("top_keys", [])[:3]
    key_lines = "\n".join(
        f"  - `{k.get('tonic')} {k.get('mode')}` "
        f"(score={k.get('score')}, accidental_ratio={k.get('accidental_ratio')}, "
        f"cadence_bonus={k.get('cadence_bonus')}, leading_tone_bonus={k.get('leading_tone_bonus')})"
        for k in top_keys
    ) or "  - (unavailable)"

    warnings = qa_report.get("warnings", [])
    warning_lines = "\n".join(f"  - {w}" for w in warnings) if warnings else "  - None"

    file_list = "\n".join(f"  - `{f}`" for f in included_files)

    return f"""# Piano Sheet Music Review Request (`sheet-song-convert`)

Please act as a piano engraving & music theory reviewer. I have attached the files from my local `sheet-convert` run:
{file_list}

## Current Run Summary
- **Engine**: `{analysis.get("engine_used", "unknown")}`
- **Detected Key**: `{qa_report.get("key_label", analysis.get("recommended_key", "unknown"))}`
- **Relative Major/Minor Ambiguous**: `{analysis.get("relative_key_ambiguous", False)}`
- **Top Key Candidates**:
{key_lines}
- **Meter / BPM / Pickup**: `{qa_report.get("meter", analysis.get("meter", "4/4"))}` | `{qa_report.get("bpm", analysis.get("bpm", 120.0))} BPM` | pickup=`{analysis.get("pickup_beats", 0.0)}`
- **Notes (RH / LH)**: `{qa_report.get("right_hand_notes", 0)}` / `{qa_report.get("left_hand_notes", 0)}`
- **Metrics**: accidental_density=`{qa_report.get("accidental_density", 0.0)}`, short_note_ratio=`{qa_report.get("short_note_ratio", 0.0)}`, extreme_ledger_ratio=`{qa_report.get("extreme_ledger_ratio", 0.0)}`, wide_span_chords=`{qa_report.get("wide_span_chords", 0)}`
- **QA Warnings**:
{warning_lines}

## Your Checklist
1. **Grand Staff & Clefs**: Verify Staff 1 is Treble Clef (RH), Staff 2 is Bass Clef (LH), and no dynamics (`p`/`f`/hairpins), pedal marks (`Ped.`), or expression slurs appear.
2. **Major vs. Minor Key**: Inspect the attached `score_page_*.png` and `analysis.json` evidence (`first_bass_pc`, `last_bass_pc`, `leading_tone_bonus`, `accidental_ratio`). If the wrong key or relative major/minor was picked, recommend the exact `--key "<Tonic> <major|minor>"`.
3. **Rhythm & Barlines**: If there are too many 16th/32nd fragments, recommend `--quantize 8` or higher `--min-note-ms`. If barlines are shifted by an anacrusis, recommend `--pickup-beats <n>`.
4. **Hand Separation / Synthesia**: If `keyboard_debug.png` is attached, verify that the red box covers all 88 keys and the yellow line sits just above the keys; if misaligned, provide `--keyboard-roi y0,y1,x0,x1` or `--left-color` / `--right-color`. Otherwise, if RH/LH ledger lines look imbalanced, recommend `--split-bias <semitones>`.

## Required Output Format
1. Brief diagnosis (3–5 bullet points).
2. Exact copy-pasteable local terminal command(s) I should run next, e.g.:
```bash
sheet-convert score --work-dir "{work_dir}" --key "<Key>" --meter "<Meter>" --quantize 16
sheet-convert render --work-dir "{work_dir}"
```
If the score already looks clean and playable, say **"No changes needed — score looks good!"**
"""


def export_review_bundle(
    work_dir: Path,
    output_dir: Path | None = None,
    max_pages: int = 2,
    create_zip: bool = True,
) -> ReviewBundleResult:
    """Collect analysis JSON, QA report, debug/score PNGs, and a ready-to-paste AI prompt."""
    work_dir = work_dir.resolve()
    if not work_dir.exists():
        raise FileNotFoundError(f"Work directory not found: {work_dir}")

    bundle_dir = (output_dir or (work_dir / "review_bundle")).resolve()
    bundle_dir.mkdir(parents=True, exist_ok=True)

    included: list[str] = []

    def _copy_if_exists(src: Path, dest_name: str | None = None) -> None:
        if src.exists() and src.is_file():
            dst = bundle_dir / (dest_name or src.name)
            shutil.copy2(src, dst)
            included.append(dst.name)

    _copy_if_exists(work_dir / "probe.json")
    _copy_if_exists(work_dir / "analysis.json")
    _copy_if_exists(work_dir / "qa_report.json")
    _copy_if_exists(work_dir / "keyboard_debug.png")
    _copy_if_exists(work_dir / "frames" / "frame_01.png", dest_name="video_frame_01.png")

    for page_png in sorted(work_dir.glob("score_page*.png"))[:max_pages]:
        _copy_if_exists(page_png)

    analysis = load_json(work_dir / "analysis.json") if (work_dir / "analysis.json").exists() else {}
    qa_report = load_json(work_dir / "qa_report.json") if (work_dir / "qa_report.json").exists() else {}

    prompt_text = _build_review_prompt(work_dir, analysis, qa_report, included)
    prompt_path = bundle_dir / "REVIEW_PROMPT.md"
    prompt_path.write_text(prompt_text, encoding="utf-8")
    included.append(prompt_path.name)

    zip_path: Path | None = None
    if create_zip:
        zip_path = bundle_dir.parent / f"{bundle_dir.name}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fname in included:
                zf.write(bundle_dir / fname, arcname=fname)

    return ReviewBundleResult(
        bundle_dir=str(bundle_dir),
        prompt_path=str(prompt_path),
        zip_path=str(zip_path) if zip_path else None,
        included_files=included,
    )
