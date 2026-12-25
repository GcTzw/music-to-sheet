"""Command-line interface for sheet-song-convert."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import click

from . import __version__
from .pipeline import run_extract, run_full_pipeline, run_render, run_score, run_synthesia
from .probe import probe_media
from .review import export_review_bundle


@click.group()
@click.version_option(__version__, prog_name="sheet-convert")
def main() -> None:
    """Convert solo piano audio/video and Synthesia videos into clean two-hand grand staff sheet music."""


@main.command()
@click.argument("input_path", type=click.Path(exists=True, path_type=Path))
@click.option("--work-dir", type=click.Path(path_type=Path), default=Path("work"), show_default=True)
@click.option("--sample-frames", type=int, default=4, show_default=True, help="Number of video frames to sample.")
def probe(input_path: Path, work_dir: Path, sample_frames: int) -> None:
    """Inspect input media, detect GPU/CPU tools, and sample video frames."""
    res = probe_media(input_path=input_path, work_dir=work_dir, sample_frames=sample_frames)
    click.echo(json.dumps(asdict(res), ensure_ascii=False, indent=2))


@main.command()
@click.argument("video_path", type=click.Path(exists=True, path_type=Path))
@click.option("--work-dir", type=click.Path(path_type=Path), default=Path("work"), show_default=True)
@click.option(
    "--keyboard-roi",
    type=str,
    default=None,
    help="Optional manual keyboard ROI 'y_top,y_bottom,x_left,x_right'.",
)
@click.option("--left-color", type=str, default=None, help="Left-hand color name (e.g. 'blue') or hue 0-360.")
@click.option("--right-color", type=str, default=None, help="Right-hand color name (e.g. 'green') or hue 0-360.")
@click.option("--start", "start_sec", type=float, default=None)
@click.option("--end", "end_sec", type=float, default=None)
@click.option("--max-fps", type=float, default=30.0, show_default=True)
def synthesia(
    video_path: Path,
    work_dir: Path,
    keyboard_roi: str | None,
    left_color: str | None,
    right_color: str | None,
    start_sec: float | None,
    end_sec: float | None,
    max_fps: float,
) -> None:
    """Detect 88-key keyboard, render keyboard_debug.png, and track colored falling notes."""
    res = run_synthesia(
        video_path=video_path,
        work_dir=work_dir,
        keyboard_roi=keyboard_roi,
        left_color=left_color,
        right_color=right_color,
        start_sec=start_sec,
        end_sec=end_sec,
        max_fps=max_fps,
    )
    summary = {k: v for k, v in asdict(res).items() if k != "events"}
    click.echo(json.dumps(summary, ensure_ascii=False, indent=2))


@main.command()
@click.argument("input_path", type=str)
@click.option("--work-dir", type=click.Path(path_type=Path), default=Path("work"), show_default=True)
@click.option(
    "--engine",
    type=click.Choice(["auto", "transkun", "basic_pitch", "spectral"], case_sensitive=False),
    default="auto",
    show_default=True,
)
@click.option(
    "--profile",
    type=click.Choice(["accurate", "cpu-fast"], case_sensitive=False),
    default="accurate",
    show_default=True,
)
@click.option("--device", type=click.Choice(["auto", "cuda", "mps", "cpu"]), default="auto", show_default=True)
@click.option(
    "--video-mode",
    type=click.Choice(["auto", "audio-only", "synthesia"], case_sensitive=False),
    default="auto",
    show_default=True,
)
@click.option("--keyboard-roi", type=str, default=None)
@click.option("--left-color", type=str, default=None)
@click.option("--right-color", type=str, default=None)
@click.option("--filter-video-noise", is_flag=True, default=False, help="Drop audio notes not seen on Synthesia keys.")
@click.option("--start", "start_sec", type=str, default=None, help="Optional trim start (seconds or MM:SS).")
@click.option("--end", "end_sec", type=str, default=None, help="Optional trim end (seconds or MM:SS).")
@click.option("--cookies-from-browser", type=str, default=None, help="Browser name for YouTube cookies (e.g. chrome, edge).")
def extract(
    input_path: str,
    work_dir: Path,
    engine: str,
    profile: str,
    device: str,
    video_mode: str,
    keyboard_roi: str | None,
    left_color: str | None,
    right_color: str | None,
    filter_video_noise: bool,
    start_sec: str | None,
    end_sec: str | None,
    cookies_from_browser: str | None,
) -> None:
    """Extract audio (and optional Synthesia hand priors) from local file or YouTube URL."""
    res = run_extract(
        input_path=input_path,
        work_dir=work_dir,
        engine=engine,
        profile=profile,
        device=device,
        video_mode=video_mode,
        keyboard_roi=keyboard_roi,
        left_color=left_color,
        right_color=right_color,
        filter_video_noise=filter_video_noise,
        start_sec=start_sec,
        end_sec=end_sec,
        cookies_from_browser=cookies_from_browser,
    )
    click.echo(json.dumps(asdict(res), ensure_ascii=False, indent=2))


@main.command()
@click.option("--work-dir", type=click.Path(exists=True, path_type=Path), default=Path("work"), show_default=True)
@click.option("--key", "key_override", type=str, default=None, help="Override key, e.g. 'A minor' or 'G major'.")
@click.option("--meter", "meter_override", type=str, default=None, help="Override meter, e.g. '4/4' or '3/4'.")
@click.option("--bpm", "bpm_override", type=float, default=None, help="Override tempo BPM.")
@click.option("--quantize", type=click.Choice(["4", "8", "16"]), default="16", show_default=True)
@click.option("--min-note-ms", type=float, default=60.0, show_default=True)
@click.option("--pickup-beats", type=float, default=None, help="Pickup / anacrusis shift in quarter beats.")
@click.option("--split-bias", type=float, default=0.0, show_default=True, help="Hand split bias in semitones.")
@click.option("--filter-video-noise", is_flag=True, default=False)
@click.option(
    "--detect-key-changes/--no-key-changes",
    "detect_modulations",
    default=None,
    help="Auto-detect sustained mid-song key modulations (enabled by default unless --key is forced).",
)
@click.option("--max-hand-notes", type=int, default=4, show_default=True, help="Max simultaneous notes per hand.")
@click.option("--max-hand-span", type=int, default=12, show_default=True, help="Max single-hand chord span in semitones.")
@click.option(
    "--grid-mode",
    type=click.Choice(["fixed", "follow"], case_sensitive=False),
    default="fixed",
    show_default=True,
    help="Beat grid mode: 'fixed' (steady grid) or 'follow' (rubato local tempo tracking).",
)
@click.option("--title", type=str, default="Piano Transcription", show_default=True)
def score(
    work_dir: Path,
    key_override: str | None,
    meter_override: str | None,
    bpm_override: float | None,
    quantize: str,
    min_note_ms: float,
    pickup_beats: float | None,
    split_bias: float,
    filter_video_noise: bool,
    detect_modulations: bool | None,
    max_hand_notes: int,
    max_hand_span: int,
    grid_mode: str,
    title: str,
) -> None:
    """Build clean two-hand grand staff MusicXML (no dynamics/pedal/slurs)."""
    xml_path, stats = run_score(
        work_dir=work_dir,
        key_override=key_override,
        meter_override=meter_override,
        bpm_override=bpm_override,
        quantize=int(quantize),
        min_note_ms=min_note_ms,
        pickup_beats=pickup_beats,
        split_bias=split_bias,
        filter_video_noise=filter_video_noise,
        detect_modulations=detect_modulations,
        max_hand_notes=max_hand_notes,
        max_hand_span=max_hand_span,
        grid_mode=grid_mode,
        title=title,
    )
    click.echo(json.dumps({"musicxml_path": str(xml_path), **stats}, ensure_ascii=False, indent=2))


@main.command()
@click.option("--work-dir", type=click.Path(exists=True, path_type=Path), default=Path("work"), show_default=True)
@click.option("--output-dir", type=click.Path(path_type=Path), default=None)
@click.option("--require-musescore", is_flag=True, default=False, help="Fail if MuseScore CLI is unavailable.")
def render(work_dir: Path, output_dir: Path | None, require_musescore: bool) -> None:
    """Render MusicXML via MuseScore CLI to PDF/PNG and write qa_report.json."""
    report = run_render(work_dir=work_dir, output_dir=output_dir, require_musescore=require_musescore)
    click.echo(json.dumps(asdict(report), ensure_ascii=False, indent=2))


@main.command()
@click.argument("input_path", type=str)
@click.option("-o", "--output-dir", type=click.Path(path_type=Path), default=Path("output"), show_default=True)
@click.option(
    "--engine",
    type=click.Choice(["auto", "transkun", "basic_pitch", "spectral"], case_sensitive=False),
    default="auto",
    show_default=True,
)
@click.option(
    "--profile",
    type=click.Choice(["accurate", "cpu-fast"], case_sensitive=False),
    default="accurate",
    show_default=True,
)
@click.option("--device", type=click.Choice(["auto", "cuda", "mps", "cpu"]), default="auto", show_default=True)
@click.option(
    "--video-mode",
    type=click.Choice(["auto", "audio-only", "synthesia"], case_sensitive=False),
    default="auto",
    show_default=True,
)
@click.option("--keyboard-roi", type=str, default=None)
@click.option("--left-color", type=str, default=None)
@click.option("--right-color", type=str, default=None)
@click.option("--filter-video-noise", is_flag=True, default=False)
@click.option("--key", "key_override", type=str, default=None)
@click.option("--meter", "meter_override", type=str, default=None)
@click.option("--quantize", type=click.Choice(["4", "8", "16"]), default="16", show_default=True)
@click.option("--min-note-ms", type=float, default=60.0, show_default=True)
@click.option("--pickup-beats", type=float, default=None)
@click.option("--split-bias", type=float, default=0.0, show_default=True)
@click.option(
    "--detect-key-changes/--no-key-changes",
    "detect_modulations",
    default=None,
    help="Auto-detect sustained mid-song key modulations.",
)
@click.option("--max-hand-notes", type=int, default=4, show_default=True, help="Max simultaneous notes per hand.")
@click.option("--max-hand-span", type=int, default=12, show_default=True, help="Max single-hand chord span in semitones.")
@click.option(
    "--grid-mode",
    type=click.Choice(["fixed", "follow"], case_sensitive=False),
    default="fixed",
    show_default=True,
    help="Beat grid mode: 'fixed' (steady grid) or 'follow' (rubato local tempo tracking).",
)
@click.option("--start", "start_sec", type=str, default=None, help="Optional trim start (seconds or MM:SS).")
@click.option("--end", "end_sec", type=str, default=None, help="Optional trim end (seconds or MM:SS).")
@click.option("--cookies-from-browser", type=str, default=None, help="Browser name for YouTube cookies (e.g. chrome, edge).")
@click.option("--title", type=str, default=None)
@click.option("--require-musescore", is_flag=True, default=False)
def run(
    input_path: str,
    output_dir: Path,
    engine: str,
    profile: str,
    device: str,
    video_mode: str,
    keyboard_roi: str | None,
    left_color: str | None,
    right_color: str | None,
    filter_video_noise: bool,
    key_override: str | None,
    meter_override: str | None,
    quantize: str,
    min_note_ms: float,
    pickup_beats: float | None,
    split_bias: float,
    detect_modulations: bool | None,
    max_hand_notes: int,
    max_hand_span: int,
    grid_mode: str,
    start_sec: str | None,
    end_sec: str | None,
    cookies_from_browser: str | None,
    title: str | None,
    require_musescore: bool,
) -> None:
    """One-shot standalone pipeline: audio/video/YouTube/MIDI -> two-hand grand staff sheet music."""
    report = run_full_pipeline(
        input_path=input_path,
        output_dir=output_dir,
        engine=engine,
        profile=profile,
        device=device,
        video_mode=video_mode,
        keyboard_roi=keyboard_roi,
        left_color=left_color,
        right_color=right_color,
        filter_video_noise=filter_video_noise,
        key_override=key_override,
        meter_override=meter_override,
        quantize=int(quantize),
        min_note_ms=min_note_ms,
        pickup_beats=pickup_beats,
        split_bias=split_bias,
        detect_modulations=detect_modulations,
        max_hand_notes=max_hand_notes,
        max_hand_span=max_hand_span,
        grid_mode=grid_mode,
        start_sec=start_sec,
        end_sec=end_sec,
        cookies_from_browser=cookies_from_browser,
        title=title,
        require_musescore=require_musescore,
    )
    click.echo(json.dumps(asdict(report), ensure_ascii=False, indent=2))


@main.command("export-review")
@click.option("--work-dir", type=click.Path(exists=True, path_type=Path), default=Path("work"), show_default=True)
@click.option("--output-dir", type=click.Path(path_type=Path), default=None, help="Target review bundle directory.")
@click.option("--max-pages", type=int, default=2, show_default=True, help="Max rendered score PNG pages to include.")
@click.option("--no-zip", is_flag=True, default=False, help="Skip creating review_bundle.zip.")
def export_review(work_dir: Path, output_dir: Path | None, max_pages: int, no_zip: bool) -> None:
    """Export a compact review bundle + prompt for web AI subscriptions (Gemini / ChatGPT / Claude)."""
    res = export_review_bundle(
        work_dir=work_dir,
        output_dir=output_dir,
        max_pages=max_pages,
        create_zip=not no_zip,
    )
    click.echo(json.dumps(asdict(res), ensure_ascii=False, indent=2))


@main.command()
@click.option("--host", type=str, default="127.0.0.1", show_default=True, help="Host interface to bind.")
@click.option("--port", type=int, default=8765, show_default=True, help="Port number to serve the Web GUI.")
@click.option("--work-dir", type=click.Path(path_type=Path), default=Path("gui_jobs"), show_default=True, help="Directory for GUI job outputs.")
@click.option("--no-browser", is_flag=True, default=False, help="Do not automatically open the browser.")
def ui(host: str, port: int, work_dir: Path, no_browser: bool) -> None:
    """Launch the built-in local Web GUI for non-technical users."""
    from .web import run_server

    run_server(host=host, port=port, work_root=work_dir, open_browser=not no_browser)


if __name__ == "__main__":
    main()
