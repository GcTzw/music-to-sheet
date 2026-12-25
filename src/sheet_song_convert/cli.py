"""Command-line interface for sheet-song-convert."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import click

from . import __version__
from .pipeline import run_extract, run_full_pipeline, run_render, run_score
from .probe import probe_media


@click.group()
@click.version_option(__version__, prog_name="sheet-convert")
def main() -> None:
    """Convert solo piano audio/video into clean two-hand grand staff sheet music."""


@main.command()
@click.argument("input_path", type=click.Path(exists=True, path_type=Path))
@click.option("--work-dir", type=click.Path(path_type=Path), default=Path("work"), show_default=True)
@click.option("--sample-frames", type=int, default=4, show_default=True, help="Number of video frames to sample.")
def probe(input_path: Path, work_dir: Path, sample_frames: int) -> None:
    """Inspect input media, detect GPU/CPU tools, and sample video frames."""
    res = probe_media(input_path=input_path, work_dir=work_dir, sample_frames=sample_frames)
    click.echo(json.dumps(asdict(res), ensure_ascii=False, indent=2))


@main.command()
@click.argument("input_path", type=click.Path(exists=True, path_type=Path))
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
@click.option("--start", "start_sec", type=float, default=None, help="Optional trim start (seconds).")
@click.option("--end", "end_sec", type=float, default=None, help="Optional trim end (seconds).")
def extract(
    input_path: Path,
    work_dir: Path,
    engine: str,
    profile: str,
    device: str,
    start_sec: float | None,
    end_sec: float | None,
) -> None:
    """Extract audio, transcribe to performance MIDI, and analyze key/tempo."""
    res = run_extract(
        input_path=input_path,
        work_dir=work_dir,
        engine=engine,
        profile=profile,
        device=device,
        start_sec=start_sec,
        end_sec=end_sec,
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
@click.argument("input_path", type=click.Path(exists=True, path_type=Path))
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
@click.option("--key", "key_override", type=str, default=None)
@click.option("--meter", "meter_override", type=str, default=None)
@click.option("--quantize", type=click.Choice(["4", "8", "16"]), default="16", show_default=True)
@click.option("--min-note-ms", type=float, default=60.0, show_default=True)
@click.option("--pickup-beats", type=float, default=None)
@click.option("--split-bias", type=float, default=0.0, show_default=True)
@click.option("--start", "start_sec", type=float, default=None)
@click.option("--end", "end_sec", type=float, default=None)
@click.option("--title", type=str, default=None)
@click.option("--require-musescore", is_flag=True, default=False)
def run(
    input_path: Path,
    output_dir: Path,
    engine: str,
    profile: str,
    device: str,
    key_override: str | None,
    meter_override: str | None,
    quantize: str,
    min_note_ms: float,
    pickup_beats: float | None,
    split_bias: float,
    start_sec: float | None,
    end_sec: float | None,
    title: str | None,
    require_musescore: bool,
) -> None:
    """One-shot standalone pipeline: audio/video/MIDI -> two-hand grand staff sheet music."""
    report = run_full_pipeline(
        input_path=input_path,
        output_dir=output_dir,
        engine=engine,
        profile=profile,
        device=device,
        key_override=key_override,
        meter_override=meter_override,
        quantize=int(quantize),
        min_note_ms=min_note_ms,
        pickup_beats=pickup_beats,
        split_bias=split_bias,
        start_sec=start_sec,
        end_sec=end_sec,
        title=title,
        require_musescore=require_musescore,
    )
    click.echo(json.dumps(asdict(report), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
