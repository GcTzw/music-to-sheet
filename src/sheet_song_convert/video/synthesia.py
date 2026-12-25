"""Synthesia falling-notes color tracker and dual-hand clustering."""

from __future__ import annotations

import colorsys
import importlib.util
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import median
from typing import Any, Iterator

from PIL import Image

from ..models import save_json
from .keyboard import KeyboardLayout, detect_keyboard_layout, render_keyboard_debug

NAMED_COLOR_HUES: dict[str, float] = {
    "red": 0.0,
    "orange": 30.0,
    "yellow": 60.0,
    "green": 120.0,
    "teal": 165.0,
    "cyan": 185.0,
    "blue": 220.0,
    "indigo": 255.0,
    "purple": 280.0,
    "magenta": 310.0,
    "pink": 335.0,
}


@dataclass
class VideoNoteEvent:
    """Single note event detected from Synthesia falling bars."""

    pitch: int
    start: float
    end: float
    hand: str  # "left" | "right"
    hue: float  # 0..360 degrees
    rgb: tuple[int, int, int] = (0, 0, 0)

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class SynthesiaResult:
    """Complete output of Synthesia video analysis (`video_priors.json`)."""

    video_path: str
    fps: float
    frame_count: int
    layout: dict[str, Any]
    left_hue: float | None
    right_hue: float | None
    event_count: int
    left_count: int
    right_count: int
    debug_image: str | None
    events: list[VideoNoteEvent] = field(default_factory=list)


def parse_color_hue(spec: str | None) -> float | None:
    """Parse a color name ('blue', 'green', ...) or hue degree ('210') into 0..360."""
    if spec is None or not spec.strip():
        return None
    low = spec.strip().lower()
    if low in NAMED_COLOR_HUES:
        return NAMED_COLOR_HUES[low]
    return float(low) % 360.0


def _hue_dist(h1: float, h2: float) -> float:
    d = abs(h1 - h2) % 360.0
    return min(d, 360.0 - d)


def _circular_mean(hues: list[float]) -> float:
    if not hues:
        return 0.0
    sx = sum(math.cos(math.radians(h)) for h in hues)
    sy = sum(math.sin(math.radians(h)) for h in hues)
    angle = math.degrees(math.atan2(sy, sx)) % 360.0
    return round(angle, 2)


def _cluster_two_hand_hues(
    raw_events: list[dict[str, Any]],
    left_hue_override: float | None = None,
    right_hue_override: float | None = None,
) -> tuple[float | None, float | None]:
    """Find two circular hue centroids and map them to (left_hue, right_hue)."""
    if not raw_events:
        return left_hue_override, right_hue_override

    if left_hue_override is not None and right_hue_override is not None:
        return left_hue_override, right_hue_override

    hues = [e["hue"] for e in raw_events]
    if len(hues) == 1:
        return hues[0], hues[0]

    # Pick two farthest hues as initial seeds
    c0 = hues[0]
    c1 = max(hues, key=lambda h: _hue_dist(h, c0))
    if _hue_dist(c0, c1) < 18.0:
        # Monochrome video: fall back to pitch-based split later
        return None, None

    for _ in range(12):
        g0 = [h for h in hues if _hue_dist(h, c0) <= _hue_dist(h, c1)]
        g1 = [h for h in hues if _hue_dist(h, c0) > _hue_dist(h, c1)]
        if not g0 or not g1:
            break
        nc0 = _circular_mean(g0)
        nc1 = _circular_mean(g1)
        if _hue_dist(nc0, c0) < 0.5 and _hue_dist(nc1, c1) < 0.5:
            c0, c1 = nc0, nc1
            break
        c0, c1 = nc0, nc1

    if left_hue_override is not None:
        return left_hue_override, (c1 if _hue_dist(c0, left_hue_override) <= _hue_dist(c1, left_hue_override) else c0)
    if right_hue_override is not None:
        return (c1 if _hue_dist(c0, right_hue_override) <= _hue_dist(c1, right_hue_override) else c0), right_hue_override

    # Assign lower average MIDI pitch cluster to Left Hand, higher to Right Hand
    p0 = [e["pitch"] for e in raw_events if _hue_dist(e["hue"], c0) <= _hue_dist(e["hue"], c1)]
    p1 = [e["pitch"] for e in raw_events if _hue_dist(e["hue"], c0) > _hue_dist(e["hue"], c1)]
    avg0 = sum(p0) / max(1, len(p0))
    avg1 = sum(p1) / max(1, len(p1))
    if avg0 <= avg1:
        return c0, c1
    return c1, c0


