"""Module OCR ảnh câu hỏi bằng Gemini API (`google-genai`) + Windows WinRT OCR dự phòng.

Tính năng:
- Đọc ảnh theo lô (GEMINI_BATCH_SIZE, mặc định 5 ảnh/lần) với structured output JSON schema.
- Chép NGUYÊN VĂN câu hỏi & lựa chọn A/B/C/D..., không dịch, không tự trả lời.
- Bỏ qua watermark, logo, chữ "FU THANH LAM", "@username", nhãn giao diện.
- Giới hạn RPM cho API key miễn phí, backoff khi gặp lỗi 429/5xx, cache kết quả theo SHA-256 ảnh.
- Tự động tách lẻ từng ảnh khi cả lô bị chặn recitation hoặc trả thiếu; nếu ảnh đơn vẫn bị
  Gemini chặn recitation thì chuyển tức thời sang Windows WinRT OCR tích hợp sẵn trên máy.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import subprocess
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import config

logger = logging.getLogger(__name__)

_SYSTEM_INSTRUCTION = (
    "Bạn là công cụ OCR chính xác cho ảnh chụp câu hỏi trắc nghiệm. "
    "Nhiệm vụ duy nhất: chép NGUYÊN VĂN câu hỏi và tất cả các lựa chọn trả lời có trong từng ảnh.\n"
    "Quy tắc bắt buộc:\n"
    "1. KHÔNG dịch sang ngôn ngữ khác (tiếng Anh giữ nguyên tiếng Anh, tiếng Việt giữ nguyên tiếng Việt).\n"
    "2. KHÔNG tự trả lời, KHÔNG giải thích, KHÔNG sửa lỗi chính tả hay ngữ pháp gốc trong đề.\n"
    "3. BỎ QUA hoàn toàn: logo, watermark, chữ 'FU THANH LAM', '@hoangtubf18', '@username', "
    "mã môn/kỳ trên thanh tiêu đề màu xanh (ví dụ 'ENW493C', 'FA26 · FE'), nhãn 'Câu 1', 'Câu 2'..., "
    "các dòng chữ 'Chọn 1 đáp án', 'Chọn nhiều đáp án', 'Chọn N đáp án', và con số thứ tự đứng lẻ "
    "một mình ngay trên dòng đầu câu hỏi (ví dụ số '13' hoặc '28' nằm riêng 1 dòng trước đề).\n"
    "4. Nếu ảnh có yêu cầu chọn nhiều đáp án (ví dụ nhãn 'Chọn 2 đáp án', 'Chọn 4 đáp án', "
    "'Select two', 'Select all that apply', 'Choose more than one'), đặt multi_select = true; ngược lại false.\n"
    "5. Giữ nguyên nhãn lựa chọn (A, B, C, D, E, ...) đúng như trên ảnh. "
    "Mỗi phần tử trong items phải có image_index (1-based) khớp đúng thứ tự ảnh được gửi."
)

_OCR_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "image_index": {"type": "integer"},
                    "question": {"type": "string"},
                    "options": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {"type": "string"},
                                "text": {"type": "string"},
                            },
                            "required": ["label", "text"],
                        },
                    },
                    "multi_select": {"type": "boolean"},
                    "error": {"type": "string"},
                },
                "required": ["image_index", "question", "options", "multi_select"],
            },
        }
    },
    "required": ["items"],
}

_WINRT_OCR_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
  $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
  $netTask = $asTask.Invoke($null, @($WinRtTask))
  $netTask.Wait(-1) | Out-Null
  return $netTask.Result
}
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null

$imgPath = $env:QUIZ_OCR_IMG_PATH
$bytes = [System.IO.File]::ReadAllBytes($imgPath)
$ms = New-Object System.IO.MemoryStream(,$bytes)
$stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

$engine = $null
try {
  $lang = New-Object Windows.Globalization.Language('en-US')
  $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
} catch {}
if ($null -eq $engine) {
  $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if ($null -eq $engine) {
  throw 'Không khởi tạo được Windows.Media.Ocr.OcrEngine'
}

$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$linesOut = @()
foreach ($line in $result.Lines) {
  $wordsOut = @()
  foreach ($w in $line.Words) {
    $r = $w.BoundingRect
    $wordsOut += [pscustomobject]@{
      x = [double]$r.X
      y = [double]$r.Y
      text = [string]$w.Text
    }
  }
  if ($wordsOut.Count -gt 0) {
    $linesOut += [pscustomobject]@{
      x = [double]$wordsOut[0].x
      y = [double]$wordsOut[0].y
      text = [string]$line.Text
      words = $wordsOut
    }
  }
}

$payload = [pscustomobject]@{
  width = [int]$decoder.PixelWidth
  height = [int]$decoder.PixelHeight
  lines = $linesOut
}
$payload | ConvertTo-Json -Depth 6 -Compress
"""

