"""Unit and end-to-end tests for Phase 1 standalone piano transcription & scoring pipeline."""

from __future__ import annotations

import math
import struct
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET
from pathlib import Path

from click.testing import CliRunner

from sheet_song_convert.cli import main as cli_main
from sheet_song_convert.midi_io import read_midi_notes, write_midi_notes
from sheet_song_convert.models import BeatGrid, NoteEvent
from sheet_song_convert.pipeline import run_full_pipeline
from sheet_song_convert.render.musescore import inspect_musicxml_compliance
from sheet_song_convert.scoring.hand_split import split_hands_dp
from sheet_song_convert.scoring.key_analysis import analyze_key, parse_key_spec, spell_pitch
from sheet_song_convert.scoring.musicxml_builder import build_grand_staff_musicxml


def _synth_piano_wav(notes: list[NoteEvent], wav_path: Path, sr: int = 16000) -> Path:
    """Synthesize a clean multi-harmonic piano-like 16-bit mono WAV for end-to-end testing."""
    total_sec = max((n.end for n in notes), default=1.0) + 0.25
    n_samples = int(sr * total_sec)
    buf = [0.0] * n_samples

    for n in notes:
        freq = 440.0 * (2.0 ** ((n.pitch - 69) / 12.0))
        i0 = max(0, int(n.start * sr))
        i1 = min(n_samples, int(n.end * sr))
        length = max(1, i1 - i0)
        for idx in range(i0, i1):
            t = (idx - i0) / float(sr)
            # Simple piano-like envelope (fast attack, gentle decay)
            env = min(1.0, t / 0.015) * math.exp(-1.2 * t)
            if i1 - idx < int(0.02 * sr):
                env *= (i1 - idx) / max(1.0, 0.02 * sr)
            sample = (
                0.75 * math.sin(2.0 * math.pi * freq * t)
                + 0.20 * math.sin(2.0 * math.pi * 2.0 * freq * t)
                + 0.05 * math.sin(2.0 * math.pi * 3.0 * freq * t)
            )
            buf[idx] += env * sample

    peak = max((abs(x) for x in buf), default=1.0) or 1.0
    scale = 0.85 * 32767.0 / peak
    pcm = struct.pack(f"<{n_samples}h", *[int(max(-32767, min(32767, x * scale))) for x in buf])

    wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    return wav_path


