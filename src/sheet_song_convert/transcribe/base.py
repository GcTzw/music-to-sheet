"""Base interface and factory for pluggable Audio-to-MIDI transcribers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from ..probe import detect_hardware


@dataclass
class TranscribeResult:
    """Result returned by an Audio-to-MIDI backend."""

    midi_path: Path
    engine_name: str
    device: str


class BaseTranscriber(ABC):
    """Abstract base class for piano AMT engines."""

    name: str = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this backend's runtime dependencies are installed."""

    @abstractmethod
    def transcribe(self, wav_path: Path, output_midi: Path, device: str = "auto") -> TranscribeResult:
        """Transcribe solo piano WAV audio into a performance MIDI file."""


def get_transcriber(engine: str = "auto", profile: str = "accurate") -> BaseTranscriber:
    """Select an AMT backend based on requested engine, profile, and installed packages.

    - GPU / accurate profile: prefers `transkun`, then `basic_pitch`, then `spectral`.
    - `cpu-fast` profile: prefers `basic_pitch`, then `transkun`, then `spectral`.
    """
    from .basic_pitch_backend import BasicPitchTranscriber
    from .spectral_fallback import SpectralFallbackTranscriber
    from .transkun_backend import TranskunTranscriber

    registry: dict[str, BaseTranscriber] = {
        "transkun": TranskunTranscriber(),
        "basic_pitch": BasicPitchTranscriber(),
        "spectral": SpectralFallbackTranscriber(),
    }

    if engine != "auto":
        backend = registry.get(engine)
        if backend is None:
            raise ValueError(f"Unknown transcription engine: {engine}. Choose from {list(registry)}")
        if not backend.is_available():
            raise RuntimeError(
                f"Requested transcription engine '{engine}' is not installed in this environment."
            )
        return backend

    order = (
        ["basic_pitch", "transkun", "spectral"]
        if profile == "cpu-fast"
        else ["transkun", "basic_pitch", "spectral"]
    )
    for key in order:
        if registry[key].is_available():
            return registry[key]
    return registry["spectral"]


def transcribe_audio(
    wav_path: Path,
    output_midi: Path,
    engine: str = "auto",
    profile: str = "accurate",
    device: str = "auto",
) -> TranscribeResult:
    """Run audio-to-MIDI transcription with automatic hardware detection."""
    if device == "auto":
        device = detect_hardware()["device"]
    backend = get_transcriber(engine=engine, profile=profile)
    return backend.transcribe(wav_path=wav_path, output_midi=output_midi, device=device)
