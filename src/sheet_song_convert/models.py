"""Shared data models and JSON serialization helpers."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
import json


@dataclass
class NoteEvent:
    """Single symbolic piano note event."""

    pitch: int  # MIDI pitch 21..108
    start: float  # seconds
    end: float  # seconds
    velocity: int = 80
    hand: str | None = None  # "right" | "left" | None

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class BeatGrid:
    """Detected beat and downbeat positions."""

    beats: list[float]  # beat timestamps in seconds
    downbeats: list[float]  # downbeat (bar start) timestamps in seconds
    bpm: float
    meter: str  # e.g., "4/4", "3/4", "6/8"
    pickup_beats: float = 0.0
    source: str = "fallback"  # "beat_this" | "onset_tempo" | "fallback"


@dataclass
class KeyCandidate:
    """Candidate musical key with supporting evidence."""

    tonic: str  # e.g., "C", "A", "F#", "Bb"
    mode: str  # "major" | "minor"
    score: float  # normalized confidence/score
    correlation: float
    accidental_ratio: float
    cadence_bonus: float
    leading_tone_bonus: float

    @property
    def label(self) -> str:
        return f"{self.tonic} {self.mode}"


@dataclass
class ProbeResult:
    """Output of `sheet-convert probe`."""

    input_path: str
    input_type: str  # "audio" | "video" | "midi"
    duration_sec: float | None
    has_audio: bool
    has_video: bool
    sample_rate: int | None
    channels: int | None
    video_width: int | None
    video_height: int | None
    fps: float | None
    sampled_frames: list[str] = field(default_factory=list)
    hardware: dict[str, Any] = field(default_factory=dict)
    recommended_profile: str = "accurate"


@dataclass
class AnalysisResult:
    """Music theory analysis summary stored in `analysis.json`."""

    engine_used: str
    note_count: int
    duration_sec: float
    pitch_min: int | None
    pitch_max: int | None
    pitch_median: float | None
    bpm: float
    meter: str
    pickup_beats: float
    beat_source: str
    top_keys: list[KeyCandidate]
    recommended_key: str
    relative_key_ambiguous: bool
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class QAReport:
    """Automated quality metrics for a generated grand staff score."""

    musicxml_path: str
    pdf_path: str | None
    png_paths: list[str]
    key_label: str
    meter: str
    bpm: float
    measure_count: int
    right_hand_notes: int
    left_hand_notes: int
    accidental_density: float
    short_note_ratio: float  # ratio of notes shorter than 16th note
    extreme_ledger_ratio: float
    wide_span_chords: int  # simultaneous chord span > 14 semitones in one hand
    has_forbidden_markings: bool
    key_changes: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    passed: bool = True


def save_json(obj: Any, path: Path) -> None:
    """Atomically write dataclass or dict to UTF-8 formatted JSON."""
    import os
    import uuid

    path.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(obj) if hasattr(obj, "__dataclass_fields__") else obj
    text = json.dumps(data, ensure_ascii=False, indent=2)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(text, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def load_json(path: Path) -> dict[str, Any]:
    """Load UTF-8 JSON file."""
    return json.loads(path.read_text(encoding="utf-8"))
