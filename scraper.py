"""Module điều khiển trình duyệt: đăng nhập (login), dò cấu trúc trang (inspect) và thu thập đề (scrape)."""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import random
import re
import shutil
import socket
import subprocess
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

import config
from site_selectors import EXAM_PAGE, MODAL_VIEWER, SUBJECT_PAGE

logger = logging.getLogger(__name__)

_COUNTER_RE = re.compile(r"(\d+)\s*/\s*(\d+)")
_MEDIA_ID_RE = re.compile(r"/media-gateway/([^/?#]+)")
_EXAM_ID_RE = re.compile(r"/exams/([^/?#]+)")
_QUESTION_COUNT_RE = re.compile(r"(\d+)\s*(?:câu|ảnh|mục)", re.IGNORECASE)
_TOTAL_VOTES_RE = re.compile(r"(\d+)\s*người", re.IGNORECASE)


def _require_playwright():
    """Import Playwright theo kiểu lazy và hướng dẫn cài đặt nếu thiếu."""
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise SystemExit(
            "Chưa cài đặt Playwright. Hãy chạy:\n"
            "  pip install -r requirements.txt\n"
            "  playwright install chromium"
        ) from exc
    return sync_playwright, PlaywrightTimeoutError


def _require_pillow():
    """Import Pillow để kiểm tra và lưu ảnh gốc sang PNG lossless."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise SystemExit(
            "Chưa cài đặt Pillow. Hãy chạy:\n"
            "  pip install -r requirements.txt"
        ) from exc
    return Image


def clean_dom_text(raw: str) -> str:
    """Chuẩn hoá Unicode NFC, loại bỏ ký tự ẩn nhóm Cf (zero-width) và chuẩn hoá khoảng trắng."""
    if not raw:
        return ""
    text = unicodedata.normalize("NFC", raw)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.split("\n")]
    compact = "\n".join(lines)
    compact = re.sub(r"\n{3,}", "\n\n", compact)
    return compact.strip()


def parse_counter_text(text: str) -> tuple[int, int] | None:
    """Đọc bộ đếm 'i / N' thành tuple (i, N)."""
    cleaned = clean_dom_text(text)
    match = _COUNTER_RE.search(cleaned)
    if not match:
        return None
    current, total = int(match.group(1)), int(match.group(2))
    if current <= 0 or total <= 0:
        return None
    return (current, total)


def extract_media_id(url: str) -> str:
    """Trích xuất định danh media_id từ URL /media-gateway/<media_id>?... (hỗ trợ UUID, q_*, BANK__*, v.v.)."""
    if not url:
        return ""
    match = _MEDIA_ID_RE.search(url)
    return urllib.parse.unquote(match.group(1)).strip() if match else ""


def parse_ai_answer_letters(title_text: str) -> str:
    """Từ 'ĐÁP ÁN AI (THAM KHẢO): D' hoặc 'A, C' chỉ lấy chữ cái đáp án in hoa."""
    cleaned = clean_dom_text(title_text)
    if not cleaned:
        return ""
    after_colon = cleaned.split(":", 1)[1] if ":" in cleaned else cleaned
    after_colon = after_colon.upper()
    # Chỉ lấy các chữ cái đơn lẻ A-Z (hỗ trợ cả đáp án đơn và nhiều đáp án như "A, C" hoặc "A/C")
    tokens = re.findall(r"\b([A-H])\b", after_colon)
    if not tokens:
        return ""
    seen: list[str] = []
    for tok in tokens:
        if tok not in seen:
            seen.append(tok)
    return ",".join(seen)


def _safe_exists(path: Path) -> bool:
    """Kiểm tra file tồn tại an toàn trên Windows (tránh PermissionError ở một số thư mục hệ thống)."""
    try:
        return path.is_file()
    except OSError:
        return False


def _browser_candidates() -> list[tuple[str, Path]]:
    """Danh sách đường dẫn trình duyệt Chromium chính thức phổ biến trên Windows."""
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local_app_data = os.environ.get("LOCALAPPDATA", "")

    candidates: list[tuple[str, Path]] = []

    chrome_paths = [
        Path(program_files) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(program_files_x86) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    brave_paths = [
        Path(program_files) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
        Path(program_files_x86) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
    ]
    edge_paths = [
        Path(program_files_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(program_files) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    ]

    if local_app_data:
        chrome_paths.append(Path(local_app_data) / "Google" / "Chrome" / "Application" / "chrome.exe")
        brave_paths.append(Path(local_app_data) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe")

    for p in chrome_paths:
        candidates.append(("chrome", p))
    for p in brave_paths:
        candidates.append(("brave", p))
    for p in edge_paths:
        candidates.append(("edge", p))

    return candidates


def find_system_browser(browser_type: str | None = None) -> tuple[str, Path] | None:
    """Tìm trình duyệt hệ thống (Chrome / Brave / Edge).

    Trả về tuple `(tên_trình_duyệt, đường_dẫn_exe)` hoặc `None` nếu không tìm thấy
    hoặc người dùng chọn `chromium` (dùng Chromium kèm Playwright).
    """
    requested = (browser_type or config.BROWSER_TYPE or "auto").strip().lower()
    if requested == "chromium":
        return None

    if config.BROWSER_EXECUTABLE_PATH:
        custom_path = Path(config.BROWSER_EXECUTABLE_PATH)
        if _safe_exists(custom_path):
            name = requested if requested in ("chrome", "brave", "edge") else custom_path.stem.lower()
            return (name, custom_path)
        logger.warning(
            "Không tìm thấy trình duyệt tại BROWSER_EXECUTABLE_PATH=%s, sẽ tự dò tìm trình duyệt hệ thống.",
            config.BROWSER_EXECUTABLE_PATH,
        )

    candidates = _browser_candidates()
    if requested in ("chrome", "brave", "edge"):
        for name, path in candidates:
            if name == requested and _safe_exists(path):
                return (name, path)
        logger.warning("Không tìm thấy trình duyệt '%s' đã chỉ định, sẽ tự dò tìm trình duyệt khác.", requested)

    for name, path in candidates:
        if _safe_exists(path):
            return (name, path)

    return None


def _read_profile_info() -> dict[str, str] | None:
    """Đọc thông tin trình duyệt đã gắn với ./browser_profile."""
    if not config.PROFILE_INFO_FILE.exists():
        return None
    try:
        data = json.loads(config.PROFILE_INFO_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("executable"):
            return {
                "browser_name": str(data.get("browser_name", "")),
                "executable": str(data.get("executable", "")),
            }
    except Exception as exc:
        logger.debug("Không đọc được %s: %s", config.PROFILE_INFO_FILE, exc)
    return None


def _write_profile_info(browser_name: str, executable: str) -> None:
    """Ghi thông tin trình duyệt đã gắn với ./browser_profile."""
    config.BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "browser_name": browser_name,
        "executable": executable,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    config.PROFILE_INFO_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _prepare_profile_for_browser(browser_name: str, executable: str, reset: bool = False) -> None:
    """Đảm bảo ./browser_profile tương thích với trình duyệt đang dùng.

    Nếu người dùng truyền `reset=True`, hoặc profile cũ được tạo bởi trình duyệt khác
    (ví dụ Chromium thử nghiệm cũ), xoá sạch và tạo mới để tránh lỗi khoá mã hoá cookie.
    """
    profile_dir = config.BROWSER_PROFILE_DIR
    need_reset = reset

    if profile_dir.exists() and any(profile_dir.iterdir()):
        info = _read_profile_info()
        if info is None:
            logger.info("Phát hiện ./browser_profile cũ (tạo bằng Chromium thử nghiệm), sẽ làm mới cho %s.", browser_name)
            need_reset = True
        elif Path(info["executable"]).resolve() != Path(executable).resolve():
            logger.info(
                "Phát hiện ./browser_profile gắn với %s khác với %s hiện tại, sẽ làm mới profile.",
                info.get("browser_name") or info["executable"],
                browser_name,
            )
            need_reset = True

    if need_reset and profile_dir.exists():
        logger.info("Đang làm mới thư mục profile: %s", profile_dir)
        shutil.rmtree(profile_dir, ignore_errors=True)
        if profile_dir.exists() and any(profile_dir.iterdir()):
            logger.warning(
                "Không thể xoá hoàn toàn %s (có thể một cửa sổ trình duyệt của profile này đang mở).",
                profile_dir,
            )

    profile_dir.mkdir(parents=True, exist_ok=True)
    _write_profile_info(browser_name, executable)


def _resolve_browser_for_cdp(browser_type: str | None = None) -> tuple[str, Path] | None:
    """Chọn trình duyệt cho inspect/scrape: ưu tiên trình duyệt đã dùng lúc login."""
    requested = (browser_type or config.BROWSER_TYPE or "auto").strip().lower()
    if requested == "chromium":
        return None

    if requested == "auto":
        info = _read_profile_info()
        if info and info.get("executable"):
            exe = Path(info["executable"])
            if _safe_exists(exe):
                return (info.get("browser_name") or exe.stem.lower(), exe)

    return find_system_browser(requested)


def _find_free_port() -> int:
    """Chọn một cổng TCP trống trên 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