_SOURCE_MISSING_OPTIONS_MARKERS = (
    "cần bổ sung đề gốc",
    "chưa trích xuất được từ đề gốc",
)

_MULTI_SELECT_PHRASES = (
    "select two",
    "select three",
    "select four",
    "select five",
    "select all",
    "choose all",
    "choose two",
    "choose three",
    "choose four",
    "more than one",
    "which are correct",
)


class _FriendlyHttpLogFilter(logging.Filter):
    """Ẩn log kỹ thuật HTTP Request từ httpx/httpx2 và dịch cảnh báo 429/5xx sang tiếng Việt."""

    _TRANSIENT_STATUS_RE = re.compile(r"\b(429|500|502|503|504)\b")

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True

        if "HTTP Request:" in msg:
            match = self._TRANSIENT_STATUS_RE.search(msg)
            if match:
                status = match.group(1)
                logger.warning(
                    "Máy chủ Gemini đang bận tạm thời (%s) — đang tự động chờ vài giây để gửi lại, vui lòng đợi...",
                    status,
                )
            return False
        return True


def _install_http_log_filter() -> None:
    """Gắn filter tiếng Việt cho logger httpx và httpx2 (chỉ gắn một lần)."""
    for name in ("httpx", "httpx2"):
        http_logger = logging.getLogger(name)
        if not any(isinstance(f, _FriendlyHttpLogFilter) for f in http_logger.filters):
            http_logger.addFilter(_FriendlyHttpLogFilter())


def _require_genai():
    try:
        from google import genai
        from google.genai import errors
    except ImportError as exc:
        raise SystemExit(
            "Chưa cài đặt google-genai. Hãy chạy:\n"
            "  pip install -r requirements.txt"
        ) from exc
    return genai, errors


def _load_api_key() -> str:
    """Nạp lại .env để nhận key mới nếu người dùng vừa cập nhật qua extension."""
    try:
        from dotenv import load_dotenv

        if config.ENV_FILE.exists():
            load_dotenv(dotenv_path=config.ENV_FILE, override=True)
    except ImportError:
        pass
    return os.getenv("GEMINI_API_KEY", "").strip() or config.GEMINI_API_KEY


def _get_model_name() -> str:
    return os.getenv("GEMINI_MODEL", "").strip() or config.GEMINI_MODEL


def compute_sha256(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _detect_mime_type(file_path: Path) -> str:
    suffix = file_path.suffix.lower()
    if suffix in (".jpg", ".jpeg"):
        return "image/jpeg"
    if suffix == ".webp":
        return "image/webp"
    return "image/png"


def _load_cache() -> dict[str, dict[str, Any]]:
    cache_path = config.OCR_CACHE_FILE
    if not cache_path.exists():
        return {}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception as exc:
        logger.warning("Không đọc được OCR cache %s: %s (tạo cache mới).", cache_path, exc)
    return {}


def _save_cache_atomic(cache: dict[str, dict[str, Any]]) -> None:
    cache_path = config.OCR_CACHE_FILE
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, cache_path)


def _save_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


