"""Localhost Bridge Server (127.0.0.1:8765) để Browser Extension gọi các lệnh Python an toàn.

- Chỉ lắng nghe trên 127.0.0.1 (không mở ra mạng ngoài).
- Chỉ chấp nhận danh sách lệnh & tham số được kiểm duyệt chặt (không chạy shell tự do).
- In log trực tiếp ra cửa sổ Terminal phía sau VÀ gửi log về Extension theo thời gian thực.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import urllib.parse
from collections import deque
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import config

logger = logging.getLogger(__name__)

_SUBJECT_RE = re.compile(r"^[A-Z0-9]{2,15}$")
_PROGRESS_RE = re.compile(r"Câu\s+(\d+)\s*/\s*(\d+)")
_OCR_PROGRESS_RE = re.compile(r"\((\d+)\s*/\s*(\d+)\s*ảnh\)")
_ALLOWED_EXAM_TYPES = {"FE", "PE", "all"}
_ALLOWED_BROWSERS = {"auto", "brave", "chrome", "edge", "chromium"}
_ALLOWED_MODELS = {"gemini-3.5-flash-lite", "gemini-helium", "gemini-3.1-flash-lite"}


class _JobManager:
    """Quản lý một tác vụ nền duy nhất và buffer log để extension poll."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state: str = "idle"  # idle | running | done | error | stopped
        self.action: str = ""
        self.label: str = ""
        self.started_at: str = ""
        self.finished_at: str = ""
        self.error_message: str = ""
        self.progress_current: int = 0
        self.progress_total: int = 0
        self.logs: deque[str] = deque(maxlen=250)
        self._proc: subprocess.Popen[str] | None = None
        self._stop_requested: bool = False

    def _append_log(self, line: str) -> None:
        clean = line.rstrip("\r\n")
        if not clean:
            return
        with self._lock:
            self.logs.append(clean)
            m = _PROGRESS_RE.search(clean) or _OCR_PROGRESS_RE.search(clean)
            if m:
                self.progress_current = int(m.group(1))
                self.progress_total = int(m.group(2))
        print(clean, flush=True)

    def _build_steps(self, action: str, params: dict[str, Any]) -> tuple[str, list[tuple[str, list[str]]]]:
        python_exe = sys.executable
        main_py = str(config.BASE_DIR / "main.py")

        browser = str(params.get("browser", "auto")).strip().lower()
        if browser not in _ALLOWED_BROWSERS:
            browser = "auto"

        if action == "login":
            args = [python_exe, "-u", main_py, "login", "--browser", browser]
            if params.get("reset"):
                args.append("--reset")
            return "Đăng nhập trình duyệt", [("Đăng nhập Google", args)]

        subject = str(params.get("subject", "")).strip().upper()
        if action in ("scrape", "merge", "export", "html", "repair", "run_all"):
            if not _SUBJECT_RE.match(subject):
                raise ValueError("Mã môn không hợp lệ (ví dụ hợp lệ: ENW493C, PRF192, DBI202).")

        if action == "scrape":
            exam_type = str(params.get("exam_type", "FE")).strip()
            if exam_type.upper() in ("FE", "PE"):
                exam_type = exam_type.upper()
            else:
                exam_type = "all"

            args = [
                python_exe,
                "-u",
                main_py,
                "scrape",
                "--subject",
                subject,
                "--type",
                exam_type,
                "--browser",
                browser,
            ]
            limit = params.get("limit")
            if limit not in (None, "", 0, "0"):
                limit_int = int(limit)
                if limit_int <= 0:
                    raise ValueError("Giới hạn số đề phải là số nguyên dương.")
                args.extend(["--limit", str(limit_int)])
            if params.get("headless"):
                args.append("--headless")
            return f"Thu thập đề {subject} ({exam_type})", [("Thu thập đề", args)]

        if action == "ocr":
            args = [python_exe, "-u", main_py, "ocr"]
            if subject and _SUBJECT_RE.match(subject):
                args.extend(["--subject", subject])
            label = f"Đọc ảnh Gemini OCR ({subject or 'Tất cả'})"
            return label, [("OCR Gemini", args)]

        if action == "merge":
            args = [python_exe, "-u", main_py, "merge", "--subject", subject]
            return f"Lọc trùng & gộp {subject}", [("Lọc trùng & gộp", args)]

        if action == "export":
            args = [python_exe, "-u", main_py, "export", "--subject", subject]
            return f"Xuất MD & HTML {subject}", [("Xuất Markdown & HTML", args)]

        if action == "html":
            args = [python_exe, "-u", main_py, "html", "--subject", subject, "--open"]
            return f"Mở HTML ôn tập {subject}", [("Chuyển & mở HTML", args)]

        if action == "repair":
            args = [python_exe, "-u", main_py, "repair", "--subject", subject, "--browser", browser]
            if params.get("headless"):
                args.append("--headless")
            if params.get("offline"):
                args.append("--offline")
            return f"Quét & Sửa câu lỗi {subject}", [("Khắc phục ảnh/OCR lỗi", args)]

        if action == "run_all":
            exam_type = str(params.get("exam_type", "FE")).strip()
            if exam_type.upper() in ("FE", "PE"):
                exam_type = exam_type.upper()
            else:
                exam_type = "all"

            scrape_args = [
                python_exe,
                "-u",
                main_py,
                "scrape",
                "--subject",
                subject,
                "--type",
                exam_type,
                "--browser",
                browser,
            ]
            limit = params.get("limit")
            if limit not in (None, "", 0, "0"):
                limit_int = int(limit)
                if limit_int > 0:
                    scrape_args.extend(["--limit", str(limit_int)])
            if params.get("headless"):
                scrape_args.append("--headless")

            steps = [
                ("1/4 Thu thập đề", scrape_args),
                ("2/4 OCR Gemini", [python_exe, "-u", main_py, "ocr", "--subject", subject]),
                ("3/4 Lọc trùng & Gộp", [python_exe, "-u", main_py, "merge", "--subject", subject]),
                ("4/4 Xuất file", [python_exe, "-u", main_py, "export", "--subject", subject]),
            ]
            return f"Chạy trọn gói {subject} ({exam_type})", steps

        raise ValueError(f"Hành động không được hỗ trợ: {action}")

    def start(self, action: str, params: dict[str, Any]) -> None:
        label, steps = self._build_steps(action, params)
        with self._lock:
            if self.state == "running":
                raise RuntimeError("Đang có một tác vụ khác đang chạy. Hãy đợi xong hoặc bấm Dừng.")
            self.state = "running"
            self.action = action
            self.label = label
            self.started_at = datetime.now().strftime("%H:%M:%S")
            self.finished_at = ""
            self.error_message = ""
            self.progress_current = 0
            self.progress_total = 0
            self.logs.clear()
            self._stop_requested = False

        thread = threading.Thread(target=self._run_worker, args=(steps,), daemon=True)
        thread.start()

    def _run_worker(self, steps: list[tuple[str, list[str]]]) -> None:
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        try:
            for step_name, args in steps:
                with self._lock:
                    if self._stop_requested:
                        self.state = "stopped"
                        self.finished_at = datetime.now().strftime("%H:%M:%S")
                        return
                    self.progress_current = 0
                    self.progress_total = 0

                self._append_log(f"===== BẮT ĐẦU: {step_name} =====")
                proc = subprocess.Popen(
                    args,
                    cwd=str(config.BASE_DIR),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                    bufsize=1,
                )
                with self._lock:
                    self._proc = proc

                if proc.stdout is not None:
                    for line in proc.stdout:
                        self._append_log(line)

                exit_code = proc.wait()
                with self._lock:
                    self._proc = None
                    stopped = self._stop_requested

                if stopped:
                    self._append_log("===== ĐÃ DỪNG BỞI NGƯỜI DÙNG =====")
                    with self._lock:
                        self.state = "stopped"
                        self.finished_at = datetime.now().strftime("%H:%M:%S")
                    return

                if exit_code != 0:
                    msg = f"Bước '{step_name}' thất bại (mã thoát {exit_code})."
                    self._append_log(f"[LỖI] {msg}")
                    with self._lock:
                        self.state = "error"
                        self.error_message = msg
                        self.finished_at = datetime.now().strftime("%H:%M:%S")
                    return

            self._append_log("===== HOÀN TẤT TOÀN BỘ TÁC VỤ =====")
            with self._lock:
                self.state = "done"
                self.finished_at = datetime.now().strftime("%H:%M:%S")
        except Exception as exc:
            self._append_log(f"[LỖI HỆ THỐNG] {exc}")
            with self._lock:
                self.state = "error"
                self.error_message = str(exc)
                self.finished_at = datetime.now().strftime("%H:%M:%S")
                self._proc = None

    def stop(self) -> bool:
        with self._lock:
            self._stop_requested = True
            proc = self._proc
        if proc is not None and proc.poll() is None:
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                        capture_output=True,
                        check=False,
                        timeout=10,
                    )
                except Exception:
                    proc.terminate()
            else:
                proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
            return True
        return False

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self.state,
                "action": self.action,
                "label": self.label,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "error_message": self.error_message,
                "progress_current": self.progress_current,
                "progress_total": self.progress_total,
                "logs": list(self.logs),
            }


