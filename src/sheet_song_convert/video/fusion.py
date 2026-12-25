"""Audio-visual fusion: combine AMT note timing/pitch with Synthesia hand priors."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from ..models import NoteEvent, load_json
from .synthesia import VideoNoteEvent


def load_video_priors(priors_path: Path) -> list[VideoNoteEvent]:
    """Load VideoNoteEvent list from `video_priors.json`."""
    raw = load_json(priors_path)
    events: list[VideoNoteEvent] = []
    for item in raw.get("events", []):
        rgb_raw = item.get("rgb", [0, 0, 0])
        events.append(
            VideoNoteEvent(
                pitch=int(item["pitch"]),
                start=float(item["start"]),
                end=float(item["end"]),
                hand=str(item["hand"]),
                hue=float(item.get("hue", 0.0)),
                rgb=(int(rgb_raw[0]), int(rgb_raw[1]), int(rgb_raw[2])),
            )
        )
    return events


def _overlap_score(a_start: float, a_end: float, v_start: float, v_end: float, tol: float) -> float:
    """Return positive score if intervals overlap within tolerance, else -1.0."""
    inter = min(a_end, v_end) - max(a_start, v_start)
    onset_diff = abs(a_start - v_start)
    if inter > 0:
        return inter + max(0.0, tol - onset_diff)
    if onset_diff <= tol:
        return tol - onset_diff
    return -1.0


def fuse_audio_and_video(
    audio_notes: list[NoteEvent],
    video_events: list[VideoNoteEvent],
    tolerance_sec: float = 0.16,
    filter_unmatched: bool = False,
) -> tuple[list[NoteEvent], dict[str, Any]]:
    """Fuse audio-transcribed notes with Synthesia visual hand labels.

    - If audio_notes is empty and video_events is non-empty, falls back cleanly
      to visual-only notes (silent Synthesia video support).
    - Otherwise uses audio pitch & timing as the backbone and applies visual
      left/right hand labels to matched notes, optionally filtering unmatched
      audio overtone noise.
    """
    if not video_events:
        return list(audio_notes), {
            "fusion_mode": "audio_only",
            "matched_count": 0,
            "unmatched_audio_count": len(audio_notes),
            "filtered_noise_count": 0,
            "match_rate": 0.0,
        }

    if not audio_notes:
        visual_notes = [
            NoteEvent(
                pitch=ev.pitch,
                start=ev.start,
                end=ev.end,
                velocity=80,
                hand=ev.hand,
            )
            for ev in video_events
        ]
        return visual_notes, {
            "fusion_mode": "visual_only_fallback",
            "matched_count": len(visual_notes),
            "unmatched_audio_count": 0,
            "filtered_noise_count": 0,
            "match_rate": 1.0,
        }

    by_pitch: dict[int, list[VideoNoteEvent]] = {}
    for ev in video_events:
        by_pitch.setdefault(ev.pitch, []).append(ev)

    fused: list[NoteEvent] = []
    matched = 0
    unmatched = 0
    filtered = 0

    for note in audio_notes:
        candidates = by_pitch.get(note.pitch, [])
        best_ev: VideoNoteEvent | None = None
        best_score = -1.0
        for ev in candidates:
            sc = _overlap_score(note.start, note.end, ev.start, ev.end, tolerance_sec)
            if sc > best_score:
                best_score = sc
                best_ev = ev

        if best_ev is not None:
            fused.append(replace(note, hand=best_ev.hand))
            matched += 1
        else:
            unmatched += 1
            if filter_unmatched:
                filtered += 1
            else:
                fused.append(note)

    total_audio = len(audio_notes) or 1
    stats = {
        "fusion_mode": "audio_visual_fusion",
        "matched_count": matched,
        "unmatched_audio_count": unmatched,
        "filtered_noise_count": filtered,
        "match_rate": round(matched / total_audio, 4),
    }
    return fused, stats