_PROFILE_CLEANUP_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$target = [string]$env:QUIZ_PROFILE_DIR
if (-not $target) { exit 0 }
$targetLower = $target.ToLowerInvariant()
$procs = Get-CimInstance Win32_Process -Filter "Name='chrome.exe' OR Name='brave.exe' OR Name='msedge.exe' OR Name='chromium.exe'"
foreach ($p in $procs) {
  $cmd = [string]$p.CommandLine
  if ($cmd -and $cmd.ToLowerInvariant().Contains($targetLower)) {
    [Console]::Out.WriteLine($p.ProcessId)
  }
}
"""


def _is_profile_locked() -> bool:
    """Kiểm tra ./browser_profile có đang bị tiến trình trình duyệt khác khoá hay không."""
    profile_dir = config.BROWSER_PROFILE_DIR
    lock_path = profile_dir / "lockfile"
    if lock_path.exists():
        try:
            with lock_path.open("ab"):
                pass
        except OSError:
            return True
    if (profile_dir / "SingletonLock").exists():
        return True
    return False


def _kill_process_tree(pid: int, force: bool = True) -> None:
    """Kết thúc tiến trình trình duyệt cùng toàn bộ tiến trình con của nó."""
    if pid <= 0:
        return
    if os.name == "nt":
        cmd = ["taskkill", "/PID", str(pid), "/T"]
        if force:
            cmd.append("/F")
        try:
            subprocess.run(cmd, capture_output=True, check=False, timeout=10)
        except Exception as exc:
            logger.debug("taskkill thất bại cho PID %s: %s", pid, exc)
    else:
        try:
            import signal

            os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
        except OSError:
            pass


def _find_profile_browser_pids() -> list[int]:
    """Tìm các PID trình duyệt đang dùng đúng thư mục ./browser_profile (không đụng trình duyệt cá nhân)."""
    if os.name != "nt":
        return []
    profile_str = str(config.BROWSER_PROFILE_DIR.resolve())
    env = os.environ.copy()
    env["QUIZ_PROFILE_DIR"] = profile_str
    encoded_cmd = base64.b64encode(_PROFILE_CLEANUP_PS.encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=10,
        )
        pids: list[int] = []
        for line in (proc.stdout or "").splitlines():
            s = line.strip()
            if s.isdigit():
                pids.append(int(s))
        return list(dict.fromkeys(pids))
    except Exception as exc:
        logger.debug("Không dò được PID trình duyệt của ./browser_profile: %s", exc)
        return []


def _cleanup_stale_profile_browsers() -> None:
    """Tự động đóng gọn tiến trình trình duyệt cũ còn giữ khoá ./browser_profile."""
    if not _is_profile_locked():
        return

    logger.info("Phát hiện tiến trình trình duyệt cũ đang giữ ./browser_profile — đang tự động đóng gọn...")

    # Lượt 1: đóng nhẹ để trình duyệt kịp lưu cookie nếu là cửa sổ đăng nhập đang mở
    pids = _find_profile_browser_pids()
    for pid in pids:
        _kill_process_tree(pid, force=False)

    grace_deadline = time.monotonic() + 1.8
    while time.monotonic() < grace_deadline:
        if not _is_profile_locked():
            return
        time.sleep(0.2)

    # Lượt 2: ép đóng toàn bộ cây tiến trình headless/mồ côi còn bám lockfile
    pids = _find_profile_browser_pids()
    for pid in pids:
        _kill_process_tree(pid, force=True)

    force_deadline = time.monotonic() + 3.0
    while time.monotonic() < force_deadline:
        if not _is_profile_locked():
            return
        time.sleep(0.2)


def _wait_for_cdp(port: int, proc: subprocess.Popen[Any], timeout_s: float = 15.0) -> None:
    """Chờ cổng remote debugging CDP của trình duyệt sẵn sàng."""
    url = f"http://127.0.0.1:{port}/json/version"
    deadline = time.monotonic() + timeout_s

    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(
                "Có một cửa sổ trình duyệt của ./browser_profile vẫn đang mở "
                "(hoặc trình duyệt vừa tự thoát). Hãy đóng cửa sổ đó rồi chạy lại lệnh."
            )
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.25)

    raise TimeoutError(
        f"Không kết nối được tới cổng điều khiển trình duyệt (127.0.0.1:{port}) sau {timeout_s:.0f} giây."
    )


def _launch_persistent_context(playwright: Any, headless: bool = False):
    """Fallback: mở Chromium kèm Playwright với ./browser_profile."""
    config.BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    logger.info("Dùng Chromium kèm Playwright với profile: %s", config.BROWSER_PROFILE_DIR)

    launch_kwargs: dict[str, Any] = {
        "user_data_dir": str(config.BROWSER_PROFILE_DIR),
        "headless": headless,
    }
    if headless:
        launch_kwargs["viewport"] = {"width": 1440, "height": 900}
    else:
        launch_kwargs["no_viewport"] = True
        launch_kwargs["args"] = ["--start-maximized"]

    context = playwright.chromium.launch_persistent_context(**launch_kwargs)
    context.set_default_timeout(config.PAGE_TIMEOUT_MS)
    return context


@contextmanager
def _open_browser_context(
    playwright: Any,
    headless: bool = False,
    browser_type: str | None = None,
) -> Iterator[Any]:
    """Mở context trình duyệt dùng chung ./browser_profile (ưu tiên trình duyệt hệ thống qua CDP)."""
    found = _resolve_browser_for_cdp(browser_type)
    if found is None:
        context = _launch_persistent_context(playwright, headless=headless)
        try:
            yield context
        finally:
            _safe_close_context(context)
        return

    browser_name, exe_path = found
    config.BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    port = _find_free_port()

    cmd = [
        str(exe_path),
        f"--user-data-dir={config.BROWSER_PROFILE_DIR}",
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-mode",
    ]
    if headless:
        cmd.extend(["--headless=new", "--window-size=1440,900"])
    else:
        cmd.append("--start-maximized")
    cmd.append("about:blank")

    logger.info("Khởi chạy trình duyệt %s (%s) với profile: %s", browser_name, exe_path, config.BROWSER_PROFILE_DIR)
    _cleanup_stale_profile_browsers()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    browser = None
    try:
        _wait_for_cdp(port, proc, timeout_s=15.0)
        browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        context.set_default_timeout(config.PAGE_TIMEOUT_MS)
        yield context
    finally:
        if browser is not None:
            closed_via_cdp = False
            try:
                cdp = browser.new_browser_cdp_session()
                cdp.send("Browser.close")
                closed_via_cdp = True
            except Exception as exc:
                logger.debug("Không gửi được Browser.close qua browser CDP session: %s", exc)

            if not closed_via_cdp:
                try:
                    if browser.contexts and browser.contexts[0].pages:
                        cdp = browser.contexts[0].new_cdp_session(browser.contexts[0].pages[0])
                        cdp.send("Browser.close")
                except Exception as exc:
                    logger.debug("Bỏ qua lỗi khi gửi Browser.close qua page CDP session: %s", exc)

            try:
                browser.close()
            except Exception as exc:
                logger.debug("Bỏ qua lỗi khi đóng kết nối CDP: %s", exc)

        if proc.poll() is None:
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                logger.debug("Trình duyệt chưa thoát sau 3 giây, tiến hành đóng cả cây tiến trình (PID %s).", proc.pid)
                _kill_process_tree(proc.pid, force=True)
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()

        if _is_profile_locked():
            _cleanup_stale_profile_browsers()


def _get_or_create_page(context: Any):
    """Tái sử dụng tab đầu tiên đang mở hoặc tạo tab mới."""
    open_pages = [page for page in context.pages if not page.is_closed()]
    if open_pages:
        return open_pages[0]
    return context.new_page()


def _select_active_page(context: Any):
    """Chọn tab đang hoạt động để lưu HTML/screenshot khi có nhiều tab mở."""
    open_pages = [page for page in context.pages if not page.is_closed()]
    if not open_pages:
        return None

    if len(open_pages) == 1:
        return open_pages[0]

    for page in reversed(open_pages):
        try:
            if page.evaluate("() => document.hasFocus()"):
                return page
        except Exception:
            continue
    return open_pages[-1]


def _safe_close_context(context: Any) -> None:
    """Đóng context an toàn để đảm bảo phiên đăng nhập được ghi xuống ổ đĩa."""
    try:
        context.close()
    except Exception as exc:
        logger.debug("Bỏ qua lỗi khi đóng trình duyệt (có thể đã đóng trước đó): %s", exc)


def _extract_page_metadata(page: Any) -> dict[str, Any]:
    """Trích xuất tóm tắt URL, title, iframe, img và background-image phục vụ Bước 0."""
    script = """
    () => {
      const imgs = Array.from(document.querySelectorAll('img')).slice(0, 50).map((img) => {
        const rect = img.getBoundingClientRect();
        return {
          src: img.getAttribute('src') || '',
          currentSrc: img.currentSrc || '',
          srcset: img.getAttribute('srcset') || '',
          alt: img.getAttribute('alt') || '',
          className: img.className || '',
          width: Math.round(rect.width),
          height: Math.round(rect.height),
          naturalWidth: img.naturalWidth || 0,
          naturalHeight: img.naturalHeight || 0,
        };
      });

      const bgElements = [];
      for (const el of document.querySelectorAll('*')) {
        if (bgElements.length >= 50) break;
        const style = window.getComputedStyle(el);
        const bg = style.backgroundImage;
        if (bg && bg !== 'none') {
          const rect = el.getBoundingClientRect();
          bgElements.push({
            tag: el.tagName.toLowerCase(),
            id: el.id || '',
            className: typeof el.className === 'string' ? el.className : '',
            backgroundImage: bg,
            width: Math.round(rect.width),
            height: Math.round(rect.height),
          });
        }
      }

      return {
        url: window.location.href,
        title: document.title || '',
        iframeCount: document.querySelectorAll('iframe').length,
        imgCount: document.querySelectorAll('img').length,
        imagesSample: imgs,
        backgroundImageCount: bgElements.length,
        backgroundImagesSample: bgElements,
      };
    }
    """
    return page.evaluate(script)


def _build_unique_capture_paths(timestamp: str) -> tuple[Path, Path, Path, str]:
    """Tạo bộ đường dẫn HTML/PNG/metadata không ghi đè nếu chụp cùng một giây."""
    config.DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    suffix = ""
    index = 1
    while True:
        stem = f"page_{timestamp}{suffix}"
        html_path = config.DEBUG_DIR / f"{stem}.html"
        png_path = config.DEBUG_DIR / f"{stem}.png"
        meta_path = config.DEBUG_DIR / f"{stem}_meta.json"
        if not html_path.exists() and not png_path.exists() and not meta_path.exists():
            return html_path, png_path, meta_path, stem
        index += 1
        suffix = f"_{index}"


def run_login(
    headless: bool = False,
    browser_type: str | None = None,
    reset: bool = False,
) -> None:
    """Mở trình duyệt chính thức (thuần tuý, không gắn tự động hoá) để đăng nhập Google OAuth."""
    if headless:
        logger.warning(
            "Lệnh login yêu cầu thao tác đăng nhập thủ công nên sẽ tự chuyển sang chế độ hiện trình duyệt."
        )

    config.ensure_dirs()
    found = find_system_browser(browser_type)

    if found is None:
        logger.warning(
            "Không tìm thấy Chrome/Brave/Edge trên máy (hoặc bạn chọn chromium). "
            "Sẽ mở Chromium kèm Playwright — lưu ý Google OAuth có thể chặn trình duyệt thử nghiệm."
        )
        sync_playwright, PlaywrightTimeoutError = _require_playwright()
        with sync_playwright() as playwright:
            context = _launch_persistent_context(playwright, headless=False)
            try:
                page = _get_or_create_page(context)
                try:
                    page.goto(f"{config.BASE_URL}/account/login", wait_until="domcontentloaded")
                except PlaywrightTimeoutError:
                    logger.warning("Trang tải hơi chậm, bạn vẫn có thể tiếp tục đăng nhập.")
                input("\nNhấn Enter sau khi đã đăng nhập xong...")
            finally:
                _safe_close_context(context)
        return

    browser_name, exe_path = found
    _cleanup_stale_profile_browsers()
    _prepare_profile_for_browser(browser_name, str(exe_path), reset=reset)

    login_url = f"{config.BASE_URL}/account/login"
    cmd = [
        str(exe_path),
        f"--user-data-dir={config.BROWSER_PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-mode",
        login_url,
    ]

    print("\n=== ĐĂNG NHẬP FU THANH LAM (TRÌNH DUYỆT CHÍNH THỨC) ===")
    print(f"Trình duyệt sử dụng: {browser_name.upper()} ({exe_path})")
    print(f"Profile riêng của tool: {config.BROWSER_PROFILE_DIR}")
    print("  (Tách biệt hoàn toàn khỏi cửa sổ trình duyệt cá nhân đang mở của bạn)\n")
    print("Các bước:")
    print("  1. Trên cửa sổ trình duyệt vừa mở, bấm đăng nhập Google như bình thường.")
    print("  2. Chờ trình duyệt chuyển về futhanhlam.tech và thấy tài khoản đã đăng nhập.")
    print("  3. Đóng cửa sổ trình duyệt vừa mở đó lại (bấm nút X). Tool sẽ tự động lưu phiên!\n")

    start_time = time.monotonic()
    proc = subprocess.Popen(cmd)

    try:
        proc.wait()
    except KeyboardInterrupt:
        print()
        logger.warning("Nhận tín hiệu dừng, đang đóng trình duyệt để lưu phiên...")
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        return

    elapsed = time.monotonic() - start_time
    if elapsed < 1.5:
        logger.warning(
            "Trình duyệt đóng quá nhanh (%.1fs). Có thể một cửa sổ của ./browser_profile đang mở sẵn — "
            "hãy đóng hết cửa sổ đó rồi chạy lại `python main.py login`.",
            elapsed,
        )
        return

    _write_profile_info(browser_name, str(exe_path))
    logger.info("Đã lưu phiên đăng nhập thành công tại %s (trình duyệt: %s).", config.BROWSER_PROFILE_DIR, browser_name)


def run_inspect(
    url: str,
    headless: bool = False,
    browser_type: str | None = None,
) -> None:
    """Mở trình duyệt tới URL và cho phép chụp nhiều màn hình liên tiếp vào debug/."""
    if headless:
        logger.warning(
            "Lệnh inspect cần bạn thao tác thủ công tới đúng màn hình nên sẽ tự chuyển sang chế độ hiện trình duyệt."
        )
        headless = False

    sync_playwright, PlaywrightTimeoutError = _require_playwright()
    config.ensure_dirs()

    with sync_playwright() as playwright:
        with _open_browser_context(playwright, headless=headless, browser_type=browser_type) as context:
            page = _get_or_create_page(context)
            logger.info("Đang mở URL: %s", url)
            try:
                page.goto(url, wait_until="domcontentloaded")
            except PlaywrightTimeoutError:
                logger.warning(
                    "Quá thời gian chờ domcontentloaded khi mở %s. Bạn vẫn có thể thao tác tiếp trên trình duyệt.",
                    url,
                )

            print("\n=== DÒ CẤU TRÚC TRANG (INSPECT - CHỤP NHIỀU LẦN) ===")
            print("Cách dùng:")
            print("  - Thao tác trên trình duyệt tới màn hình cần chụp rồi nhấn ENTER để lưu.")
            print("  - Trình duyệt VẪN GIỮ MỞ để bạn bấm tiếp sang màn hình khác và nhấn ENTER lần nữa:")
            print("      Ví dụ: Lần 1 ở Trang đề (lưới 30 câu) → bấm vào Câu 1 mở modal → Lần 2 chụp Modal.")
            print("  - Gõ q rồi nhấn ENTER (hoặc đóng cửa sổ trình duyệt) khi chụp xong.\n")

            capture_count = 0
            while True:
                try:
                    user_input = input("[Enter = chụp màn hình | q + Enter = kết thúc]: ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    print()
                    logger.info("Kết thúc inspect.")
                    break

                if user_input in ("q", "quit", "exit"):
                    logger.info("Đã hoàn tất inspect (tổng cộng %d lần chụp).", capture_count)
                    break

                try:
                    open_pages = [p for p in context.pages if not p.is_closed()]
                except Exception:
                    logger.info("Cửa sổ trình duyệt đã đóng, kết thúc inspect.")
                    break

                if not open_pages:
                    logger.info("Không còn tab trình duyệt nào đang mở, kết thúc inspect.")
                    break

                logger.info("Danh sách tab đang mở (%d):", len(open_pages))
                for idx, open_page in enumerate(open_pages, start=1):
                    logger.info("  [%d] %s", idx, open_page.url)

                target_page = _select_active_page(context)
                if target_page is None:
                    logger.error("Không xác định được tab đang hoạt động.")
                    continue

                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                html_path, png_path, meta_path, _stem = _build_unique_capture_paths(timestamp)

                try:
                    html_content = target_page.content()
                    html_path.write_text(html_content, encoding="utf-8")
                    target_page.screenshot(path=str(png_path), full_page=False)
                except Exception as exc:
                    logger.error("Không thể chụp tab %s: %s", target_page.url, exc)
                    continue

                capture_count += 1
                logger.info("Đã lưu lần #%d (tab: %s):", capture_count, target_page.url)
                logger.info("  HTML: %s", html_path)
                logger.info("  PNG : %s", png_path)

                try:
                    metadata = _extract_page_metadata(target_page)
                    metadata["capturedAt"] = timestamp
                    metadata["openTabs"] = [p.url for p in open_pages]
                    meta_path.write_text(
                        json.dumps(metadata, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    logger.info(
                        "  META: %s (img=%s, iframe=%s, background-image=%s)",
                        meta_path,
                        metadata.get("imgCount", 0),
                        metadata.get("iframeCount", 0),
                        metadata.get("backgroundImageCount", 0),
                    )
                except Exception as exc:
                    logger.warning("Không thể trích xuất metadata bổ sung (HTML và PNG đã được lưu): %s", exc)


# ---------------------------------------------------------------------------
# SCRAPE LOGIC (Bước 2)
# ---------------------------------------------------------------------------


def _sleep_random(delay_range: tuple[float, float]) -> None:
    low, high = delay_range
    time.sleep(random.uniform(low, high))


def _ensure_logged_in(page: Any) -> None:
    """Kiểm tra nhanh trạng thái đăng nhập trên trang futhanhlam.tech."""
    is_logged_out = page.evaluate(
        """
        ({ loginSel, logoutSel }) => {
          const hasLogout = Boolean(document.querySelector(logoutSel));
          const loginLink = document.querySelector(loginSel);
          const loginVisible = Boolean(loginLink && loginLink.offsetParent !== null);
          return !hasLogout && loginVisible;
        }
        """,
        {"loginSel": SUBJECT_PAGE.login_link, "logoutSel": SUBJECT_PAGE.logout_form},
    )
    if is_logged_out:
        raise RuntimeError(
            "Phiên đăng nhập chưa có hoặc đã hết hạn. Hãy chạy `python main.py login` để đăng nhập lại."
        )


def _extract_exam_rows_from_current_page(page: Any, subject: str, exam_type: str) -> list[dict[str, Any]]:
    """Đọc danh sách đề từ các dòng .exam-list-row (tránh thẻ honeypot ẩn)."""
    raw_rows = page.evaluate(
        """
        (cfg) => {
          const rows = Array.from(document.querySelectorAll(cfg.examRow));
          return rows.map((row) => {
            const codeLink = row.querySelector(cfg.codeLink);
            const viewLink = row.querySelector(cfg.viewLink);
            const href = (viewLink && viewLink.getAttribute('href'))
              || (codeLink && codeLink.getAttribute('href'))
              || '';
            const isFe = Boolean(row.querySelector(cfg.badgeFe));
            const isPe = Boolean(row.querySelector(cfg.badgePe));
            const name = codeLink ? (codeLink.textContent || '').trim() : '';
            let title = '';
            if (codeLink && codeLink.nextElementSibling && codeLink.nextElementSibling.tagName === 'SPAN') {
              title = (codeLink.nextElementSibling.textContent || '').trim();
            }
            const fullText = (row.innerText || row.textContent || '').trim();
            return { href, isFe, isPe, name, title, fullText };
          });
        }
        """,
        {
            "examRow": SUBJECT_PAGE.exam_row,
            "codeLink": SUBJECT_PAGE.exam_code_link,
            "viewLink": SUBJECT_PAGE.view_exam_link,
            "badgeFe": SUBJECT_PAGE.badge_fe,
            "badgePe": SUBJECT_PAGE.badge_pe,
        },
    )

    results: list[dict[str, Any]] = []
    wanted_type = exam_type.upper()

    for row in raw_rows:
        href = str(row.get("href") or "").strip()
        if not href.startswith("/exams/"):
            continue
        id_match = _EXAM_ID_RE.search(href)
        if not id_match:
            continue
        exam_id = id_match.group(1)

        if row.get("isFe"):
            detected_type = "FE"
        elif row.get("isPe"):
            detected_type = "PE"
        else:
            detected_type = "OTHER"

        if wanted_type in ("FE", "PE") and detected_type != wanted_type:
            continue

        exam_name = clean_dom_text(str(row.get("name") or "")) or exam_id
        exam_title = clean_dom_text(str(row.get("title") or ""))
        full_text = clean_dom_text(str(row.get("fullText") or ""))

        count_match = _QUESTION_COUNT_RE.search(full_text)
        question_count = int(count_match.group(1)) if count_match else 0

        exam_url = urllib.parse.urljoin(config.BASE_URL, href)
        results.append(
            {
                "subject": subject,
                "exam_id": exam_id,
                "exam_name": exam_name,
                "exam_title": exam_title,
                "exam_type": detected_type,
                "exam_url": exam_url,
                "listed_question_count": question_count,
            }
        )

    return results


def _collect_subject_exams(
    page: Any,
    subject: str,
    exam_type: str = "all",
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Mở trang môn, lọc loại đề và thu thập danh sách đề (hỗ trợ phân trang)."""
    tab_param = {"FE": "fe", "PE": "pe"}.get(exam_type.upper(), "exams")
    subject_url = f"{config.BASE_URL}/subjects/{subject}"
    logger.info("Đang mở trang môn: %s", subject_url)
    page.goto(subject_url, wait_until="domcontentloaded")
    page.wait_for_selector("main.fuo-main .fuo-tabs-bar", timeout=config.PAGE_TIMEOUT_MS)
    _ensure_logged_in(page)

    if tab_param in ("fe", "pe"):
        tab_selector = SUBJECT_PAGE.tab_fe if tab_param == "fe" else SUBJECT_PAGE.tab_pe
        tab_loc = page.locator(tab_selector).first
        if tab_loc.count() > 0:
            logger.info("Đang lọc tab đề %s...", exam_type.upper())
            tab_loc.click()
            page.wait_for_load_state("domcontentloaded")
            page.wait_for_selector(SUBJECT_PAGE.exam_row, timeout=config.PAGE_TIMEOUT_MS)
        else:
            filtered_url = f"{subject_url}?tab={tab_param}"
            logger.info("Không thấy nút tab, chuyển trực tiếp tới %s", filtered_url)
            page.goto(filtered_url, wait_until="domcontentloaded")
            page.wait_for_selector(SUBJECT_PAGE.exam_row, timeout=config.PAGE_TIMEOUT_MS)

    collected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    visited_urls: set[str] = set()
    pending_urls: list[str] = [page.url]

    while pending_urls:
        current_url = pending_urls.pop(0)
        if current_url in visited_urls:
            continue
        visited_urls.add(current_url)

        if page.url != current_url:
            logger.info("Đang mở trang phân trang: %s", current_url)
            page.goto(current_url, wait_until="domcontentloaded")
            page.wait_for_selector(SUBJECT_PAGE.exam_row, timeout=config.PAGE_TIMEOUT_MS)

        page_exams = _extract_exam_rows_from_current_page(page, subject=subject, exam_type=exam_type)
        for exam in page_exams:
            if exam["exam_id"] in seen_ids:
                continue
            seen_ids.add(exam["exam_id"])
            collected.append(exam)
            if limit is not None and len(collected) >= limit:
                return collected

        pagination_hrefs = page.evaluate(
            """
            (sel) => Array.from(document.querySelectorAll(sel))
              .map((a) => a.getAttribute('href') || '')
              .filter(Boolean)
            """,
            SUBJECT_PAGE.pagination_links,
        )
        for href in pagination_hrefs:
            full_url = urllib.parse.urljoin(config.BASE_URL, href)
            if full_url not in visited_urls and full_url not in pending_urls:
                pending_urls.append(full_url)

    return collected


