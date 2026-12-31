"""CLI chính cho tool thu thập, OCR, lọc trùng và xuất câu hỏi từ futhanhlam.tech."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

import bridge_server
import config
import export
import merge
import ocr
import repair
import scraper


def _configure_stdio_utf8() -> None:
    """Đảm bảo xuất tiếng Việt không lỗi mã hoá trên Windows PowerShell/CMD."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Giá trị phải là số nguyên dương: {value}") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError(f"Giá trị phải lớn hơn 0: {value}")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    """Khởi tạo bộ phân tích tham số dòng lệnh."""
    parser = argparse.ArgumentParser(
        prog="main.py",
        description=(
            "Tool Python (Playwright + Gemini API) tự động thu thập câu hỏi trắc nghiệm "
            "từ futhanhlam.tech, OCR ảnh, lọc trùng giữa các đề và xuất bản tổng hợp."
        ),
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=False,
        help="Chạy trình duyệt ẩn (mặc định hiện trình duyệt).",
    )
    parser.add_argument(
        "--browser",
        choices=("auto", "brave", "edge", "chrome", "chromium"),
        default=config.BROWSER_TYPE,
        help="Chọn trình duyệt sử dụng (mặc định: auto - tự tìm Chrome/Brave/Edge).",
    )

    subparsers = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    # login
    login_parser = subparsers.add_parser(
        "login",
        help="Mở trình duyệt chính thức (Brave/Chrome/Edge) để tự đăng nhập Google và lưu phiên vào ./browser_profile.",
    )
    login_parser.add_argument(
        "--headless",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Cờ tùy chọn (lệnh login luôn mở giao diện để bạn đăng nhập).",
    )
    login_parser.add_argument(
        "--browser",
        choices=("auto", "brave", "edge", "chrome", "chromium"),
        default=argparse.SUPPRESS,
        help="Chọn trình duyệt sử dụng (mặc định: auto - tự tìm Chrome/Brave/Edge).",
    )
    login_parser.add_argument(
        "--reset",
        action="store_true",
        default=False,
        help="Xoá sạch ./browser_profile cũ và tạo hồ sơ đăng nhập mới.",
    )

    # inspect
    inspect_parser = subparsers.add_parser(
        "inspect",
        help="Mở URL, cho phép chụp nhiều màn hình liên tiếp (HTML/PNG/metadata) vào debug/.",
    )
    inspect_parser.add_argument(
        "--url",
        required=True,
        help="URL cần mở để dò cấu trúc (ví dụ: https://futhanhlam.tech/subjects/ENW493C).",
    )
    inspect_parser.add_argument(
        "--headless",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Cờ tùy chọn (lệnh inspect luôn mở giao diện để bạn thao tác).",
    )
    inspect_parser.add_argument(
        "--browser",
        choices=("auto", "brave", "edge", "chrome", "chromium"),
        default=argparse.SUPPRESS,
        help="Chọn trình duyệt sử dụng (mặc định: auto - ưu tiên trình duyệt đã dùng lúc login).",
    )

    # scrape
    scrape_parser = subparsers.add_parser(
        "scrape",
        help="Thu thập câu hỏi và ảnh từ danh sách đề của một môn.",
    )
    scrape_parser.add_argument(
        "--subject",
        required=True,
        help="Mã môn học (ví dụ: ENW493C).",
    )
    scrape_parser.add_argument(
        "--type",
        dest="exam_type",
        choices=("FE", "PE", "all"),
        default="all",
        help="Loại đề cần lấy: FE, PE hoặc all (mặc định: all).",
    )
    scrape_parser.add_argument(
        "--limit",
        type=_positive_int,
        default=None,
        help="Giới hạn số đề cần thu thập (dùng để chạy thử, ví dụ: --limit 1).",
    )
    scrape_parser.add_argument(
        "--headless",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Chạy trình duyệt ẩn (mặc định hiện trình duyệt).",
    )
    scrape_parser.add_argument(
        "--browser",
        choices=("auto", "brave", "edge", "chrome", "chromium"),
        default=argparse.SUPPRESS,
        help="Chọn trình duyệt sử dụng (mặc định: auto - ưu tiên trình duyệt đã dùng lúc login).",
    )

    # ocr
    ocr_parser = subparsers.add_parser(
        "ocr",
        help="Đọc nội dung câu hỏi trong ảnh bằng Gemini API.",
    )
    ocr_parser.add_argument(
        "--subject",
        default=None,
        help="Tùy chọn chỉ OCR các đề thuộc mã môn này.",
    )

    # merge
    merge_parser = subparsers.add_parser(
        "merge",
        help="Chuẩn hoá, lọc trùng và gộp câu hỏi giữa các đề của một môn.",
    )
    merge_parser.add_argument(
        "--subject",
        required=True,
        help="Mã môn học cần lọc trùng và gộp (ví dụ: ENW493C).",
    )

    # export
    export_parser = subparsers.add_parser(
        "export",
        help="Xuất bản tổng hợp ra file Markdown (output/<MA_MON>.md) và HTML học tập (output/<MA_MON>.html).",
    )
    export_parser.add_argument(
        "--subject",
        required=True,
        help="Mã môn học cần xuất file (ví dụ: ENW493C).",
    )

    # html
    html_parser = subparsers.add_parser(
        "html",
        help="Chuyển file Markdown (.md) sang trang HTML học tập tương tác.",
    )
    html_parser.add_argument(
        "--subject",
        default=None,
        help="Mã môn học (chuyển từ output/<MA_MON>.md).",
    )
    html_parser.add_argument(
        "--file",
        dest="md_file",
        default=None,
        help="Đường dẫn tới file .md bất kỳ muốn chuyển sang .html.",
    )
    html_parser.add_argument(
        "--open",
        dest="open_browser",
        action="store_true",
        default=False,
        help="Tự mở trang HTML vừa tạo trên trình duyệt.",
    )

    # repair
    repair_parser = subparsers.add_parser(
        "repair",
        help="Tự quét & khắc phục câu thiếu/hỏng ảnh hoặc lỗi OCR, rồi tự gộp và xuất lại file.",
    )
    repair_parser.add_argument(
        "--subject",
        required=True,
        help="Mã môn học cần khắc phục lỗi (ví dụ: ENW493C).",
    )
    repair_parser.add_argument(
        "--offline",
        action="store_true",
        default=False,
        help="Chỉ dùng Windows OCR cục bộ (không gọi Gemini API) khi sửa các câu lỗi OCR.",
    )
    repair_parser.add_argument(
        "--headless",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Chạy trình duyệt ẩn nếu cần tải lại ảnh bị hỏng/thiếu.",
    )
    repair_parser.add_argument(
        "--browser",
        choices=("auto", "brave", "edge", "chrome", "chromium"),
        default=argparse.SUPPRESS,
        help="Chọn trình duyệt sử dụng khi tải lại ảnh.",
    )

    # bridge
    bridge_parser = subparsers.add_parser(
        "bridge",
        help="Chạy server cục bộ (127.0.0.1:8765) để Browser Extension bấm nút gọi Python.",
    )
    bridge_parser.add_argument(
        "--port",
        type=_positive_int,
        default=8765,
        help="Cổng localhost lắng nghe (mặc định: 8765).",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _configure_stdio_utf8()
    config.setup_logging()

    parser = build_parser()
    args = parser.parse_args(argv)
    headless = bool(getattr(args, "headless", False))
    browser_type = str(getattr(args, "browser", config.BROWSER_TYPE))

    try:
        if args.command == "login":
            scraper.run_login(headless=headless, browser_type=browser_type, reset=args.reset)
        elif args.command == "inspect":
            scraper.run_inspect(url=args.url, headless=headless, browser_type=browser_type)
        elif args.command == "scrape":
            scraper.run_scrape(
                subject=args.subject.upper(),
                exam_type=args.exam_type,
                limit=args.limit,
                headless=headless,
                browser_type=browser_type,
            )
        elif args.command == "ocr":
            subject = args.subject.upper() if args.subject else None
            ocr.run_ocr(subject=subject)
        elif args.command == "merge":
            merge.run_merge(subject=args.subject.upper())
        elif args.command == "export":
            export.run_export(subject=args.subject.upper())
        elif args.command == "html":
            export.run_html(
                subject=args.subject.upper() if args.subject else None,
                md_file=args.md_file,
                open_browser=bool(args.open_browser),
            )
        elif args.command == "repair":
            repair.run_repair(
                subject=args.subject.upper(),
                offline_ocr=bool(args.offline),
                headless=headless,
                browser_type=browser_type,
            )
        elif args.command == "bridge":
            bridge_server.run_bridge(port=args.port)
        else:
            parser.error(f"Lệnh không hợp lệ: {args.command}")
    except NotImplementedError as exc:
        print(f"\n[Chưa kích hoạt] {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nĐã dừng bởi người dùng.", file=sys.stderr)
        return 130

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
