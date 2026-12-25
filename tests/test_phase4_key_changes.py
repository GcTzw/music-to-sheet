"""Unit and MusicXML engraving tests for Phase 4 automatic mid-song key change detection."""

from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from sheet_song_convert.models import BeatGrid, NoteEvent
from sheet_song_convert.render.musescore import inspect_musicxml_compliance
from sheet_song_convert.scoring.key_analysis import detect_key_changes
from sheet_song_convert.scoring.musicxml_builder import build_grand_staff_musicxml


def _make_bar_notes(bar_idx: int, pitches: list[int], bar_sec: float = 2.0) -> list[NoteEvent]:
    """Create 4 quarter notes in measure `bar_idx` (0-indexed)."""
    t0 = bar_idx * bar_sec
    beat = bar_sec / 4.0
    out: list[NoteEvent] = []
    for i, p in enumerate(pitches):
        out.append(NoteEvent(pitch=p, start=t0 + i * beat, end=t0 + (i + 1) * beat - 0.02))
    return out


class TestPhase4KeyChanges(unittest.TestCase):
    def test_single_key_with_brief_chromatic_bar_stays_single_key(self) -> None:
        # 16 bars of D Major with 1 chromatic passing bar at bar 8 -> must NOT falsely modulate
        d_maj_bar = [(50, 1.0), (62, 1.0), (66, 1.0), (69, 1.0), (74, 1.0)]
        passing_bar = [(48, 1.0), (60, 1.0), (63, 1.0), (67, 1.0)]
        bars = [passing_bar if i == 7 else d_maj_bar for i in range(16)]

        segs = detect_key_changes(bars, default_key=("D", "major"))
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0].tonic, "D")
        self.assertEqual(segs[0].mode, "major")

    def test_detects_e_major_to_ab_major_modulation_and_engraves_musicxml(self) -> None:
        # 8 bars of E Major (E, F#, G#, A, B, C#, D#) followed by 8 bars of Ab Major (Ab, Bb, C, Db, Eb, F, G)
        # Modeled directly after classic pop ballad modulations like Titanic!
        e_cycle = [
            [52, 64, 68, 71],  # E (I)
            [57, 69, 73, 76],  # A (IV)
            [59, 66, 71, 75],  # B (V)
            [52, 64, 68, 71],  # E (I)
        ]
        ab_cycle = [
            [56, 68, 72, 75],  # Ab (I)
            [49, 61, 65, 68],  # Db (IV)
            [51, 63, 67, 70],  # Eb (V)
            [56, 68, 72, 75],  # Ab (I)
        ]

        notes: list[NoteEvent] = []
        for b in range(8):
            notes.extend(_make_bar_notes(b, e_cycle[b % 4]))
        for b in range(8, 16):
            notes.extend(_make_bar_notes(b, ab_cycle[(b - 8) % 4]))

        beats = [i * 0.5 for i in range(65)]
        downbeats = [i * 2.0 for i in range(17)]
        beat_grid = BeatGrid(beats=beats, downbeats=downbeats, bpm=120.0, meter="4/4")

        with tempfile.TemporaryDirectory() as tmp:
            xml_path = Path(tmp) / "modulated.musicxml"
            _path, stats = build_grand_staff_musicxml(
                notes=notes,
                beat_grid=beat_grid,
                key_spec="E major",
                output_path=xml_path,
                title="Modulation Test",
                quantize=8,
                detect_modulations=True,
            )

            has_forbidden, warnings = inspect_musicxml_compliance(xml_path)
            self.assertFalse(has_forbidden)
            self.assertEqual(warnings, [])

            key_changes = stats["key_changes"]
            self.assertEqual(len(key_changes), 2, msg=f"Expected 2 key segments, got {key_changes}")
            self.assertEqual(key_changes[0]["tonic"], "E")
            self.assertEqual(key_changes[1]["tonic"], "Ab")
            self.assertEqual(key_changes[1]["fifths"], -4)
            self.assertAlmostEqual(stats["accidental_density"], 0.0, places=2)

            # Verify MusicXML emits two <key> blocks and flat spelling in the Ab Major section
            root = ET.parse(xml_path).getroot()
            key_els = root.findall(".//measure/attributes/key")
            self.assertEqual(len(key_els), 2)
            self.assertEqual(key_els[0].findtext("fifths"), "4")
            self.assertEqual(key_els[1].findtext("fifths"), "-4")

            words = [el.text for el in root.findall(".//words")]
            self.assertTrue(any("Key: E Major" in (w or "") for w in words))
            self.assertTrue(any("Key: Ab Major" in (w or "") for w in words))

            # Verify --no-key-changes keeps single key
            xml_single = Path(tmp) / "single.musicxml"
            _p2, stats2 = build_grand_staff_musicxml(
                notes=notes,
                beat_grid=beat_grid,
                key_spec="E major",
                output_path=xml_single,
                quantize=8,
                detect_modulations=False,
            )
            self.assertEqual(len(stats2["key_changes"]), 1)
            self.assertGreater(stats2["accidental_density"], 0.12)

    def test_sustain_pedal_6_note_overlap_is_trimmed_to_playable_chord(self) -> None:
        # Simulate sustain pedal holding beat-1 triad [Ab3, C4, Eb4] while beat-2 plays [Ab4, C5, Eb5]
        # Without sustain-tail release, beat 2 would stack into an unplayable 6-note, 19-semitone chord!
        notes = [
            NoteEvent(60, 0.0, 1.9),  # C4 (held by pedal)
            NoteEvent(63, 0.0, 1.9),  # Eb4 (held by pedal)
            NoteEvent(68, 0.0, 1.9),  # Ab4 (held by pedal)
            NoteEvent(72, 0.5, 1.9),  # C5 (new beat-2 triad)
            NoteEvent(75, 0.5, 1.9),  # Eb5
            NoteEvent(80, 0.5, 1.9),  # Ab5
        ]
        for n in notes:
            n.hand = "right"
        beat_grid = BeatGrid(beats=[0.0, 0.5, 1.0, 1.5, 2.0], downbeats=[0.0, 2.0], bpm=120.0, meter="4/4")

        with tempfile.TemporaryDirectory() as tmp:
            xml_path = Path(tmp) / "playable.musicxml"
            _path, stats = build_grand_staff_musicxml(
                notes=notes,
                beat_grid=beat_grid,
                key_spec="Ab major",
                output_path=xml_path,
                quantize=8,
                detect_modulations=False,
                max_hand_notes=4,
                max_hand_span=12,
            )
            self.assertEqual(stats["wide_span_chords"], 0)
            # Count max simultaneous chord size in MusicXML staff 1
            root = ET.parse(xml_path).getroot()
            max_chord_size = 0
            cur_chord = 0
            for note_el in root.findall(".//measure/note"):
                if note_el.findtext("staff") != "1" or note_el.find("rest") is not None:
                    cur_chord = 0
                    continue
                if note_el.find("chord") is not None:
                    cur_chord += 1
                else:
                    cur_chord = 1
                max_chord_size = max(max_chord_size, cur_chord)
            self.assertLessEqual(max_chord_size, 4)


if __name__ == "__main__":
    unittest.main()
