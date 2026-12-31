"""Cấu hình chung cho tool thu thập và tổng hợp đề thi futhanhlam.tech."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # Cho phép chạy --help trước khi cài thư viện ngoài.
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"

if load_dotenv is not None and ENV_FILE.exists():
    load_dotenv(dotenv_path=ENV_FILE)

# Địa chỉ gốc của trang web
BASE_URL = "https://futhanhlam.tech"

# Đường dẫn thư mục dữ liệu
BROWSER_PROFILE_DIR = BASE_DIR / "browser_profile"
PROFILE_INFO_FILE = BROWSER_PROFILE_DIR / ".tool_browser_info.json"
DEBUG_DIR = BASE_DIR / "debug"

# Cấu hình trình duyệt hệ thống (auto, brave, chrome, edge, chromium)
BROWSER_TYPE = os.getenv("BROWSER_TYPE", "auto").strip().lower() or "auto"
BROWSER_EXECUTABLE_PATH = os.getenv("BROWSER_EXECUTABLE_PATH", "").strip()
DATA_DIR = BASE_DIR / "data"
IMAGES_DIR = DATA_DIR / "images"
RAW_DIR = DATA_DIR / "raw"
OCR_CACHE_FILE = DATA_DIR / "ocr_cache.json"
OCR_DIR = DATA_DIR / "ocr"
MERGED_DIR = DATA_DIR / "merged"
OUTPUT_DIR = BASE_DIR / "output"

# Cấu hình thời gian chờ và retry cho scraper
QUESTION_DELAY_RANGE = (1.0, 2.0)
EXAM_DELAY_RANGE = (3.0, 5.0)
PAGE_TIMEOUT_MS = 45_000
QUESTION_SWITCH_TIMEOUT_MS = 10_000
QUESTION_SWITCH_RETRIES = 3


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


# Cấu hình Gemini OCR
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
GEMINI_BATCH_SIZE = max(1, min(10, _env_int("GEMINI_BATCH_SIZE", 5)))
GEMINI_RPM_LIMIT = max(1, _env_int("GEMINI_RPM_LIMIT", 10))
GEMINI_MAX_RETRIES = max(1, _env_int("GEMINI_MAX_RETRIES", 5))

# Cấu hình lọc trùng
FUZZY_THRESHOLD = _env_float("FUZZY_THRESHOLD", 90.0)


def ensure_dirs() -> None:
    """Tạo các thư mục làm việc cần thiết nếu chưa tồn tại."""
    for directory in (
        BROWSER_PROFILE_DIR,
        DEBUG_DIR,
        DATA_DIR,
        IMAGES_DIR,
        RAW_DIR,
        OCR_DIR,
        MERGED_DIR,
        OUTPUT_DIR,
    ):
        directory.mkdir(parents=True, exist_ok=True)


def setup_logging(level: int = logging.INFO) -> None:
    """Cấu hình logging tiếng Việt chuẩn UTF-8 ra console."""
    root_logger = logging.getLogger()
    if root_logger.handlers:
        root_logger.setLevel(level)
        return

    handler = logging.StreamHandler(stream=sys.stdout)
    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    handler.setFormatter(formatter)
    root_logger.setLevel(level)
    root_logger.addHandler(handler)
