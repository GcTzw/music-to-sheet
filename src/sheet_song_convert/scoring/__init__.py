"""Symbolic scoring modules: beat tracking, key analysis, hand separation, and MusicXML generation."""

from .beats import detect_beats, parse_meter
from .hand_split import split_hands_dp
from .key_analysis import analyze_key, parse_key_spec, spell_pitch
from .musicxml_builder import build_grand_staff_musicxml

__all__ = [
    "analyze_key",
    "build_grand_staff_musicxml",
    "detect_beats",
    "parse_key_spec",
    "parse_meter",
    "spell_pitch",
    "split_hands_dp",
]
