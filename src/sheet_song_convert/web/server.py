"""Zero-dependency local HTTP server for the music-to-sheet Web GUI."""

from __future__ import annotations

import json
import mimetypes
import re
import threading
import time
import urllib.parse
import uuid
import webbrowser
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .. import __version__
from ..models import load_json, save_json
from ..pipeline import run_extract, run_render, run_score
from ..probe import detect_hardware, probe_media
from ..youtube import download_youtube_media, is_youtube_url, parse_timecode_to_seconds

_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._\-\u4e00-\u9fff ]+")
_MAX_UPLOAD_BYTES = 512 * 1024 * 1024  # 512 MB
_MAX_JSON_BYTES = 1 * 1024 * 1024  # 1 MB
_STATIC_INDEX = Path(__file__).with_name("index.html")


def _sanitize_filename(raw_name: str) -> str:
    """Keep only a safe single-segment filename."""
    base = Path(raw_name or "upload.mp3").name
    cleaned = _SAFE_NAME_RE.sub("_", base).strip(" .")
    if not cleaned:
        return "upload.mp3"
    return cleaned[:120]


def _validate_job_id(job_id: str) -> bool:
    return bool(_JOB_ID_RE.match(job_id))


def _resolve_job_file(job_dir: Path, filename: str) -> Path | None:
    """Resolve a single-segment filename strictly inside job_dir (blocks path traversal)."""
    if not filename or "/" in filename or "\\" in filename or filename in (".", ".."):
        return None
    root = job_dir.resolve()
    target = (root / filename).resolve()
    if target.parent != root or not target.is_file():
        return None
    return target


def _try_load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return load_json(path)
    except Exception:
        return None