def _image_path_for_question(exam_id: str, question_index: int) -> Path:
    return config.IMAGES_DIR / exam_id / f"q{question_index:02d}.png"


def _raw_path_for_exam(exam_id: str) -> Path:
    return config.RAW_DIR / f"{exam_id}.json"


def _load_existing_exam_progress(exam_id: str) -> dict[str, Any] | None:
    raw_path = _raw_path_for_exam(exam_id)
    if not raw_path.exists():
        return None
    try:
        data = json.loads(raw_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception as exc:
        logger.warning("Không đọc được file tiến độ cũ %s: %s (sẽ thu thập lại).", raw_path, exc)
    return None


def _is_question_complete(exam_id: str, record: dict[str, Any] | None) -> bool:
    if not record:
        return False
    try:
        idx = int(record.get("index", 0))
    except (TypeError, ValueError):
        return False
    if idx <= 0:
        return False
    img_path = _image_path_for_question(exam_id, idx)
    return img_path.exists() and img_path.stat().st_size > 0


def _is_exam_complete(exam_id: str, data: dict[str, Any] | None, listed_count: int = 0) -> bool:
    if not data or not data.get("completed"):
        return False
    total = int(data.get("total_questions") or listed_count or 0)
    if total <= 0:
        return False
    questions_map = {
        int(q["index"]): q
        for q in data.get("questions", [])
        if isinstance(q, dict) and q.get("index") is not None
    }
    return all(_is_question_complete(exam_id, questions_map.get(i)) for i in range(1, total + 1))


def _save_exam_progress_atomic(raw_path: Path, payload: dict[str, Any]) -> None:
    """Ghi tiến độ đề thi an toàn theo kiểu atomic (.tmp -> replace) sau mỗi câu."""
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = raw_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, raw_path)


