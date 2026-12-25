"""End-to-end and atomic pipeline orchestration for sheet-song-convert."""

from __future__ import annotations

import shutil
from pathlib import Path
from statistics import median
from typing import Any

from .midi_io import read_midi_notes, write_midi_notes
from .models import AnalysisResult, BeatGrid, QAReport, load_json, save_json
from .preprocess import extract_audio_wav
from .probe import MIDI_EXTENSIONS, VIDEO_EXTENSIONS, detect_hardware, probe_media
from .render import evaluate_qa, render_comparison_wav, render_with_musescore
from .scoring import analyze_key, build_grand_staff_musicxml, detect_beats
from .transcribe import transcribe_audio
from .video import (
    SynthesiaResult,
    analyze_synthesia_video,
    fuse_audio_and_video,
    is_synthesia_frame,
    parse_roi_string,
)
from .video.fusion import load_video_priors
from .youtube import download_youtube_media, is_youtube_url, parse_timecode_to_seconds


def resolve_media_input(
    input_source: Path | str,
    work_dir: Path,
    video_mode: str = "auto",
    cookies_from_browser: str | None = None,
) -> Path:
    """Resolve a local file path or download a YouTube URL into work_dir."""
    if is_youtube_url(input_source):
        return download_youtube_media(
            url=str(input_source),
            work_dir=work_dir,
            video_mode=video_mode,
            cookies_from_browser=cookies_from_browser,
        )
    path = Path(input_source).resolve()
    if not path.exists():
        raise FileNotFoundError(f"找不到輸入檔案：{input_source}")
    return path