_JOB_MANAGER = _JobManager()


def _read_env_status() -> dict[str, Any]:
    env_map: dict[str, str] = {}
    if config.ENV_FILE.exists():
        for raw_line in config.ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env_map[k.strip()] = v.strip()

    api_key = env_map.get("GEMINI_API_KEY", "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
    has_key = bool(api_key and api_key != "your_gemini_api_key_here")
    masked = ""
    if has_key:
        masked = f"{api_key[:4]}...{api_key[-4:]}" if len(api_key) >= 10 else "****"

    model = env_map.get("GEMINI_MODEL", "").strip() or config.GEMINI_MODEL

    has_profile = False
    profile_browser = ""
    if config.PROFILE_INFO_FILE.exists():
        try:
            info = json.loads(config.PROFILE_INFO_FILE.read_text(encoding="utf-8"))
            profile_browser = str(info.get("browser_name", ""))
            has_profile = True
        except Exception:
            has_profile = config.BROWSER_PROFILE_DIR.exists()

    return {
        "has_gemini_key": has_key,
        "gemini_key_masked": masked,
        "gemini_model": model,
        "has_login_profile": has_profile,
        "profile_browser": profile_browser,
    }


def _update_env_file(api_key: str | None, model: str | None) -> None:
    lines: list[str] = []
    if config.ENV_FILE.exists():
        lines = config.ENV_FILE.read_text(encoding="utf-8").splitlines()
    elif (config.BASE_DIR / ".env.example").exists():
        lines = (config.BASE_DIR / ".env.example").read_text(encoding="utf-8").splitlines()

    updates: dict[str, str] = {}
    if api_key is not None and api_key.strip():
        updates["GEMINI_API_KEY"] = api_key.strip()
    if model is not None and model.strip():
        chosen = model.strip()
        if chosen not in _ALLOWED_MODELS:
            raise ValueError(f"Model không nằm trong danh sách hỗ trợ: {', '.join(sorted(_ALLOWED_MODELS))}")
        updates["GEMINI_MODEL"] = chosen

    if not updates:
        return

    found_keys: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                new_lines.append(f"{key}={updates[key]}")
                found_keys.add(key)
                continue
        new_lines.append(line)

    for key, val in updates.items():
        if key not in found_keys:
            new_lines.append(f"{key}={val}")

    config.ENV_FILE.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def _collect_subject_stats(subject: str) -> dict[str, Any]:
    target = subject.strip().upper() if subject else ""
    raw_exams = 0
    raw_questions = 0
    ocr_ok = 0
    ocr_error = 0
    missing_images = 0
    ocr_covered_exams = 0
    merged_questions = 0
    flagged_questions = 0
    exported_files: list[str] = []

    if config.RAW_DIR.exists():
        for raw_file in config.RAW_DIR.glob("*.json"):
            try:
                data = json.loads(raw_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            if target and str(data.get("subject", "")).upper() != target:
                continue
            raw_exams += 1
            for q in data.get("questions", []):
                raw_questions += 1
                img_rel = str(q.get("image_file") or "")
                img_path = config.BASE_DIR / img_rel if img_rel else None
                if not img_path or not img_path.exists() or img_path.stat().st_size <= 256:
                    missing_images += 1

    if config.OCR_DIR.exists():
        for ocr_file in config.OCR_DIR.glob("*.json"):
            try:
                data = json.loads(ocr_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            if target and str(data.get("subject", "")).upper() != target:
                continue
            ocr_covered_exams += 1
            ocr_ok += int(data.get("ocr_ok_count") or 0)
            ocr_error += int(data.get("ocr_error_count") or 0)

    error_questions = missing_images + ocr_error
    if ocr_covered_exams == 0 and raw_questions > 0:
        error_questions = missing_images

    if target:
        merged_file = config.MERGED_DIR / f"{target}.json"
        if merged_file.exists():
            try:
                mdata = json.loads(merged_file.read_text(encoding="utf-8"))
                merged_questions = int(mdata.get("total_unique_questions") or 0)
                flagged_questions = int(mdata.get("flagged_count") or 0)
            except Exception:
                pass
        for fname in (f"{target}.md", f"{target}.html"):
            if (config.OUTPUT_DIR / fname).exists():
                exported_files.append(fname)

    return {
        "subject": target,
        "raw_exams": raw_exams,
        "raw_questions": raw_questions,
        "ocr_ok": ocr_ok,
        "error_questions": error_questions,
        "missing_images": missing_images,
        "ocr_error": ocr_error,
        "merged_questions": merged_questions,
        "flagged_questions": flagged_questions,
        "exported_files": exported_files,
    }


def _is_allowed_origin(origin: str) -> bool:
    if not origin:
        return True
    return (
        origin.startswith("chrome-extension://")
        or origin.startswith("http://127.0.0.1")
        or origin.startswith("http://localhost")
    )


class _BridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Ẩn log HTTP polling lặp lại mỗi giây để cửa sổ terminal phía sau sạch dễ đọc
        return

    def _set_cors(self) -> None:
        origin = self.headers.get("Origin", "")
        if _is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin or "chrome-extension://*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Vary", "Origin")

    def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._set_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}

    def do_OPTIONS(self) -> None:  # noqa: N802
        origin = self.headers.get("Origin", "")
        if not _is_allowed_origin(origin):
            self.send_response(HTTPStatus.FORBIDDEN)
            self.end_headers()
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._set_cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/api/health":
            snap = _JOB_MANAGER.snapshot()
            self._send_json(
                {
                    "ok": True,
                    "pid": os.getpid(),
                    "running": snap["state"] == "running",
                    "state": snap["state"],
                }
            )
            return

        if parsed.path == "/api/status":
            subject = (query.get("subject", [""])[0] or "").strip().upper()
            self._send_json(
                {
                    "ok": True,
                    "job": _JOB_MANAGER.snapshot(),
                    "env": _read_env_status(),
                    "stats": _collect_subject_stats(subject),
                    "workspace": str(config.BASE_DIR),
                }
            )
            return

        self._send_json({"ok": False, "error": "Không tìm thấy endpoint."}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        origin = self.headers.get("Origin", "")
        if not _is_allowed_origin(origin):
            self._send_json({"ok": False, "error": "Origin không được phép."}, status=HTTPStatus.FORBIDDEN)
            return

        parsed = urllib.parse.urlparse(self.path)
        try:
            body = self._read_json_body()
        except Exception:
            self._send_json({"ok": False, "error": "Dữ liệu JSON không hợp lệ."}, status=HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/run":
            action = str(body.get("action", "")).strip()
            params = body.get("params") if isinstance(body.get("params"), dict) else body
            try:
                _JOB_MANAGER.start(action, params)
                self._send_json({"ok": True, "job": _JOB_MANAGER.snapshot()})
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except RuntimeError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.CONFLICT)
            return

        if parsed.path == "/api/stop":
            stopped = _JOB_MANAGER.stop()
            self._send_json({"ok": True, "stopped": stopped, "job": _JOB_MANAGER.snapshot()})
            return

        if parsed.path == "/api/save-env":
            try:
                _update_env_file(
                    api_key=body.get("gemini_api_key"),
                    model=body.get("gemini_model"),
                )
                self._send_json({"ok": True, "env": _read_env_status()})
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/open-html":
            subject = str(body.get("subject", "")).strip().upper()
            if not _SUBJECT_RE.match(subject):
                self._send_json({"ok": False, "error": "Mã môn không hợp lệ."}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                import export as export_mod

                html_path = export_mod.run_html(subject=subject, open_browser=True)
                self._send_json({"ok": True, "path": str(html_path)})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if parsed.path == "/api/open-output":
            config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            target = str(config.OUTPUT_DIR)
            try:
                if hasattr(os, "startfile"):
                    os.startfile(target)  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(["explorer", target])
                self._send_json({"ok": True, "path": target})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        self._send_json({"ok": False, "error": "Không tìm thấy endpoint."}, status=HTTPStatus.NOT_FOUND)


def run_bridge(host: str = "127.0.0.1", port: int = 8765) -> None:
    """Khởi chạy server cục bộ kết nối Browser Extension với tool Python."""
    config.ensure_dirs()
    server = ThreadingHTTPServer((host, port), _BridgeHandler)
    print("\n" + "=" * 60)
    print("  FU QUIZ TOOL — BRIDGE SERVER (TERMINAL PHÍA SAU)")
    print("=" * 60)
    print(f"  Đang lắng nghe tại : http://{host}:{port}")
    print(f"  Thư mục dự án      : {config.BASE_DIR}")
    print("  Mở Extension trên Chrome/Brave để bấm nút điều khiển.")
    print("  Nhấn Ctrl+C (hoặc đóng cửa sổ này) khi muốn dừng.")
    print("=" * 60 + "\n", flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nĐang dừng bridge server...", flush=True)
        _JOB_MANAGER.stop()
    finally:
        server.server_close()