def _dismiss_promo_modal_if_open(page: Any) -> None:
    """Đóng popup quảng cáo nếu tự bật lên trên trang đề."""
    try:
        promo_open = page.locator(EXAM_PAGE.promo_modal_open).first
        if promo_open.count() > 0 and promo_open.is_visible():
            close_btn = page.locator(EXAM_PAGE.promo_close_button).first
            if close_btn.count() > 0 and close_btn.is_visible():
                close_btn.click()
            else:
                page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            logger.debug("Đã đóng popup quảng cáo trên trang đề.")
    except Exception as exc:
        logger.debug("Bỏ qua kiểm tra popup quảng cáo: %s", exc)


def _read_modal_snapshot(page: Any) -> dict[str, Any]:
    """Đọc trạng thái hiện tại của modal câu hỏi trong một lần evaluate."""
    return page.evaluate(
        """
        (sel) => {
          const modal = document.querySelector(sel.modalOpen);
          const counterEl = document.querySelector(sel.counter);
          const titleEl = document.querySelector(sel.title);
          const imgEl = document.querySelector(sel.questionImg);
          const sidebarEl = document.querySelector(sel.sidebar);
          const commentsEl = document.querySelector(sel.comments);
          const pollCardEl = document.querySelector(sel.pollCard);
          const ansCardEl = document.querySelector(sel.ansCard);
          const ansToggleEl = document.querySelector(sel.ansToggle);
          const ansTitleEl = document.querySelector(sel.ansTitle);
          const expModePillEl = document.querySelector(sel.expModePill);
          const expBodyEl = document.querySelector(sel.expBody);
          const expModeBtn = document.querySelector(sel.expModeBtn);
          const pollSubEl = document.querySelector(sel.pollSub);
          const pollOptEls = Array.from(document.querySelectorAll(sel.pollOpt));

          const sidebarStyle = sidebarEl ? window.getComputedStyle(sidebarEl) : null;
          const sidebarVisible = Boolean(
            sidebarEl && sidebarStyle && sidebarStyle.display !== 'none' && sidebarStyle.visibility !== 'hidden'
              && sidebarEl.getBoundingClientRect().width > 20
          );

          const commentsText = commentsEl ? (commentsEl.innerText || commentsEl.textContent || '') : '';
          const commentsHtml = commentsEl ? commentsEl.innerHTML : '';

          const pollOptions = pollOptEls.map((btn) => {
            const keyEl = btn.querySelector(sel.pollKey);
            const cntEl = btn.querySelector(sel.pollCnt);
            const pctEl = btn.querySelector(sel.pollPct);
            const key = keyEl ? (keyEl.textContent || '').trim() : (btn.getAttribute('data-poll-opt') || '').trim();
            const cntText = cntEl ? (cntEl.textContent || '').trim() : '0';
            const pctText = pctEl ? (pctEl.textContent || '').trim() : '0%';
            return {
              key,
              count_text: cntText,
              percent_text: pctText,
            };
          });

          const extractCleanExpText = (el) => {
            if (!el) return '';
            const clone = el.cloneNode(true);
            clone.querySelectorAll('.katex-display').forEach((node) => {
              const ann = node.querySelector('annotation[encoding="application/x-tex"]');
              const tex = ann ? (ann.textContent || '').trim() : '';
              node.replaceWith(document.createTextNode(tex ? ` $$${tex}$$ ` : (node.textContent || '')));
            });
            clone.querySelectorAll('.katex').forEach((node) => {
              const ann = node.querySelector('annotation[encoding="application/x-tex"]');
              const tex = ann ? (ann.textContent || '').trim() : '';
              node.replaceWith(document.createTextNode(tex ? `$${tex}$` : (node.textContent || '')));
            });
            return (clone.textContent || '').trim();
          };

          const expBtnVisible = Boolean(
            expModeBtn && expModeBtn.offsetParent !== null && window.getComputedStyle(expModeBtn).display !== 'none'
          );

          let galleryQuestionId = '';
          let galleryHasAnswer = false;
          if (imgEl && Array.isArray(window.__FUO_PAGE_GALLERY__)) {
            const curSrc = imgEl.getAttribute('src') || imgEl.currentSrc || '';
            const hit = window.__FUO_PAGE_GALLERY__.find(
              (it) => it && ((it.media_id && curSrc.includes(it.media_id)) || it.src === curSrc)
            );
            if (hit) {
              if (hit.question_id) {
                galleryQuestionId = String(hit.question_id);
              }
              galleryHasAnswer = Boolean(hit.has_answer);
            }
          }

          return {
            modalOpen: Boolean(modal),
            counterText: counterEl ? (counterEl.textContent || '').trim() : '',
            titleText: titleEl ? (titleEl.textContent || '').trim() : '',
            imgSrc: imgEl ? (imgEl.currentSrc || imgEl.getAttribute('src') || '') : '',
            imgComplete: Boolean(imgEl && imgEl.complete && imgEl.naturalWidth > 0),
            imgNaturalWidth: imgEl ? (imgEl.naturalWidth || 0) : 0,
            imgNaturalHeight: imgEl ? (imgEl.naturalHeight || 0) : 0,
            sidebarVisible,
            commentsLoading: commentsText.includes('Đang tải'),
            commentsText,
            commentsHtml,
            hasAnswerCard: Boolean(ansCardEl),
            ansToggleExpanded: ansToggleEl ? ansToggleEl.getAttribute('aria-expanded') : null,
            aiAnswerRaw: ansTitleEl ? (ansTitleEl.textContent || '').trim() : '',
            aiExplanationMode: expModePillEl ? (expModePillEl.textContent || '').trim() : '',
            aiExplanationRaw: expBodyEl ? extractCleanExpText(expBodyEl) : '',
            expBtnVisible,
            expBtnIsShort: Boolean(expModeBtn && expModeBtn.classList.contains(sel.expShortClass)),
            galleryQuestionId,
            galleryHasAnswer,
            pollMediaId: pollCardEl ? (pollCardEl.getAttribute('data-poll-media-id') || '') : '',
            pollSummaryRaw: pollSubEl ? (pollSubEl.textContent || '').trim() : '',
            pollOptions,
          };
        }
        """,
        {
            "modalOpen": MODAL_VIEWER.modal_open,
            "counter": MODAL_VIEWER.counter,
            "title": MODAL_VIEWER.title,
            "questionImg": MODAL_VIEWER.question_image,
            "sidebar": MODAL_VIEWER.sidebar,
            "comments": MODAL_VIEWER.comments_container,
            "pollCard": MODAL_VIEWER.poll_card,
            "ansCard": MODAL_VIEWER.answer_card,
            "ansToggle": MODAL_VIEWER.answer_toggle_button,
            "ansTitle": MODAL_VIEWER.ai_answer_title,
            "expModePill": MODAL_VIEWER.ai_explanation_mode_pill,
            "expBody": MODAL_VIEWER.ai_explanation_body,
            "expModeBtn": MODAL_VIEWER.explanation_mode_button,
            "expShortClass": MODAL_VIEWER.explanation_short_class,
            "pollSub": MODAL_VIEWER.poll_summary,
            "pollOpt": MODAL_VIEWER.poll_option,
            "pollKey": MODAL_VIEWER.poll_option_key,
            "pollCnt": MODAL_VIEWER.poll_option_count,
            "pollPct": MODAL_VIEWER.poll_option_percent,
        },
    )


