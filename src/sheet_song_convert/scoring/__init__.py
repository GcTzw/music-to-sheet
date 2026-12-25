"""Symbolic scoring modules: beat tracking, key analysis, hand separation, and MusicXML generation."""

from .beats import detect_beats, parse_meter
from .hand_split import split_hands_dp
from .key_analysis import KeySegment, analyze_key, detect_key_changes, parse_key_spec, spell_pitch
from .musicxml_builder import build_grand_staff_musicxml
from .rubato import AttackCluster, build_follow_beat_grid, cluster_note_attacks

__all__ = [
    "AttackCluster",
    "KeySegment",
    "analyze_key",
    "build_follow_beat_grid",
    "build_grand_staff_musicxml",
    "cluster_note_attacks",
    "detect_beats",
    "detect_key_changes",
    "parse_key_spec",
    "parse_meter",
    "spell_pitch",
    "split_hands_dp",
]