class _RateLimiter:
    """Giới hạn số lượt gọi API mỗi phút bằng cửa sổ trượt 60 giây."""

    def __init__(self, rpm: int) -> None:
        self.rpm = max(1, rpm)
        self._timestamps: deque[float] = deque()

    def wait_slot(self) -> None:
        now = time.monotonic()
        while self._timestamps and now - self._timestamps[0] >= 60.0:
            self._timestamps.popleft()

        if len(self._timestamps) >= self.rpm:
            wait_s = 60.0 - (now - self._timestamps[0]) + 0.5
            if wait_s > 0:
                logger.info("Đạt giới hạn %d request/phút, chờ %.1fs để tránh 429...", self.rpm, wait_s)
                time.sleep(wait_s)
            now = time.monotonic()
            while self._timestamps and now - self._timestamps[0] >= 60.0:
                self._timestamps.popleft()

        self._timestamps.append(time.monotonic())


def _is_recitation_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "recitation" in msg or "copyright" in msg


def _is_rate_limit_or_transient(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (429, 500, 502, 503, 504):
        return True
    msg = str(exc).lower()
    return any(tok in msg for tok in ("429", "rate limit", "quota", "resource_exhausted", "temporarily", "timeout", "503"))


def _extract_retry_delay(exc: Exception, default_wait: float) -> float:
    msg = str(exc)
    match = re.search(r"retry\s*(?:in|after)\s*(\d+(?:\.\d+)?)\s*s", msg, re.IGNORECASE)
    if match:
        return max(default_wait, float(match.group(1)) + 1.0)
    return default_wait


def _normalize_options_field(raw_options: Any) -> dict[str, str]:
    options_dict: dict[str, str] = {}
    if isinstance(raw_options, list):
        for entry in raw_options:
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("label") or "").strip().upper().rstrip(".)")
            text = str(entry.get("text") or "").strip()
            if label:
                options_dict[label] = text
    elif isinstance(raw_options, dict):
        for key, val in raw_options.items():
            label = str(key).strip().upper().rstrip(".)")
            if label:
                options_dict[label] = str(val or "").strip()
    return options_dict


def _normalize_ocr_item(raw_item: dict[str, Any], model: str) -> dict[str, Any]:
    question = str(raw_item.get("question") or "").strip()
    options_dict = _normalize_options_field(raw_item.get("options"))
    multi_select = bool(raw_item.get("multi_select", False))
    error = str(raw_item.get("error") or "").strip()
    if not question and not error:
        error = "OCR không trích xuất được nội dung câu hỏi"

    return {
        "question": question,
        "options": options_dict,
        "multi_select": multi_select,
        "error": error,
        "model": model,
        "ocr_at": datetime.now().isoformat(timespec="seconds"),
    }


def is_ocr_record_valid(
    ocr_data: dict[str, Any] | None,
    expected_ai_answer: str = "",
    strict_options: bool = False,
) -> bool:
    """Kiểm tra bản ghi OCR có đầy đủ câu hỏi và danh sách lựa chọn hay không."""
    if not isinstance(ocr_data, dict):
        return False
    if str(ocr_data.get("error") or "").strip():
        return False

    question = str(ocr_data.get("question") or "").strip()
    if not question or "[chưa ocr" in question.lower():
        return False

    options = ocr_data.get("options")
    opts_dict: dict[str, str] = options if isinstance(options, dict) else {}
    non_empty_opts = {
        str(k).strip().upper(): str(v).strip()
        for k, v in opts_dict.items()
        if str(k).strip() and str(v).strip()
    }

    expected_letters = [
        tok.strip().upper()
        for tok in str(expected_ai_answer or "").split(",")
        if re.fullmatch(r"[A-Ha-h]", tok.strip())
    ]

    if expected_letters:
        if len(non_empty_opts) < 2:
            q_lower = question.lower()
            if any(marker in q_lower for marker in _SOURCE_MISSING_OPTIONS_MARKERS):
                return True
            return False
        if strict_options and any(letter not in non_empty_opts for letter in expected_letters):
            return False

    return True


