"""Spotify Basic Pitch lightweight CPU-friendly transcription backend."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from .base import BaseTranscriber, TranscribeResult


class BasicPitchTranscriber(BaseTranscriber):
    """Lightweight instrument-agnostic AMT engine for fast CPU transcription."""

    name = "basic_pitch"

    def is_available(self) -> bool:
        return importlib.util.find_spec("basic_pitch") is not None

    def transcribe(self, wav_path: Path, output_midi: Path, device: str = "auto") -> TranscribeResult:
        from basic_pitch.inference import predict

        output_midi.parent.mkdir(parents=True, exist_ok=True)
        _model_output, midi_data, _note_events = predict(str(wav_path))
        midi_data.write(str(output_midi))
        return TranscribeResult(midi_path=output_midi, engine_name=self.name, device="cpu")
