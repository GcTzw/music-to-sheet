"""Tests for the built-in local Web GUI server, instant re-score, security, and launchers."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sheet_song_convert.midi_io import write_midi_notes
from sheet_song_convert.models import NoteEvent
from sheet_song_convert.web import create_server


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class TestWebGUI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.work_root = Path(self._tmp.name) / "gui_jobs"
        self.server = create_server(host="127.0.0.1", port=0, work_root=self.work_root)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3)
        self._tmp.cleanup()

    def test_gui_serves_html_and_status(self) -> None:
        with urllib.request.urlopen(f"{self.base_url}/", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("music-to-sheet", html)
            self.assertIn("快速微調排版", html)
            self.assertIn("liveScoreCanvas", html)
            self.assertIn("livePianoCanvas", html)
            self.assertIn("playbackRateSelect", html)

        status, body = _http_json(f"{self.base_url}/api/status")
        self.assertEqual(status, 200)
        self.assertIn("version", body)
        self.assertIn("hardware", body)
        self.assertIn("device", body["hardware"])

    def test_gui_upload_run_rescore_and_download(self) -> None:
        # Build a tiny C-major piano MIDI fixture
        midi_path = Path(self._tmp.name) / "demo.mid"
        notes = [
            NoteEvent(pitch=48, start=0.0, end=1.0, velocity=70),
            NoteEvent(pitch=60, start=0.0, end=0.5, velocity=80),
            NoteEvent(pitch=64, start=0.5, end=1.0, velocity=80),
            NoteEvent(pitch=67, start=1.0, end=2.0, velocity=85),
            NoteEvent(pitch=55, start=1.0, end=2.0, velocity=70),
        ]
        write_midi_notes(notes, midi_path, bpm=120.0)
        raw_bytes = midi_path.read_bytes()

        # 1. Upload
        req = urllib.request.Request(
            f"{self.base_url}/api/upload?filename=demo.mid",
            data=raw_bytes,
            headers={"Content-Type": "application/octet-stream"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 201)
            uploaded = json.loads(resp.read().decode("utf-8"))
        job_id = uploaded["job_id"]

        # 2. Full run
        status, _ = _http_json(
            f"{self.base_url}/api/jobs/{job_id}/run",
            method="POST",
            payload={"quantize": 16, "title": "GUI Test Song"},
        )
        self.assertEqual(status, 202)

        job = self._wait_done(job_id)
        self.assertEqual(job["status"], "done", msg=job.get("error"))
        self.assertTrue(job["has_midi"])
        self.assertIsNotNone(job["analysis"])
        self.assertIsNotNone(job["qa_report"])
        self.assertIsNotNone(job.get("timeline_url"))

        # 2.5 Verify score_timeline.json for live playhead
        tl_status, tl = _http_json(f"{self.base_url}{job['timeline_url']}")
        self.assertEqual(tl_status, 200)
        self.assertGreaterEqual(len(tl["measures"]), 1)
        self.assertEqual(len(tl["notes"]), 5)
        for n in tl["notes"]:
            self.assertIn(n["hand"], ("right", "left"))
            self.assertGreater(n["audio_end"], n["audio_start"])
            self.assertIn("diatonic", n)
            self.assertIn("name", n)

        # 3. Download MusicXML
        with urllib.request.urlopen(f"{self.base_url}/api/jobs/{job_id}/files/score.musicxml", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            xml_text = resp.read().decode("utf-8")
            self.assertIn("<score-partwise", xml_text)
            self.assertIn("GUI Test Song", xml_text)

        # 4. Instant re-score (no AI re-run) with forced key & quantize=8
        status, _ = _http_json(
            f"{self.base_url}/api/jobs/{job_id}/rescore",
            method="POST",
            payload={"quantize": 8, "key_override": "G major", "detect_modulations": False, "max_hand_notes": 3},
        )
        self.assertEqual(status, 202)
        rescored = self._wait_done(job_id)
        self.assertEqual(rescored["status"], "done", msg=rescored.get("error"))
        self.assertEqual(rescored["score_stats"]["key_label"], "G Major")

        # Verify timeline updates to match rescored key signature
        _, tl2 = _http_json(f"{self.base_url}{rescored['timeline_url']}")
        self.assertEqual(tl2["measures"][0]["key_label"], "G Major")
        self.assertEqual(tl2["measures"][0]["fifths"], 1)

    def test_gui_blocks_path_traversal(self) -> None:
        for bad_url in [
            f"{self.base_url}/api/jobs/..%2F..%2Fetc/files/passwd",
            f"{self.base_url}/api/jobs/valid_id/files/..%2Fpyproject.toml",
            f"{self.base_url}/api/jobs/valid_id/files/nonexistent.pdf",
        ]:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_url, timeout=5)
            self.assertIn(ctx.exception.code, (400, 404))

    def test_launchers_and_release_checklist_exist(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        checklist = repo_root / "docs" / "RELEASE_CHECKLIST.md"
        bat = repo_root / "start_gui.bat"
        cmd = repo_root / "start_gui.command"

        self.assertTrue(checklist.is_file())
        self.assertTrue(bat.is_file())
        self.assertTrue(cmd.is_file())

        cl_text = checklist.read_text(encoding="utf-8")
        for kw in ("安裝程式", "GUI", "單元", "README.md"):
            self.assertIn(kw, cl_text)
        self.assertIn("sheet_song_convert.cli ui", bat.read_text(encoding="utf-8"))
        self.assertIn("sheet_song_convert.cli ui", cmd.read_text(encoding="utf-8"))

    def _wait_done(self, job_id: str, timeout_sec: float = 15.0) -> dict:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            _, snap = _http_json(f"{self.base_url}/api/jobs/{job_id}")
            if snap["status"] in ("done", "error"):
                return snap
            time.sleep(0.1)
        self.fail(f"Job {job_id} did not finish within {timeout_sec}s")


if __name__ == "__main__":
    unittest.main()