def _is_winrt_option_badge(token: str, x_pos: float, words: list[Any], width: float) -> bool:
    """Phân biệt nhãn lựa chọn [A]..[H] với mạo từ tiếng Anh 'A' đứng đầu câu hỏi."""
    if re.fullmatch(r"[A-Ha-h][.)]", token):
        return width * 0.03 <= x_pos <= width * 0.095
    if re.fullmatch(r"[A-Ha-h]", token):
        if not (width * 0.055 <= x_pos <= width * 0.095):
            return False
        if len(words) <= 1:
            return True
        if isinstance(words[1], dict):
            return float(words[1].get("x") or 0.0) >= width * 0.095
        return True
    return False


def _ocr_with_windows_winrt(image_path: Path, model_tag: str = "windows-winrt-ocr") -> dict[str, Any]:
    """Đọc ảnh câu hỏi bằng Windows.Media.Ocr tích hợp sẵn trên Windows 10/11 (0 quota, không cần mạng)."""
    env = os.environ.copy()
    env["QUIZ_OCR_IMG_PATH"] = str(image_path.resolve())
    encoded_cmd = base64.b64encode(_WINRT_OCR_SCRIPT.encode("utf-16-le")).decode("ascii")
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded_cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=30,
    )
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Windows OCR lỗi: {err_msg}")

    raw_out = (proc.stdout or "").strip()
    if not raw_out:
        raise RuntimeError("Windows OCR trả về rỗng.")

    data = json.loads(raw_out)
    width = float(data.get("width") or 920)
    lines = data.get("lines") or []
    header_cutoff = width * 0.072

    multi_select = False
    option_markers: list[tuple[str, float]] = []
    content_lines: list[tuple[float, float, str]] = []

    for line in lines:
        if not isinstance(line, dict):
            continue
        ly = float(line.get("y") or 0.0)
        lx = float(line.get("x") or 0.0)
        text = str(line.get("text") or "").strip()
        words = line.get("words") or []
        if not text:
            continue

        if ly < header_cutoff:
            # Kiểm tra nhãn số đáp án góc phải (ví dụ "Chọn 4 đáp án")
            if lx > width * 0.55 and lx < width * 0.85:
                if re.search(r"\b[2-9]\b", text):
                    multi_select = True
            continue

        upper_text = text.upper()
        if upper_text == "FU THANH LAM" or text.startswith("@"):
            continue

        # Kiểm tra từ đầu tiên có phải nhãn lựa chọn A..H trong cột trái (tránh nhầm mạo từ 'A' đầu câu hỏi)
        matched_label = False
        if words and isinstance(words[0], dict):
            w0 = words[0]
            w0x = float(w0.get("x") or 0.0)
            w0y = float(w0.get("y") or ly)
            w0t = str(w0.get("text") or "").strip()
            if _is_winrt_option_badge(w0t, w0x, words, width):
                label = w0t[0].upper()
                option_markers.append((label, w0y))
                matched_label = True
                rest_words = [
                    str(w.get("text") or "").strip()
                    for w in words[1:]
                    if float(w.get("x") or 0.0) > width * 0.095 and str(w.get("text") or "").strip()
                ]
                if rest_words:
                    rest_x = float(words[1].get("x") or (width * 0.1))
                    content_lines.append((w0y, rest_x, " ".join(rest_words)))

        if not matched_label:
            if _is_winrt_option_badge(text, lx, words, width):
                option_markers.append((text[0].upper(), ly))
            else:
                content_lines.append((ly, lx, text))

    # Sắp xếp nhãn lựa chọn theo chiều dọc Y và khử trùng nhãn nếu có
    option_markers.sort(key=lambda pair: pair[1])
    dedup_markers: list[tuple[str, float]] = []
    seen_labels: set[str] = set()
    for lbl, my in option_markers:
        if lbl in seen_labels:
            continue
        seen_labels.add(lbl)
        dedup_markers.append((lbl, my))

    content_lines.sort(key=lambda item: (item[0], item[1]))
    question_lines: list[str] = []
    options_lines: dict[str, list[str]] = {lbl: [] for lbl, _ in dedup_markers}

    first_opt_y = dedup_markers[0][1] if dedup_markers else float("inf")
    for ly, lx, text in content_lines:
        if ly < first_opt_y - 16.0:
            question_lines.append(text)
        elif dedup_markers and lx > width * 0.09:
            assigned = dedup_markers[0][0]
            for idx, (lbl, my) in enumerate(dedup_markers):
                next_y = dedup_markers[idx + 1][1] - 16.0 if idx + 1 < len(dedup_markers) else float("inf")
                if my - 16.0 <= ly < next_y:
                    assigned = lbl
                    break
            options_lines[assigned].append(text)

    # Bỏ dòng số thứ tự / "Question: 1" đứng lẻ ở đầu (ví dụ "16", "23", "Question: I")
    while question_lines and re.fullmatch(
        r"(?:question\s*[:.]?\s*)?(?:\d{1,3}|[ivx]{1,4})[.)]?",
        question_lines[0].strip(),
        re.IGNORECASE,
    ):
        question_lines = question_lines[1:]

    question = " ".join(question_lines).strip()
    options_dict = {lbl: " ".join(parts).strip() for lbl, parts in options_lines.items()}

    q_lower = question.lower()
    if any(phrase in q_lower for phrase in _MULTI_SELECT_PHRASES):
        multi_select = True

    error = ""
    if not question:
        error = "Windows OCR không trích xuất được nội dung câu hỏi"

    return {
        "question": question,
        "options": options_dict,
        "multi_select": multi_select,
        "error": error,
        "model": model_tag,
        "ocr_at": datetime.now().isoformat(timespec="seconds"),
    }