class TestMidiIO(unittest.TestCase):
    def test_roundtrip_midi(self) -> None:
        notes = [
            NoteEvent(pitch=48, start=0.0, end=0.5, velocity=80),
            NoteEvent(pitch=64, start=0.0, end=0.5, velocity=90),
            NoteEvent(pitch=67, start=0.5, end=1.0, velocity=85),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            mid = Path(tmp) / "test.mid"
            write_midi_notes(notes, mid, bpm=120.0)
            loaded, bpm = read_midi_notes(mid)
            self.assertAlmostEqual(bpm, 120.0, places=1)
            self.assertEqual([n.pitch for n in loaded], [48, 64, 67])
            self.assertAlmostEqual(loaded[2].start, 0.5, places=2)


class TestKeyAnalysis(unittest.TestCase):
    def test_distinguishes_c_major_from_a_minor(self) -> None:
        # Clear C major progression: C - F - G - C
        c_maj_notes = [
            # Bar 1: C major
            NoteEvent(48, 0.0, 1.0), NoteEvent(60, 0.0, 0.5), NoteEvent(64, 0.5, 1.0), NoteEvent(67, 1.0, 2.0),
            # Bar 2: F major -> G major
            NoteEvent(53, 2.0, 3.0), NoteEvent(65, 2.0, 3.0), NoteEvent(55, 3.0, 4.0), NoteEvent(71, 3.0, 4.0),
            # Bar 3: C major cadence
            NoteEvent(48, 4.0, 6.0), NoteEvent(60, 4.0, 6.0), NoteEvent(64, 4.0, 6.0), NoteEvent(67, 4.0, 6.0),
        ]
        cands, _ev = analyze_key(c_maj_notes)
        self.assertEqual(cands[0].label, "C major")

        # Clear A minor progression with harmonic minor leading tone G# (pitch 68) -> A
        a_min_notes = [
            # Bar 1: Am
            NoteEvent(45, 0.0, 1.5), NoteEvent(57, 0.0, 1.5), NoteEvent(60, 0.0, 0.75), NoteEvent(64, 0.75, 1.5),
            # Bar 2: Dm -> E7 (with G# = 68)
            NoteEvent(50, 1.5, 2.5), NoteEvent(62, 1.5, 2.5), NoteEvent(65, 1.5, 2.5),
            NoteEvent(52, 2.5, 3.5), NoteEvent(64, 2.5, 3.5), NoteEvent(68, 2.5, 3.5), NoteEvent(71, 2.5, 3.5),
            # Bar 3: Am cadence
            NoteEvent(45, 3.5, 5.5), NoteEvent(57, 3.5, 5.5), NoteEvent(60, 3.5, 5.5), NoteEvent(64, 3.5, 5.5),
        ]
        cands_min, _ev_min = analyze_key(a_min_notes)
        self.assertEqual(cands_min[0].label, "A minor")

    def test_pitch_spelling_for_flat_and_minor_keys(self) -> None:
        self.assertEqual(parse_key_spec("F major"), ("F", "major", -1))
        self.assertEqual(parse_key_spec("A minor"), ("A", "minor", 0))
        # Bb4 in F major should be spelled B-flat, not A-sharp
        self.assertEqual(spell_pitch(70, "F", "major"), ("B", -1, 4))
        # G#4 leading tone in A minor should be spelled G-sharp
        self.assertEqual(spell_pitch(68, "A", "minor"), ("G", 1, 4))


class TestHandSplitAndMusicXML(unittest.TestCase):
    def test_dp_hand_separation_splits_bass_and_melody(self) -> None:
        notes = [
            NoteEvent(48, 0.0, 1.0),  # C3 -> left
            NoteEvent(55, 0.0, 1.0),  # G3 -> left
            NoteEvent(64, 0.0, 0.5),  # E4 -> right
            NoteEvent(67, 0.0, 0.5),  # G4 -> right
            NoteEvent(72, 0.5, 1.0),  # C5 -> right
        ]
        assigned = split_hands_dp(notes)
        hands = {n.pitch: n.hand for n in assigned}
        self.assertEqual(hands[48], "left")
        self.assertEqual(hands[55], "left")
        self.assertEqual(hands[64], "right")
        self.assertEqual(hands[67], "right")
        self.assertEqual(hands[72], "right")

    def test_dp_hand_separation_handles_out_of_order_human_onsets(self) -> None:
        # Expressive playing: RH melody (A5=81) struck 12ms before LH bass (A2=45)
        notes = [
            NoteEvent(81, 1.000, 1.800),  # A5 -> must be right
            NoteEvent(45, 1.012, 1.800),  # A2 -> must be left
            NoteEvent(74, 1.018, 1.800),  # D5 -> must be right
            NoteEvent(52, 1.022, 1.800),  # E3 -> must be left
        ]
        assigned = split_hands_dp(notes)
        hands = {n.pitch: n.hand for n in assigned}
        self.assertEqual(hands[45], "left")
        self.assertEqual(hands[52], "left")
        self.assertEqual(hands[74], "right")
        self.assertEqual(hands[81], "right")

    def test_musicxml_has_grand_staff_key_label_and_no_forbidden_markings(self) -> None:
        notes = [
            NoteEvent(45, 0.0, 2.0),  # A2
            NoteEvent(64, 0.0, 1.0),  # E4
            NoteEvent(68, 1.0, 2.0),  # G#4
            NoteEvent(69, 2.0, 4.0),  # A4
            NoteEvent(45, 2.0, 4.0),  # A2
        ]
        beat_grid = BeatGrid(
            beats=[0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0],
            downbeats=[0.0, 2.0, 4.0],
            bpm=120.0,
            meter="4/4",
        )
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = Path(tmp) / "score.musicxml"
            build_grand_staff_musicxml(
                notes=notes,
                beat_grid=beat_grid,
                key_spec="A minor",
                output_path=xml_path,
                title="Test Piece",
            )
            has_forbidden, warnings = inspect_musicxml_compliance(xml_path)
            self.assertFalse(has_forbidden)
            self.assertEqual(warnings, [])

            root = ET.parse(xml_path).getroot()
            self.assertEqual(root.findtext(".//attributes/staves"), "2")
            self.assertEqual(root.findtext(".//attributes/key/fifths"), "0")
            self.assertEqual(root.findtext(".//attributes/key/mode"), "minor")
            words = [el.text for el in root.findall(".//words")]
            self.assertTrue(any("Key: A Minor" in (w or "") for w in words))


class TestEndToEndPipeline(unittest.TestCase):
    def test_synthetic_piano_wav_end_to_end_and_cli(self) -> None:
        # Two-hand C major arpeggio/melody synthesized as WAV
        synth_notes = [
            NoteEvent(48, 0.0, 0.9),  # C3
            NoteEvent(64, 0.0, 0.45),  # E4
            NoteEvent(67, 0.5, 0.95),  # G4
            NoteEvent(55, 1.0, 1.9),  # G3
            NoteEvent(71, 1.0, 1.45),  # B4
            NoteEvent(74, 1.5, 1.95),  # D5
            NoteEvent(48, 2.0, 2.9),  # C3
            NoteEvent(72, 2.0, 2.9),  # C5
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            wav_path = _synth_piano_wav(synth_notes, tmp_dir / "piano.wav")
            out_dir = tmp_dir / "out"

            report = run_full_pipeline(
                input_path=wav_path,
                output_dir=out_dir,
                engine="spectral",
                title="Synthetic Piano Test",
                require_musescore=False,
            )
            self.assertTrue(report.passed)
            self.assertFalse(report.has_forbidden_markings)
            self.assertGreater(report.right_hand_notes + report.left_hand_notes, 0)
            self.assertTrue((out_dir / "probe.json").exists())
            self.assertTrue((out_dir / "analysis.json").exists())
            self.assertTrue((out_dir / "performance.mid").exists())
            self.assertTrue((out_dir / "score.musicxml").exists())
            self.assertTrue((out_dir / "qa_report.json").exists())

            # Verify CLI subcommands via Click CliRunner
            runner = CliRunner()
            cli_out = tmp_dir / "cli_out"
            res = runner.invoke(
                cli_main,
                ["run", str(wav_path), "-o", str(cli_out), "--engine", "spectral", "--key", "C major"],
            )
            self.assertEqual(res.exit_code, 0, msg=res.output)
            self.assertIn("C Major", res.output)


if __name__ == "__main__":
    unittest.main()