def _ensure_sidebar_and_explanation_expanded(page: Any) -> dict[str, Any]:
    """Đảm bảo khung bên phải mở và đáp án AI được hiện (không cần mở lời giải chi tiết)."""
    snap = _read_modal_snapshot(page)

    if not snap["sidebarVisible"]:
        toggle = page.locator(MODAL_VIEWER.sidebar_toggle_button).first
        if toggle.count() > 0:
            logger.debug("Khung Đáp án & Bình luận đang ẩn, bấm mở lại...")
            toggle.click()
            page.wait_for_timeout(300)
            snap = _read_modal_snapshot(page)

    if snap["ansToggleExpanded"] == "false":
        ans_btn = page.locator(MODAL_VIEWER.answer_toggle_button).first
        if ans_btn.count() > 0:
            logger.debug("Đáp án AI đang bị thu gọn, bấm mở...")
            ans_btn.click()
            page.wait_for_timeout(250)
            snap = _read_modal_snapshot(page)

    return snap


def _wait_for_question_ready(
    page: Any,
    expected_index: int | None = None,
    prev_img_src: str = "",
    prev_comments_html: str = "",
    prev_index: int | None = None,
    timeout_ms: int | None = None,
) -> dict[str, Any]:
    """Chờ cho tới khi bộ đếm, ảnh và khung đáp án bên phải đồng bộ cho câu hỏi mới."""
    timeout_s = (timeout_ms or config.QUESTION_SWITCH_TIMEOUT_MS) / 1000.0
    start_t = time.monotonic()
    deadline = start_t + timeout_s
    last_snap: dict[str, Any] | None = None

    while time.monotonic() < deadline:
        snap = _read_modal_snapshot(page)
        last_snap = snap
        if not snap["modalOpen"]:
            time.sleep(0.15)
            continue

        if not snap["sidebarVisible"]:
            toggle = page.locator(MODAL_VIEWER.sidebar_toggle_button).first
            if toggle.count() > 0:
                try:
                    toggle.click()
                except Exception:
                    pass
                time.sleep(0.2)
                continue

        counter = parse_counter_text(snap["counterText"])
        if counter is None:
            time.sleep(0.15)
            continue
        cur_idx, _total = counter

        if expected_index is not None and cur_idx != expected_index:
            time.sleep(0.15)
            continue

        img_src = snap["imgSrc"]
        if not img_src or not snap["imgComplete"]:
            time.sleep(0.15)
            continue

        if prev_img_src and img_src == prev_img_src:
            time.sleep(0.15)
            continue

        if snap["commentsLoading"]:
            time.sleep(0.15)
            continue

        img_media_id = extract_media_id(img_src)
        gallery_qid = str(snap.get("galleryQuestionId") or "").strip()
        poll_media_id = str(snap.get("pollMediaId") or "").strip()
        valid_poll_ids = {x for x in (img_media_id, gallery_qid) if x}
        if poll_media_id and valid_poll_ids:
            if poll_media_id not in valid_poll_ids:
                time.sleep(0.15)
                continue
        elif prev_comments_html:
            comments_changed = snap["commentsHtml"] != prev_comments_html
            mentions_old_q = bool(prev_index is not None and f"Câu {prev_index}" in snap["commentsText"])
            if not comments_changed or mentions_old_q:
                time.sleep(0.15)
                continue

        sidebar_empty = not poll_media_id and not str(snap.get("commentsText") or "").strip()
        missing_expected_answer = bool(snap.get("galleryHasAnswer")) and not bool(snap.get("hasAnswerCard"))
        if (sidebar_empty or missing_expected_answer) and (time.monotonic() - start_t) < min(3.5, timeout_s * 0.6):
            time.sleep(0.15)
            continue

        return snap

    diag = ""
    if last_snap:
        diag = (
            f" [counter={last_snap.get('counterText')!r}, "
            f"img_media_id={extract_media_id(last_snap.get('imgSrc') or '')!r}, "
            f"poll_media_id={last_snap.get('pollMediaId')!r}, "
            f"commentsLoading={last_snap.get('commentsLoading')}]"
        )
    raise TimeoutError(
        f"Quá thời gian chờ tải dữ liệu câu hỏi (expected_index={expected_index}, timeout={timeout_s:.1f}s).{diag}"
    )