def _auto_detect_synthesia(input_path: Path, work_dir: Path) -> bool:
    """Check whether a video input appears to be a Synthesia falling-notes video."""
    probe_json = work_dir / "probe.json"
    frames: list[Path] = []
    if probe_json.exists():
        pdata = load_json(probe_json)
        frames = [Path(p) for p in pdata.get("sampled_frames", []) if Path(p).exists()]
    if frames:
        hits = sum(1 for fp in frames if is_synthesia_frame(fp)[0])
        return hits >= max(1, (len(frames) + 1) // 2)

    # Fallback: check first frame directly via PyAV/OpenCV
    try:
        from .video.synthesia import _iter_video_frames

        _fps, it = _iter_video_frames(input_path, max_fps=5.0)
        for _ts, img in it:
            ok, _conf = is_synthesia_frame(img)
            return ok
    except Exception:
        return False
    return False


def run_synthesia(
    video_path: Path,
    work_dir: Path,
    keyboard_roi: str | None = None,
    left_color: str | None = None,
    right_color: str | None = None,
    start_sec: float | None = None,
    end_sec: float | None = None,
    max_fps: float = 30.0,
) -> SynthesiaResult:
    """Run Synthesia keyboard detection & dual-color falling-notes tracking."""
    roi_tuple = parse_roi_string(keyboard_roi) if keyboard_roi else None
    return analyze_synthesia_video(
        video_path=video_path,
        work_dir=work_dir,
        keyboard_roi=roi_tuple,
        left_color=left_color,
        right_color=right_color,
        start_sec=start_sec,
        end_sec=end_sec,
        max_fps=max_fps,
    )


def run_extract(
    input_path: Path | str,
    work_dir: Path,
    engine: str = "auto",
    profile: str = "accurate",
    device: str = "auto",
    video_mode: str = "auto",
    keyboard_roi: str | None = None,
    left_color: str | None = None,
    right_color: str | None = None,
    filter_video_noise: bool = False,
    start_sec: float | str | None = None,
    end_sec: float | str | None = None,
    cookies_from_browser: str | None = None,
) -> AnalysisResult:
    """Extract audio/video priors, transcribe to MIDI, fuse hands, and analyze key/tempo."""
    work_dir = work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    input_path = resolve_media_input(
        input_source=input_path,
        work_dir=work_dir,
        video_mode=video_mode,
        cookies_from_browser=cookies_from_browser,
    )
    start_sec = parse_timecode_to_seconds(start_sec)
    end_sec = parse_timecode_to_seconds(end_sec)

    midi_path = work_dir / "performance.mid"
    wav_path: Path | None = None
    is_video = input_path.suffix.lower() in VIDEO_EXTENSIONS

    # Determine whether to run Synthesia visual extraction
    use_synthesia = False
    if video_mode == "synthesia":
        use_synthesia = True
    elif video_mode == "auto" and is_video:
        use_synthesia = _auto_detect_synthesia(input_path, work_dir)

    video_events = []
    synthesia_summary: dict[str, Any] | None = None
    if use_synthesia:
        syn_res = run_synthesia(
            video_path=input_path,
            work_dir=work_dir,
            keyboard_roi=keyboard_roi,
            left_color=left_color,
            right_color=right_color,
            start_sec=start_sec,
            end_sec=end_sec,
        )
        video_events = syn_res.events
        synthesia_summary = {
            "enabled": True,
            "event_count": syn_res.event_count,
            "left_count": syn_res.left_count,
            "right_count": syn_res.right_count,
            "left_hue": syn_res.left_hue,
            "right_hue": syn_res.right_hue,
            "debug_image": syn_res.debug_image,
            "layout": syn_res.layout,
        }

    if input_path.suffix.lower() in MIDI_EXTENSIONS:
        shutil.copy2(input_path, midi_path)
        engine_used = "midi_passthrough"
        notes, midi_bpm = read_midi_notes(midi_path)
    else:
        wav_path = extract_audio_wav(
            input_path=input_path,
            output_wav=work_dir / "audio.wav",
            start_sec=start_sec,
            end_sec=end_sec,
            allow_missing_audio=use_synthesia,
        )
        if wav_path is not None:
            tx_res = transcribe_audio(
                wav_path=wav_path,
                output_midi=midi_path,
                engine=engine,
                profile=profile,
                device=device,
            )
            engine_used = tx_res.engine_name
            notes, midi_bpm = read_midi_notes(midi_path)
        else:
            # Silent Synthesia video fallback
            engine_used = "synthesia_visual_only"
            notes = []
            midi_bpm = 120.0

    # Fuse audio notes with Synthesia visual priors when available
    fusion_stats: dict[str, Any] = {"fusion_mode": "audio_only"}
    if video_events:
        notes, fusion_stats = fuse_audio_and_video(
            audio_notes=notes,
            video_events=video_events,
            filter_unmatched=filter_video_noise,
        )
        # Ensure performance.mid exists even for silent Synthesia fallback
        if wav_path is None:
            write_midi_notes(notes, midi_path, bpm=midi_bpm)

    resolved_device = detect_hardware()["device"] if device == "auto" else device
    beat_grid = detect_beats(
        wav_path=wav_path,
        notes=notes,
        fallback_bpm=midi_bpm,
        device=resolved_device,
    )
    save_json(beat_grid, work_dir / "beat_grid.json")

    candidates, evidence = analyze_key(notes)
    if synthesia_summary:
        evidence["synthesia"] = synthesia_summary
    evidence["fusion"] = fusion_stats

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
    filter_video_noise: bool = False,
    detect_modulations: bool | None = None,
    max_hand_notes: int = 4,
    max_hand_span: int = 12,
    grid_mode: str = "fixed",
    title: str = "Piano Transcription",
) -> tuple[Path, dict[str, Any]]:
    """Build clean two-hand grand staff MusicXML from extracted MIDI + optional video priors."""
    work_dir = work_dir.resolve()
    midi_path = work_dir / "performance.mid"
    if not midi_path.exists():
        raise FileNotFoundError(f"Missing {midi_path}. Run `sheet-convert extract` first.")

    notes, midi_bpm = read_midi_notes(midi_path)

    # Re-apply Synthesia visual hand priors if present in work_dir
    priors_path = work_dir / "video_priors.json"
    if priors_path.exists():
        video_events = load_video_priors(priors_path)
        if video_events:
            notes, _fusion_stats = fuse_audio_and_video(
                audio_notes=notes,
                video_events=video_events,
                filter_unmatched=filter_video_noise,
            )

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
    # Enable automatic mid-song key change detection by default unless user forced a single --key
    should_detect_mod = detect_modulations if detect_modulations is not None else (key_override is None)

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
        detect_modulations=should_detect_mod,
        max_hand_notes=max_hand_notes,
        max_hand_span=max_hand_span,
        grid_mode=grid_mode,
    )
    save_json(stats, work_dir / "score_stats.json")
    return xml_path, stats


