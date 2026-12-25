"""YouTube URL validation, timecode parsing, and yt-dlp media download."""

from __future__ import annotations

import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
}

_ALLOWED_BROWSERS = {"chrome", "chromium", "edge", "firefox", "safari", "brave", "opera", "vivaldi"}


def is_youtube_url(value: str | Path) -> bool:
    """Return True if value is an http(s) URL pointing to an allowed YouTube host."""
    text = str(value).strip()
    if not text.startswith(("http://", "https://")):
        return False
    try:
        parsed = urllib.parse.urlparse(text)
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    return host in _YOUTUBE_HOSTS


def parse_timecode_to_seconds(value: str | float | int | None) -> float | None:
    """Parse seconds or MM:SS / HH:MM:SS timecode strings into float seconds."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        sec = float(value)
        if sec < 0:
            raise ValueError("時間不可為負數。")
        return sec
    text = str(value).strip()
    if not text:
        return None
    if ":" not in text:
        sec = float(text)
        if sec < 0:
            raise ValueError("時間不可為負數。")
        return sec
    parts = text.split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"無法解析時間格式：{text}（請使用秒數或 MM:SS / HH:MM:SS）")
    nums = [float(p) for p in parts]
    if any(n < 0 for n in nums):
        raise ValueError("時間不可為負數。")
    if len(nums) == 2:
        return nums[0] * 60.0 + nums[1]
    return nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]


def find_yt_dlp_command() -> list[str] | None:
    """Return an argv prefix to invoke yt-dlp, or None if unavailable."""
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    try:
        import importlib.util

        if importlib.util.find_spec("yt_dlp") is not None:
            return [sys.executable, "-m", "yt_dlp"]
    except Exception:
        pass
    return None


def build_yt_dlp_args(
    url: str,
    output_dir: Path,
    video_mode: str = "auto",
    cookies_from_browser: str | None = None,
) -> list[str]:
    """Build safe yt-dlp argv for downloading YouTube audio or video."""
    if not is_youtube_url(url):
        raise ValueError(f"不支援的網址（目前僅支援 YouTube 網址）：{url}")

    cmd_prefix = find_yt_dlp_command()
    if not cmd_prefix:
        raise RuntimeError(
            "找不到 yt-dlp。請先安裝：`pip install yt-dlp`（或重新執行一鍵安裝腳本）。"
        )

    out_dir = output_dir.resolve()
    out_tpl = str(out_dir / "youtube_source.%(ext)s")

    if video_mode == "audio-only":
        fmt = "bestaudio[ext=m4a]/bestaudio/best"
    else:
        # auto or synthesia: keep <=720p MP4 video + audio so Synthesia detection works cleanly
        fmt = "best[ext=mp4][height<=720]/bestvideo[ext=mp4][height<=720]+bestaudio[ext=m4a]/best"

    cmd = [
        *cmd_prefix,
        "--no-playlist",
        "--no-warnings",
        "--restrict-filenames",
        "-f",
        fmt,
        "-o",
        out_tpl,
    ]

    if video_mode != "audio-only":
        cmd.extend(["--merge-output-format", "mp4"])

    if cookies_from_browser:
        browser = cookies_from_browser.strip().lower()
        if browser not in _ALLOWED_BROWSERS:
            raise ValueError(f"不支援的瀏覽器名稱：{cookies_from_browser}")
        cmd.extend(["--cookies-from-browser", browser])

    cmd.extend(["--", url.strip()])
    return cmd


def download_youtube_media(
    url: str,
    work_dir: Path,
    video_mode: str = "auto",
    cookies_from_browser: str | None = None,
    timeout_sec: int = 600,
) -> Path:
    """Download a YouTube video/audio into work_dir and return the local media path."""
    out_dir = work_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Remove stale youtube_source.* files before downloading
    for stale in out_dir.glob("youtube_source.*"):
        try:
            stale.unlink()
        except OSError:
            pass

    cmd = build_yt_dlp_args(
        url=url,
        output_dir=out_dir,
        video_mode=video_mode,
        cookies_from_browser=cookies_from_browser,
    )
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        hint = ""
        if "Sign in" in err or "cookies" in err.lower() or "bot" in err.lower():
            hint = "（提示：YouTube 要求登入驗證，請嘗試加上 --cookies-from-browser chrome 或於 GUI 選擇瀏覽器 Cookies）"
        raise RuntimeError(f"YouTube 下載失敗：{err[:400]}{hint}")

    candidates = [
        p
        for p in sorted(out_dir.glob("youtube_source.*"))
        if p.is_file() and not p.name.endswith((".part", ".ytdl", ".temp"))
    ]
    if not candidates:
        raise RuntimeError("yt-dlp 執行成功但未找到下載的媒體檔案。")
    return candidates[0]