def _download_question_image(page: Any, img_url: str, output_path: Path) -> dict[str, Any]:
    """Tải ảnh gốc qua fetch trong phiên đăng nhập và lưu PNG lossless; fallback chụp phần tử ảnh."""
    Image = _require_pillow()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    raw_bytes: bytes | None = None
    source_mode = "fetch"
    for cache_mode in ("force-cache", "default"):
        try:
            payload = page.evaluate(
                """
                async ({ url, cacheMode }) => {
                  const resp = await fetch(url, { credentials: 'include', cache: cacheMode });
                  if (!resp.ok) {
                    throw new Error(`HTTP ${resp.status}`);
                  }
                  const buf = await resp.arrayBuffer();
                  const bytes = new Uint8Array(buf);
                  const chunk = 0x8000;
                  let binary = '';
                  for (let i = 0; i < bytes.length; i += chunk) {
                    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
                  }
                  return { b64: btoa(binary), contentType: resp.headers.get('content-type') || '' };
                }
                """,
                {"url": img_url, "cacheMode": cache_mode},
            )
            candidate = base64.b64decode(payload["b64"])
            if candidate:
                with Image.open(io.BytesIO(candidate)) as img:
                    img.load()
                    img.save(output_path, format="PNG")
                    return {
                        "mode": source_mode,
                        "width": img.width,
                        "height": img.height,
                        "content_type": payload.get("contentType", ""),
                    }
        except Exception as exc:
            logger.debug("Tải ảnh gốc (cache=%s) thất bại: %s", cache_mode, exc)

    logger.warning("Không tải được byte ảnh gốc từ %s, chuyển sang chụp đúng phần tử ảnh.", img_url)
    page.locator(MODAL_VIEWER.question_image).first.screenshot(path=str(output_path))
    with Image.open(output_path) as img:
        return {
            "mode": "element_screenshot",
            "width": img.width,
            "height": img.height,
            "content_type": "image/png",
        }


