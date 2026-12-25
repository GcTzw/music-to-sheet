"""Pure-Python Standard MIDI File (SMF) reader and writer.

Supports Type 0 and Type 1 MIDI files with tempo maps, avoiding heavy external
dependencies for core symbolic processing while remaining compatible with
MIDI files produced by Transkun, Basic Pitch, and DAWs.
"""

from __future__ import annotations

import struct
from pathlib import Path

from .models import NoteEvent


def _read_vlq(data: bytes, offset: int) -> tuple[int, int]:
    """Read a MIDI Variable-Length Quantity (1..4 bytes) with strict bounds checking."""
    value = 0
    for _ in range(4):
        if offset >= len(data):
            raise ValueError("Truncated MIDI variable-length quantity")
        byte = data[offset]
        offset += 1
        value = (value << 7) | (byte & 0x7F)
        if not (byte & 0x80):
            return value, offset
    raise ValueError("Malformed MIDI variable-length quantity exceeds 4 bytes")


def _write_vlq(value: int) -> bytes:
    if value < 0:
        value = 0
    chunks = [value & 0x7F]
    value >>= 7
    while value:
        chunks.append((value & 0x7F) | 0x80)
        value >>= 7
    return bytes(reversed(chunks))


def read_midi_notes(midi_path: Path) -> tuple[list[NoteEvent], float]:
    """Read piano note events (seconds) and estimated initial BPM from a MIDI file."""
    data = midi_path.read_bytes()
    if len(data) < 14 or data[:4] != b"MThd":
        raise ValueError(f"Invalid MIDI header in {midi_path}")

    header_len = struct.unpack(">I", data[4:8])[0]
    _fmt, num_tracks, division = struct.unpack(">HHH", data[8:14])
    if division & 0x8000:
        raise ValueError("SMPTE MIDI time division is not supported")
    ticks_per_beat = division

    offset = 8 + header_len
    tempo_events: list[tuple[int, int]] = [(0, 500_000)]  # (tick, us_per_beat)
    raw_notes: list[tuple[int, int, int, int, int]] = []  # (start_tick, end_tick, pitch, vel, track_idx)

    for track_idx in range(num_tracks):
        if offset + 8 > len(data) or data[offset : offset + 4] != b"MTrk":
            break
        track_len = struct.unpack(">I", data[offset + 4 : offset + 8])[0]
        track_start = offset + 8
        track_end = min(len(data), track_start + track_len)
        pos = track_start
        abs_tick = 0
        running_status = 0
        active: dict[tuple[int, int], list[tuple[int, int]]] = {}

        while pos < track_end:
            delta, pos = _read_vlq(data, pos)
            abs_tick += delta
            if pos >= track_end:
                break

            status = data[pos]
            if status < 0x80:
                status = running_status
            else:
                pos += 1
                if status < 0xF0:
                    running_status = status

            if status == 0xFF:
                if pos >= track_end:
                    break
                meta_type = data[pos]
                pos += 1
                length, pos = _read_vlq(data, pos)
                meta_data = data[pos : pos + length]
                pos += length
                if meta_type == 0x51 and len(meta_data) == 3:
                    us_per_beat = (meta_data[0] << 16) | (meta_data[1] << 8) | meta_data[2]
                    tempo_events.append((abs_tick, us_per_beat))
                elif meta_type == 0x2F:
                    break
            elif status in (0xF0, 0xF7):
                length, pos = _read_vlq(data, pos)
                pos += length
            else:
                msg_type = status & 0xF0
                channel = status & 0x0F
                if msg_type in (0xC0, 0xD0):
                    pos += 1
                elif msg_type in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                    if pos + 2 > track_end:
                        break
                    d1, d2 = data[pos], data[pos + 1]
                    pos += 2
                    if msg_type == 0x90 and d2 > 0:
                        active.setdefault((channel, d1), []).append((abs_tick, d2))
                    elif msg_type == 0x80 or (msg_type == 0x90 and d2 == 0):
                        stack = active.get((channel, d1))
                        if stack:
                            start_tick, vel = stack.pop(0)
                            if abs_tick > start_tick:
                                raw_notes.append((start_tick, abs_tick, d1, vel, track_idx))
                else:
                    break

        # Close any dangling notes
        for (_ch, pitch), stack in active.items():
            for start_tick, vel in stack:
                end_tick = max(abs_tick, start_tick + ticks_per_beat // 2)
                raw_notes.append((start_tick, end_tick, pitch, vel, track_idx))

        offset = track_end

    # Sort and deduplicate tempo map
    tempo_events.sort(key=lambda item: item[0])
    merged_tempo: list[tuple[int, int]] = []
    for tick, us in tempo_events:
        if merged_tempo and merged_tempo[-1][0] == tick:
            merged_tempo[-1] = (tick, us)
        else:
            merged_tempo.append((tick, us))

    # Build cumulative seconds at each tempo change
    tempo_segments: list[tuple[int, float, int]] = []  # (tick, sec_at_tick, us_per_beat)
    cur_tick = 0
    cur_sec = 0.0
    cur_us = merged_tempo[0][1]
    tempo_segments.append((0, 0.0, cur_us))
    for tick, us in merged_tempo[1:]:
        cur_sec += ((tick - cur_tick) / ticks_per_beat) * (cur_us / 1_000_000.0)
        cur_tick = tick
        cur_us = us
        tempo_segments.append((cur_tick, cur_sec, cur_us))

    def tick_to_sec(t: int) -> float:
        seg_tick, seg_sec, seg_us = tempo_segments[0]
        for st, ss, su in tempo_segments:
            if st <= t:
                seg_tick, seg_sec, seg_us = st, ss, su
            else:
                break
        return seg_sec + ((t - seg_tick) / ticks_per_beat) * (seg_us / 1_000_000.0)

    notes: list[NoteEvent] = []
    for start_tick, end_tick, pitch, vel, _track_idx in raw_notes:
        if 21 <= pitch <= 108:
            start_s = tick_to_sec(start_tick)
            end_s = tick_to_sec(end_tick)
            if end_s > start_s:
                notes.append(NoteEvent(pitch=pitch, start=start_s, end=end_s, velocity=vel))

    notes.sort(key=lambda n: (n.start, n.pitch))
    initial_bpm = round(60_000_000.0 / merged_tempo[0][1], 2)
    return notes, initial_bpm


def write_midi_notes(
    notes: list[NoteEvent],
    output_path: Path,
    bpm: float = 120.0,
    ticks_per_beat: int = 480,
) -> Path:
    """Write a list of NoteEvent objects to a standard Type 0 MIDI file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    us_per_beat = int(round(60_000_000.0 / max(20.0, bpm)))

    def sec_to_tick(sec: float) -> int:
        return max(0, int(round(sec * (bpm / 60.0) * ticks_per_beat)))

    events: list[tuple[int, int, bytes]] = []
    # Tempo meta event at tick 0
    events.append((0, 0, b"\xFF\x51\x03" + us_per_beat.to_bytes(3, "big")))
    # Acoustic Grand Piano program change on channel 0
    events.append((0, 1, bytes([0xC0, 0])))

    for note in notes:
        pitch = max(21, min(108, int(note.pitch)))
        vel = max(1, min(127, int(note.velocity)))
        s_tick = sec_to_tick(note.start)
        e_tick = max(s_tick + 1, sec_to_tick(note.end))
        events.append((s_tick, 3, bytes([0x90, pitch, vel])))
        events.append((e_tick, 2, bytes([0x80, pitch, 0])))

    events.sort(key=lambda item: (item[0], item[1]))

    track_bytes = bytearray()
    last_tick = 0
    for tick, _order, payload in events:
        delta = tick - last_tick
        last_tick = tick
        track_bytes.extend(_write_vlq(delta))
        track_bytes.extend(payload)

    # End of track
    track_bytes.extend(_write_vlq(0))
    track_bytes.extend(b"\xFF\x2F\x00")

    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, ticks_per_beat)
    track = b"MTrk" + struct.pack(">I", len(track_bytes)) + bytes(track_bytes)
    output_path.write_bytes(header + track)
    return output_path
