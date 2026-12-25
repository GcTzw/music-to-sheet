"""Beat and downbeat detection (`Beat This!` with pure-Python onset-IOI fallback)."""

from __future__ import annotations

import importlib.util
from collections import Counter
from pathlib import Path

from ..models import BeatGrid, NoteEvent


def parse_meter(meter: str) -> tuple[int, int]:
    """Parse a time signature string like '4/4' or '3/4' into (beats, beat_type)."""
    parts = meter.strip().split("/")
    if len(parts) != 2:
        raise ValueError(f"Invalid meter '{meter}'. Expected format like '4/4' or '3/4'.")
    num, den = int(parts[0]), int(parts[1])
    if num <= 0 or den not in (2, 4, 8, 16):
        raise ValueError(f"Unsupported meter '{meter}'.")
    return num, den


def _estimate_bpm_from_notes(notes: list[NoteEvent], default_bpm: float = 120.0) -> float:
    """Estimate tempo in BPM from inter-onset intervals (IOIs) of symbolic notes."""
    if len(notes) < 4:
        return default_bpm

    # Deduplicate simultaneous chord onsets within 35 ms
    onsets: list[float] = []
    for n in sorted(notes, key=lambda x: x.start):
        if not onsets or (n.start - onsets[-1]) >= 0.035:
            onsets.append(n.start)

    if len(onsets) < 3:
        return default_bpm

    # Histogram candidate beat BPMs folded into [65, 160]
    bpm_votes: Counter[int] = Counter()
    for i in range(len(onsets)):
        for j in range(i + 1, min(len(onsets), i + 5)):
            dt = onsets[j] - onsets[i]
            if dt < 0.12 or dt > 2.2:
                continue
            bpm = 60.0 / dt
            while bpm < 65.0:
                bpm *= 2.0
            while bpm > 160.0:
                bpm /= 2.0
            bucket = int(round(bpm / 2.0) * 2)
            bpm_votes[bucket] += 1

    if not bpm_votes:
        return default_bpm
    best_bpm, _count = bpm_votes.most_common(1)[0]
    return float(best_bpm)


def _infer_meter_from_downbeats(beats: list[float], downbeats: list[float]) -> str:
    """Infer time signature from beat/downbeat intervals."""
    if len(downbeats) < 2 or len(beats) < 4:
        return "4/4"
    counts: Counter[int] = Counter()
    for i in range(len(downbeats) - 1):
        d0, d1 = downbeats[i], downbeats[i + 1]
        in_bar = sum(1 for b in beats if d0 - 0.04 <= b < d1 - 0.04)
        if in_bar in (2, 3, 4, 6):
            counts[in_bar] += 1
    if not counts:
        return "4/4"
    top_n, _ = counts.most_common(1)[0]
    if top_n == 3:
        return "3/4"
    if top_n == 6:
        return "6/8"
    if top_n == 2:
        return "2/4"
    return "4/4"


def detect_beats(
    wav_path: Path | None,
    notes: list[NoteEvent],
    fallback_bpm: float = 120.0,
    meter_override: str | None = None,
    device: str = "cpu",
) -> BeatGrid:
    """Detect beats and downbeats using `Beat This!` if available, else onset-IOI grid."""
    if wav_path is not None and wav_path.exists() and importlib.util.find_spec("beat_this") is not None:
        try:
            from beat_this.inference import File2Beats

            tracker = File2Beats(checkpoint_path="final0", device=device, dbn=False)
            beats_arr, downbeats_arr = tracker(str(wav_path))
            beats = [round(float(x), 4) for x in beats_arr]
            downbeats = [round(float(x), 4) for x in downbeats_arr]
            if len(beats) >= 4:
                diffs = [beats[i + 1] - beats[i] for i in range(len(beats) - 1) if beats[i + 1] > beats[i]]
                diffs.sort()
                median_dt = diffs[len(diffs) // 2]
                bpm = round(60.0 / max(0.15, median_dt), 1)
                meter = meter_override or _infer_meter_from_downbeats(beats, downbeats)
                pickup = 0.0
                if downbeats and beats:
                    first_db = downbeats[0]
                    pickup = float(sum(1 for b in beats if b < first_db - 0.04))
                return BeatGrid(
                    beats=beats,
                    downbeats=downbeats,
                    bpm=bpm,
                    meter=meter,
                    pickup_beats=pickup,
                    source="beat_this",
                )
        except Exception:
            pass

    # Pure-Python onset-IOI fallback
    bpm = _estimate_bpm_from_notes(notes, default_bpm=fallback_bpm)
    meter = meter_override or "4/4"
    num_beats, beat_type = parse_meter(meter)
    beat_sec = 60.0 / bpm
    bar_beats = num_beats * (4.0 / beat_type)

    start_time = min((n.start for n in notes), default=0.0)
    end_time = max((n.end for n in notes), default=4.0)
    origin = 0.0 if start_time < beat_sec * 0.5 else start_time

    beats: list[float] = []
    t = origin
    while t <= end_time + beat_sec * 2:
        beats.append(round(t, 4))
        t += beat_sec

    step = max(1, int(round(bar_beats)))
    downbeats = [beats[i] for i in range(0, len(beats), step)]
    return BeatGrid(
        beats=beats,
        downbeats=downbeats,
        bpm=round(bpm, 1),
        meter=meter,
        pickup_beats=0.0,
        source="onset_tempo",
    )
