"""Video-assisted piano transcription (Synthesia falling-notes analysis & fusion)."""

from .fusion import fuse_audio_and_video
from .keyboard import (
    KeyboardLayout,
    detect_keyboard_layout,
    is_synthesia_frame,
    parse_roi_string,
    render_keyboard_debug,
)
from .synthesia import SynthesiaResult, VideoNoteEvent, analyze_synthesia_video

__all__ = [
    "KeyboardLayout",
    "SynthesiaResult",
    "VideoNoteEvent",
    "analyze_synthesia_video",
    "detect_keyboard_layout",
    "fuse_audio_and_video",
    "is_synthesia_frame",
    "parse_roi_string",
    "render_keyboard_debug",
]
