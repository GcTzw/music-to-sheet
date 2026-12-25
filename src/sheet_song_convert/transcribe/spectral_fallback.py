"""Zero-ML-dependency polyphonic spectral fallback transcriber.

Uses a Goertzel/DFT filterbank tuned to the 88 piano keys (A0..C8) in pure Python
(using numpy when available) so the CLI pipeline remains testable and runnable
even before installing PyTorch/Transkun/Basic Pitch.
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from ..midi_io import write_midi_notes
from ..models import NoteEvent
from .base import BaseTranscriber, TranscribeResult


def _read_wav_mono_float(wav_path: Path) -> tuple[list[float], int]:
    with wave.open(str(wav_path), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got {sampwidth * 8}-bit")

    total_samples = n_frames * n_channels
    ints = struct.unpack(f"<{total_samples}h", raw)
    if n_channels == 1:
        samples = [s / 32768.0 for s in ints]
    else:
        samples = [
            sum(ints[i : i + n_channels]) / (n_channels * 32768.0)
            for i in range(0, total_samples, n_channels)
        ]
    return samples, sr


def _goertzel_power(frame: list[float], freq: float, sr: int) -> float:
    n = len(frame)
    omega = 2.0 * math.pi * freq / sr
    coeff = 2.0 * math.cos(omega)
    s0 = 0.0
    s1 = 0.0
    s2 = 0.0
    for x in frame:
        s0 = x + coeff * s1 - s2
        s2 = s1
        s1 = s0
    power = s1 * s1 + s2 * s2 - coeff * s1 * s2
    return max(0.0, power) / (n * n)


class SpectralFallbackTranscriber(BaseTranscriber):
    """Pure-Python 88-key filterbank fallback transcriber (for minimal/test environments)."""

    name = "spectral"

    def is_available(self) -> bool:
        return True

    def transcribe(self, wav_path: Path, output_midi: Path, device: str = "auto") -> TranscribeResult:
        samples, sr = _read_wav_mono_float(wav_path)
        # Downsample if > 22050 Hz for fast pure-Python analysis
        if sr > 22050:
            step = max(1, sr // 16000)
            samples = samples[::step]
            sr = sr // step

        frame_size = int(sr * 0.08)  # 80 ms window
        hop_size = int(sr * 0.04)  # 40 ms hop
        if frame_size < 64 or len(samples) < frame_size:
            write_midi_notes([], output_midi)
            return TranscribeResult(midi_path=output_midi, engine_name=self.name, device="cpu")

        # Hann window
        hann = [0.5 - 0.5 * math.cos(2.0 * math.pi * i / (frame_size - 1)) for i in range(frame_size)]
        pitches = list(range(36, 97))  # C2..C7 practical piano range
        freqs = {p: 440.0 * (2.0 ** ((p - 69) / 12.0)) for p in pitches}

        # Compute per-frame pitch energies
        frame_energies: list[dict[int, float]] = []
        max_energy = 0.0
        for start in range(0, len(samples) - frame_size + 1, hop_size):
            windowed = [samples[start + i] * hann[i] for i in range(frame_size)]
            rms = math.sqrt(sum(x * x for x in windowed) / frame_size)
            if rms < 0.005:
                frame_energies.append({})
                continue
            energies = {p: _goertzel_power(windowed, freqs[p], sr) for p in pitches}
            frame_max = max(energies.values(), default=0.0)
            if frame_max > max_energy:
                max_energy = frame_max
            frame_energies.append(energies)

        threshold = max(1e-6, max_energy * 0.08)
        hop_sec = hop_size / float(sr)

        # Suppress octave overtones (if p-12 is strongly active, require p to be comparable)
        active_frames: list[set[int]] = []
        for energies in frame_energies:
            if not energies:
                active_frames.append(set())
                continue
            fmax = max(energies.values(), default=0.0)
            local_thresh = max(threshold, fmax * 0.12)
            cand = {p for p, e in energies.items() if e >= local_thresh}
            # Keep local spectral peaks in semitone neighborhood
            filtered = set()
            for p in cand:
                e = energies[p]
                if e >= energies.get(p - 1, 0.0) and e >= energies.get(p + 1, 0.0):
                    # Overtone suppression for 2nd harmonic (+12)
                    if (p - 12) in cand and e < energies[p - 12] * 0.45:
                        continue
                    filtered.add(p)
            active_frames.append(filtered)

        # Group consecutive active frames into NoteEvents
        notes: list[NoteEvent] = []
        ongoing: dict[int, int] = {}
        for idx, active in enumerate(active_frames):
            for p in list(ongoing.keys()):
                if p not in active:
                    s_idx = ongoing.pop(p)
                    dur = (idx - s_idx) * hop_sec
                    if dur >= 0.07:
                        notes.append(
                            NoteEvent(
                                pitch=p,
                                start=round(s_idx * hop_sec, 4),
                                end=round(idx * hop_sec, 4),
                                velocity=80,
                            )
                        )
            for p in active:
                if p not in ongoing:
                    ongoing[p] = idx

        end_idx = len(active_frames)
        for p, s_idx in ongoing.items():
            dur = (end_idx - s_idx) * hop_sec
            if dur >= 0.07:
                notes.append(
                    NoteEvent(
                        pitch=p,
                        start=round(s_idx * hop_sec, 4),
                        end=round(end_idx * hop_sec, 4),
                        velocity=80,
                    )
                )

        notes.sort(key=lambda n: (n.start, n.pitch))
        write_midi_notes(notes, output_midi, bpm=120.0)
        return TranscribeResult(midi_path=output_midi, engine_name=self.name, device="cpu")