def run_render(
    work_dir: Path,
    output_dir: Path | None = None,
    require_musescore: bool = False,
) -> QAReport:
    """Render MusicXML with MuseScore CLI, build comparison.wav preview, and write `qa_report.json`."""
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

    # Generate listening-check audio mix (original audio + synthesized transcribed notes)
    midi_path = work_dir / "performance.mid"
    audio_wav = work_dir / "audio.wav"
    if midi_path.exists():
        try:
            render_comparison_wav(
                midi_path=midi_path,
                output_wav=out_dir / "comparison.wav",
                original_wav=audio_wav if audio_wav.exists() else None,
            )
        except Exception as exc:
            render_warnings.append(f"comparison.wav preview generation skipped: {exc}")

    return evaluate_qa(
        musicxml_path=xml_path,
        score_stats=stats,
        pdf_path=pdf_path,
        png_paths=png_paths,
        render_warnings=render_warnings,
        output_json=work_dir / "qa_report.json",
    )


def run_full_pipeline(
    input_path: Path | str,
    output_dir: Path,
    engine: str = "auto",
    profile: str = "accurate",
    device: str = "auto",
    video_mode: str = "auto",
    keyboard_roi: str | None = None,
    left_color: str | None = None,
    right_color: str | None = None,
    filter_video_noise: bool = False,
    key_override: str | None = None,
    meter_override: str | None = None,
    quantize: int = 16,
    min_note_ms: float = 60.0,
    pickup_beats: float | None = None,
    split_bias: float = 0.0,
    detect_modulations: bool | None = None,
    max_hand_notes: int = 4,
    max_hand_span: int = 12,
    grid_mode: str = "fixed",
    start_sec: float | str | None = None,
    end_sec: float | str | None = None,
    cookies_from_browser: str | None = None,
    title: str | None = None,
    require_musescore: bool = False,
) -> QAReport:
    """One-shot standalone conversion from audio/video/YouTube/MIDI to sheet music."""
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    resolved_input = resolve_media_input(
        input_source=input_path,
        work_dir=output_dir,
        video_mode=video_mode,
        cookies_from_browser=cookies_from_browser,
    )
    resolved_start = parse_timecode_to_seconds(start_sec)
    resolved_end = parse_timecode_to_seconds(end_sec)

    probe_media(resolved_input, work_dir=output_dir)
    run_extract(
        input_path=resolved_input,
        work_dir=output_dir,
        engine=engine,
        profile=profile,
        device=device,
        video_mode=video_mode,
        keyboard_roi=keyboard_roi,
        left_color=left_color,
        right_color=right_color,
        filter_video_noise=filter_video_noise,
        start_sec=resolved_start,
        end_sec=resolved_end,
    )
    run_score(
        work_dir=output_dir,
        key_override=key_override,
        meter_override=meter_override,
        quantize=quantize,
        min_note_ms=min_note_ms,
        pickup_beats=pickup_beats,
        split_bias=split_bias,
        filter_video_noise=filter_video_noise,
        detect_modulations=detect_modulations,
        max_hand_notes=max_hand_notes,
        max_hand_span=max_hand_span,
        grid_mode=grid_mode,
        title=title or resolved_input.stem,
    )
    return run_render(work_dir=output_dir, output_dir=output_dir, require_musescore=require_musescore)
