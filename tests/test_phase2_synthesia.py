"""Unit and end-to-end tests for Phase 2 Synthesia falling-notes video module."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from click.testing import CliRunner
from PIL import Image, ImageDraw

from sheet_song_convert.cli import main as cli_main
from sheet_song_convert.models import NoteEvent
from sheet_song_convert.pipeline import run_full_pipeline
from sheet_song_convert.video.fusion import fuse_audio_and_video
from sheet_song_convert.video.keyboard import (
    BLACK_KEY_PCS,
    detect_keyboard_layout,
    is_synthesia_frame,
    render_keyboard_debug,
)
from sheet_song_convert.video.synthesia import VideoNoteEvent, analyze_synthesia_video


def _draw_synthesia_frame(
    width: int,
    height: int,
    kb_y0: int,
    kb_y1: int,
    active_bars: list[tuple[int, tuple[int, int, int]]],
) -> Image.Image:
    """Render a realistic synthetic 88-key Synthesia frame with dark background and falling bars."""
    img = Image.new("RGB", (width, height), (20, 22, 28))
    draw = ImageDraw.Draw(img)

    # Compute 52 white key positions (MIDI 21..108)
    white_pitches = [p for p in range(21, 109) if (p % 12) not in BLACK_KEY_PCS]
    white_w = width / float(len(white_pitches))
    white_idx = {p: i for i, p in enumerate(white_pitches)}

    # Draw white keys
    for i in range(len(white_pitches)):
        x0 = int(round(i * white_w))
        x1 = int(round((i + 1) * white_w)) - 1
        draw.rectangle([x0, kb_y0, x1, kb_y1], fill=(242, 242, 242), outline=(90, 90, 90))

    # Draw black keys (top 62% of keyboard)
    bk_y1 = kb_y0 + int((kb_y1 - kb_y0) * 0.62)
    bk_half = max(2, int(white_w * 0.30))
    for p in range(21, 109):
        if (p % 12) in BLACK_KEY_PCS:
            bx = int(round((white_idx[p - 1] + 1) * white_w))
            draw.rectangle([bx - bk_half, kb_y0, bx + bk_half, bk_y1], fill=(18, 18, 22))

    # Draw falling note bars arriving at keyboard top edge
    for pitch, color in active_bars:
        if (pitch % 12) not in BLACK_KEY_PCS:
            cx = (white_idx[pitch] + 0.5) * white_w
            half_w = max(2, int(white_w * 0.36))
        else:
            cx = (white_idx[pitch - 1] + 1.0) * white_w
            half_w = max(2, int(white_w * 0.28))
        draw.rectangle([int(cx - half_w), kb_y0 - 70, int(cx + half_w), kb_y0 - 2], fill=color)

    return img


def _write_synthesia_mp4(
    mp4_path: Path,
    events: list[tuple[int, float, float, tuple[int, int, int]]],
    duration_sec: float = 2.4,
    fps: int = 15,
    width: int = 640,
    height: int = 360,
) -> Path:
    """Encode a silent Synthesia MP4 test video using OpenCV (`cv2`) or PyAV (`av`)."""
    kb_y0 = int(height * 0.78)
    kb_y1 = height - 1
    mp4_path.parent.mkdir(parents=True, exist_ok=True)
    total_frames = int(round(duration_sec * fps))

    if importlib.util.find_spec("cv2") is not None:
        import cv2
        import numpy as np

        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(mp4_path), fourcc, float(fps), (width, height))
        try:
            for idx in range(total_frames):
                t = idx / float(fps)
                active = [(p, col) for p, s, e, col in events if s <= t < e]
                pil_img = _draw_synthesia_frame(width, height, kb_y0, kb_y1, active)
                bgr = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
                writer.write(bgr)
        finally:
            writer.release()
        return mp4_path

    if importlib.util.find_spec("av") is not None:
        import av

        container = av.open(str(mp4_path), mode="w")
        stream = container.add_stream("mpeg4", rate=fps)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"

        for idx in range(total_frames):
            t = idx / float(fps)
            active = [(p, col) for p, s, e, col in events if s <= t < e]
            pil_img = _draw_synthesia_frame(width, height, kb_y0, kb_y1, active)
            frame = av.VideoFrame.from_image(pil_img)
            for packet in stream.encode(frame):
                container.mux(packet)

        for packet in stream.encode():
            container.mux(packet)
        container.close()
        return mp4_path

    raise RuntimeError("Either opencv-python-headless (`cv2`) or PyAV (`av`) is required to run MP4 tests.")


class TestKeyboardDetection(unittest.TestCase):
    def test_detects_synthesia_keyboard_and_renders_debug_png(self) -> None:
        img = _draw_synthesia_frame(640, 360, 280, 359, [])
        is_syn, conf = is_synthesia_frame(img)
        self.assertTrue(is_syn, f"Expected Synthesia frame, got conf={conf}")
        self.assertGreaterEqual(conf, 0.7)

        layout = detect_keyboard_layout(img)
        self.assertEqual(len(layout.key_centers), 88)
        self.assertAlmostEqual(layout.roi[0], 280, delta=6)

        with tempfile.TemporaryDirectory() as tmp:
            dbg = render_keyboard_debug(img, layout, Path(tmp) / "keyboard_debug.png")
            self.assertTrue(dbg.exists())
            self.assertGreater(dbg.stat().st_size, 1000)


class TestSynthesiaTrackingAndFusion(unittest.TestCase):
    def test_dual_color_hand_tracking_including_hand_crossing(self) -> None:
        blue_lh = (45, 130, 245)   # Left hand (blue)
        green_rh = (60, 215, 95)   # Right hand (green)

        # Include a hand-crossing note: LH plays E4 (64) > C4 in blue!
        gt_events = [
            (48, 0.2, 0.8, blue_lh),   # C3 LH
            (64, 0.9, 1.5, blue_lh),   # E4 LH (crosses above C4!)
            (67, 0.2, 0.8, green_rh),  # G4 RH
            (72, 0.9, 1.5, green_rh),  # C5 RH
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            mp4 = _write_synthesia_mp4(tmp_dir / "demo_synthesia.mp4", gt_events, duration_sec=2.0)
            work = tmp_dir / "work"

            res = analyze_synthesia_video(mp4, work_dir=work)
            self.assertTrue((work / "video_priors.json").exists())
            self.assertTrue((work / "keyboard_debug.png").exists())
            self.assertEqual(res.event_count, 4)

            by_pitch = {ev.pitch: ev for ev in res.events}
            self.assertEqual(by_pitch[48].hand, "left")
            # Crucial test: E4 (64) is above Middle C, yet colored blue -> must be classified LEFT!
            self.assertEqual(by_pitch[64].hand, "left")
            self.assertEqual(by_pitch[67].hand, "right")
            self.assertEqual(by_pitch[72].hand, "right")

    def test_audio_visual_fusion_assigns_hands_and_filters_noise(self) -> None:
        audio_notes = [
            NoteEvent(pitch=64, start=0.92, end=1.48),  # LH crossing note
            NoteEvent(pitch=72, start=0.90, end=1.50),  # RH melody
            NoteEvent(pitch=84, start=0.91, end=1.10),  # Spurious octave overtone not pressed on screen
        ]
        video_events = [
            VideoNoteEvent(pitch=64, start=0.90, end=1.50, hand="left", hue=215.0),
            VideoNoteEvent(pitch=72, start=0.90, end=1.50, hand="right", hue=130.0),
        ]
        fused, stats = fuse_audio_and_video(audio_notes, video_events, filter_unmatched=True)
        self.assertEqual(stats["fusion_mode"], "audio_visual_fusion")
        self.assertEqual(stats["matched_count"], 2)
        self.assertEqual(stats["filtered_noise_count"], 1)
        self.assertEqual([(n.pitch, n.hand) for n in fused], [(64, "left"), (72, "right")])

    def test_silent_synthesia_mp4_end_to_end_pipeline_and_cli(self) -> None:
        blue_lh = (45, 130, 245)
        green_rh = (60, 215, 95)
        gt_events = [
            (48, 0.2, 0.9, blue_lh),   # C3
            (60, 0.2, 0.6, green_rh),  # C4
            (64, 0.6, 1.0, green_rh),  # E4
            (55, 1.1, 1.8, blue_lh),   # G3
            (67, 1.1, 1.8, green_rh),  # G4
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            mp4 = _write_synthesia_mp4(tmp_dir / "silent_syn.mp4", gt_events, duration_sec=2.1)
            out_dir = tmp_dir / "out"

            # Auto-detects Synthesia and falls back cleanly to visual-only notes for silent MP4
            report = run_full_pipeline(
                input_path=mp4,
                output_dir=out_dir,
                video_mode="auto",
                require_musescore=False,
            )
            self.assertTrue(report.passed)
            self.assertFalse(report.has_forbidden_markings)
            self.assertGreater(report.left_hand_notes, 0)
            self.assertGreater(report.right_hand_notes, 0)
            self.assertTrue((out_dir / "keyboard_debug.png").exists())
            self.assertTrue((out_dir / "video_priors.json").exists())
            self.assertTrue((out_dir / "score.musicxml").exists())

            # Test CLI `synthesia` subcommand
            runner = CliRunner()
            cli_work = tmp_dir / "cli_syn"
            cli_res = runner.invoke(cli_main, ["synthesia", str(mp4), "--work-dir", str(cli_work)])
            self.assertEqual(cli_res.exit_code, 0, msg=cli_res.output)
            self.assertIn("keyboard_debug.png", cli_res.output)


if __name__ == "__main__":
    unittest.main()
