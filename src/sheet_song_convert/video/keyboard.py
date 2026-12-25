"""88-key piano keyboard geometry detection and debug overlay for Synthesia videos."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

# Pitch classes that are black keys (C#, D#, F#, G#, A#)
BLACK_KEY_PCS = {1, 3, 6, 8, 10}


@dataclass
class KeyboardLayout:
    """Detected piano keyboard geometry mapping MIDI pitches to horizontal pixel coordinates."""

    roi: tuple[int, int, int, int]  # (y_top, y_bottom, x_left, x_right)
    sample_y: int  # Y coordinate just above keyboard where falling notes arrive
    start_midi: int  # default 21 (A0)
    end_midi: int  # default 108 (C8)
    key_centers: dict[int, float]  # midi_pitch -> x center pixel
    key_widths: dict[int, float]  # midi_pitch -> sampling width in pixels
    is_white_key: dict[int, bool]  # midi_pitch -> True if white key
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "roi": list(self.roi),
            "sample_y": self.sample_y,
            "start_midi": self.start_midi,
            "end_midi": self.end_midi,
            "key_count": len(self.key_centers),
            "confidence": round(self.confidence, 3),
        }


def parse_roi_string(roi_str: str) -> tuple[int, int, int, int]:
    """Parse 'y_top,y_bottom,x_left,x_right' into a 4-int tuple."""
    parts = [int(p.strip()) for p in roi_str.split(",")]
    if len(parts) != 4:
        raise ValueError(f"Invalid --keyboard-roi '{roi_str}'. Expected 'y_top,y_bottom,x_left,x_right'.")
    y0, y1, x0, x1 = parts
    if y1 <= y0 or x1 <= x0:
        raise ValueError(f"Invalid --keyboard-roi bounds: {parts}")
    return y0, y1, x0, x1


def _row_white_stats(img_rgb: Image.Image, y: int, x0: int, x1: int) -> tuple[float, int]:
    """Return (white_pixel_ratio, dark_to_bright_transitions) along horizontal scanline y."""
    width = max(1, x1 - x0)
    step = max(1, width // 320)
    white_count = 0
    total = 0
    transitions = 0
    prev_bright: bool | None = None

    px = img_rgb.load()
    for x in range(x0, x1, step):
        r, g, b = px[x, y][:3]
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        sat = (max(r, g, b) - min(r, g, b)) / max(1, max(r, g, b))
        is_white = lum >= 165.0 and sat <= 0.35
        is_bright = lum >= 120.0
        if is_white:
            white_count += 1
        if prev_bright is not None and is_bright != prev_bright:
            transitions += 1
        prev_bright = is_bright
        total += 1

    return white_count / max(1, total), transitions


def _detect_keyboard_roi(img_rgb: Image.Image) -> tuple[tuple[int, int, int, int], float]:
    """Locate the bottom piano keyboard band (y_top, y_bottom, x_left, x_right) and confidence."""
    w, h = img_rgb.size
    search_y0 = int(h * 0.50)

    # 1. Find rows belonging to the keyboard (high white ratio + alternating dark/white keys)
    row_scores: list[tuple[int, float, int]] = []
    for y in range(search_y0, h):
        white_ratio, transitions = _row_white_stats(img_rgb, y, 0, w)
        row_scores.append((y, white_ratio, transitions))

    # A valid keyboard row either sits in the upper half (black+white keys: white_ratio 0.35..0.85,
    # transitions >= 24) or lower half (white keys only: white_ratio >= 0.70)
    kb_rows = [
        y
        for y, wr, tr in row_scores
        if (wr >= 0.32 and tr >= 20) or (wr >= 0.72)
    ]
    if not kb_rows:
        # Fallback: bottom 18% of frame
        return (int(h * 0.82), h - 1, 0, w - 1), 0.15

    # Find longest contiguous vertical band of keyboard rows (allowing small 2px gaps)
    best_start = kb_rows[0]
    best_end = kb_rows[0]
    cur_start = kb_rows[0]
    cur_end = kb_rows[0]
    for y in kb_rows[1:]:
        if y - cur_end <= 3:
            cur_end = y
        else:
            if (cur_end - cur_start) > (best_end - best_start):
                best_start, best_end = cur_start, cur_end
            cur_start = y
            cur_end = y
    if (cur_end - cur_start) > (best_end - best_start):
        best_start, best_end = cur_start, cur_end

    y_top, y_bottom = best_start, best_end
    band_h = max(1, y_bottom - y_top)

    # 2. Trim left/right dark margins using lower white-key portion of the band
    probe_y = min(h - 1, y_top + int(band_h * 0.78))
    px = img_rgb.load()
    x_left = 0
    for x in range(w):
        r, g, b = px[x, probe_y][:3]
        if (0.299 * r + 0.587 * g + 0.114 * b) >= 140.0:
            x_left = x
            break
    x_right = w - 1
    for x in range(w - 1, -1, -1):
        r, g, b = px[x, probe_y][:3]
        if (0.299 * r + 0.587 * g + 0.114 * b) >= 140.0:
            x_right = x
            break
    if x_right - x_left < int(w * 0.4):
        x_left, x_right = 0, w - 1

    # 3. Compute confidence from upper-band black/white key transitions
    upper_y = min(h - 1, y_top + int(band_h * 0.30))
    upper_wr, upper_tr = _row_white_stats(img_rgb, upper_y, x_left, x_right)
    lower_wr, _lower_tr = _row_white_stats(img_rgb, probe_y, x_left, x_right)

    conf = 0.0
    if band_h >= max(16, int(h * 0.06)):
        conf += 0.30
    if 0.25 <= upper_wr <= 0.85 and upper_tr >= 28:
        conf += 0.40
    elif upper_tr >= 16:
        conf += 0.20
    if lower_wr >= 0.65:
        conf += 0.30

    return (y_top, y_bottom, x_left, x_right), min(1.0, conf)


def is_synthesia_frame(frame: Image.Image | Path, threshold: float = 0.65) -> tuple[bool, float]:
    """Heuristically determine whether a video frame looks like a Synthesia keyboard layout."""
    img = Image.open(frame).convert("RGB") if isinstance(frame, Path) else frame.convert("RGB")
    _roi, conf = _detect_keyboard_roi(img)
    return conf >= threshold, round(conf, 3)


def detect_keyboard_layout(
    frame: Image.Image | Path,
    roi: tuple[int, int, int, int] | None = None,
    start_midi: int = 21,
    end_midi: int = 108,
) -> KeyboardLayout:
    """Build pixel-to-MIDI mapping for an 88-key (or custom range) Synthesia piano keyboard."""
    img = Image.open(frame).convert("RGB") if isinstance(frame, Path) else frame.convert("RGB")
    w, h = img.size

    if roi is None:
        detected_roi, conf = _detect_keyboard_roi(img)
    else:
        detected_roi, conf = roi, 1.0

    y_top, y_bottom, x_left, x_right = detected_roi
    y_top = max(0, min(h - 2, y_top))
    y_bottom = max(y_top + 1, min(h - 1, y_bottom))
    x_left = max(0, min(w - 2, x_left))
    x_right = max(x_left + 1, min(w - 1, x_right))

    pitches = list(range(start_midi, end_midi + 1))
    white_pitches = [p for p in pitches if (p % 12) not in BLACK_KEY_PCS]
    num_white = len(white_pitches)
    kb_width = float(x_right - x_left + 1)
    white_w = kb_width / max(1, num_white)

    white_index = {p: idx for idx, p in enumerate(white_pitches)}
    key_centers: dict[int, float] = {}
    key_widths: dict[int, float] = {}
    is_white_key: dict[int, bool] = {}

    for p in pitches:
        pc = p % 12
        if pc not in BLACK_KEY_PCS:
            idx = white_index[p]
            center = x_left + (idx + 0.5) * white_w
            key_centers[p] = round(center, 2)
            key_widths[p] = round(max(2.0, white_w * 0.45), 2)
            is_white_key[p] = True
        else:
            # Black key sits near the boundary between the preceding and following white keys
            prev_white = p - 1
            if prev_white in white_index:
                boundary_x = x_left + (white_index[prev_white] + 1.0) * white_w
            else:
                boundary_x = x_left + 0.5 * white_w
            key_centers[p] = round(boundary_x, 2)
            key_widths[p] = round(max(2.0, white_w * 0.35), 2)
            is_white_key[p] = False

    # Sample falling bars just above the keyboard top edge
    sample_y = max(2, y_top - max(6, int((y_bottom - y_top) * 0.12)))

    return KeyboardLayout(
        roi=(y_top, y_bottom, x_left, x_right),
        sample_y=sample_y,
        start_midi=start_midi,
        end_midi=end_midi,
        key_centers=key_centers,
        key_widths=key_widths,
        is_white_key=is_white_key,
        confidence=conf,
    )


def render_keyboard_debug(
    frame: Image.Image | Path,
    layout: KeyboardLayout,
    output_path: Path,
) -> Path:
    """Draw keyboard ROI, sampling line, and C-octave markers onto `keyboard_debug.png`."""
    img = (Image.open(frame) if isinstance(frame, Path) else frame).convert("RGB").copy()
    draw = ImageDraw.Draw(img)
    y0, y1, x0, x1 = layout.roi

    # Draw keyboard ROI rectangle (red)
    draw.rectangle([x0, y0, x1, y1], outline=(255, 60, 60), width=2)
    # Draw falling-note sampling line (yellow)
    draw.line([(x0, layout.sample_y), (x1, layout.sample_y)], fill=(255, 220, 40), width=2)

    # Draw key center ticks and label every C note (C1..C8)
    for pitch, cx in layout.key_centers.items():
        ix = int(round(cx))
        is_white = layout.is_white_key[pitch]
        color = (0, 220, 255) if is_white else (255, 120, 255)
        tick_y = y0 + (int((y1 - y0) * 0.72) if is_white else int((y1 - y0) * 0.35))
        draw.line([(ix, layout.sample_y - 3), (ix, layout.sample_y + 3)], fill=color, width=1)
        draw.ellipse([ix - 2, tick_y - 2, ix + 2, tick_y + 2], fill=color)
        if pitch % 12 == 0:
            octave = (pitch // 12) - 1
            draw.text((max(0, ix - 6), max(0, layout.sample_y - 16)), f"C{octave}", fill=(255, 255, 255))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path)
    return output_path