def _parse_poll_data(snap: dict[str, Any]) -> tuple[str, int, dict[str, dict[str, Any]]]:
    """Chuẩn hoá dữ liệu bình chọn từ snapshot modal."""
    poll_summary = clean_dom_text(str(snap.get("pollSummaryRaw") or ""))
    total_match = _TOTAL_VOTES_RE.search(poll_summary)
    poll_total_votes = int(total_match.group(1)) if total_match else 0

    poll_votes: dict[str, dict[str, Any]] = {}
    sum_counts = 0
    for opt in snap.get("pollOptions", []):
        key = clean_dom_text(str(opt.get("key") or "")).upper()
        if not key:
            continue
        cnt_match = re.search(r"\d+", str(opt.get("count_text") or ""))
        pct_match = re.search(r"\d+(?:[.,]\d+)?", str(opt.get("percent_text") or ""))
        count = int(cnt_match.group(0)) if cnt_match else 0
        percent = float(pct_match.group(0).replace(",", ".")) if pct_match else 0.0
        sum_counts += count
        poll_votes[key] = {"count": count, "percent": percent}

    if poll_total_votes == 0 and sum_counts > 0:
        poll_total_votes = sum_counts

    return poll_summary, poll_total_votes, poll_votes


def _open_question_modal_at(page: Any, target_index: int) -> None:
    """Bấm mở modal tại câu hỏi target_index (1-based)."""
    cards = page.locator(EXAM_PAGE.question_card)
    count = cards.count()
    if count == 0:
        raise RuntimeError("Không tìm thấy thẻ câu hỏi nào trên trang đề.")

    target_index = max(1, min(target_index, count))
    card = None

    by_attr = page.locator(f"{EXAM_PAGE.question_card}:has(button[data-question-index='{target_index}'])").first
    if by_attr.count() > 0:
        card = by_attr
    else:
        card = cards.nth(target_index - 1)

    thumb_btn = card.locator(EXAM_PAGE.open_modal_button).first
    thumb_btn.scroll_into_view_if_needed()
    thumb_btn.click()
    page.wait_for_selector(MODAL_VIEWER.modal_open, timeout=config.PAGE_TIMEOUT_MS)


def _advance_to_next_question(
    page: Any,
    expected_next_index: int,
    prev_index: int,
    prev_img_src: str,
    prev_comments_html: str,
) -> dict[str, Any]:
    """Chuyển sang câu tiếp theo (ArrowRight, fallback bấm nút next) và chờ dữ liệu đồng bộ."""
    last_error: Exception | None = None

    for attempt in range(1, config.QUESTION_SWITCH_RETRIES + 1):
        try:
            # Đảm bảo không đang focus vào textarea/input khi bấm phím mũi tên
            page.evaluate(
                """
                () => {
                  const el = document.activeElement;
                  if (el && (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT' || el.isContentEditable)) {
                    el.blur();
                  }
                }
                """
            )
            if attempt <= 2:
                page.keyboard.press("ArrowRight")
            else:
                logger.debug("Thử lần %d bằng nút chuyển câu kế tiếp (%s)", attempt, MODAL_VIEWER.next_button)
                page.locator(MODAL_VIEWER.next_button).first.click()

            return _wait_for_question_ready(
                page,
                expected_index=expected_next_index,
                prev_img_src=prev_img_src,
                prev_comments_html=prev_comments_html,
                prev_index=prev_index,
                timeout_ms=config.QUESTION_SWITCH_TIMEOUT_MS,
            )
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Chuyển sang Câu %d thất bại (lần %d/%d): %s",
                expected_next_index,
                attempt,
                config.QUESTION_SWITCH_RETRIES,
                exc,
            )
            if attempt < config.QUESTION_SWITCH_RETRIES:
                time.sleep(0.8)

    raise RuntimeError(
        f"Không thể chuyển sang Câu {expected_next_index} sau {config.QUESTION_SWITCH_RETRIES} lần thử. "
        f"Lỗi cuối: {last_error}"
    )