def _iter_video_frames(
    video_path: Path,
    max_fps: float = 30.0,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> tuple[float, Iterator[tuple[float, Image.Image]]]:
    """Yield `(timestamp_sec, PIL.Image RGB)` using PyAV (`av`) or OpenCV (`cv2`)."""
    if importlib.util.find_spec("cv2") is not None:
        import cv2

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise RuntimeError(f"OpenCV failed to open video: {video_path}")
        native_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        stride = max(1, int(round(native_fps / max_fps))) if native_fps > max_fps else 1
        eff_fps = native_fps / stride

        def _gen_cv2() -> Iterator[tuple[float, Image.Image]]:
            idx = 0
            try:
                while True:
                    ok, frame_bgr = cap.read()
                    if not ok:
                        break
                    t = idx / native_fps
                    if idx % stride == 0:
                        if start_sec is not None and t < start_sec:
                            idx += 1
                            continue
                        if end_sec is not None and t > end_sec:
                            break
                        frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
                        yield t - (start_sec or 0.0), Image.fromarray(frame_rgb)
                    idx += 1
            finally:
                cap.release()

        return eff_fps, _gen_cv2()

    if importlib.util.find_spec("av") is not None:
        import av

        container = av.open(str(video_path))
        stream = container.streams.video[0]
        native_fps = float(stream.average_rate or 30.0)
        stride = max(1, int(round(native_fps / max_fps))) if native_fps > max_fps else 1
        eff_fps = native_fps / stride

        def _gen_av() -> Iterator[tuple[float, Image.Image]]:
            idx = 0
            try:
                for frame in container.decode(video=0):
                    t = float(frame.pts * stream.time_base) if frame.pts is not None and stream.time_base else idx / native_fps
                    if idx % stride == 0:
                        if start_sec is not None and t < start_sec:
                            idx += 1
                            continue
                        if end_sec is not None and t > end_sec:
                            break
                        yield t - (start_sec or 0.0), frame.to_image().convert("RGB")
                    idx += 1
            finally:
                container.close()

        return eff_fps, _gen_av()

    raise RuntimeError(
        "Synthesia video analysis requires either `opencv-python-headless` (`pip install -e '.[video]'`) "
        "or `av` (PyAV)."
    )


def _sample_key_rgb(img_rgb: Image.Image, cx: float, cy: int, half_w: int = 1) -> tuple[int, int, int]:
    """Average RGB in a small patch centered at (cx, cy)."""
    w, h = img_rgb.size
    ix = max(0, min(w - 1, int(round(cx))))
    iy = max(0, min(h - 1, cy))
    px = img_rgb.load()
    rs = gs = bs = count = 0
    for dy in (-1, 0, 1):
        yy = max(0, min(h - 1, iy + dy))
        for dx in range(-half_w, half_w + 1):
            xx = max(0, min(w - 1, ix + dx))
            r, g, b = px[xx, yy][:3]
            rs += r
            gs += g
            bs += b
            count += 1
    return rs // count, gs // count, bs // count


def analyze_synthesia_video(
    video_path: Path,
    work_dir: Path,
    keyboard_roi: tuple[int, int, int, int] | None = None,
    left_color: str | None = None,
    right_color: str | None = None,
    start_sec: float | None = None,
    end_sec: float | None = None,
    max_fps: float = 30.0,
    min_note_ms: float = 45.0,
) -> SynthesiaResult:
    """Detect 88-key keyboard, track colored falling notes, and save `video_priors.json`."""
    video_path = video_path.resolve()
    work_dir = work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    fps, frame_iter = _iter_video_frames(
        video_path=video_path,
        max_fps=max_fps,
        start_sec=start_sec,
        end_sec=end_sec,
    )

    layout: KeyboardLayout | None = None
    debug_img_path = work_dir / "keyboard_debug.png"
    debug_written = False

    # Per-frame sampled RGB for every pitch
    timestamps: list[float] = []
    per_frame_rgb: list[dict[int, tuple[int, int, int]]] = []

    for ts, img in frame_iter:
        if layout is None:
            layout = detect_keyboard_layout(img, roi=keyboard_roi)
            render_keyboard_debug(img, layout, debug_img_path)
            debug_written = True

        timestamps.append(ts)
        frame_samples: dict[int, tuple[int, int, int]] = {}
        for pitch, cx in layout.key_centers.items():
            hw = max(1, int(layout.key_widths[pitch] * 0.25))
            frame_samples[pitch] = _sample_key_rgb(img, cx, layout.sample_y, half_w=hw)
        per_frame_rgb.append(frame_samples)

    if layout is None or not timestamps:
        raise RuntimeError(f"No video frames could be decoded from {video_path}")

    pitches = sorted(layout.key_centers.keys())

    # Estimate per-key background RGB as median across time (falling notes occupy a minority of frames)
    bg_rgb: dict[int, tuple[int, int, int]] = {}
    for p in pitches:
        rs = [fr[p][0] for fr in per_frame_rgb]
        gs = [fr[p][1] for fr in per_frame_rgb]
        bs = [fr[p][2] for fr in per_frame_rgb]
        bg_rgb[p] = (int(median(rs)), int(median(gs)), int(median(bs)))

    # Detect active frames per pitch (significant color delta + saturation or brightness jump)
    # Also suppress yuv420p chroma bleed onto adjacent semitones (p-1 / p+1)
    active_matrix: dict[int, list[tuple[int, int, int] | None]] = {p: [] for p in pitches}
    for fr in per_frame_rgb:
        frame_scores: dict[int, tuple[float, tuple[int, int, int]]] = {}
        for p in pitches:
            r, g, b = fr[p]
            br, bg, bb = bg_rgb[p]
            dist = math.sqrt((r - br) ** 2 + (g - bg) ** 2 + (b - bb) ** 2)
            _h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            if dist >= 55.0 and (s >= 0.28 or v >= 0.45):
                frame_scores[p] = (dist, (r, g, b))

        for p in pitches:
            if p not in frame_scores:
                active_matrix[p].append(None)
                continue
            dist, rgb = frame_scores[p]
            # Suppress faint bleed from a much stronger immediate semitone neighbor
            left_dist = frame_scores[p - 1][0] if (p - 1) in frame_scores else 0.0
            right_dist = frame_scores[p + 1][0] if (p + 1) in frame_scores else 0.0
            if dist < max(left_dist, right_dist) * 0.65:
                active_matrix[p].append(None)
            else:
                active_matrix[p].append(rgb)

    # Group consecutive active frames into note events (bridging 1-frame flicker gaps)
    min_dur = min_note_ms / 1000.0
    frame_dt = 1.0 / max(1.0, fps)
    raw_events: list[dict[str, Any]] = []

    for p in pitches:
        seq = active_matrix[p]
        n_f = len(seq)
        # Bridge single-frame dropouts
        for i in range(1, n_f - 1):
            if seq[i] is None and seq[i - 1] is not None and seq[i + 1] is not None:
                seq[i] = seq[i - 1]

        i = 0
        while i < n_f:
            if seq[i] is None:
                i += 1
                continue
            j = i
            rgbs: list[tuple[int, int, int]] = []
            while j < n_f and seq[j] is not None:
                rgbs.append(seq[j])  # type: ignore[arg-type]
                j += 1
            t_start = timestamps[i]
            t_end = timestamps[j - 1] + frame_dt
            if (t_end - t_start) >= min_dur:
                mr = int(median([c[0] for c in rgbs]))
                mg = int(median([c[1] for c in rgbs]))
                mb = int(median([c[2] for c in rgbs]))
                h_norm, _s, _v = colorsys.rgb_to_hsv(mr / 255.0, mg / 255.0, mb / 255.0)
                raw_events.append(
                    {
                        "pitch": p,
                        "start": round(t_start, 4),
                        "end": round(t_end, 4),
                        "hue": round(h_norm * 360.0, 2),
                        "rgb": (mr, mg, mb),
                    }
                )
            i = j

    left_hue, right_hue = _cluster_two_hand_hues(
        raw_events,
        left_hue_override=parse_color_hue(left_color),
        right_hue_override=parse_color_hue(right_color),
    )

    events: list[VideoNoteEvent] = []
    for ev in sorted(raw_events, key=lambda x: (x["start"], x["pitch"])):
        if left_hue is not None and right_hue is not None:
            hand = "left" if _hue_dist(ev["hue"], left_hue) <= _hue_dist(ev["hue"], right_hue) else "right"
        else:
            hand = "left" if ev["pitch"] < 60 else "right"
        events.append(
            VideoNoteEvent(
                pitch=ev["pitch"],
                start=ev["start"],
                end=ev["end"],
                hand=hand,
                hue=ev["hue"],
                rgb=ev["rgb"],
            )
        )

    result = SynthesiaResult(
        video_path=str(video_path),
        fps=round(fps, 3),
        frame_count=len(timestamps),
        layout=layout.to_dict(),
        left_hue=left_hue,
        right_hue=right_hue,
        event_count=len(events),
        left_count=sum(1 for e in events if e.hand == "left"),
        right_count=sum(1 for e in events if e.hand == "right"),
        debug_image=str(debug_img_path) if debug_written else None,
        events=events,
    )
    save_json(result, work_dir / "video_priors.json")
    return result