def _invoke_gemini_json(
    client: Any,
    model: str,
    inputs: list[dict[str, Any]],
    schema: dict[str, Any],
    limiter: _RateLimiter,
    system_instruction: str = _SYSTEM_INSTRUCTION,
) -> dict[str, Any]:
    """Gọi Gemini Interactions API trả JSON với rate-limit và retry backoff cho lỗi 429/5xx."""
    last_exc: Exception | None = None
    for attempt in range(1, config.GEMINI_MAX_RETRIES + 1):
        limiter.wait_slot()
        try:
            interaction = client.interactions.create(
                model=model,
                system_instruction=system_instruction,
                input=inputs,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema,
                },
                store=False,
            )
            output_text = getattr(interaction, "output_text", None) or ""
            if not output_text.strip():
                raise ValueError("Gemini trả về nội dung rỗng.")
            parsed = json.loads(output_text)
            if not isinstance(parsed, dict):
                raise ValueError("Gemini trả về JSON không phải object.")
            return parsed
        except Exception as exc:
            last_exc = exc
            if _is_recitation_error(exc):
                # Không retry vô ích với cùng request bị bộ lọc recitation chặn
                raise
            if _is_rate_limit_or_transient(exc) and attempt < config.GEMINI_MAX_RETRIES:
                wait_s = _extract_retry_delay(exc, default_wait=min(90.0, 5.0 * (2 ** (attempt - 1))))
                logger.warning(
                    "Máy chủ Gemini tạm bận/429 (lần %d/%d) — chờ %.1fs rồi thử lại...",
                    attempt,
                    config.GEMINI_MAX_RETRIES,
                    wait_s,
                )
                time.sleep(wait_s)
                continue
            raise

    raise RuntimeError(f"Gọi Gemini thất bại sau {config.GEMINI_MAX_RETRIES} lần thử: {last_exc}")