class JobManager:
    """Thread-safe manager for transcription & instant re-scoring jobs."""

    def __init__(self, work_root: Path) -> None:
        self.work_root = work_root.resolve()
        self.work_root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._scan_existing_jobs()

    def _scan_existing_jobs(self) -> None:
        for child in sorted(self.work_root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not child.is_dir() or not _validate_job_id(child.name):
                continue
            meta_path = child / "job.json"
            if meta_path.exists():
                try:
                    data = load_json(meta_path)
                    if data.get("status") == "running":
                        data["status"] = "error"
                        data["error"] = "先前執行時伺服器中斷，請重新執行。"
                    self._jobs[child.name] = data
                except Exception:
                    continue

    def _save_job(self, job: dict[str, Any]) -> None:
        job_dir = self.work_root / job["job_id"]
        job_dir.mkdir(parents=True, exist_ok=True)
        save_json(job, job_dir / "job.json")

    def create_uploaded_job(self, filename: str, stream: Any, content_length: int) -> dict[str, Any]:
        if content_length <= 0 or content_length > _MAX_UPLOAD_BYTES:
            raise ValueError(f"檔案大小必須介於 1 byte 與 {_MAX_UPLOAD_BYTES // (1024 * 1024)} MB 之間。")

        safe_name = _sanitize_filename(filename)
        job_id = f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        job_dir = self.work_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        input_path = job_dir / safe_name

        remaining = content_length
        with input_path.open("wb") as fh:
            while remaining > 0:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    break
                fh.write(chunk)
                remaining -= len(chunk)

        job = {
            "job_id": job_id,
            "filename": safe_name,
            "title": Path(safe_name).stem,
            "input_path": str(input_path),
            "status": "uploaded",
            "stage": "uploaded",
            "progress": 0,
            "message": "檔案已上傳，準備開始轉譜。",
            "error": None,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "params": {},
        }
        with self._lock:
            self._jobs[job_id] = job
            self._save_job(job)
        return self.get_job_snapshot(job_id)  # type: ignore[return-value]

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            ids = sorted(self._jobs.keys(), reverse=True)[:30]
        return [snap for jid in ids if (snap := self.get_job_snapshot(jid)) is not None]

    def get_job_snapshot(self, job_id: str) -> dict[str, Any] | None:
        if not _validate_job_id(job_id):
            return None
        with self._lock:
            base = dict(self._jobs.get(job_id) or {})
        if not base:
            return None

        job_dir = self.work_root / job_id
        analysis = _try_load_json(job_dir / "analysis.json")
        qa_report = _try_load_json(job_dir / "qa_report.json")
        score_stats = _try_load_json(job_dir / "score_stats.json")

        png_pages: list[str] = []
        if job_dir.exists():
            png_files = sorted(
                job_dir.glob("score_page*.png"),
                key=lambda p: (len(p.name), p.name),
            )
            png_pages = [f"/api/jobs/{job_id}/files/{urllib.parse.quote(p.name)}" for p in png_files]

        downloadables: list[dict[str, str]] = []
        for fname, label in [
            ("score.pdf", "PDF 樂譜"),
            ("score.musicxml", "MusicXML 樂譜"),
            ("comparison.wav", "聽覺檢核混音檔 WAV"),
            ("performance.mid", "原始 MIDI"),
            ("analysis.json", "分析報告 JSON"),
            ("qa_report.json", "品質檢查 JSON"),
            ("keyboard_debug.png", "Synthesia 鍵盤偵測圖"),
        ]:
            if (job_dir / fname).exists():
                downloadables.append(
                    {
                        "name": fname,
                        "label": label,
                        "url": f"/api/jobs/{job_id}/files/{urllib.parse.quote(fname)}?download=1",
                    }
                )

        comp_wav = job_dir / "comparison.wav"
        timeline_json = job_dir / "score_timeline.json"
        base["has_midi"] = (job_dir / "performance.mid").exists()
        base["comparison_wav_url"] = (
            f"/api/jobs/{job_id}/files/comparison.wav" if comp_wav.exists() else None
        )
        base["timeline_url"] = (
            f"/api/jobs/{job_id}/files/score_timeline.json" if timeline_json.exists() else None
        )
        base["analysis"] = analysis
        base["qa_report"] = qa_report
        base["score_stats"] = score_stats
        base["png_pages"] = png_pages
        base["files"] = downloadables
        return base

    def _update(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            if job_id not in self._jobs:
                return
            self._jobs[job_id].update(fields)
            self._save_job(self._jobs[job_id])

    def start_youtube_run(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        if not is_youtube_url(url):
            raise ValueError("請輸入有效的 YouTube 網址（youtube.com 或 youtu.be）。")

        # Validate timecodes early so invalid user input returns HTTP 400 immediately
        parse_timecode_to_seconds(params.get("start_sec"))
        parse_timecode_to_seconds(params.get("end_sec"))

        job_id = f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        job_dir = self.work_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        title = _opt_str(params.get("title")) or "YouTube 鋼琴轉譜"

        job = {
            "job_id": job_id,
            "filename": url.strip(),
            "title": title,
            "input_path": "",
            "source_url": url.strip(),
            "status": "running",
            "stage": "downloading",
            "progress": 5,
            "message": "正在從 YouTube 下載音訊／影片...",
            "error": None,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "params": params,
        }
        with self._lock:
            self._jobs[job_id] = job
            self._save_job(job)

        t = threading.Thread(target=self._run_youtube_worker, args=(job_id, url.strip(), params), daemon=True)
        t.start()
        return self.get_job_snapshot(job_id)  # type: ignore[return-value]

    def start_full_run(self, job_id: str, params: dict[str, Any]) -> dict[str, Any]:
        parse_timecode_to_seconds(params.get("start_sec"))
        parse_timecode_to_seconds(params.get("end_sec"))

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(f"找不到任務：{job_id}")
            if job.get("status") == "running":
                raise RuntimeError("此任務正在執行中，請稍候。")
            job["status"] = "running"
            job["stage"] = "probing"
            job["progress"] = 10
            job["message"] = "正在分析音訊／影片格式..."
            job["error"] = None
            job["params"] = params
            self._save_job(job)

        t = threading.Thread(target=self._run_full_worker, args=(job_id, params), daemon=True)
        t.start()
        return self.get_job_snapshot(job_id)  # type: ignore[return-value]

    def start_rescore(self, job_id: str, params: dict[str, Any]) -> dict[str, Any]:
        job_dir = self.work_root / job_id
        if not (job_dir / "performance.mid").exists():
            raise FileNotFoundError("尚未產生 MIDI 轉錄結果，無法快速重新排版。")

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(f"找不到任務：{job_id}")
            if job.get("status") == "running":
                raise RuntimeError("此任務正在執行中，請稍候。")
            merged_params = {**job.get("params", {}), **params}
            job["status"] = "running"
            job["stage"] = "scoring"
            job["progress"] = 50
            job["message"] = "正在重新排版樂譜（免重跑 AI）..."
            job["error"] = None
            job["params"] = merged_params
            self._save_job(job)

        t = threading.Thread(target=self._rescore_worker, args=(job_id, merged_params), daemon=True)
        t.start()
        return self.get_job_snapshot(job_id)  # type: ignore[return-value]

    def _run_youtube_worker(self, job_id: str, url: str, params: dict[str, Any]) -> None:
        job_dir = self.work_root / job_id
        try:
            downloaded = download_youtube_media(
                url=url,
                work_dir=job_dir,
                video_mode=str(params.get("video_mode") or "auto"),
                cookies_from_browser=_opt_str(params.get("cookies_from_browser")),
            )
            self._update(
                job_id,
                input_path=str(downloaded),
                stage="probing",
                progress=15,
                message="YouTube 下載完成，正在分析媒體格式...",
            )
            self._run_full_worker(job_id, params)
        except Exception as exc:
            self._update(
                job_id,
                status="error",
                stage="error",
                progress=100,
                message="YouTube 下載失敗",
                error=str(exc),
            )

    def _run_full_worker(self, job_id: str, params: dict[str, Any]) -> None:
        job_dir = self.work_root / job_id
        with self._lock:
            input_path = Path(self._jobs[job_id]["input_path"])
            default_title = self._jobs[job_id]["title"]
        try:
            probe_media(input_path, work_dir=job_dir)
            self._update(job_id, stage="extracting", progress=30, message="正在進行 AI 鋼琴轉譜與節拍／調性分析...")

            run_extract(
                input_path=input_path,
                work_dir=job_dir,
                engine=str(params.get("engine") or "auto"),
                profile=str(params.get("profile") or "accurate"),
                device=str(params.get("device") or "auto"),
                video_mode=str(params.get("video_mode") or "auto"),
                filter_video_noise=bool(params.get("filter_video_noise", False)),
                start_sec=parse_timecode_to_seconds(params.get("start_sec")),
                end_sec=parse_timecode_to_seconds(params.get("end_sec")),
            )

            self._run_score_and_render(job_id, job_dir, params, default_title)
        except Exception as exc:
            self._update(
                job_id,
                status="error",
                stage="error",
                progress=100,
                message="轉譜失敗",
                error=str(exc),
            )

    def _rescore_worker(self, job_id: str, params: dict[str, Any]) -> None:
        job_dir = self.work_root / job_id
        with self._lock:
            default_title = self._jobs[job_id]["title"]
        try:
            self._run_score_and_render(job_id, job_dir, params, default_title)
        except Exception as exc:
            self._update(
                job_id,
                status="error",
                stage="error",
                progress=100,
                message="重新排版失敗",
                error=str(exc),
            )

    def _run_score_and_render(
        self,
        job_id: str,
        job_dir: Path,
        params: dict[str, Any],
        default_title: str,
    ) -> None:
        self._update(job_id, stage="scoring", progress=70, message="正在分配左右手並建立雙手大譜表 MusicXML...")
        key_override = _opt_str(params.get("key_override"))
        meter_override = _opt_str(params.get("meter_override"))
        bpm_override = _opt_float(params.get("bpm_override"))
        quantize = int(params.get("quantize") or 8)
        if quantize not in (4, 8, 16):
            quantize = 8
        min_note_ms = float(params.get("min_note_ms") or 60.0)
        split_bias = float(params.get("split_bias") or 0.0)
        max_hand_notes = max(1, min(8, int(params.get("max_hand_notes") or 4)))
        max_hand_span = max(7, min(24, int(params.get("max_hand_span") or 12)))
        detect_mod_raw = params.get("detect_modulations")
        detect_modulations = None if detect_mod_raw is None else bool(detect_mod_raw)
        grid_mode = str(params.get("grid_mode") or "fixed").strip().lower()
        if grid_mode not in ("fixed", "follow"):
            grid_mode = "fixed"
        title = _opt_str(params.get("title")) or default_title

        run_score(
            work_dir=job_dir,
            key_override=key_override,
            meter_override=meter_override,
            bpm_override=bpm_override,
            quantize=quantize,
            min_note_ms=min_note_ms,
            split_bias=split_bias,
            filter_video_noise=bool(params.get("filter_video_noise", False)),
            detect_modulations=detect_modulations,
            max_hand_notes=max_hand_notes,
            max_hand_span=max_hand_span,
            grid_mode=grid_mode,
            title=title,
        )

        self._update(job_id, stage="rendering", progress=88, message="正在透過 MuseScore 渲染 PDF 與 PNG 樂譜...")
        report = run_render(work_dir=job_dir, output_dir=job_dir, require_musescore=False)
        msg = "轉譜與渲染完成！" if report.pdf_path else "已完成 MusicXML（未偵測到 MuseScore，僅略過 PDF/PNG 渲染）"
        self._update(
            job_id,
            status="done",
            stage="done",
            progress=100,
            message=msg,
            error=None,
            title=title,
        )


def _opt_str(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def _opt_float(val: Any) -> float | None:
    if val is None or str(val).strip() == "":
        return None
    return float(val)


def _make_handler(manager: JobManager) -> type[BaseHTTPRequestHandler]:
    class GuiHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep terminal output quiet and readable for non-technical users
            return

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(
            self,
            data: bytes,
            content_type: str,
            status: int = HTTPStatus.OK,
            download_name: str | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if download_name:
                encoded = urllib.parse.quote(download_name)
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded}")
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length == 0:
                return {}
            if length > _MAX_JSON_BYTES:
                raise ValueError("請求內容過大。")
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                html = _STATIC_INDEX.read_bytes()
                self._send_bytes(html, "text/html; charset=utf-8")
                return

            if path == "/api/status":
                hw = detect_hardware()
                self._send_json(
                    {
                        "version": __version__,
                        "work_root": str(manager.work_root),
                        "hardware": hw,
                    }
                )
                return

            if path == "/api/jobs":
                self._send_json({"jobs": manager.list_jobs()})
                return

            parts = [p for p in path.split("/") if p]
            # GET /api/jobs/<job_id>
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "jobs":
                snap = manager.get_job_snapshot(parts[2])
                if snap is None:
                    self._send_json({"error": "找不到指定任務"}, status=HTTPStatus.NOT_FOUND)
                    return
                self._send_json(snap)
                return

            # GET /api/jobs/<job_id>/files/<filename>
            if len(parts) == 5 and parts[0] == "api" and parts[1] == "jobs" and parts[3] == "files":
                job_id = parts[2]
                filename = urllib.parse.unquote(parts[4])
                if not _validate_job_id(job_id):
                    self._send_json({"error": "無效的任務 ID"}, status=HTTPStatus.BAD_REQUEST)
                    return
                target = _resolve_job_file(manager.work_root / job_id, filename)
                if target is None:
                    self._send_json({"error": "找不到檔案"}, status=HTTPStatus.NOT_FOUND)
                    return
                ctype, _ = mimetypes.guess_type(target.name)
                download_name = target.name if query.get("download") == ["1"] else None
                self._send_bytes(
                    target.read_bytes(),
                    ctype or "application/octet-stream",
                    download_name=download_name,
                )
                return

            self._send_json({"error": "找不到路徑"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            try:
                if path == "/api/upload":
                    filename = query.get("filename", ["upload.mp3"])[0]
                    content_length = int(self.headers.get("Content-Length") or "0")
                    snap = manager.create_uploaded_job(filename, self.rfile, content_length)
                    self._send_json(snap, status=HTTPStatus.CREATED)
                    return

                if path == "/api/jobs/youtube":
                    body = self._read_json_body()
                    url = str(body.get("url") or "").strip()
                    snap = manager.start_youtube_run(url=url, params=body)
                    self._send_json(snap, status=HTTPStatus.ACCEPTED)
                    return

                parts = [p for p in path.split("/") if p]
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "jobs":
                    job_id, action = parts[2], parts[3]
                    if not _validate_job_id(job_id):
                        self._send_json({"error": "無效的任務 ID"}, status=HTTPStatus.BAD_REQUEST)
                        return
                    body = self._read_json_body()
                    if action == "run":
                        snap = manager.start_full_run(job_id, body)
                        self._send_json(snap, status=HTTPStatus.ACCEPTED)
                        return
                    if action == "rescore":
                        snap = manager.start_rescore(job_id, body)
                        self._send_json(snap, status=HTTPStatus.ACCEPTED)
                        return

                self._send_json({"error": "找不到路徑"}, status=HTTPStatus.NOT_FOUND)
            except KeyError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except RuntimeError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.CONFLICT)
            except Exception as exc:
                self._send_json({"error": f"伺服器內部錯誤：{exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    return GuiHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    work_root: Path | None = None,
) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer instance (useful for testing and CLI)."""
    root = (work_root or (Path.cwd() / "gui_jobs")).resolve()
    manager = JobManager(work_root=root)
    server = ThreadingHTTPServer((host, port), _make_handler(manager))
    return server


def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    work_root: Path | None = None,
    open_browser: bool = True,
) -> None:
    """Start the local Web GUI server and optionally open the browser."""
    server = create_server(host=host, port=port, work_root=work_root)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"music-to-sheet 網頁介面已啟動：{url}")
    print(f"輸出工作目錄：{(work_root or (Path.cwd() / 'gui_jobs')).resolve()}")
    print("按 Ctrl+C 可停止伺服器。")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止伺服器。")
    finally:
        server.server_close()
