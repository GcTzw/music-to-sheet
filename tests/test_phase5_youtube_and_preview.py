"""Phase 5 tests: YouTube URL validation/args, MM:SS timecodes, comparison.wav synthesis, and GUI integration."""

from __future__ import annotations

import array
import json
import math
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sheet_song_convert.midi_io import write_midi_notes
from sheet_song_convert.models import NoteEvent
from sheet_song_convert.render.audio_preview import render_comparison_wav
from sheet_song_convert.web import create_server
from sheet_song_convert.youtube import (
    build_yt_dlp_args,
    is_youtube_url,
    parse_timecode_to_seconds,
)


def _write_test_wav(path: Path, duration_sec: float = 1.5, sample_rate: int = 16000) -> None:
    n = int(duration_sec * sample_rate)
    samples = array.array(
        "h",
        [int(12000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate)) for i in range(n)],
    )
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())


class TestPhase5YouTubeAndTimecodes(unittest.TestCase):
    def test_is_youtube_url_accepts_valid_and_rejects_unsafe(self) -> None:
        self.assertTrue(is_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
        self.assertTrue(is_youtube_url("https://youtu.be/dQw4w9WgXcQ?t=15"))
        self.assertTrue(is_youtube_url("https://music.youtube.com/watch?v=abc123"))

        self.assertFalse(is_youtube_url("file:///etc/passwd"))
        self.assertFalse(is_youtube_url("https://evil.example.com/watch?v=1"))
        self.assertFalse(is_youtube_url("C:\\Users\\test\\song.mp3"))
        self.assertFalse(is_youtube_url("/tmp/piano.wav"))

    def test_parse_timecode_to_seconds(self) -> None:
        self.assertIsNone(parse_timecode_to_seconds(None))
        self.assertIsNone(parse_timecode_to_seconds("   "))
        self.assertAlmostEqual(parse_timecode_to_seconds(45), 45.0)
        self.assertAlmostEqual(parse_timecode_to_seconds("12.5"), 12.5)
        self.assertAlmostEqual(parse_timecode_to_seconds("0:15"), 15.0)
        self.assertAlmostEqual(parse_timecode_to_seconds("2:30"), 150.0)
        self.assertAlmostEqual(parse_timecode_to_seconds("1:02:03"), 3723.0)

        with self.assertRaises(ValueError):
            parse_timecode_to_seconds("-5")
        with self.assertRaises(ValueError):
            parse_timecode_to_seconds("1:2:3:4")

    def test_build_yt_dlp_args_formats_and_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            with mock.patch("sheet_song_convert.youtube.find_yt_dlp_command", return_value=["yt-dlp"]):
                cmd_audio = build_yt_dlp_args(
                    url="https://youtu.be/test123",
                    output_dir=out_dir,
                    video_mode="audio-only",
                    cookies_from_browser="chrome",
                )
                self.assertIn("--no-playlist", cmd_audio)
                self.assertIn("--cookies-from-browser", cmd_audio)
                self.assertIn("chrome", cmd_audio)
                self.assertNotIn("--merge-output-format", cmd_audio)
                self.assertEqual(cmd_audio[-2:], ["--", "https://youtu.be/test123"])

                cmd_video = build_yt_dlp_args(
                    url="https://www.youtube.com/watch?v=abc",
                    output_dir=out_dir,
                    video_mode="synthesia",
                )
                self.assertIn("--merge-output-format", cmd_video)
                self.assertIn("mp4", cmd_video)

                with self.assertRaises(ValueError):
                    build_yt_dlp_args(
                        url="https://youtu.be/test123",
                        output_dir=out_dir,
                        cookies_from_browser="chrome;rm -rf /",
                    )


class TestPhase5ComparisonAudioAndGUI(unittest.TestCase):
    def test_render_comparison_wav_with_and_without_original(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            midi_path = tmp_dir / "performance.mid"
            orig_wav = tmp_dir / "audio.wav"
            out_mix = tmp_dir / "comparison_mix.wav"
            out_synth = tmp_dir / "comparison_synth.wav"

            notes = [
                NoteEvent(pitch=60, start=0.0, end=0.5, velocity=85),
                NoteEvent(pitch=64, start=0.5, end=1.0, velocity=85),
                NoteEvent(pitch=67, start=1.0, end=1.5, velocity=90),
            ]
            write_midi_notes(notes, midi_path, bpm=120.0)
            _write_test_wav(orig_wav, duration_sec=1.5, sample_rate=16000)

            res_mix = render_comparison_wav(midi_path=midi_path, output_wav=out_mix, original_wav=orig_wav)
            self.assertEqual(res_mix, out_mix)
            self.assertTrue(out_mix.exists())
            with wave.open(str(out_mix), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 2)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 16000)
                self.assertGreater(wf.getnframes(), 16000)

            res_synth = render_comparison_wav(midi_path=midi_path, output_wav=out_synth, original_wav=None)
            self.assertEqual(res_synth, out_synth)
            self.assertTrue(out_synth.exists())
            with wave.open(str(out_synth), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 2)
                self.assertGreater(wf.getnframes(), 22050)

    def test_gui_rejects_invalid_youtube_url_and_serves_comparison_wav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            server = create_server(host="127.0.0.1", port=0, work_root=Path(tmp) / "gui_jobs")
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                # 1. Invalid URL rejected with 400
                bad_req = urllib.request.Request(
                    f"{base}/api/jobs/youtube",
                    data=json.dumps({"url": "https://not-youtube.example.com/video"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad_req, timeout=5)
                self.assertEqual(ctx.exception.code, 400)

                # 2. Upload MIDI, run pipeline, verify comparison.wav is generated and served
                midi_path = Path(tmp) / "tiny.mid"
                write_midi_notes(
                    [
                        NoteEvent(pitch=60, start=0.0, end=0.5, velocity=80),
                        NoteEvent(pitch=67, start=0.5, end=1.0, velocity=80),
                    ],
                    midi_path,
                    bpm=120.0,
                )
                up_req = urllib.request.Request(
                    f"{base}/api/upload?filename=tiny.mid",
                    data=midi_path.read_bytes(),
                    headers={"Content-Type": "application/octet-stream"},
                    method="POST",
                )
                with urllib.request.urlopen(up_req, timeout=5) as resp:
                    job_id = json.loads(resp.read().decode("utf-8"))["job_id"]

                run_req = urllib.request.Request(
                    f"{base}/api/jobs/{job_id}/run",
                    data=json.dumps({"quantize": 8}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(run_req, timeout=5).read()

                deadline = time.time() + 15.0
                snap = {}
                while time.time() < deadline:
                    with urllib.request.urlopen(f"{base}/api/jobs/{job_id}", timeout=5) as resp:
                        snap = json.loads(resp.read().decode("utf-8"))
                    if snap["status"] in ("done", "error"):
                        break
                    time.sleep(0.1)

                self.assertEqual(snap["status"], "done", msg=snap.get("error"))
                self.assertIsNotNone(snap.get("comparison_wav_url"))
                with urllib.request.urlopen(f"{base}{snap['comparison_wav_url']}", timeout=5) as wav_resp:
                    self.assertEqual(wav_resp.status, 200)
                    wav_bytes = wav_resp.read()
                    self.assertTrue(wav_bytes.startswith(b"RIFF"))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
