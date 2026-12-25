"""Phase 8 tests: Phase-locked rubato ('follow') beat tracking, CLI & Web GUI integration."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sheet_song_convert.cli import main as cli_main
from sheet_song_convert.midi_io import write_midi_notes
from sheet_song_convert.models import BeatGrid, NoteEvent
from sheet_song_convert.scoring.musicxml_builder import build_grand_staff_musicxml, quantize_notes
from sheet_song_convert.scoring.rubato import build_follow_beat_grid, cluster_note_attacks
from sheet_song_convert.web import create_server


def _make_ritardando_notes() -> list[NoteEvent]:
    """16 beats of two-hand C-major chords: 8 beats at 120 BPM, then smooth ritardando to ~75 BPM."""
    intervals = [0.50] * 8 + [0.54, 0.58, 0.63, 0.68, 0.73, 0.77, 0.80, 0.80]
    notes: list[NoteEvent] = []
    t = 0.0
    melody = [60, 62, 64, 65, 67, 65, 64, 62, 60, 64, 67, 72, 71, 69, 67, 60]
    bass = [48, 48, 48, 48, 43, 43, 43, 43, 48, 48, 48, 48, 43, 43, 43, 48]
    for i, dt in enumerate(intervals):
        dur = dt * 0.9
        # Slight 8ms human roll between LH and RH
        notes.append(NoteEvent(pitch=bass[i], start=t, end=t + dur, velocity=78))
        notes.append(NoteEvent(pitch=melody[i], start=t + 0.008, end=t + dur, velocity=86))
        t += dt
    return notes


class TestPhase8RubatoFollow(unittest.TestCase):
    def test_cluster_note_attacks_groups_chords(self) -> None:
        notes = [
            NoteEvent(pitch=48, start=0.0, end=0.5, velocity=80),
            NoteEvent(pitch=60, start=0.012, end=0.5, velocity=85),
            NoteEvent(pitch=64, start=0.020, end=0.5, velocity=85),
            NoteEvent(pitch=67, start=0.50, end=1.0, velocity=85),
        ]
        clusters = cluster_note_attacks(notes, cluster_window_sec=0.038)
        self.assertEqual(len(clusters), 2)
        self.assertEqual(clusters[0].count, 3)
        self.assertTrue(clusters[0].has_bass)
        self.assertEqual(clusters[1].count, 1)

    def test_follow_mode_tracks_ritardando_and_reduces_timing_error(self) -> None:
        notes = _make_ritardando_notes()
        # Fixed 120 BPM metronomic beat grid
        fixed_beats = [round(i * 0.50, 4) for i in range(28)]
        base_grid = BeatGrid(
            beats=fixed_beats,
            downbeats=fixed_beats[::4],
            bpm=120.0,
            meter="4/4",
            pickup_beats=0.0,
            source="onset_tempo",
        )

        follow_grid, rstats = build_follow_beat_grid(notes, base_grid)
        self.assertTrue(rstats["rubato_active"])
        self.assertLess(rstats["local_bpm_min"], 90.0)
        self.assertGreater(rstats["local_bpm_max"], 110.0)
        # Beats must be strictly increasing
        for i in range(len(follow_grid.beats) - 1):
            self.assertGreater(follow_grid.beats[i + 1], follow_grid.beats[i])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            _, stats_fixed = build_grand_staff_musicxml(
                notes=notes,
                beat_grid=base_grid,
                key_spec="C major",
                output_path=tmp_dir / "fixed.musicxml",
                quantize=8,
                grid_mode="fixed",
            )
            _, stats_follow = build_grand_staff_musicxml(
                notes=notes,
                beat_grid=base_grid,
                key_spec="C major",
                output_path=tmp_dir / "follow.musicxml",
                quantize=8,
                grid_mode="follow",
            )

            self.assertEqual(stats_fixed["grid_mode"], "fixed")
            self.assertEqual(stats_follow["grid_mode"], "follow")
            # Follow mode should achieve significantly lower onset snap error under ritardando
            self.assertLess(stats_follow["mean_timing_error_ms"], stats_fixed["mean_timing_error_ms"])
            # 16 beats of 4/4 should remain exactly 4 clean measures under follow mode
            self.assertEqual(stats_follow["measure_count"], 4)

            # Verify every melody beat landed on a clean quarter beat (tick % 12 == 0)
            q_follow = quantize_notes(notes, follow_grid, quantize_grid=8)
            rh_ticks = [q.start_tick for q in q_follow if q.pitch >= 60]
            on_beat_ratio = sum(1 for tk in rh_ticks if tk % 12 == 0) / max(1, len(rh_ticks))
            self.assertGreaterEqual(on_beat_ratio, 0.90)

    def test_follow_mode_preserves_steady_metronomic_piece(self) -> None:
        notes = [
            NoteEvent(pitch=60 + (i % 5), start=i * 0.5, end=(i + 1) * 0.5 - 0.04, velocity=80)
            for i in range(16)
        ]
        fixed_beats = [i * 0.5 for i in range(20)]
        base_grid = BeatGrid(beats=fixed_beats, downbeats=fixed_beats[::4], bpm=120.0, meter="4/4")

        with tempfile.TemporaryDirectory() as tmp:
            _, stats = build_grand_staff_musicxml(
                notes=notes,
                beat_grid=base_grid,
                key_spec="C major",
                output_path=Path(tmp) / "steady.musicxml",
                quantize=16,
                grid_mode="follow",
            )
            self.assertLess(stats["mean_timing_error_ms"], 10.0)
            self.assertAlmostEqual(stats["bpm"], 120.0, delta=3.0)

    def test_cli_and_gui_rescore_support_grid_mode_follow(self) -> None:
        notes = _make_ritardando_notes()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            midi_path = tmp_dir / "rubato.mid"
            write_midi_notes(notes, midi_path, bpm=120.0)

            # 1. CLI test
            runner = CliRunner()
            out_dir = tmp_dir / "cli_out"
            res = runner.invoke(
                cli_main,
                ["run", str(midi_path), "-o", str(out_dir), "--quantize", "8", "--grid-mode", "follow"],
            )
            self.assertEqual(res.exit_code, 0, msg=res.output)
            score_stats = json.loads((out_dir / "score_stats.json").read_text(encoding="utf-8"))
            self.assertEqual(score_stats["grid_mode"], "follow")
            self.assertTrue(score_stats["rubato_active"])

            # 2. Web GUI instant re-score switching fixed -> follow
            server = create_server(host="127.0.0.1", port=0, work_root=tmp_dir / "gui_jobs")
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                up_req = urllib.request.Request(
                    f"{base}/api/upload?filename=rubato.mid",
                    data=midi_path.read_bytes(),
                    headers={"Content-Type": "application/octet-stream"},
                    method="POST",
                )
                with urllib.request.urlopen(up_req, timeout=5) as resp:
                    job_id = json.loads(resp.read().decode("utf-8"))["job_id"]

                run_req = urllib.request.Request(
                    f"{base}/api/jobs/{job_id}/run",
                    data=json.dumps({"quantize": 8, "grid_mode": "fixed"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(run_req, timeout=5).read()
                self._wait_job(base, job_id)

                rs_req = urllib.request.Request(
                    f"{base}/api/jobs/{job_id}/rescore",
                    data=json.dumps({"quantize": 8, "grid_mode": "follow"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(rs_req, timeout=5).read()
                snap = self._wait_job(base, job_id)
                self.assertEqual(snap["status"], "done", msg=snap.get("error"))
                self.assertEqual(snap["score_stats"]["grid_mode"], "follow")
                self.assertTrue(snap["score_stats"]["rubato_active"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def _wait_job(self, base: str, job_id: str, timeout_sec: float = 15.0) -> dict:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            with urllib.request.urlopen(f"{base}/api/jobs/{job_id}", timeout=5) as resp:
                snap = json.loads(resp.read().decode("utf-8"))
            if snap["status"] in ("done", "error"):
                return snap
            time.sleep(0.1)
        self.fail("GUI job timed out")


if __name__ == "__main__":
    unittest.main()
