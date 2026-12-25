"""Media inspection, hardware detection, and video frame sampling."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

from .models import ProbeResult, save_json

MIDI_EXTENSIONS = {".mid", ".midi"}
AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}


def find_musescore_binary() -> str | None:
    """Locate an installed MuseScore executable on PATH or standard macOS/Windows app paths."""
    for name in (
        "musescore4",
        "MuseScore4",
        "musescore3",
        "MuseScore3",
        "mscore4",
        "mscore3",
        "musescore",
        "mscore",
    ):
        found = shutil.which(name)
        if found:
            return found
    for candidate in (
        "/Applications/MuseScore 4.app/Contents/MacOS/mscore",
        "/Applications/MuseScore 3.app/Contents/MacOS/mscore",
        r"C:\Program Files\MuseScore 4\bin\MuseScore4.exe",
        r"C:\Program Files\MuseScore 3\bin\MuseScore3.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def detect_hardware() -> dict[str, Any]:
    """Inspect GPU/CPU and optional tool availability without heavy imports."""
    has_cuda = False
    has_mps = False
    gpu_name: str | None = None

    if importlib.util.find_spec("torch") is not None:
        try:
            import torch

            has_cuda = bool(torch.cuda.is_available())
            if has_cuda:
                gpu_name = torch.cuda.get_device_name(0)
            has_mps = bool(getattr(torch.backends, "mps", None) and torch.backends.mps.is_available())
        except Exception:
            pass

    ffmpeg_bin = shutil.which("ffmpeg")
    musescore_bin = find_musescore_binary()
    has_transkun = importlib.util.find_spec("transkun") is not None or shutil.which("transkun") is not None
    has_yt_dlp = importlib.util.find_spec("yt_dlp") is not None or shutil.which("yt-dlp") is not None
    has_ort = importlib.util.find_spec("onnxruntime") is not None
    has_bp_pkg = importlib.util.find_spec("basic_pitch") is not None
    has_bp_onnx = has_bp_pkg and has_ort
    has_basic_pitch = has_bp_onnx or (has_bp_pkg and importlib.util.find_spec("tensorflow") is not None)

    return {
        "device": "cuda" if has_cuda else ("mps" if has_mps else "cpu"),
        "has_cuda": has_cuda,
        "has_mps": has_mps,
        "gpu_name": gpu_name,
        "ffmpeg": ffmpeg_bin,
        "ffprobe": shutil.which("ffprobe"),
        "musescore": musescore_bin,
        "xvfb_run": shutil.which("xvfb-run"),
        "has_ffmpeg": bool(ffmpeg_bin),
        "has_musescore": bool(musescore_bin),
        "has_transkun": has_transkun,
        "has_basic_pitch": has_basic_pitch,
        "has_basic_pitch_onnx": has_bp_onnx,
        "has_yt_dlp": has_yt_dlp,
        "backends": {
            "transkun": has_transkun,
            "basic_pitch": has_basic_pitch,
            "basic_pitch_onnx": has_bp_onnx,
            "onnxruntime": has_ort,
            "beat_this": importlib.util.find_spec("beat_this") is not None,
        },
    }


def _parse_fps(rate_str: str | None) -> float | None:
    if not rate_str or rate_str in ("0/0", "N/A"):
        return None
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            den_f = float(den)
            return round(float(num) / den_f, 3) if den_f else None
        except ValueError:
            return None
    try:
        return round(float(rate_str), 3)
    except ValueError:
        return None


def _probe_with_ffprobe(input_path: Path) -> dict[str, Any] | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    resolved = input_path.resolve()
    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(resolved),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    stdout = proc.stdout or ""
    if proc.returncode != 0 or not stdout.strip():
        return None
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        return None


def _sample_video_frames(
    input_path: Path,
    frames_dir: Path,
    duration_sec: float | None,
    num_frames: int = 4,
) -> list[str]:
    input_resolved = input_path.resolve()
    frames_dir = frames_dir.resolve()
    frames_dir.mkdir(parents=True, exist_ok=True)
    dur = duration_sec if duration_sec and duration_sec > 1.0 else 10.0
    timestamps = [dur * frac for frac in (0.15, 0.38, 0.62, 0.82)][:num_frames]
    sampled: list[str] = []

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        for idx, ts in enumerate(timestamps, start=1):
            out_png = (frames_dir / f"frame_{idx:02d}.png").resolve()
            cmd = [
                ffmpeg,
                "-y",
                "-ss",
                f"{ts:.2f}",
                "-i",
                str(input_resolved),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(out_png),
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                check=False,
            )
            if proc.returncode == 0 and out_png.exists():
                sampled.append(str(out_png))
        return sampled

    if importlib.util.find_spec("av") is not None:
        import av

        container = av.open(str(input_resolved))
        try:
            if not container.streams.video:
                return []
            stream = container.streams.video[0]
            for idx, ts in enumerate(timestamps, start=1):
                out_png = (frames_dir / f"frame_{idx:02d}.png").resolve()
                try:
                    # Seek directly to target timestamp to avoid loading all frames into RAM (CWE-400)
                    target_pts = int(ts * av.time_base)
                    container.seek(target_pts, any_frame=False, backward=True)
                    for frame in container.decode(stream):
                        frame.to_image().convert("RGB").save(out_png)
                        sampled.append(str(out_png))
                        break
                except Exception:
                    continue
        finally:
            container.close()
    return sampled


def probe_media(input_path: Path, work_dir: Path | None = None, sample_frames: int = 4) -> ProbeResult:
    """Inspect audio/video/MIDI input and save `probe.json` when work_dir is provided."""
    input_path = input_path.resolve()
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    hardware = detect_hardware()
    recommended_profile = "accurate" if hardware["device"] in ("cuda", "mps") else (
        "cpu-fast" if hardware["backends"]["basic_pitch"] else "accurate"
    )

    ext = input_path.suffix.lower()
    if ext in MIDI_EXTENSIONS:
        from .midi_io import read_midi_notes

        notes, _bpm = read_midi_notes(input_path)
        end_sec = max((n.end for n in notes), default=0.0)
        result = ProbeResult(
            input_path=str(input_path),
            input_type="midi",
            duration_sec=round(float(end_sec), 3),
            has_audio=False,
            has_video=False,
            sample_rate=None,
            channels=None,
            video_width=None,
            video_height=None,
            fps=None,
            sampled_frames=[],
            hardware=hardware,
            recommended_profile=recommended_profile,
        )
        if work_dir is not None:
            save_json(result, work_dir / "probe.json")
        return result

    ff_info = _probe_with_ffprobe(input_path)
    duration_sec: float | None = None
    has_audio = False
    has_video = False
    sample_rate: int | None = None
    channels: int | None = None
    video_width: int | None = None
    video_height: int | None = None
    fps: float | None = None

    if ff_info:
        fmt = ff_info.get("format", {})
        if fmt.get("duration"):
            try:
                duration_sec = round(float(fmt["duration"]), 3)
            except ValueError:
                pass
        for stream in ff_info.get("streams", []):
            codec_type = stream.get("codec_type")
            if codec_type == "audio" and not has_audio:
                has_audio = True
                if stream.get("sample_rate"):
                    sample_rate = int(stream["sample_rate"])
                if stream.get("channels"):
                    channels = int(stream["channels"])
            elif codec_type == "video" and not has_video:
                # Ignore embedded album cover images
                disp = stream.get("disposition", {})
                if disp.get("attached_pic"):
                    continue
                has_video = True
                video_width = stream.get("width")
                video_height = stream.get("height")
                fps = _parse_fps(stream.get("avg_frame_rate") or stream.get("r_frame_rate"))
    elif ext == ".wav":
        with wave.open(str(input_path), "rb") as wf:
            has_audio = True
            sample_rate = wf.getframerate()
            channels = wf.getnchannels()
            duration_sec = round(wf.getnframes() / float(sample_rate), 3)
    elif importlib.util.find_spec("av") is not None:
        import av

        container = av.open(str(input_path))
        try:
            if container.duration:
                duration_sec = round(float(container.duration) / float(av.time_base), 3)
            if container.streams.audio:
                a_stream = container.streams.audio[0]
                has_audio = True
                sample_rate = int(a_stream.rate) if a_stream.rate else None
                channels = int(a_stream.channels) if getattr(a_stream, "channels", None) else None
            for v_stream in container.streams.video:
                # Ignore embedded album cover art in MP3/M4A
                attached_flag = getattr(getattr(av, "stream", None), "Disposition", None)
                if attached_flag is not None and (v_stream.disposition & attached_flag.attached_pic):
                    continue
                if ext in AUDIO_EXTENSIONS and v_stream.frames in (0, 1):
                    continue
                has_video = True
                video_width = v_stream.width
                video_height = v_stream.height
                fps = round(float(v_stream.average_rate), 3) if v_stream.average_rate else None
                break
        finally:
            container.close()
    else:
        has_video = ext in VIDEO_EXTENSIONS
        has_audio = ext in AUDIO_EXTENSIONS or has_video

    input_type = "video" if has_video else "audio"
    sampled_frames: list[str] = []
    if has_video and work_dir is not None and sample_frames > 0:
        sampled_frames = _sample_video_frames(
            input_path=input_path,
            frames_dir=work_dir / "frames",
            duration_sec=duration_sec,
            num_frames=sample_frames,
        )

    result = ProbeResult(
        input_path=str(input_path),
        input_type=input_type,
        duration_sec=duration_sec,
        has_audio=has_audio,
        has_video=has_video,
        sample_rate=sample_rate,
        channels=channels,
        video_width=video_width,
        video_height=video_height,
        fps=fps,
        sampled_frames=sampled_frames,
        hardware=hardware,
        recommended_profile=recommended_profile,
    )
    if work_dir is not None:
        save_json(result, work_dir / "probe.json")
    return result