def _call_gemini_batch(
    client: Any,
    model: str,
    batch: list[dict[str, Any]],
    limiter: _RateLimiter,
) -> dict[int, dict[str, Any]]:
    """Gửi một lô ảnh lên Gemini API và trả về dict {image_index(1-based): result}."""
    inputs: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                f"Hãy OCR nguyên văn {len(batch)} ảnh câu hỏi sau đây. "
                f"Đánh số image_index từ 1 đến {len(batch)} theo đúng thứ tự từng ảnh."
            ),
        }
    ]
    for idx, entry in enumerate(batch, start=1):
        img_bytes = entry["image_path"].read_bytes()
        b64_data = base64.b64encode(img_bytes).decode("ascii")
        inputs.append({"type": "text", "text": f"--- ẢNH {idx} ---"})
        inputs.append(
            {
                "type": "image",
                "mime_type": _detect_mime_type(entry["image_path"]),
                "data": b64_data,
            }
        )

    parsed = _invoke_gemini_json(
        client=client,
        model=model,
        inputs=inputs,
        schema=_OCR_RESPONSE_SCHEMA,
        limiter=limiter,
    )
    items = parsed.get("items", [])
    results: dict[int, dict[str, Any]] = {}
    for pos, raw_item in enumerate(items, start=1):
        if not isinstance(raw_item, dict):
            continue
        img_idx = int(raw_item.get("image_index") or pos)
        if 1 <= img_idx <= len(batch):
            results[img_idx] = _normalize_ocr_item(raw_item, model=model)
    return results


def _call_gemini_single_with_fallback(
    client: Any,
    primary_model: str,
    item: dict[str, Any],
    limiter: _RateLimiter,
) -> dict[str, Any]:
    """Đọc 1 ảnh đơn lẻ trên primary_model; mọi lỗi hoặc kết quả thiếu lựa chọn đều fallback sang Windows WinRT OCR."""
    expected_ans = str(item.get("expected_ai_answer") or "")
    img_bytes = item["image_path"].read_bytes()
    b64_data = base64.b64encode(img_bytes).decode("ascii")
    mime_type = _detect_mime_type(item["image_path"])

    def _try_windows_ocr(reason: str) -> dict[str, Any] | None:
        try:
            win_result = _ocr_with_windows_winrt(item["image_path"])
            if not win_result.get("error"):
                logger.info(
                    "Ảnh %s %s — đã chuyển sang Windows OCR cục bộ thành công.",
                    item["label"],
                    reason,
                )
            return win_result
        except Exception as win_exc:
            logger.warning("Windows OCR dự phòng cho %s cũng thất bại: %s", item["label"], win_exc)
            return None

    try:
        inputs = [
            {
                "type": "text",
                "text": "Chép nguyên văn câu hỏi và các lựa chọn trong ảnh này (image_index = 1).",
            },
            {"type": "image", "mime_type": mime_type, "data": b64_data},
        ]
        parsed = _invoke_gemini_json(
            client=client,
            model=primary_model,
            inputs=inputs,
            schema=_OCR_RESPONSE_SCHEMA,
            limiter=limiter,
        )
        items = parsed.get("items", [])
        if items and isinstance(items[0], dict):
            result = _normalize_ocr_item(items[0], model=primary_model)
            if is_ocr_record_valid(result, expected_ai_answer=expected_ans, strict_options=True):
                return result
            win_result = _try_windows_ocr("trả thiếu câu hỏi/lựa chọn từ Gemini")
            if win_result and is_ocr_record_valid(win_result, expected_ai_answer=expected_ans, strict_options=False):
                return win_result
            return result
        raise ValueError("Gemini không trả phần tử nào cho ảnh đơn.")
    except Exception as exc:
        reason = "bị Gemini chặn recitation" if _is_recitation_error(exc) else f"gặp lỗi Gemini ({exc})"
        win_result = _try_windows_ocr(reason)
        if win_result is not None and not win_result.get("error"):
            return win_result

        err_msg = f"Lỗi gọi Gemini: {exc}"
        if win_result is not None and win_result.get("error"):
            err_msg = f"{err_msg} | Windows OCR: {win_result['error']}"
        return {
            "question": "",
            "options": {},
            "multi_select": False,
            "error": err_msg,
            "model": primary_model,
            "ocr_at": datetime.now().isoformat(timespec="seconds"),
        }


