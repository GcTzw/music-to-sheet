"""Dynamic programming (Viterbi) piano two-hand separation."""

from __future__ import annotations

from dataclasses import replace

from ..models import NoteEvent


def _hand_span_penalty(pitches: list[int]) -> float:
    if len(pitches) <= 1:
        return 0.0
    span = max(pitches) - min(pitches)
    if span <= 12:
        return 0.0
    if span <= 15:
        return (span - 12) * 3.0
    return 9.0 + (span - 15) * 12.0


def _partition_cost(
    lh: list[int],
    rh: list[int],
    prev_lh: float,
    prev_rh: float,
    split_center: float,
) -> float:
    cost = _hand_span_penalty(lh) + _hand_span_penalty(rh)

    # Pitch-region priors relative to split_center (default ~60 / Middle C)
    for p in lh:
        if p > split_center + 4:
            cost += (p - (split_center + 4)) * 2.5
        if p > split_center + 12:
            cost += (p - (split_center + 12)) * 8.0
    for p in rh:
        if p < split_center - 4:
            cost += ((split_center - 4) - p) * 2.5
        if p < split_center - 12:
            cost += ((split_center - 12) - p) * 8.0

    # Hand continuity (smoothness from previous onset slice)
    if lh:
        cur_lh = sum(lh) / len(lh)
        cost += abs(cur_lh - prev_lh) * 0.25
    if rh:
        cur_rh = sum(rh) / len(rh)
        cost += abs(cur_rh - prev_rh) * 0.25

    # Encourage separating wide simultaneous chords across both hands
    if lh and rh:
        if max(lh) > min(rh):
            cost += 20.0  # penalize hand crossing unless needed
    return cost


def split_hands_dp(
    notes: list[NoteEvent],
    split_bias: float = 0.0,
    chord_window_sec: float = 0.035,
) -> list[NoteEvent]:
    """Assign each note to 'left' or 'right' hand using Viterbi dynamic programming.

    Notes that already have `hand` set (e.g., from Synthesia video priors) are preserved.
    `split_bias` shifts the default Middle-C (MIDI 60) boundary in semitones:
    positive values send more middle-register notes to the left hand;
    negative values send more to the right hand.
    """
    if not notes:
        return []

    indexed = sorted(enumerate(notes), key=lambda item: (item[1].start, item[1].pitch))
    split_center = 60.0 + split_bias

    # Group into simultaneous onset slices, then sort each slice strictly by ascending pitch
    # so monotonic LH/RH partitions never invert hands when a high note starts a few ms early.
    slices: list[list[tuple[int, NoteEvent]]] = []
    for item in indexed:
        if not slices or (item[1].start - slices[-1][0][1].start) > chord_window_sec:
            slices.append([item])
        else:
            slices[-1].append(item)
    for sl in slices:
        sl.sort(key=lambda item: item[1].pitch)

    # DP state per slice: list of (partition_idx, cost, backptr, lh_centroid, rh_centroid, assignment)
    dp_layers: list[list[tuple[float, int, float, float, list[str]]]] = []

    for s_idx, sl in enumerate(slices):
        pitches = [n.pitch for _, n in sl]
        n_k = len(pitches)

        # Generate monotonic candidate splits (k notes in LH, remaining in RH)
        # Respect pre-assigned hands if present on all or some notes.
        has_preassigned = any(n.hand in ("left", "right") for _, n in sl)
        candidates: list[list[str]] = []
        if has_preassigned and all(n.hand in ("left", "right") for _, n in sl):
            candidates.append([n.hand for _, n in sl])  # type: ignore[misc]
        else:
            for k in range(n_k + 1):
                assign = ["left"] * k + ["right"] * (n_k - k)
                if has_preassigned:
                    if any(
                        n.hand in ("left", "right") and assign[i] != n.hand
                        for i, (_, n) in enumerate(sl)
                    ):
                        continue
                candidates.append(assign)
            if not candidates:
                candidates.append([n.hand or ("left" if n.pitch < split_center else "right") for _, n in sl])

        layer: list[tuple[float, int, float, float, list[str]]] = []
        for assign in candidates:
            lh = [p for p, h in zip(pitches, assign) if h == "left"]
            rh = [p for p, h in zip(pitches, assign) if h == "right"]

            if s_idx == 0:
                init_lh = 48.0
                init_rh = 67.0
                c = _partition_cost(lh, rh, init_lh, init_rh, split_center)
                new_lh = sum(lh) / len(lh) if lh else init_lh
                new_rh = sum(rh) / len(rh) if rh else init_rh
                layer.append((c, -1, new_lh, new_rh, assign))
            else:
                best_cost = float("inf")
                best_prev = 0
                best_lh_c = 48.0
                best_rh_c = 67.0
                for p_idx, (prev_cost, _bp, prev_lh, prev_rh, _pa) in enumerate(dp_layers[-1]):
                    step_cost = _partition_cost(lh, rh, prev_lh, prev_rh, split_center)
                    total = prev_cost + step_cost
                    if total < best_cost:
                        best_cost = total
                        best_prev = p_idx
                        best_lh_c = sum(lh) / len(lh) if lh else prev_lh
                        best_rh_c = sum(rh) / len(rh) if rh else prev_rh
                layer.append((best_cost, best_prev, best_lh_c, best_rh_c, assign))

        dp_layers.append(layer)

    # Backtrack optimal path
    best_last_idx = min(range(len(dp_layers[-1])), key=lambda i: dp_layers[-1][i][0])
    chosen_assignments: list[list[str]] = [[] for _ in slices]
    cur_idx = best_last_idx
    for s_idx in range(len(slices) - 1, -1, -1):
        _cost, backptr, _lc, _rc, assign = dp_layers[s_idx][cur_idx]
        chosen_assignments[s_idx] = assign
        cur_idx = backptr

    # Reconstruct result preserving original note order
    out = list(notes)
    for sl, assign in zip(slices, chosen_assignments):
        for (orig_idx, note), hand in zip(sl, assign):
            out[orig_idx] = replace(note, hand=hand)
    return out
