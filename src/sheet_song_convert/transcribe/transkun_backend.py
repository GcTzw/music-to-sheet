"""Transkun (Neural Semi-CRF + Transformer) piano transcription backend."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

from .base import BaseTranscriber, TranscribeResult


class TranskunTranscriber(BaseTranscriber):
    """High-accuracy open-source solo piano transcriber (GPU preferred, CPU supported)."""

    name = "transkun"

    def is_available(self) -> bool:
        return (
            shutil.which("transkun") is not None
            or importlib.util.find_spec("transkun") is not None
        )

    def transcribe(self, wav_path: Path, output_midi: Path, device: str = "auto") -> TranscribeResult:
        wav_path = wav_path.resolve()
        output_midi = output_midi.resolve()
        output_midi.parent.mkdir(parents=True, exist_ok=True)
        resolved_device = "cuda" if device == "cuda" else "cpu"

        exe = shutil.which("transkun")
        if exe:
            cmd = [exe, str(wav_path), str(output_midi), "--device", resolved_device]
        else:
            cmd = [
                sys.executable,
                "-m",
                "transkun.transcribe",
                str(wav_path),
                str(output_midi),
                "--device",
                resolved_device,
            ]

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, check=False)
        if proc.returncode != 0 or not output_midi.exists():
            raise RuntimeError(
                f"Transkun transcription failed (device={resolved_device}): "
                f"{proc.stderr.strip() or proc.stdout.strip()}"
            )
        return TranscribeResult(midi_path=output_midi, engine_name=self.name, device=resolved_device)
