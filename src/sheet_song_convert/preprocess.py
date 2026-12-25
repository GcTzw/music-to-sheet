"""Audio extraction and normalization using ffmpeg (with PyAV and WAV fallbacks)."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import wave
from pathlib import Path


def _extract_audio_with_pyav(
    input_path: Path,
    output_wav: Path,
    sample_rate: int = 44100,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> Path | None:
    """Decode audio stream via PyAV (`av`) when ffmpeg CLI is unavailable.

    Returns None if the input container has no audio stream (e.g., silent video).
    """
    import av

    container = av.open(str(input_path))
    try:
        if not container.streams.audio:
            return None
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)

        pcm_chunks: list[bytes] = []
        for frame in container.decode(stream):
            t = float(frame.pts * stream.time_base) if frame.pts is not None and stream.time_base else 0.0
            if start_sec is not None and t < start_sec:
                continue
            if end_sec is not None and t > end_sec:
                break
            for resampled in resampler.resample(frame):
                pcm_chunks.append(bytes(resampled.planes[0]))

        for flushed in resampler.resample(None):
            pcm_chunks.append(bytes(flushed.planes[0]))

        if not pcm_chunks:
            return None

        output_wav.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(b"".join(pcm_chunks))
        return output_wav
    finally:
        container.close()


def extract_audio_wav(
    input_path: Path,
    output_wav: Path,
    sample_rate: int = 44100,
    start_sec: float | None = None,
    end_sec: float | None = None,
    allow_missing_audio: bool = False,
) -> Path | None:
    """Convert any audio/video file to standardized mono 16-bit PCM WAV."""
    input_path = input_path.resolve()
    output_wav = output_wav.resolve()
    output_wav.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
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
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            check=False,
        )
        if proc.returncode == 0 and output_wav.exists() and output_wav.stat().st_size > 44:
            return output_wav
        if allow_missing_audio:
            return None
        raise RuntimeError(f"ffmpeg audio extraction failed: {(proc.stderr or '').strip()}")

    if input_path.suffix.lower() == ".wav" and start_sec is None and end_sec is None:
        shutil.copy2(input_path, output_wav)
        return output_wav

    if importlib.util.find_spec("av") is not None:
        res = _extract_audio_with_pyav(
            input_path=input_path,
            output_wav=output_wav,
            sample_rate=sample_rate,
            start_sec=start_sec,
            end_sec=end_sec,
        )
        if res is not None:
            return res
        if allow_missing_audio:
            return None
        raise RuntimeError(f"No audio stream found in {input_path}")

    if allow_missing_audio:
        return None
    raise RuntimeError(
        "ffmpeg (or PyAV) is required to extract or normalize audio. "
        "Install it with: sudo apt-get install -y ffmpeg"
    )
