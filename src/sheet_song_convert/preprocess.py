"""Audio extraction and normalization using ffmpeg (with WAV passthrough)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def extract_audio_wav(
    input_path: Path,
    output_wav: Path,
    sample_rate: int = 44100,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> Path:
    """Convert any audio/video file to standardized mono 16-bit PCM WAV."""
    input_path = input_path.resolve()
    output_wav.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        if input_path.suffix.lower() == ".wav" and start_sec is None and end_sec is None:
            shutil.copy2(input_path, output_wav)
            return output_wav
        raise RuntimeError(
            "ffmpeg is required to extract or normalize audio. "
            "Install it with: sudo apt-get install -y ffmpeg"
        )

    cmd = [ffmpeg, "-y"]
    if start_sec is not None and start_sec > 0:
        cmd += ["-ss", f"{start_sec:.3f}"]
    cmd += ["-i", str(input_path)]
    if end_sec is not None:
        if start_sec is not None and start_sec > 0:
            duration = max(0.1, end_sec - start_sec)
            cmd += ["-t", f"{duration:.3f}"]
        else:
            cmd += ["-to", f"{end_sec:.3f}"]
    cmd += [
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        str(output_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not output_wav.exists():
        raise RuntimeError(f"ffmpeg audio extraction failed: {proc.stderr.strip()}")
    return output_wav
