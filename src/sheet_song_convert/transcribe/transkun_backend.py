"""Transkun (Neural Semi-CRF + Transformer) piano transcription backend."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

from .base import BaseTranscriber, TranscribeResult


_TRANSKUN_COMPAT_SHIM = (
    "import sys, torch; "
    "setattr(torch.jit, 'script', getattr(torch.jit, 'script', "
    "lambda fn=None, *a, **kw: fn if fn is not None else (lambda f: f))); "
    "import transkun.transcribe as _t; "
    "sys.argv = ['transkun', *sys.argv[1:]]; "
    "_t.main()"
)


class TranskunTranscriber(BaseTranscriber):
    """High-accuracy open-source solo piano transcriber (GPU preferred, CPU supported)."""

    name = "transkun"

    def is_available(self) -> bool:
        return (
            importlib.util.find_spec("transkun") is not None
            or shutil.which("transkun") is not None
        )

    def transcribe(self, wav_path: Path, output_midi: Path, device: str = "auto") -> TranscribeResult:
        wav_path = wav_path.resolve()
        output_midi = output_midi.resolve()
        output_midi.parent.mkdir(parents=True, exist_ok=True)
        resolved_device = "cuda" if device == "cuda" else "cpu"

        if importlib.util.find_spec("transkun") is not None:
            cmd = [
                sys.executable,
                "-c",
                _TRANSKUN_COMPAT_SHIM,
                str(wav_path),
                str(output_midi),
                "--device",
                resolved_device,
            ]
        else:
            exe = shutil.which("transkun")
            if not exe:
                raise RuntimeError("Transkun is not installed in this environment.")
            cmd = [exe, str(wav_path), str(output_midi), "--device", resolved_device]

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1800,
            check=False,
        )
        if proc.returncode != 0 or not output_midi.exists():
            raise RuntimeError(
                f"Transkun transcription failed (device={resolved_device}): "
                f"{(proc.stderr or proc.stdout or '').strip()}"
            )
        return TranscribeResult(midi_path=output_midi, engine_name=self.name, device=resolved_device)
