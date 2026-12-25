"""Phase-locked local tempo (rubato) beat tracking for expressive piano quantization."""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median
from typing import Any

from ..models import BeatGrid, NoteEvent
from .beats import parse_meter


@dataclass(frozen=True)
class AttackCluster:
    """Simultaneous or rolled note attacks grouped into a single rhythmic event."""

    time: float
    count: int
    has_bass: bool
    weight: float


def cluster_note_attacks(
    notes: list[NoteEvent],
    cluster_window_sec: float = 0.038,
) -> list[AttackCluster]:
    """Group near-simultaneous note onsets into salience-weighted attack clusters."""
    if not notes:
        return []

    ordered = sorted(notes, key=lambda n: (n.start, n.pitch))
    clusters: list[AttackCluster] = []
    cur_group: list[NoteEvent] = [ordered[0]]

    def _flush(group: list[NoteEvent]) -> AttackCluster:
        # Weight each note's onset by velocity (and slightly boost bass notes as beat anchors)
        w_sum = 0.0
        t_sum = 0.0
        has_bass = False
        for n in group:
            vel_w = max(0.3, (n.velocity or 80) / 127.0)
            if n.pitch < 60:
                has_bass = True
                vel_w *= 1.2
            w_sum += vel_w
            t_sum += n.start * vel_w
        mean_t = t_sum / w_sum if w_sum > 0 else group[0].start
        weight = 1.0 + 0.35 * min(len(group) - 1, 4) + (0.45 if has_bass else 0.0)
        return AttackCluster(time=mean_t, count=len(group), has_bass=has_bass, weight=weight)

    for n in ordered[1:]:
        if (n.start - cur_group[0].start) <= cluster_window_sec:
            cur_group.append(n)
        else:
            clusters.append(_flush(cur_group))
            cur_group = [n]
    clusters.append(_flush(cur_group))
    return clusters


def _pick_initial_anchor(
    clusters: list[AttackCluster],
    base_period: float,
    base_grid: BeatGrid,
) -> float:
    """Pick the beat-0 timestamp that best aligns early attack clusters."""
    first_t = clusters[0].time
    early = [c for c in clusters if c.time <= first_t + 8.5 * base_period]
    if not early:
        return first_t

    candidates = [c.time for c in early[: min(4, len(early))]]
    if base_grid.beats:
        b0 = base_grid.beats[0]
        if abs(b0 - first_t) <= 0.45 * base_period:
            candidates.append(b0)

    best_t = first_t
    best_score = -1.0
    sigma = 0.14 * base_period

    for cand in candidates:
        score = 0.0
        for c in early:
            rel = (c.time - cand) / base_period
            nearest = round(rel)
            if nearest < 0:
                continue
            err = (rel - nearest) * base_period
            if abs(err) <= 0.25 * base_period:
                score += c.weight * math.exp(-((err / sigma) ** 2))
        if score > best_score:
            best_score = score
            best_t = cand

    # Step back in whole beats if the chosen anchor starts after the first note
    while best_t - base_period >= max(0.0, first_t - 0.15 * base_period):
        best_t -= base_period
    return max(0.0, best_t)


def build_follow_beat_grid(
    notes: list[NoteEvent],
    base_grid: BeatGrid,
    cluster_window_sec: float = 0.038,
) -> tuple[BeatGrid, dict[str, Any]]:
    """Track expressive/rubato local tempo with a bounded phase-locked loop (PLL).

    Returns `(follow_grid, rubato_stats)` without mutating `base_grid` or `notes`.
    """
    base_bpm = max(30.0, min(240.0, float(base_grid.bpm or 120.0)))
    base_period = 60.0 / base_bpm
    clusters = cluster_note_attacks(notes, cluster_window_sec=cluster_window_sec)

    if len(clusters) < 4:
        return base_grid, {
            "grid_mode": "follow",
            "rubato_active": False,
            "tracked_beats": len(base_grid.beats),
            "local_bpm_min": round(base_bpm, 1),
            "local_bpm_max": round(base_bpm, 1),
            "local_bpm_median": round(base_bpm, 1),
        }

    t0 = _pick_initial_anchor(clusters, base_period=base_period, base_grid=base_grid)
    end_limit = max(n.end for n in notes) + base_period * 1.5

    min_period = base_period * 0.62
    max_period = base_period * 1.65
    alpha_phase = 0.76
    alpha_tempo = 0.40
    beta_anchor = 0.02

    beats: list[float] = [round(t0, 4)]
    period = base_period
    c_idx = 0
    n_clusters = len(clusters)
    locked_count = 0

    while beats[-1] < end_limit:
        cur_t = beats[-1]
        t_pred = cur_t + period
        win = 0.36 * period

        # Advance cluster cursor past expired clusters
        while c_idx < n_clusters and clusters[c_idx].time < t_pred - win:
            c_idx += 1

        # Evaluate clusters inside capture window around predicted beat
        best_cluster: AttackCluster | None = None
        best_score = -1.0
        j = c_idx
        sigma = 0.20 * period
        while j < n_clusters and clusters[j].time <= t_pred + win:
            c = clusters[j]
            err = c.time - t_pred
            score = c.weight * math.exp(-((err / sigma) ** 2))
            if score > best_score:
                best_score = score
                best_cluster = c
            j += 1

        if best_cluster is not None:
            err = best_cluster.time - t_pred
            next_t = t_pred + alpha_phase * err
            next_t = max(cur_t + min_period * 0.85, next_t)
            observed_period = next_t - cur_t
            period = (1.0 - alpha_tempo) * period + alpha_tempo * observed_period
            period += beta_anchor * (base_period - period)
            period = max(min_period, min(max_period, period))
            locked_count += 1
        else:
            next_t = t_pred
            period += 0.04 * (base_period - period)
            period = max(min_period, min(max_period, period))

        beats.append(round(next_t, 4))
        if len(beats) > 20000:
            break

    num_beats, beat_type = parse_meter(base_grid.meter)
    bar_beats = max(1, int(round(num_beats * (4.0 / beat_type))))
    pickup_offset = int(round(base_grid.pickup_beats or 0.0)) % bar_beats
    downbeats = [beats[i] for i in range(pickup_offset, len(beats), bar_beats)]

    intervals = [beats[i + 1] - beats[i] for i in range(len(beats) - 1) if beats[i + 1] > beats[i]]
    local_bpms = [60.0 / dt for dt in intervals if dt > 1e-4] or [base_bpm]
    med_bpm = float(median(local_bpms))

    follow_grid = BeatGrid(
        beats=beats,
        downbeats=downbeats,
        bpm=round(med_bpm, 1),
        meter=base_grid.meter,
        pickup_beats=base_grid.pickup_beats,
        source=f"{base_grid.source}+follow",
    )
    rubato_stats = {
        "grid_mode": "follow",
        "rubato_active": True,
        "tracked_beats": len(beats),
        "locked_beats": locked_count,
        "local_bpm_min": round(min(local_bpms), 1),
        "local_bpm_max": round(max(local_bpms), 1),
        "local_bpm_median": round(med_bpm, 1),
    }
    return follow_grid, rubato_stats
