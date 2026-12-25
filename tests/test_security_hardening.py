"""Security regression tests for CVE pins, MIDI bounds checks, and memory-safe PyAV seeking."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from sheet_song_convert.midi_io import _read_vlq, read_midi_notes
from sheet_song_convert.probe import probe_media

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestSecurityHardening(unittest.TestCase):
    def test_vlq_rejects_truncated_and_overlong_input(self) -> None:
        with self.assertRaises(ValueError):
            _read_vlq(b"\x80\x80", 0)
        with self.assertRaises(ValueError):
            _read_vlq(b"\x81\x81\x81\x81\x00", 0)

    def test_malformed_midi_raises_value_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.mid"
            # Valid MThd header + truncated track with unterminated VLQ
            bad.write_bytes(b"MThd\x00\x00\x00\x06\x00\x00\x00\x01\x01\xe0MTrk\x00\x00\x00\x05\x80\x80\x80\x80\x80")
            with self.assertRaises(ValueError):
                read_midi_notes(bad)

    def test_pyav_seek_frame_sampling_works_on_mp4(self) -> None:
        from test_phase2_synthesia import _write_synthesia_mp4

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            mp4 = _write_synthesia_mp4(tmp_dir / "seek_test.mp4", [], duration_sec=2.0, fps=15, width=320, height=180)
            work = tmp_dir / "work"
            res = probe_media(mp4, work_dir=work, sample_frames=3)
            self.assertGreaterEqual(len(res.sampled_frames), 1)
            for fp in res.sampled_frames:
                self.assertTrue(Path(fp).exists())

    def test_pyproject_pins_cve_patched_minimums(self) -> None:
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("torch>=2.6.0", pyproject)
        self.assertIn("Pillow>=13.0.0", pyproject)
        self.assertIn("opencv-python-headless>=4.12.0", pyproject)


if __name__ == "__main__":
    unittest.main()
