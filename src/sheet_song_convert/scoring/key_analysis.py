"""24-key major/minor detection with music-theory evidence and enharmonic pitch spelling."""

from __future__ import annotations

import math
from typing import Any

from ..models import KeyCandidate, NoteEvent

# Krumhansl-Schmuckler key profiles (pitch classes 0=C .. 11=B)
MAJOR_PROFILE = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
MINOR_PROFILE = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]

MAJOR_SCALE_INTERVALS = {0, 2, 4, 5, 7, 9, 11}
MINOR_SCALE_INTERVALS = {0, 2, 3, 5, 7, 8, 10}  # natural minor
HARMONIC_MINOR_INTERVALS = {0, 2, 3, 5, 7, 8, 11}

# Canonical tonic names per pitch class for major and minor keys
MAJOR_NAMES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
MINOR_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B"]

# Circle of fifths mapping: (tonic, mode) -> fifths (-7..+7)
KEY_FIFTHS: dict[tuple[str, str], int] = {
    ("C", "major"): 0,
    ("G", "major"): 1,
    ("D", "major"): 2,
    ("A", "major"): 3,
    ("E", "major"): 4,
    ("B", "major"): 5,
    ("F#", "major"): 6,
    ("Gb", "major"): -6,
    ("C#", "major"): 7,
    ("Db", "major"): -5,
    ("Ab", "major"): -4,
    ("Eb", "major"): -3,
    ("Bb", "major"): -2,
    ("F", "major"): -1,
    ("A", "minor"): 0,
    ("E", "minor"): 1,
    ("B", "minor"): 2,
    ("F#", "minor"): 3,
    ("C#", "minor"): 4,
    ("G#", "minor"): 5,
    ("D#", "minor"): 6,
    ("Eb", "minor"): -6,
    ("Bb", "minor"): -5,
    ("F", "minor"): -4,
    ("C", "minor"): -3,
    ("G", "minor"): -2,
    ("D", "minor"): -1,
}

TONIC_TO_PC: dict[str, int] = {
    "C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3,
    "E": 4, "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8,
    "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11,
}

SHARP_SPELLING = [
    ("C", 0), ("C", 1), ("D", 0), ("D", 1), ("E", 0), ("F", 0),
    ("F", 1), ("G", 0), ("G", 1), ("A", 0), ("A", 1), ("B", 0),
]
FLAT_SPELLING = [
    ("C", 0), ("D", -1), ("D", 0), ("E", -1), ("E", 0), ("F", 0),
    ("G", -1), ("G", 0), ("A", -1), ("A", 0), ("B", -1), ("B", 0),
]


def _pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den_x = math.sqrt(sum((x - mx) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - my) ** 2 for y in ys))
    if den_x == 0 or den_y == 0:
        return 0.0
    return num / (den_x * den_y)


def parse_key_spec(key_str: str) -> tuple[str, str, int]:
    """Parse a key string such as 'A minor', 'C major', 'F#m', or 'Bb' into (tonic, mode, fifths)."""
    cleaned = key_str.strip()
    if not cleaned:
        return "C", "major", 0

    parts = cleaned.split()
    if len(parts) == 2:
        raw_tonic, raw_mode = parts[0], parts[1].lower()
    else:
        token = parts[0]
        if token.lower().endswith("minor"):
            raw_tonic, raw_mode = token[:-5], "minor"
        elif token.lower().endswith("major"):
            raw_tonic, raw_mode = token[:-5], "major"
        elif token.endswith("m") and len(token) >= 2:
            raw_tonic, raw_mode = token[:-1], "minor"
        else:
            raw_tonic, raw_mode = token, "major"

    tonic = raw_tonic[0].upper() + raw_tonic[1:]
    mode = "minor" if raw_mode.startswith("min") else "major"
    if (tonic, mode) not in KEY_FIFTHS:
        # Normalize enharmonic tonic name
        pc = TONIC_TO_PC.get(tonic)
        if pc is None:
            raise ValueError(f"Unrecognized key specification: '{key_str}'")
        tonic = MINOR_NAMES[pc] if mode == "minor" else MAJOR_NAMES[pc]

    return tonic, mode, KEY_FIFTHS[(tonic, mode)]