def _write_exam_ocr_file(raw_data: dict[str, Any], cache: dict[str, dict[str, Any]]) -> tuple[int, int]:
    """Ghi file data/ocr/<exam_id>.json kết hợp dữ liệu raw và cache OCR. Trả về (ok_count, error_count)."""
    exam_id = raw_data["exam_id"]
    out_path = config.OCR_DIR / f"{exam_id}.json"
    ok_count = 0
    err_count = 0
    questions_out: list[dict[str, Any]] = []

    for q in raw_data.get("questions", []):
        img_rel = q.get("image_file", "")
        img_path = config.BASE_DIR / img_rel if img_rel else None
        sha = compute_sha256(img_path) if img_path and img_path.exists() else ""
        ocr_data = cache.get(sha) if sha else None

        if ocr_data and not ocr_data.get("error"):
            status = "ok"
            ok_count += 1
        elif ocr_data and ocr_data.get("error"):
            status = "error"
            err_count += 1
        else:
            status = "missing"
            err_count += 1

        merged_q = dict(q)
        merged_q["image_sha256"] = sha
        merged_q["ocr_status"] = status
        merged_q["ocr"] = ocr_data
        questions_out.append(merged_q)

    payload = {
        "subject": raw_data.get("subject", ""),
        "exam_id": exam_id,
        "exam_name": raw_data.get("exam_name", exam_id),
        "exam_title": raw_data.get("exam_title", ""),
        "exam_type": raw_data.get("exam_type", ""),
        "total_questions": raw_data.get("total_questions", len(questions_out)),
        "ocr_ok_count": ok_count,
        "ocr_error_count": err_count,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "questions": questions_out,
    }
    _save_json_atomic(out_path, payload)
    return ok_count, err_count