def _scrape_single_exam(page: Any, exam_info: dict[str, Any]) -> bool:
    """Thu thập một đề thi. Trả về True nếu có mở trình duyệt tải dữ liệu mới, False nếu bỏ qua."""
    exam_id = exam_info["exam_id"]
    exam_name = exam_info["exam_name"]
    raw_path = _raw_path_for_exam(exam_id)

    existing = _load_existing_exam_progress(exam_id)
    if _is_exam_complete(exam_id, existing, exam_info.get("listed_question_count", 0)):
        logger.info("[SKIP] %s (%s) đã thu thập đủ %s câu.", exam_name, exam_id, existing.get("total_questions"))
        return False

    questions_by_idx: dict[int, dict[str, Any]] = {}
    if existing:
        for item in existing.get("questions", []):
            if isinstance(item, dict) and item.get("index") is not None:
                idx = int(item["index"])
                if _is_question_complete(exam_id, item):
                    questions_by_idx[idx] = item

    logger.info("Đang mở đề %s (%s)...", exam_name, exam_info["exam_url"])
    page.goto(exam_info["exam_url"], wait_until="domcontentloaded")

    try:
        page.wait_for_selector(EXAM_PAGE.question_card, timeout=15_000)
    except Exception:
        logger.warning("[SKIP] Đề %s (%s) không có lưới ảnh câu hỏi (%s).", exam_name, exam_id, EXAM_PAGE.question_grid)
        return False

    _ensure_logged_in(page)
    # Chờ nhẹ để popup quảng cáo (nếu có) hiện lên rồi đóng gọn
    page.wait_for_timeout(800)
    _dismiss_promo_modal_if_open(page)

    grid_count = page.locator(EXAM_PAGE.question_card).count()
    start_idx = 1
    while start_idx <= grid_count and start_idx in questions_by_idx:
        start_idx += 1
    if start_idx > grid_count:
        start_idx = 1

    logger.info("Mở trình xem câu hỏi tại Câu %d (lưới có %d thẻ)...", start_idx, grid_count)
    _open_question_modal_at(page, start_idx)
    snap = _wait_for_question_ready(page, expected_index=start_idx)

    counter = parse_counter_text(snap["counterText"])
    if counter is None:
        raise RuntimeError(f"Không đọc được bộ đếm trên modal đề {exam_name}: {snap['counterText']!r}")
    current_idx, total_n = counter

    def _build_payload(completed: bool) -> dict[str, Any]:
        return {
            "subject": exam_info["subject"],
            "exam_id": exam_id,
            "exam_name": exam_name,
            "exam_title": exam_info.get("exam_title", ""),
            "exam_type": exam_info.get("exam_type", "OTHER"),
            "exam_url": exam_info["exam_url"],
            "total_questions": total_n,
            "completed": completed,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "questions": [questions_by_idx[k] for k in sorted(questions_by_idx)],
        }

    if existing and questions_by_idx:
        logger.info("Resume đề %s: đã có sẵn %d/%d câu hợp lệ.", exam_name, len(questions_by_idx), total_n)

    while True:
        snap = _ensure_sidebar_and_explanation_expanded(page)
        counter = parse_counter_text(snap["counterText"])
        if counter is None:
            raise RuntimeError(f"Mất bộ đếm ở đề {exam_name}: {snap['counterText']!r}")
        current_idx, total_n = counter

        img_src = snap["imgSrc"]
        media_id = extract_media_id(img_src) or snap.get("pollMediaId", "")
        img_path = _image_path_for_question(exam_id, current_idx)

        if not _is_question_complete(exam_id, questions_by_idx.get(current_idx)):
            img_info = _download_question_image(page, img_src, img_path)
            ai_answer_raw = clean_dom_text(str(snap.get("aiAnswerRaw") or ""))
            ai_answer = parse_ai_answer_letters(ai_answer_raw)

            record = {
                "index": current_idx,
                "counter": f"{current_idx} / {total_n}",
                "title": clean_dom_text(str(snap.get("titleText") or "")),
                "media_id": media_id,
                "image_url": img_src,
                "image_file": str(img_path.relative_to(config.BASE_DIR)).replace("\\", "/"),
                "image_mode": img_info["mode"],
                "image_width": img_info["width"],
                "image_height": img_info["height"],
                "ai_answer": ai_answer,
                "ai_answer_raw": ai_answer_raw,
                "scraped_at": datetime.now().isoformat(timespec="seconds"),
            }
            questions_by_idx[current_idx] = record
            _save_exam_progress_atomic(raw_path, _build_payload(completed=False))

            logger.info(
                "[%s] Câu %d/%d | Đáp án: %s | Ảnh: %s (%dx%d, %s)",
                exam_name,
                current_idx,
                total_n,
                ai_answer or "N/A",
                img_path.name,
                img_info["width"],
                img_info["height"],
                img_info["mode"],
            )
        else:
            logger.info("[%s] Câu %d/%d đã có sẵn, bỏ qua.", exam_name, current_idx, total_n)

        if current_idx >= total_n:
            all_done = all(_is_question_complete(exam_id, questions_by_idx.get(i)) for i in range(1, total_n + 1))
            _save_exam_progress_atomic(raw_path, _build_payload(completed=all_done))
            logger.info(
                "Hoàn tất đề %s: đã lưu %d/%d câu vào %s (completed=%s)",
                exam_name,
                len(questions_by_idx),
                total_n,
                raw_path,
                all_done,
            )
            break

        prev_img_src = img_src
        prev_comments_html = snap["commentsHtml"]
        prev_idx = current_idx

        _sleep_random(config.QUESTION_DELAY_RANGE)
        snap = _advance_to_next_question(
            page,
            expected_next_index=prev_idx + 1,
            prev_index=prev_idx,
            prev_img_src=prev_img_src,
            prev_comments_html=prev_comments_html,
        )

    return True


def run_scrape(
    subject: str,
    exam_type: str = "all",
    limit: int | None = None,
    headless: bool = False,
    browser_type: str | None = None,
) -> None:
    """Thu thập toàn bộ đề của môn học theo loại (FE/PE/all) với cơ chế lưu tiến độ & resume."""
    subject = subject.strip().upper()
    exam_type = exam_type.strip()
    if exam_type.upper() in ("FE", "PE"):
        exam_type = exam_type.upper()
    else:
        exam_type = "all"

    sync_playwright, _PlaywrightTimeoutError = _require_playwright()
    _require_pillow()
    config.ensure_dirs()

    logger.info(
        "Bắt đầu scrape môn=%s | loại=%s | limit=%s | headless=%s | browser=%s",
        subject,
        exam_type,
        limit,
        headless,
        browser_type or config.BROWSER_TYPE,
    )

    with sync_playwright() as playwright:
        with _open_browser_context(playwright, headless=headless, browser_type=browser_type) as context:
            page = _get_or_create_page(context)
            exams = _collect_subject_exams(page, subject=subject, exam_type=exam_type, limit=limit)

            if not exams:
                logger.warning("Không tìm thấy đề nào khớp điều kiện (môn=%s, loại=%s).", subject, exam_type)
                return

            logger.info("Tìm thấy %d đề cần xử lý:", len(exams))
            for idx, exam in enumerate(exams, start=1):
                logger.info(
                    "  [%d/%d] %s (%s) — %s câu — %s",
                    idx,
                    len(exams),
                    exam["exam_name"],
                    exam["exam_type"],
                    exam["listed_question_count"] or "?",
                    exam["exam_id"],
                )

            for idx, exam in enumerate(exams, start=1):
                logger.info("=== Xử lý đề %d/%d: %s ===", idx, len(exams), exam["exam_name"])
                did_scrape = _scrape_single_exam(page, exam)
                if did_scrape and idx < len(exams):
                    wait_s = random.uniform(*config.EXAM_DELAY_RANGE)
                    logger.info("Chờ %.1fs trước khi chuyển sang đề tiếp theo...", wait_s)
                    time.sleep(wait_s)

    logger.info("Hoàn tất toàn bộ phiên scrape môn %s.", subject)
