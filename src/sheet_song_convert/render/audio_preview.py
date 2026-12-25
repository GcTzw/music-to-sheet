"""Synthesize a lightweight comparison WAV (original audio + transcribed note preview)."""

from __future__ import annotations

import array
import math
import wave
from pathlib import Path

from ..midi_io import read_midi_notes
from ..models import NoteEvent


def _midi_to_hz(pitch: int) -> float:
    return 440.0 * (2.0 ** ((pitch - 69) / 12.0))


def _read_wav_mono(wav_path: Path) -> tuple[list[float], int]:
    """Read a 16-bit PCM WAV file into normalized mono float samples [-1, 1]."""
    with wave.open(str(wav_path), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if sampwidth != 2:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes (expected 16-bit PCM)")

    samples = array.array("h")
    samples.frombytes(raw)
    if n_channels == 1:
        mono = [s / 32768.0 for s in samples]
    else:
        mono = [
            sum(samples[i + ch] for ch in range(n_channels)) / (n_channels * 32768.0)
            for i in range(0, len(samples), n_channels)
        ]
    return mono, sample_rate


def _synthesize_notes_numpy(
    notes: list[NoteEvent],
    sample_rate: int,
    total_samples: int,
) -> "object":
    import numpy as np

    buf = np.zeros(total_samples, dtype=np.float32)
    attack_len = max(1, int(0.006 * sample_rate))

    for n in notes:
        start_idx = max(0, int(n.start * sample_rate))
        if start_idx >= total_samples:
            continue
        dur_sec = max(0.06, min(n.end - n.start, 4.0))
        end_idx = min(total_samples, start_idx + int(dur_sec * sample_rate))
        length = end_idx - start_idx
        if length <= 1:
            continue

        t = np.arange(length, dtype=np.float32) / float(sample_rate)
        freq = _midi_to_hz(n.pitch)
        vel = max(0.15, min(1.0, (n.velocity or 80) / 127.0))

        # Crisp harmonic tone (fundamental + 2nd + 3rd) so it stands out against acoustic piano
        wave_tone = (
            0.68 * np.sin(2.0 * np.pi * freq * t)
            + 0.22 * np.sin(4.0 * np.pi * freq * t)
            + 0.10 * np.sin(6.0 * np.pi * freq * t)
        )
        env = np.exp(-3.2 * t / max(0.25, dur_sec))
        att = min(attack_len, length)
        env[:att] *= np.linspace(0.0, 1.0, att, dtype=np.float32)
        rel = min(max(1, int(0.02 * sample_rate)), length)
        env[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)

        buf[start_idx:end_idx] += (0.22 * vel) * wave_tone * env

    peak = float(np.max(np.abs(buf))) if buf.size else 0.0
    if peak > 1e-6:
        buf *= 0.85 / peak
    return buf


def _synthesize_notes_pure_python(
    notes: list[NoteEvent],
    sample_rate: int,
    total_samples: int,
) -> list[float]:
    buf = [0.0] * total_samples
    attack_len = max(1, int(0.006 * sample_rate))
    two_pi = 2.0 * math.pi

    for n in notes:
        start_idx = max(0, int(n.start * sample_rate))
        if start_idx >= total_samples:
            continue
        dur_sec = max(0.06, min(n.end - n.start, 4.0))
        end_idx = min(total_samples, start_idx + int(dur_sec * sample_rate))
        length = end_idx - start_idx
        if length <= 1:
            continue

        freq = _midi_to_hz(n.pitch)
        vel = max(0.15, min(1.0, (n.velocity or 80) / 127.0))
        decay_rate = 3.2 / max(0.25, dur_sec)
        w1 = two_pi * freq / sample_rate
        w2 = 2.0 * w1
        att = min(attack_len, length)
        rel = min(max(1, int(0.02 * sample_rate)), length)

        for i in range(length):
            t = i / sample_rate
            env = math.exp(-decay_rate * t)
            if i < att:
                env *= i / att
            if i >= length - rel:
                env *= (length - i) / rel
            val = (0.75 * math.sin(w1 * i) + 0.25 * math.sin(w2 * i)) * env * 0.22 * vel
            buf[start_idx + i] += val

    peak = max((abs(x) for x in buf), default=0.0)
    if peak > 1e-6:
        scale = 0.85 / peak
        buf = [x * scale for x in buf]
    return buf


def render_comparison_wav(
    midi_path: Path,
    output_wav: Path,
    original_wav: Path | None = None,
    sample_rate: int = 22050,
) -> Path | None:
    """Create a stereo comparison.wav (L-biased original audio + R-biased synth notes).

    If original_wav is absent or unreadable, writes a clean synthesized preview of the MIDI notes.
    Returns the output path, or None if midi_path has no notes.
    """
    if not midi_path.exists():
        return None
    notes, _bpm = read_midi_notes(midi_path)
    if not notes:
        return None

    orig_samples: list[float] | None = None
    sr = sample_rate
    if original_wav is not None and original_wav.exists():
        try:
            orig_samples, orig_sr = _read_wav_mono(original_wav)
            sr = orig_sr
        except Exception:
            orig_samples = None

    max_note_end = max((n.end for n in notes), default=0.0) + 0.35
    total_samples = max(int(max_note_end * sr), len(orig_samples) if orig_samples else 0)
    if total_samples <= 0:
        return None

    output_wav.parent.mkdir(parents=True, exist_ok=True)

    try:
        import numpy as np

        synth = _synthesize_notes_numpy(notes, sr, total_samples)
        if orig_samples is not None:
            orig = np.zeros(total_samples, dtype=np.float32)
            orig[: len(orig_samples)] = np.asarray(orig_samples, dtype=np.float32)
            o_peak = float(np.max(np.abs(orig)))
            if o_peak > 1e-6:
                orig *= 0.85 / o_peak
            left = np.clip(0.78 * orig + 0.22 * synth, -1.0, 1.0)
            right = np.clip(0.22 * orig + 0.78 * synth, -1.0, 1.0)
        else:
            left = np.clip(synth, -1.0, 1.0)
            right = left

        interleaved = np.empty(total_samples * 2, dtype=np.int16)
        interleaved[0::2] = (left * 32767.0).astype(np.int16)
        interleaved[1::2] = (right * 32767.0).astype(np.int16)
        pcm_bytes = interleaved.tobytes()
    except ImportError:
        synth_list = _synthesize_notes_pure_python(notes, sr, total_samples)
        pcm = array.array("h")
        if orig_samples is not None:
            o_peak = max((abs(x) for x in orig_samples), default=0.0)
            o_scale = (0.85 / o_peak) if o_peak > 1e-6 else 1.0
            n_orig = len(orig_samples)
            for i in range(total_samples):
                o = orig_samples[i] * o_scale if i < n_orig else 0.0
                s = synth_list[i]
                l_val = max(-1.0, min(1.0, 0.78 * o + 0.22 * s))
                r_val = max(-1.0, min(1.0, 0.22 * o + 0.78 * s))
                pcm.append(int(l_val * 32767.0))
                pcm.append(int(r_val * 32767.0))
        else:
            for s in synth_list:
                v = int(max(-1.0, min(1.0, s)) * 32767.0)
                pcm.append(v)
                pcm.append(v)
        pcm_bytes = pcm.tobytes()

    with wave.open(str(output_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm_bytes)

    return output_wav