def spell_pitch(midi_pitch: int, tonic: str, mode: str) -> tuple[str, int, int]:
    """Convert a MIDI pitch to (step, alter, octave) spelled appropriately for the key."""
    pc = midi_pitch % 12
    octave = (midi_pitch // 12) - 1
    fifths = KEY_FIFTHS.get((tonic, mode), 0)
    tonic_pc = TONIC_TO_PC.get(tonic, 0)

    # Raised 7th (leading tone) in minor keys should be spelled as sharp of the 7th degree
    # e.g., in A minor (tonic=9), G# (pc=8) is G+1; in D minor (tonic=2), C# (pc=1) is C+1;
    # in G minor (tonic=7), F# (pc=6) is F+1; in C minor (tonic=0), B (pc=11) is B+0.
    if mode == "minor" and pc == (tonic_pc - 1) % 12:
        step, alter = SHARP_SPELLING[pc]
        return step, alter, octave

    table = FLAT_SPELLING if fifths < 0 else SHARP_SPELLING
    step, alter = table[pc]
    return step, alter, octave


def analyze_key(notes: list[NoteEvent]) -> tuple[list[KeyCandidate], dict[str, Any]]:
    """Rank all 24 major/minor keys using pitch distribution, cadences, and leading tones."""
    if not notes:
        default = KeyCandidate("C", "major", 1.0, 0.0, 0.0, 0.0, 0.0)
        return [default], {"note": "no notes"}

    # Duration-weighted pitch-class histogram
    pc_weights = [0.0] * 12
    for n in notes:
        w = max(0.05, n.duration)
        # Slightly emphasize bass notes for harmonic grounding
        if n.pitch < 55:
            w *= 1.25
        pc_weights[n.pitch % 12] += w

    total_weight = sum(pc_weights) or 1.0

    # Identify opening and closing bass notes (strong cadence indicators)
    sorted_notes = sorted(notes, key=lambda n: n.start)
    first_t = sorted_notes[0].start
    last_t = max(n.start for n in sorted_notes)
    opening_notes = [n for n in sorted_notes if n.start <= first_t + 0.6]
    closing_notes = [n for n in sorted_notes if n.start >= last_t - 0.8]

    first_bass_pc = min(opening_notes, key=lambda n: n.pitch).pitch % 12 if opening_notes else None
    last_bass_pc = min(closing_notes, key=lambda n: n.pitch).pitch % 12 if closing_notes else None
    closing_pcs = {n.pitch % 12 for n in closing_notes}

    candidates: list[KeyCandidate] = []
    for pc in range(12):
        rotated = [pc_weights[(pc + i) % 12] for i in range(12)]
        for mode, profile, scale_set, names in (
            ("major", MAJOR_PROFILE, MAJOR_SCALE_INTERVALS, MAJOR_NAMES),
            ("minor", MINOR_PROFILE, MINOR_SCALE_INTERVALS, MINOR_NAMES),
        ):
            corr = _pearson(rotated, profile)
            if mode == "minor":
                in_scale = sum(rotated[i] for i in HARMONIC_MINOR_INTERVALS | MINOR_SCALE_INTERVALS)
            else:
                in_scale = sum(rotated[i] for i in scale_set)
            accidental_ratio = max(0.0, 1.0 - (in_scale / total_weight))

            # Cadence bonus: tonic in final bass / closing triad / opening bass
            cadence_bonus = 0.0
            if last_bass_pc == pc:
                cadence_bonus += 0.14
            elif pc in closing_pcs:
                cadence_bonus += 0.06
            if first_bass_pc == pc:
                cadence_bonus += 0.05

            # Harmonic minor leading-tone bonus (raised 7th = interval 11 in minor)
            leading_tone_bonus = 0.0
            if mode == "minor":
                raised_7_ratio = rotated[11] / total_weight
                natural_7_ratio = rotated[10] / total_weight
                if raised_7_ratio >= 0.025 and raised_7_ratio >= natural_7_ratio * 0.5:
                    leading_tone_bonus = min(0.12, raised_7_ratio * 1.5)

            score = corr - 0.35 * accidental_ratio + cadence_bonus + leading_tone_bonus
            candidates.append(
                KeyCandidate(
                    tonic=names[pc],
                    mode=mode,
                    score=round(score, 4),
                    correlation=round(corr, 4),
                    accidental_ratio=round(accidental_ratio, 4),
                    cadence_bonus=round(cadence_bonus, 4),
                    leading_tone_bonus=round(leading_tone_bonus, 4),
                )
            )

    candidates.sort(key=lambda c: c.score, reverse=True)

    # Check if top-2 are relative major/minor and close in score
    ambiguous = False
    if len(candidates) >= 2:
        c1, c2 = candidates[0], candidates[1]
        f1 = KEY_FIFTHS.get((c1.tonic, c1.mode))
        f2 = KEY_FIFTHS.get((c2.tonic, c2.mode))
        if f1 == f2 and c1.mode != c2.mode and (c1.score - c2.score) < 0.12:
            ambiguous = True

    pc_names = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    evidence = {
        "first_bass_pc": pc_names[first_bass_pc] if first_bass_pc is not None else None,
        "last_bass_pc": pc_names[last_bass_pc] if last_bass_pc is not None else None,
        "closing_pitch_classes": sorted(pc_names[p] for p in closing_pcs),
        "pitch_class_distribution": {
            pc_names[i]: round(pc_weights[i] / total_weight, 4) for i in range(12)
        },
        "relative_key_ambiguous": ambiguous,
    }
    return candidates, evidence
