"""End-to-end and atomic pipeline orchestration for sheet-song-convert."""

from __future__ import annotations

import shutil
from pathlib import Path
from statistics import median
from typing import Any

from .midi_io import read_midi_notes
from .models import AnalysisResult, BeatGrid, QAReport, load_json, save_json
from .preprocess import extract_audio_wav
from .probe import MIDI_EXTENSIONS, detect_hardware, probe_media
from .render import evaluate_qa, render_with_musescore
from .scoring import analyze_key, build_grand_staff_musicxml, detect_beats
from .transcribe import transcribe_audio


def run_extract(
    input_path: Path,
    work_dir: Path,
    engine: str = "auto",
    profile: str = "accurate",
    device: str = "auto",
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> AnalysisResult:
    """Extract normalized audio, transcribe to performance MIDI, and run music theory analysis."""
    input_path = input_path.resolve()
    work_dir = work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    midi_path = work_dir / "performance.mid"
    wav_path: Path | None = None

    if input_path.suffix.lower() in MIDI_EXTENSIONS:
        shutil.copy2(input_path, midi_path)
        engine_used = "midi_passthrough"
    else:
        wav_path = extract_audio_wav(
            input_path=input_path,
            output_wav=work_dir / "audio.wav",
            start_sec=start_sec,
            end_sec=end_sec,
        )
        tx_res = transcribe_audio(
            wav_path=wav_path,
            output_midi=midi_path,
            engine=engine,
            profile=profile,
            device=device,
        )
        engine_used = tx_res.engine_name

    notes, midi_bpm = read_midi_notes(midi_path)
    resolved_device = detect_hardware()["device"] if device == "auto" else device
    beat_grid = detect_beats(
        wav_path=wav_path,
        notes=notes,
        fallback_bpm=midi_bpm,
        device=resolved_device,
    )
    save_json(beat_grid, work_dir / "beat_grid.json")

    candidates, evidence = analyze_key(notes)
    pitches = [n.pitch for n in notes]
    duration_sec = round(max((n.end for n in notes), default=0.0), 3)

    analysis = AnalysisResult(
        engine_used=engine_used,
        note_count=len(notes),
        duration_sec=duration_sec,
        pitch_min=min(pitches) if pitches else None,
        pitch_max=max(pitches) if pitches else None,
        pitch_median=float(median(pitches)) if pitches else None,
        bpm=beat_grid.bpm,
        meter=beat_grid.meter,
        pickup_beats=beat_grid.pickup_beats,
        beat_source=beat_grid.source,
        top_keys=candidates[:5],
        recommended_key=candidates[0].label if candidates else "C major",
        relative_key_ambiguous=bool(evidence.get("relative_key_ambiguous", False)),
        evidence=evidence,
    )
    save_json(analysis, work_dir / "analysis.json")
    return analysis


def run_score(
    work_dir: Path,
    key_override: str | None = None,
    meter_override: str | None = None,
    bpm_override: float | None = None,
    quantize: int = 16,
    min_note_ms: float = 60.0,
    pickup_beats: float | None = None,
    split_bias: float = 0.0,
    title: str = "Piano Transcription",
) -> tuple[Path, dict[str, Any]]:
    """Build clean two-hand grand staff MusicXML from extracted MIDI + beat grid."""
    work_dir = work_dir.resolve()
    midi_path = work_dir / "performance.mid"
    if not midi_path.exists():
        raise FileNotFoundError(f"Missing {midi_path}. Run `sheet-convert extract` first.")

    notes, midi_bpm = read_midi_notes(midi_path)

    analysis_path = work_dir / "analysis.json"
    analysis_data = load_json(analysis_path) if analysis_path.exists() else {}

    beat_grid_path = work_dir / "beat_grid.json"
    if beat_grid_path.exists():
        bg_raw = load_json(beat_grid_path)
        beat_grid = BeatGrid(
            beats=bg_raw["beats"],
            downbeats=bg_raw["downbeats"],
            bpm=float(bpm_override or bg_raw["bpm"]),
            meter=meter_override or bg_raw["meter"],
            pickup_beats=float(pickup_beats if pickup_beats is not None else bg_raw.get("pickup_beats", 0.0)),
            source=bg_raw.get("source", "loaded"),
        )
    else:
        beat_grid = detect_beats(None, notes, fallback_bpm=bpm_override or midi_bpm, meter_override=meter_override)

    key_spec = key_override or analysis_data.get("recommended_key") or "C major"
    resolved_pickup = pickup_beats if pickup_beats is not None else beat_grid.pickup_beats

    xml_path, stats = build_grand_staff_musicxml(
        notes=notes,
        beat_grid=beat_grid,
        key_spec=key_spec,
        output_path=work_dir / "score.musicxml",
        title=title,
        quantize=quantize,
        min_note_ms=min_note_ms,
        pickup_beats=resolved_pickup,
        split_bias=split_bias,
    )
    save_json(stats, work_dir / "score_stats.json")
    return xml_path, stats


def run_render(
    work_dir: Path,
    output_dir: Path | None = None,
    require_musescore: bool = False,
) -> QAReport:
    """Render MusicXML with MuseScore CLI and generate `qa_report.json`."""
    work_dir = work_dir.resolve()
    out_dir = (output_dir or work_dir).resolve()
    xml_path = work_dir / "score.musicxml"
    if not xml_path.exists():
        raise FileNotFoundError(f"Missing {xml_path}. Run `sheet-convert score` first.")

    stats_path = work_dir / "score_stats.json"
    stats = load_json(stats_path) if stats_path.exists() else {}

    pdf_path, png_paths, render_warnings = render_with_musescore(
        musicxml_path=xml_path,
        output_dir=out_dir,
        base_name="score",
        require_musescore=require_musescore,
    )
    return evaluate_qa(
        musicxml_path=xml_path,
        score_stats=stats,
        pdf_path=pdf_path,
        png_paths=png_paths,
        render_warnings=render_warnings,
        output_json=work_dir / "qa_report.json",
    )


def run_full_pipeline(
    input_path: Path,
    output_dir: Path,
    engine: str = "auto",
    profile: str = "accurate",
    device: str = "auto",
    key_override: str | None = None,
    meter_override: str | None = None,
    quantize: int = 16,
    min_note_ms: float = 60.0,
    pickup_beats: float | None = None,
    split_bias: float = 0.0,
    start_sec: float | None = None,
    end_sec: float | None = None,
    title: str | None = None,
    require_musescore: bool = False,
) -> QAReport:
    """One-shot standalone conversion from audio/video/MIDI to sheet music."""
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    probe_media(input_path, work_dir=output_dir)
    run_extract(
        input_path=input_path,
        work_dir=output_dir,
        engine=engine,
        profile=profile,
        device=device,
        start_sec=start_sec,
        end_sec=end_sec,
    )
    run_score(
        work_dir=output_dir,
        key_override=key_override,
        meter_override=meter_override,
        quantize=quantize,
        min_note_ms=min_note_ms,
        pickup_beats=pickup_beats,
        split_bias=split_bias,
        title=title or input_path.stem,
    )
    return run_render(work_dir=output_dir, output_dir=output_dir, require_musescore=require_musescore)
