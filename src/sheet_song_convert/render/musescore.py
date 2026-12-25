"""Headless MuseScore CLI rendering (PDF + per-page PNG) and MusicXML QA checks."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

from ..models import QAReport, save_json
from ..probe import find_musescore_binary
from ..scoring.musicxml_builder import FORBIDDEN_MUSICXML_TAGS


def _run_musescore_export(mscore_bin: str, input_xml: Path, output_file: Path) -> tuple[bool, str]:
    """Run MuseScore CLI headlessly to export a MusicXML file to PDF or PNG."""
    input_xml = input_xml.resolve()
    output_file = output_file.resolve()
    env = os.environ.copy()

    if sys.platform.startswith("linux") and not env.get("DISPLAY"):
        xvfb = shutil.which("xvfb-run")
        if xvfb:
            cmd = [xvfb, "-a", mscore_bin, "-o", str(output_file), str(input_xml)]
        else:
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            cmd = [mscore_bin, "-o", str(output_file), str(input_xml)]
    else:
        # macOS (cocoa) and Windows (windows) do not bundle Qt's offscreen plugin;
        # MuseScore CLI runs headlessly with its native platform plugin.
        cmd = [mscore_bin, "-o", str(output_file), str(input_xml)]

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=180,
        check=False,
    )
    return proc.returncode == 0, (proc.stderr or proc.stdout or "").strip()


def render_with_musescore(
    musicxml_path: Path,
    output_dir: Path,
    base_name: str = "score",
    require_musescore: bool = True,
) -> tuple[Path | None, list[Path], list[str]]:
    """Render MusicXML to PDF and per-page PNGs using MuseScore CLI.

    Returns `(pdf_path, png_paths, warnings)`.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    mscore_bin = find_musescore_binary()
    warnings: list[str] = []

    if not mscore_bin:
        msg = (
            "MuseScore CLI executable not found on PATH (checked musescore4/musescore3/mscore). "
            "Install MuseScore Studio (e.g., `sudo apt-get install -y musescore3 xvfb`) to render PDF/PNG."
        )
        if require_musescore:
            raise RuntimeError(msg)
        warnings.append(msg)
        return None, [], warnings

    pdf_path = output_dir / f"{base_name}.pdf"
    ok_pdf, err_pdf = _run_musescore_export(mscore_bin, musicxml_path, pdf_path)
    if not ok_pdf or not pdf_path.exists():
        warnings.append(f"MuseScore PDF export failed: {err_pdf}")
        pdf_path = None  # type: ignore[assignment]

    # Remove stale PNG pages from previous renders before exporting new ones
    for old_png in output_dir.glob(f"{base_name}_page*.png"):
        old_png.unlink(missing_ok=True)

    # MuseScore exports multi-page PNGs as `<base>_page-1.png`, `<base>_page-2.png`, ...
    png_target = output_dir / f"{base_name}_page.png"
    ok_png, err_png = _run_musescore_export(mscore_bin, musicxml_path, png_target)
    png_paths = sorted(output_dir.glob(f"{base_name}_page*.png"))
    if not ok_png or not png_paths:
        warnings.append(f"MuseScore PNG export failed: {err_png}")

    return pdf_path, png_paths, warnings


def inspect_musicxml_compliance(musicxml_path: Path) -> tuple[bool, list[str]]:
    """Verify structural compliance: grand staff, clefs, key signature, and zero forbidden tags."""
    tree = ET.parse(musicxml_path)
    root = tree.getroot()
    warnings: list[str] = []

    # Check forbidden expression markings (dynamics, wedge, pedal, slur)
    found_forbidden: set[str] = set()
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag in FORBIDDEN_MUSICXML_TAGS:
            found_forbidden.add(tag)

    has_forbidden = bool(found_forbidden)
    if has_forbidden:
        warnings.append(f"Forbidden expression markings found in MusicXML: {sorted(found_forbidden)}")

    # Check 2 staves + Treble/Bass clefs + Key signature
    staves_el = root.find(".//attributes/staves")
    if staves_el is None or staves_el.text != "2":
        warnings.append("Score does not declare a 2-staff grand staff (<staves>2</staves>).")

    clefs = {c.attrib.get("number"): (c.findtext("sign"), c.findtext("line")) for c in root.findall(".//attributes/clef")}
    if clefs.get("1") != ("G", "2") or clefs.get("2") != ("F", "4"):
        warnings.append(f"Unexpected clef configuration: {clefs} (expected staff 1=G2, staff 2=F4).")

    key_el = root.find(".//attributes/key")
    if key_el is None or key_el.find("fifths") is None or key_el.find("mode") is None:
        warnings.append("Missing <key> signature or <mode> (major/minor) in measure 1.")

    return has_forbidden, warnings


def evaluate_qa(
    musicxml_path: Path,
    score_stats: dict[str, Any],
    pdf_path: Path | None,
    png_paths: list[Path],
    render_warnings: list[str] | None = None,
    output_json: Path | None = None,
) -> QAReport:
    """Build a structured QA report for independent users and AI Skill visual review."""
    has_forbidden, xml_warnings = inspect_musicxml_compliance(musicxml_path)
    warnings = list(render_warnings or []) + xml_warnings

    acc_density = float(score_stats.get("accidental_density", 0.0))
    short_ratio = float(score_stats.get("short_note_ratio", 0.0))
    ledger_ratio = float(score_stats.get("extreme_ledger_ratio", 0.0))
    wide_spans = int(score_stats.get("wide_span_chords", 0))

    if acc_density > 0.25:
        warnings.append(
            f"High accidental density ({acc_density:.1%}); consider checking key signature candidates."
        )
    if short_ratio > 0.20:
        warnings.append(
            f"High ratio of very short notes ({short_ratio:.1%}); try `--quantize 8` or higher `--min-note-ms`."
        )
    if ledger_ratio > 0.15:
        warnings.append(
            f"High extreme ledger-line ratio ({ledger_ratio:.1%}); try adjusting `--split-bias`."
        )
    if wide_spans > 0:
        warnings.append(
            f"Detected {wide_spans} single-hand chord(s) wider than 14 semitones; review hand separation."
        )
    if score_stats.get("right_hand_notes", 0) == 0 and score_stats.get("left_hand_notes", 0) == 0:
        warnings.append("Generated score contains 0 notes.")

    passed = (not has_forbidden) and (
        score_stats.get("right_hand_notes", 0) + score_stats.get("left_hand_notes", 0) > 0
    )

    report = QAReport(
        musicxml_path=str(musicxml_path),
        pdf_path=str(pdf_path) if pdf_path else None,
        png_paths=[str(p) for p in png_paths],
        key_label=str(score_stats.get("key_label", "C Major")),
        meter=str(score_stats.get("meter", "4/4")),
        bpm=float(score_stats.get("bpm", 120.0)),
        measure_count=int(score_stats.get("measure_count", 0)),
        right_hand_notes=int(score_stats.get("right_hand_notes", 0)),
        left_hand_notes=int(score_stats.get("left_hand_notes", 0)),
        accidental_density=acc_density,
        short_note_ratio=short_ratio,
        extreme_ledger_ratio=ledger_ratio,
        wide_span_chords=wide_spans,
        has_forbidden_markings=has_forbidden,
        key_changes=list(score_stats.get("key_changes", [])),
        warnings=warnings,
        passed=passed,
    )
    if output_json is not None:
        save_json(report, output_json)
    return report