def run_ocr(subject: str | None = None) -> None:
    """Chạy OCR cho các ảnh đã thu thập trong data/raw/ và lưu cache theo SHA-256."""
    _install_http_log_filter()
    config.ensure_dirs()
    raw_files = sorted(config.RAW_DIR.glob("*.json"))
    if not raw_files:
        raise RuntimeError(
            "Chưa có dữ liệu đề nào trong data/raw/. Hãy chạy bước Thu thập đề (scrape) trước."
        )

    target_subject = subject.strip().upper() if subject else None
    exams_data: list[dict[str, Any]] = []
    for raw_file in raw_files:
        try:
            data = json.loads(raw_file.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Bỏ qua file raw lỗi %s: %s", raw_file, exc)
            continue
        if target_subject and str(data.get("subject", "")).upper() != target_subject:
            continue
        exams_data.append(data)

    if not exams_data:
        raise RuntimeError(
            f"Không tìm thấy dữ liệu đề nào cho môn {target_subject or '(tất cả)'} trong data/raw/."
        )

    cache = _load_cache()
    pending_by_hash: dict[str, dict[str, Any]] = {}
    cached_hits = 0

    for exam in exams_data:
        for q in exam.get("questions", []):
            img_rel = q.get("image_file", "")
            img_path = config.BASE_DIR / img_rel if img_rel else None
            if not img_path or not img_path.exists():
                logger.warning("Thiếu file ảnh %s (đề %s câu %s).", img_rel, exam.get("exam_name"), q.get("index"))
                continue
            sha = compute_sha256(img_path)
            existing = cache.get(sha)
            expected_ans = str(q.get("ai_answer") or "")
            if is_ocr_record_valid(existing, expected_ai_answer=expected_ans, strict_options=False):
                cached_hits += 1
                continue
            if sha not in pending_by_hash:
                pending_by_hash[sha] = {
                    "sha256": sha,
                    "image_path": img_path,
                    "label": f"{exam.get('exam_name')} Câu {q.get('index')}",
                    "expected_ai_answer": expected_ans,
                }

    pending_list = list(pending_by_hash.values())
    logger.info(
        "OCR môn=%s | %d đề | Đã có cache: %d ảnh | Cần gọi Gemini: %d ảnh mới.",
        target_subject or "TẤT CẢ",
        len(exams_data),
        cached_hits,
        len(pending_list),
    )

    if pending_list:
        api_key = _load_api_key()
        if not api_key or api_key == "your_gemini_api_key_here":
            raise RuntimeError(
                "Chưa cấu hình GEMINI_API_KEY. Hãy điền API key vào file .env "
                "(hoặc trong mục Cài đặt của Extension) trước khi chạy OCR."
            )

        genai, _errors = _require_genai()
        model = _get_model_name()
        batch_size = config.GEMINI_BATCH_SIZE
        limiter = _RateLimiter(config.GEMINI_RPM_LIMIT)

        logger.info("Khởi tạo Gemini client | model=%s | batch=%d | rpm_limit=%d", model, batch_size, config.GEMINI_RPM_LIMIT)
        client = genai.Client(api_key=api_key, http_options={"timeout": 45_000})

        total_batches = (len(pending_list) + batch_size - 1) // batch_size
        done_images = 0

        for batch_num in range(total_batches):
            start = batch_num * batch_size
            batch = pending_list[start : start + batch_size]
            labels = ", ".join(item["label"] for item in batch)
            logger.info("Gửi lô OCR %d/%d (%d ảnh): %s", batch_num + 1, total_batches, len(batch), labels)

            batch_results: dict[int, dict[str, Any]] = {}
            batch_error: Exception | None = None
            try:
                batch_results = _call_gemini_batch(client, model=model, batch=batch, limiter=limiter)
            except Exception as exc:
                batch_error = exc
                if len(batch) > 1:
                    if _is_recitation_error(exc):
                        logger.warning(
                            "Lô OCR %d/%d bị bộ lọc bản quyền/recitation chặn khi gộp %d ảnh — tự động tách lẻ từng ảnh để đọc lại...",
                            batch_num + 1,
                            total_batches,
                            len(batch),
                        )
                    else:
                        logger.warning(
                            "Lô OCR %d/%d lỗi (%s) — tự động tách lẻ từng ảnh để thử lại...",
                            batch_num + 1,
                            total_batches,
                            exc,
                        )

            for idx, item in enumerate(batch, start=1):
                result = batch_results.get(idx)
                if result is not None and not result.get("error"):
                    cache[item["sha256"]] = result
                    done_images += 1
                    continue

                if batch_error is not None or result is None:
                    logger.info("Đọc lẻ ảnh: %s", item["label"])
                    single_result = _call_gemini_single_with_fallback(
                        client=client,
                        primary_model=model,
                        item=item,
                        limiter=limiter,
                    )
                    cache[item["sha256"]] = single_result
                    done_images += 1
                    _save_cache_atomic(cache)
                    if single_result.get("error"):
                        logger.warning("  ✗ %s lỗi: %s", item["label"], single_result["error"])
                    else:
                        logger.info(
                            "  ✓ %s OK (%s) — (%d/%d ảnh)",
                            item["label"],
                            single_result.get("model", model),
                            done_images,
                            len(pending_list),
                        )
                else:
                    cache[item["sha256"]] = result
                    done_images += 1

            _save_cache_atomic(cache)
            logger.info(
                "Đã lưu cache sau lô %d/%d (%d/%d ảnh).",
                batch_num + 1,
                total_batches,
                done_images,
                len(pending_list),
            )
    else:
        logger.info("Tất cả ảnh đã có trong cache OCR, không cần gọi Gemini API.")

    for exam in exams_data:
        ok_cnt, err_cnt = _write_exam_ocr_file(exam, cache)
        logger.info(
            "Đã cập nhật OCR đề %s: %d OK, %d lỗi/thiếu -> data/ocr/%s.json",
            exam.get("exam_name"),
            ok_cnt,
            err_cnt,
            exam["exam_id"],
        )

    logger.info("Hoàn tất OCR.")
