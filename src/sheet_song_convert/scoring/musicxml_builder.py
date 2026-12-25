"""Clean Piano Grand Staff MusicXML 4.0 generator.

Produces a standard two-staff piano score:
- Staff 1: Treble clef (right hand)
- Staff 2: Bass clef (left hand)
- Accurate key signature + explicit major/minor label in the score header
- Strictly strips dynamics, pedal marks, and expression slurs
- Preserves rhythmic ties across beats and barlines
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

from ..models import BeatGrid, NoteEvent, save_json
from .beats import parse_meter
from .hand_split import split_hands_dp
from .key_analysis import parse_key_spec, spell_pitch

_STEP_TO_DIATONIC = {"C": 0, "D": 1, "E": 2, "F": 3, "G": 4, "A": 5, "B": 6}

# Divisions per quarter note (12 supports 16th=3, 8th=6, dotted-8th=9, quarter=12, half=24, whole=48, triplet-8th=4)
DIVISIONS = 12

# Standard single-notehead durations in ticks (largest first for greedy decomposition)
DURATION_SPECS: list[tuple[int, str, bool]] = [
    (48, "whole", False),
    (36, "half", True),
    (24, "half", False),
    (18, "quarter", True),
    (12, "quarter", False),
    (9, "eighth", True),
    (6, "eighth", False),
    (4, "eighth", False),  # fallback for triplet if needed
    (3, "16th", False),
]

FORBIDDEN_MUSICXML_TAGS = {"dynamics", "wedge", "pedal", "slur"}


@dataclass
class QuantizedNote:
    pitch: int
    start_tick: int
    end_tick: int
    hand: str  # "right" | "left"
    source_start: float = 0.0
    source_end: float = 0.0


def _sec_to_beat(t: float, beat_grid: BeatGrid) -> float:
    """Map timestamp in seconds to continuous beat units using detected beat grid."""
    beats = beat_grid.beats
    beat_sec = 60.0 / max(20.0, beat_grid.bpm)
    if len(beats) < 2:
        return max(0.0, t / beat_sec)

    if t <= beats[0]:
        return max(0.0, (t - beats[0]) / beat_sec)
    if t >= beats[-1]:
        return (len(beats) - 1) + (t - beats[-1]) / beat_sec

    # Binary search enclosing beat interval
    lo, hi = 0, len(beats) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if beats[mid] <= t:
            lo = mid
        else:
            hi = mid
    span = max(1e-6, beats[hi] - beats[lo])
    return lo + (t - beats[lo]) / span


def _beat_to_sec(beat: float, beat_grid: BeatGrid) -> float:
    """Inverse of `_sec_to_beat`: map continuous beat index back to audio seconds."""
    beats = beat_grid.beats
    beat_sec = 60.0 / max(20.0, beat_grid.bpm)
    if len(beats) < 2:
        return max(0.0, beat * beat_sec)

    if beat <= 0.0:
        return max(0.0, beats[0] + beat * beat_sec)
    last_idx = len(beats) - 1
    if beat >= last_idx:
        return beats[-1] + (beat - last_idx) * beat_sec

    lo = int(beat)
    frac = beat - lo
    return beats[lo] + frac * (beats[lo + 1] - beats[lo])


def quantize_notes(
    notes: list[NoteEvent],
    beat_grid: BeatGrid,
    quantize_grid: int = 16,
    min_note_ms: float = 60.0,
    pickup_beats: float = 0.0,
) -> list[QuantizedNote]:
    """Quantize NoteEvent timestamps into integer MusicXML ticks."""
    step_ticks = {4: 12, 8: 6, 16: 3}.get(quantize_grid, 3)
    min_sec = min_note_ms / 1000.0
    pickup_ticks = int(round(pickup_beats * DIVISIONS))

    qnotes: list[QuantizedNote] = []
    for n in notes:
        if n.duration < min_sec:
            continue
        b_start = _sec_to_beat(n.start, beat_grid)
        b_end = _sec_to_beat(n.end, beat_grid)
        s_tick = int(round((b_start * DIVISIONS) / step_ticks)) * step_ticks + pickup_ticks
        e_tick = int(round((b_end * DIVISIONS) / step_ticks)) * step_ticks + pickup_ticks
        s_tick = max(0, s_tick)
        if e_tick <= s_tick:
            e_tick = s_tick + step_ticks
        qnotes.append(
            QuantizedNote(
                pitch=n.pitch,
                start_tick=s_tick,
                end_tick=e_tick,
                hand=n.hand or ("right" if n.pitch >= 60 else "left"),
                source_start=float(n.start),
                source_end=float(n.end),
            )
        )

    # Deduplicate identical (hand, start_tick, pitch) keeping longest duration
    dedup: dict[tuple[str, int, int], QuantizedNote] = {}
    for q in qnotes:
        key = (q.hand, q.start_tick, q.pitch)
        prev = dedup.get(key)
        if prev is None or q.end_tick > prev.end_tick:
            dedup[key] = q

    result = sorted(dedup.values(), key=lambda q: (q.start_tick, q.pitch))
    return result


def _decompose_duration(ticks: int) -> list[tuple[int, str, bool]]:
    """Decompose a positive tick duration into standard notehead/rest pieces."""
    parts: list[tuple[int, str, bool]] = []
    rem = ticks
    while rem > 0:
        matched = False
        for dur, ntype, dotted in DURATION_SPECS:
            if dur <= rem and dur != 4:
                parts.append((dur, ntype, dotted))
                rem -= dur
                matched = True
                break
        if not matched:
            parts.append((rem, "16th", False))
            break
    return parts


def _build_staff_measure_events(
    hand_notes: list[QuantizedNote],
    bar_start: int,
    bar_end: int,
) -> list[tuple[int, int, list[tuple[int, bool, bool]]]]:
    """Build non-overlapping chord/rest segments for one hand within a single measure.

    Returns a list of `(seg_start, seg_end, [(pitch, tie_stop, tie_start), ...])`
    covering `[bar_start, bar_end)` completely. An empty pitch list represents a rest.
    """
    active = [n for n in hand_notes if n.end_tick > bar_start and n.start_tick < bar_end]
    if not active:
        return [(bar_start, bar_end, [])]

    # Collect cut points at note onsets inside this measure (polyphonic-friendly homophonic reduction)
    cut_points = {bar_start, bar_end}
    for n in active:
        cut_points.add(max(bar_start, n.start_tick))
        cut_points.add(min(bar_end, n.end_tick))

    points = sorted(cut_points)
    segments: list[tuple[int, int, list[tuple[int, bool, bool]]]] = []

    for i in range(len(points) - 1):
        s0, s1 = points[i], points[i + 1]
        if s1 <= s0:
            continue
        pitches_in_seg: list[tuple[int, bool, bool]] = []
        for n in active:
            if n.start_tick <= s0 and n.end_tick >= s1:
                tie_stop = n.start_tick < s0
                tie_start = n.end_tick > s1
                pitches_in_seg.append((n.pitch, tie_stop, tie_start))
        # Deduplicate pitches inside the same segment
        seen: dict[int, tuple[int, bool, bool]] = {}
        for p, ts, te in pitches_in_seg:
            if p not in seen:
                seen[p] = (p, ts, te)
            else:
                old_p, old_ts, old_te = seen[p]
                seen[p] = (old_p, old_ts or ts, old_te or te)
        segments.append((s0, s1, sorted(seen.values(), key=lambda x: x[0])))

    return segments


def _append_note_xml(
    measure_el: ET.Element,
    pitch: int | None,
    duration: int,
    note_type: str,
    dotted: bool,
    voice: int,
    staff: int,
    tonic: str,
    mode: str,
    is_chord: bool = False,
    tie_stop: bool = False,
    tie_start: bool = False,
) -> None:
    note_el = ET.SubElement(measure_el, "note")
    if is_chord:
        ET.SubElement(note_el, "chord")

    if pitch is None:
        ET.SubElement(note_el, "rest")
    else:
        step, alter, octave = spell_pitch(pitch, tonic, mode)
        pitch_el = ET.SubElement(note_el, "pitch")
        ET.SubElement(pitch_el, "step").text = step
        if alter != 0:
            ET.SubElement(pitch_el, "alter").text = str(alter)
        ET.SubElement(pitch_el, "octave").text = str(octave)

    ET.SubElement(note_el, "duration").text = str(duration)
    if pitch is not None:
        if tie_stop:
            ET.SubElement(note_el, "tie", {"type": "stop"})
        if tie_start:
            ET.SubElement(note_el, "tie", {"type": "start"})

    ET.SubElement(note_el, "voice").text = str(voice)
    ET.SubElement(note_el, "type").text = note_type
    if dotted:
        ET.SubElement(note_el, "dot")
    ET.SubElement(note_el, "staff").text = str(staff)

    if pitch is not None and (tie_stop or tie_start):
        notations_el = ET.SubElement(note_el, "notations")
        if tie_stop:
            ET.SubElement(notations_el, "tied", {"type": "stop"})
        if tie_start:
            ET.SubElement(notations_el, "tied", {"type": "start"})


def _write_staff_segments(
    measure_el: ET.Element,
    segments: list[tuple[int, int, list[tuple[int, bool, bool]]]],
    voice: int,
    staff: int,
    tonic: str,
    mode: str,
) -> None:
    for s0, s1, chord_notes in segments:
        pieces = _decompose_duration(s1 - s0)
        for p_idx, (dur, ntype, dotted) in enumerate(pieces):
            is_first_piece = p_idx == 0
            is_last_piece = p_idx == len(pieces) - 1
            if not chord_notes:
                _append_note_xml(
                    measure_el=measure_el,
                    pitch=None,
                    duration=dur,
                    note_type=ntype,
                    dotted=dotted,
                    voice=voice,
                    staff=staff,
                    tonic=tonic,
                    mode=mode,
                )
            else:
                for n_idx, (pitch, orig_tie_stop, orig_tie_start) in enumerate(chord_notes):
                    t_stop = orig_tie_stop if is_first_piece else True
                    t_start = orig_tie_start if is_last_piece else True
                    _append_note_xml(
                        measure_el=measure_el,
                        pitch=pitch,
                        duration=dur,
                        note_type=ntype,
                        dotted=dotted,
                        voice=voice,
                        staff=staff,
                        tonic=tonic,
                        mode=mode,
                        is_chord=(n_idx > 0),
                        tie_stop=t_stop,
                        tie_start=t_start,
                    )


def _trim_chord_to_limit(notes_at_tick: list[QuantizedNote], max_notes: int, max_span: int) -> list[QuantizedNote]:
    """Keep a playable subset of simultaneous newly struck notes in one hand."""
    if not notes_at_tick:
        return []
    ordered = sorted(notes_at_tick, key=lambda n: n.pitch)
    # First constrain span from the top melody note downward (for RH) or bottom upward (for LH)
    if len(ordered) > 1 and (ordered[-1].pitch - ordered[0].pitch) > max_span:
        if ordered[0].hand == "right":
            top_p = ordered[-1].pitch
            ordered = [n for n in ordered if (top_p - n.pitch) <= max_span]
        else:
            bot_p = ordered[0].pitch
            ordered = [n for n in ordered if (n.pitch - bot_p) <= max_span]
    if len(ordered) <= max_notes:
        return ordered
    # Keep outer voices (lowest + highest) and evenly spaced inner notes up to max_notes
    if max_notes <= 1:
        return [ordered[-1] if ordered[0].hand == "right" else ordered[0]]
    if max_notes == 2:
        return [ordered[0], ordered[-1]]
    inner = ordered[1:-1]
    keep_inner = max_notes - 2
    step = len(inner) / float(keep_inner)
    selected_inner = [inner[int(i * step)] for i in range(keep_inner)]
    return [ordered[0], *selected_inner, ordered[-1]]


def _clean_hand_sustain_overlaps(
    hand_notes: list[QuantizedNote],
    max_hand_notes: int = 4,
    max_hand_span: int = 12,
) -> list[QuantizedNote]:
    """Release carried-over sustain-pedal tails whenever they would create unplayable chords.

    Ensures every simultaneously sounding chord in one hand respects `max_hand_notes`
    (default 4) and `max_hand_span` (default 12 semitones / 1 octave), and trims
    clashing <=2-semitone pedal-smear overlaps when a new chord enters.
    """
    if not hand_notes:
        return []

    by_start: dict[int, list[QuantizedNote]] = {}
    for n in hand_notes:
        by_start.setdefault(n.start_tick, []).append(n)

    cleaned: list[QuantizedNote] = []
    active: list[QuantizedNote] = []

    for cur_tick in sorted(by_start.keys()):
        new_notes = _trim_chord_to_limit(by_start[cur_tick], max_hand_notes, max_hand_span)
        new_pitches = {n.pitch for n in new_notes}
        new_center = sum(n.pitch for n in new_notes) / len(new_notes)

        # Keep only still-ringing carried notes from earlier onsets
        carried = [n for n in active if n.end_tick > cur_tick]

        # 1. Release carried notes that are re-struck or clash within a whole step of a new chord
        kept_carried: list[QuantizedNote] = []
        for c in carried:
            if c.pitch in new_pitches:
                c.end_tick = cur_tick
            elif len(new_notes) >= 2 and any(abs(c.pitch - np) <= 2 for np in new_pitches):
                c.end_tick = cur_tick
            else:
                kept_carried.append(c)
        carried = kept_carried

        # 2. Release oldest/farthest carried sustain tails until combined chord is physically playable
        while carried:
            all_pitches = [c.pitch for c in carried] + [n.pitch for n in new_notes]
            too_many = len(all_pitches) > max_hand_notes
            too_wide = (max(all_pitches) - min(all_pitches)) > max_hand_span
            if not too_many and not too_wide:
                break
            # Drop oldest sustain tail first; break ties by distance from the new onset center
            drop_idx = min(
                range(len(carried)),
                key=lambda i: (carried[i].start_tick, -abs(carried[i].pitch - new_center)),
            )
            dropped = carried.pop(drop_idx)
            dropped.end_tick = cur_tick

        cleaned.extend(new_notes)
        active = carried + new_notes

    return [n for n in cleaned if n.end_tick > n.start_tick]


def _mean_quantize_error_ms(
    notes: list[NoteEvent],
    beat_grid: BeatGrid,
    quantize_grid: int,
    min_note_ms: float,
) -> float:
    """Measure average onset-to-grid snap error in milliseconds."""
    step_ticks = {4: 12, 8: 6, 16: 3}.get(quantize_grid, 3)
    min_sec = min_note_ms / 1000.0
    beat_sec = 60.0 / max(20.0, beat_grid.bpm)
    errs_ms: list[float] = []
    for n in notes:
        if n.duration < min_sec:
            continue
        b_start = _sec_to_beat(n.start, beat_grid)
        raw_ticks = b_start * DIVISIONS
        snapped_ticks = round(raw_ticks / step_ticks) * step_ticks
        diff_beats = abs(raw_ticks - snapped_ticks) / DIVISIONS
        errs_ms.append(diff_beats * beat_sec * 1000.0)
    return round(sum(errs_ms) / len(errs_ms), 2) if errs_ms else 0.0


def build_grand_staff_musicxml(
    notes: list[NoteEvent],
    beat_grid: BeatGrid,
    key_spec: str,
    output_path: Path,
    title: str = "Piano Transcription",
    quantize: int = 16,
    min_note_ms: float = 60.0,
    pickup_beats: float = 0.0,
    split_bias: float = 0.0,
    detect_modulations: bool = True,
    max_hand_notes: int = 4,
    max_hand_span: int = 12,
    grid_mode: str = "fixed",
) -> tuple[Path, dict[str, Any]]:
    """Generate a clean two-hand grand staff MusicXML 4.0 file and return stats."""
    from .key_analysis import (
        KeySegment,
        MAJOR_SCALE_INTERVALS,
        MINOR_SCALE_INTERVALS,
        TONIC_TO_PC,
        detect_key_changes,
    )
    from .rubato import build_follow_beat_grid

    mode_norm = (grid_mode or "fixed").strip().lower()
    if mode_norm not in ("fixed", "follow"):
        raise ValueError(f"Unsupported grid_mode '{grid_mode}'. Choose 'fixed' or 'follow'.")

    active_grid = beat_grid
    rubato_stats: dict[str, Any] = {
        "grid_mode": "fixed",
        "rubato_active": False,
        "local_bpm_min": round(float(beat_grid.bpm), 1),
        "local_bpm_max": round(float(beat_grid.bpm), 1),
    }
    if mode_norm == "follow":
        active_grid, rubato_stats = build_follow_beat_grid(notes, beat_grid)

    tonic, mode, fifths = parse_key_spec(key_spec)
    beats_num, beat_type = parse_meter(active_grid.meter)
    measure_ticks = int(round(beats_num * (4.0 / beat_type) * DIVISIONS))

    assigned = split_hands_dp(notes, split_bias=split_bias)
    mean_timing_err_ms = _mean_quantize_error_ms(assigned, active_grid, quantize, min_note_ms)
    qnotes = quantize_notes(
        assigned,
        beat_grid=active_grid,
        quantize_grid=quantize,
        min_note_ms=min_note_ms,
        pickup_beats=pickup_beats,
    )

    rh_notes = _clean_hand_sustain_overlaps(
        [q for q in qnotes if q.hand == "right"],
        max_hand_notes=max_hand_notes,
        max_hand_span=max_hand_span,
    )
    lh_notes = _clean_hand_sustain_overlaps(
        [q for q in qnotes if q.hand == "left"],
        max_hand_notes=max_hand_notes,
        max_hand_span=max_hand_span,
    )
    qnotes = sorted(rh_notes + lh_notes, key=lambda q: (q.start_tick, q.pitch))

    max_tick = max((q.end_tick for q in qnotes), default=measure_ticks)
    num_measures = max(1, (max_tick + measure_ticks - 1) // measure_ticks)

    # Detect sustained mid-song key modulations (or keep single key when disabled)
    if detect_modulations:
        measure_note_buckets: list[list[tuple[int, float]]] = [[] for _ in range(num_measures)]
        for q in qnotes:
            m0 = min(num_measures - 1, max(0, q.start_tick // measure_ticks))
            measure_note_buckets[m0].append((q.pitch, float(max(1, q.end_tick - q.start_tick))))
        key_segments = detect_key_changes(measure_note_buckets, default_key=(tonic, mode))
    else:
        key_segments = [KeySegment(1, num_measures, tonic, mode, fifths)]

    # Map 1-indexed measure -> active KeySegment
    measure_key_map: dict[int, KeySegment] = {}
    for seg in key_segments:
        for b_num in range(seg.start_measure, seg.end_measure + 1):
            measure_key_map[b_num] = seg

    first_seg = key_segments[0]
    key_display = first_seg.label

    # Root MusicXML 4.0 document
    root = ET.Element("score-partwise", {"version": "4.0"})

    work_el = ET.SubElement(root, "work")
    ET.SubElement(work_el, "work-title").text = title
    ET.SubElement(root, "movement-title").text = title

    ident_el = ET.SubElement(root, "identification")
    encoding_el = ET.SubElement(ident_el, "encoding")
    ET.SubElement(encoding_el, "software").text = "sheet-song-convert"

    part_list = ET.SubElement(root, "part-list")
    score_part = ET.SubElement(part_list, "score-part", {"id": "P1"})
    ET.SubElement(score_part, "part-name").text = "Piano"
    score_inst = ET.SubElement(score_part, "score-instrument", {"id": "P1-I1"})
    ET.SubElement(score_inst, "instrument-name").text = "Piano"

    part_el = ET.SubElement(root, "part", {"id": "P1"})
    wide_spans = 0

    for m_idx in range(num_measures):
        bar_num = m_idx + 1
        bar_start = m_idx * measure_ticks
        bar_end = bar_start + measure_ticks
        measure_el = ET.SubElement(part_el, "measure", {"number": str(bar_num)})
        active_seg = measure_key_map.get(bar_num, first_seg)

        if m_idx == 0:
            attrs = ET.SubElement(measure_el, "attributes")
            ET.SubElement(attrs, "divisions").text = str(DIVISIONS)

            key_el = ET.SubElement(attrs, "key")
            ET.SubElement(key_el, "fifths").text = str(active_seg.fifths)
            ET.SubElement(key_el, "mode").text = active_seg.mode

            time_el = ET.SubElement(attrs, "time")
            ET.SubElement(time_el, "beats").text = str(beats_num)
            ET.SubElement(time_el, "beat-type").text = str(beat_type)

            ET.SubElement(attrs, "staves").text = "2"

            clef_rh = ET.SubElement(attrs, "clef", {"number": "1"})
            ET.SubElement(clef_rh, "sign").text = "G"
            ET.SubElement(clef_rh, "line").text = "2"

            clef_lh = ET.SubElement(attrs, "clef", {"number": "2"})
            ET.SubElement(clef_lh, "sign").text = "F"
            ET.SubElement(clef_lh, "line").text = "4"

            # Tempo & explicit key label above measure 1
            direction_el = ET.SubElement(measure_el, "direction", {"placement": "above"})
            dir_type = ET.SubElement(direction_el, "direction-type")
            ET.SubElement(dir_type, "words", {"font-weight": "bold"}).text = f"Key: {active_seg.label}"
            dir_type_metro = ET.SubElement(direction_el, "direction-type")
            metro = ET.SubElement(dir_type_metro, "metronome")
            ET.SubElement(metro, "beat-unit").text = "quarter"
            ET.SubElement(metro, "per-minute").text = str(int(round(active_grid.bpm)))
            ET.SubElement(direction_el, "sound", {"tempo": str(int(round(active_grid.bpm)))})
        elif bar_num == active_seg.start_measure:
            # Mid-song key change: emit new key signature + explicit Major/Minor label
            attrs = ET.SubElement(measure_el, "attributes")
            key_el = ET.SubElement(attrs, "key")
            ET.SubElement(key_el, "fifths").text = str(active_seg.fifths)
            ET.SubElement(key_el, "mode").text = active_seg.mode

            direction_el = ET.SubElement(measure_el, "direction", {"placement": "above"})
            dir_type = ET.SubElement(direction_el, "direction-type")
            ET.SubElement(dir_type, "words", {"font-weight": "bold"}).text = f"Key: {active_seg.label}"

        # Staff 1 (Right Hand, Voice 1)
        rh_segments = _build_staff_measure_events(rh_notes, bar_start, bar_end)
        for _s0, _s1, chord in rh_segments:
            if len(chord) > 1 and (chord[-1][0] - chord[0][0]) > 14:
                wide_spans += 1
        _write_staff_segments(measure_el, rh_segments, voice=1, staff=1, tonic=active_seg.tonic, mode=active_seg.mode)

        # Backup to bar start for Staff 2 (Left Hand, Voice 2)
        backup_el = ET.SubElement(measure_el, "backup")
        ET.SubElement(backup_el, "duration").text = str(measure_ticks)

        lh_segments = _build_staff_measure_events(lh_notes, bar_start, bar_end)
        for _s0, _s1, chord in lh_segments:
            if len(chord) > 1 and (chord[-1][0] - chord[0][0]) > 14:
                wide_spans += 1
        _write_staff_segments(measure_el, lh_segments, voice=2, staff=2, tonic=active_seg.tonic, mode=active_seg.mode)

    # Pretty-indent and write XML with DOCTYPE
    ET.indent(root, space="  ")
    xml_body = ET.tostring(root, encoding="unicode")
    xml_full = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
        '"http://www.musicxml.org/dtds/partwise.dtd">\n'
        f"{xml_body}\n"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(xml_full, encoding="utf-8")

    # Build real-time audio-synced timeline JSON for interactive GUI playhead & note highlighting
    pickup_ticks = int(round(pickup_beats * DIVISIONS))
    timeline_measures: list[dict[str, Any]] = []
    for m_idx in range(num_measures):
        bar_num = m_idx + 1
        bar_start_tick = m_idx * measure_ticks
        bar_end_tick = bar_start_tick + measure_ticks
        active_seg = measure_key_map.get(bar_num, first_seg)
        m_start_sec = _beat_to_sec((bar_start_tick - pickup_ticks) / float(DIVISIONS), active_grid)
        m_end_sec = _beat_to_sec((bar_end_tick - pickup_ticks) / float(DIVISIONS), active_grid)
        timeline_measures.append(
            {
                "number": bar_num,
                "start_tick": bar_start_tick,
                "end_tick": bar_end_tick,
                "start_sec": round(m_start_sec, 4),
                "end_sec": round(max(m_start_sec + 0.05, m_end_sec), 4),
                "key_label": active_seg.label,
                "fifths": active_seg.fifths,
                "mode": active_seg.mode,
                "is_key_change": (m_idx == 0 or bar_num == active_seg.start_measure),
            }
        )

    timeline_notes: list[dict[str, Any]] = []
    for q in qnotes:
        bar_num = min(num_measures, max(1, (q.start_tick // measure_ticks) + 1))
        seg = measure_key_map.get(bar_num, first_seg)
        step, alter, octave = spell_pitch(q.pitch, seg.tonic, seg.mode)
        acc_str = "#" if alter == 1 else ("b" if alter == -1 else "")
        diatonic = octave * 7 + _STEP_TO_DIATONIC[step]

        grid_start_sec = _beat_to_sec((q.start_tick - pickup_ticks) / float(DIVISIONS), active_grid)
        grid_end_sec = _beat_to_sec((q.end_tick - pickup_ticks) / float(DIVISIONS), active_grid)
        if q.source_end > q.source_start:
            audio_start = q.source_start
            # Cap overly long pedal tails near the cleaned score duration while keeping >=120ms visual flash
            audio_end = min(q.source_end, max(q.source_start + 0.12, grid_end_sec + 0.05))
        else:
            audio_start = grid_start_sec
            audio_end = max(grid_start_sec + 0.12, grid_end_sec)

        beat_in_bar = ((q.start_tick % measure_ticks) / float(DIVISIONS)) + 1.0
        timeline_notes.append(
            {
                "pitch": q.pitch,
                "hand": q.hand,
                "step": step,
                "alter": alter,
                "octave": octave,
                "diatonic": diatonic,
                "name": f"{step}{acc_str}{octave}",
                "measure": bar_num,
                "start_tick": q.start_tick,
                "end_tick": q.end_tick,
                "beat_in_measure": round(beat_in_bar, 2),
                "start_sec": round(grid_start_sec, 4),
                "end_sec": round(max(grid_start_sec + 0.05, grid_end_sec), 4),
                "audio_start": round(audio_start, 4),
                "audio_end": round(max(audio_start + 0.08, audio_end), 4),
            }
        )

    duration_sec = max(
        (m["end_sec"] for m in timeline_measures),
        default=0.0,
    )
    timeline_payload = {
        "version": 1,
        "title": title,
        "meter": active_grid.meter,
        "beats_per_measure": round(measure_ticks / float(DIVISIONS), 3),
        "bpm": active_grid.bpm,
        "grid_mode": rubato_stats["grid_mode"],
        "measure_ticks": measure_ticks,
        "divisions": DIVISIONS,
        "duration_sec": round(duration_sec, 4),
        "measures": timeline_measures,
        "notes": timeline_notes,
    }
    save_json(timeline_payload, output_path.parent / "score_timeline.json")

    # Compute structural metrics for QA
    short_notes = sum(1 for q in qnotes if (q.end_tick - q.start_tick) < 3)
    extreme_ledger = sum(
        1
        for q in qnotes
        if (q.hand == "right" and (q.pitch < 55 or q.pitch > 88))
        or (q.hand == "left" and (q.pitch < 33 or q.pitch > 67))
    )

    # Estimate accidental density relative to each note's active measure key signature
    accidentals = 0
    for q in qnotes:
        b_num = min(num_measures, max(1, (q.start_tick // measure_ticks) + 1))
        seg = measure_key_map.get(b_num, first_seg)
        seg_pc = TONIC_TO_PC[seg.tonic]
        diatonic = MAJOR_SCALE_INTERVALS if seg.mode == "major" else MINOR_SCALE_INTERVALS
        if ((q.pitch - seg_pc) % 12) not in diatonic:
            accidentals += 1

    total_n = len(qnotes) or 1
    stats = {
        "key_label": key_display,
        "key_changes": [seg.to_dict() for seg in key_segments],
        "meter": active_grid.meter,
        "bpm": active_grid.bpm,
        "grid_mode": rubato_stats["grid_mode"],
        "rubato_active": rubato_stats["rubato_active"],
        "local_bpm_min": rubato_stats["local_bpm_min"],
        "local_bpm_max": rubato_stats["local_bpm_max"],
        "mean_timing_error_ms": mean_timing_err_ms,
        "measure_count": num_measures,
        "right_hand_notes": len(rh_notes),
        "left_hand_notes": len(lh_notes),
        "accidental_density": round(accidentals / total_n, 4),
        "short_note_ratio": round(short_notes / total_n, 4),
        "extreme_ledger_ratio": round(extreme_ledger / total_n, 4),
        "wide_span_chords": wide_spans,
    }
    return output_path, stats
