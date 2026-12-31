"""Module tự động chẩn đoán và khắc phục câu bị lỗi ảnh / không đọc được dữ liệu.

Quy trình 4 bước:
1. Quét `data/raw/` & `data/images/` phát hiện câu thiếu ảnh hoặc file PNG hỏng → mở trình duyệt tải bù.
2. Quét kết quả OCR bằng `ocr.is_ocr_record_valid(..., strict_options=True)` → đọc lại câu lỗi/rỗng/thiếu lựa chọn
   (ưu tiên Gemini ảnh đơn, tự động chuyển sang Windows WinRT OCR nếu Gemini lỗi/chặn hoặc khi dùng `--offline`).
3. Chạy lại `merge.run_merge(subject)` để cập nhật bản gộp và xoá cờ cảnh báo đã sửa xong.
4. Chạy lại `export.run_export(subject)` để xuất bản mới `.md`, `_anki.csv`, `.xlsx`
   (tự lưu `<SUBJECT>_fixed.xlsx` nếu file cũ đang mở trong Excel).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import config
import export
import merge
import ocr
import scraper

logger = logging.getLogger(__name__)

_MIN_VALID_IMAGE_BYTES = 256


def _is_valid_image_file(img_path: Path) -> bool:
    """Kiểm tra file ảnh tồn tại, không rỗng và mở/verify hợp lệ bằng Pillow."""
    if not img_path.exists():
        return False
    try:
        if img_path.stat().st_size <= _MIN_VALID_IMAGE_BYTES:
            return False
        from PIL import Image

        with Image.open(img_path) as img:
            img.verify()
        return True
    except Exception:
        return False


def _load_subject_raw_exams(subject: str) -> list[tuple[Path, dict[str, Any]]]:
    target = subject.strip().upper()
    items: list[tuple[Path, dict[str, Any]]] = []
    if not config.RAW_DIR.exists():
        return items
    for raw_file in sorted(config.RAW_DIR.glob("*.json")):
        try:
            data = json.loads(raw_file.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Bỏ qua file raw lỗi %s: %s", raw_file, exc)
            continue
        if isinstance(data, dict) and str(data.get("subject", "")).upper() == target:
            items.append((raw_file, data))
    return items


def _step1_repair_missing_or_corrupt_images(
    subject: str,
    headless: bool = False,
    browser_type: str | None = None,
) -> int:
    """Quét và tải lại các ảnh bị thiếu/hỏng cho những đề đã thu thập của môn học."""
    raw_exams = _load_subject_raw_exams(subject)
    exams_to_rescrape: list[dict[str, Any]] = []
    removed_bad_count = 0

    for raw_path, data in raw_exams:
        exam_id = str(data.get("exam_id") or "").strip()
        exam_name = str(data.get("exam_name") or exam_id)
        total_q = int(data.get("total_questions") or 0)
        questions = data.get("questions") or []

        good_questions: list[dict[str, Any]] = []
        bad_indices: list[int] = []
        seen_good: set[int] = set()

        for q in questions:
            if not isinstance(q, dict) or q.get("index") is None:
                continue
            idx = int(q["index"])
            img_rel = str(q.get("image_file") or "")
            img_path = config.BASE_DIR / img_rel if img_rel else (config.IMAGES_DIR / exam_id / f"q{idx:02d}.png")
            if _is_valid_image_file(img_path):
                good_questions.append(q)
                seen_good.add(idx)
            else:
                bad_indices.append(idx)
                if img_path.exists():
                    try:
                        img_path.unlink()
                    except OSError:
                        pass

        missing_indices = [i for i in range(1, total_q + 1) if i not in seen_good] if total_q > 0 else []
        need_rescrape = bool(bad_indices or missing_indices or not data.get("completed"))

        if need_rescrape:
            removed_bad_count += len(bad_indices)
            logger.warning(
                "Đề %s có vấn đề ảnh/câu: ảnh hỏng=%s, câu thiếu=%s, completed=%s → sẽ tải bù.",
                exam_name,
                bad_indices,
                missing_indices,
                data.get("completed"),
            )
            data["questions"] = good_questions
            data["completed"] = False
            data["updated_at"] = datetime.now().isoformat(timespec="seconds")
            scraper._save_exam_progress_atomic(raw_path, data)

            exams_to_rescrape.append(
                {
                    "subject": subject,
                    "exam_id": exam_id,
                    "exam_name": exam_name,
                    "exam_title": data.get("exam_title", ""),
                    "exam_type": data.get("exam_type", "OTHER"),
                    "exam_url": data.get("exam_url") or f"{config.BASE_URL}/exams/{exam_id}",
                    "listed_question_count": total_q,
                }
            )

    if not exams_to_rescrape:
        logger.info("[Bước 1/4] Toàn bộ %d đề của môn %s đều đủ câu và ảnh PNG hợp lệ.", len(raw_exams), subject)
        return 0

    logger.info("[Bước 1/4] Đang mở trình duyệt tải bù cho %d đề bị thiếu/hỏng ảnh...", len(exams_to_rescrape))
    sync_playwright, _ = scraper._require_playwright()
    scraper._require_pillow()
    with sync_playwright() as playwright:
        with scraper._open_browser_context(playwright, headless=headless, browser_type=browser_type) as context:
            page = scraper._get_or_create_page(context)
            for exam_info in exams_to_rescrape:
                scraper._scrape_single_exam(page, exam_info)

    return max(removed_bad_count, len(exams_to_rescrape))


def _step2_repair_bad_ocr(subject: str, offline_ocr: bool = False) -> tuple[int, int]:
    """Quét và đọc lại mọi câu bị lỗi OCR / rỗng câu hỏi / thiếu lựa chọn."""
    ocr._install_http_log_filter()
    raw_exams = _load_subject_raw_exams(subject)
    cache = ocr._load_cache()

    bad_items_by_sha: dict[str, dict[str, Any]] = {}
    for _raw_path, data in raw_exams:
        exam_name = str(data.get("exam_name") or data.get("exam_id"))
        for q in data.get("questions", []):
            img_rel = str(q.get("image_file") or "")
            img_path = config.BASE_DIR / img_rel if img_rel else None
            if not img_path or not img_path.exists():
                continue
            sha = ocr.compute_sha256(img_path)
            expected_ans = str(q.get("ai_answer") or "")
            existing = cache.get(sha)
            if ocr.is_ocr_record_valid(existing, expected_ai_answer=expected_ans, strict_options=True):
                continue
            if sha not in bad_items_by_sha:
                bad_items_by_sha[sha] = {
                    "sha256": sha,
                    "image_path": img_path,
                    "label": f"{exam_name} Câu {q.get('index')}",
                    "expected_ai_answer": expected_ans,
                }

    bad_items = list(bad_items_by_sha.values())
    if not bad_items:
        logger.info("[Bước 2/4] Toàn bộ ảnh OCR môn %s đều đạt chuẩn (không có câu rỗng/lỗi/thiếu lựa chọn).", subject)
        for _raw_path, data in raw_exams:
            ocr._write_exam_ocr_file(data, cache)
        return 0, 0

    logger.info("[Bước 2/4] Phát hiện %d ảnh lỗi/chưa đạt chuẩn OCR — đang tiến hành khắc phục...", len(bad_items))

    api_key = "" if offline_ocr else ocr._load_api_key()
    use_gemini = bool(not offline_ocr and api_key and api_key != "your_gemini_api_key_here")
    client = None
    model = ocr._get_model_name()
    limiter = ocr._RateLimiter(config.GEMINI_RPM_LIMIT)

    if use_gemini:
        genai, _ = ocr._require_genai()
        client = genai.Client(api_key=api_key, http_options={"timeout": 45_000})
        logger.info("Chế độ sửa OCR: ưu tiên Gemini (%s), tự động chuyển Windows WinRT OCR nếu lỗi.", model)
    else:
        logger.info("Chế độ sửa OCR: Windows WinRT OCR cục bộ (offline).")

    fixed_count = 0
    still_bad_count = 0

    for idx, item in enumerate(bad_items, start=1):
        sha = item["sha256"]
        cache.pop(sha, None)

        if use_gemini and client is not None:
            result = ocr._call_gemini_single_with_fallback(
                client=client,
                primary_model=model,
                item=item,
                limiter=limiter,
            )
        else:
            try:
                result = ocr._ocr_with_windows_winrt(item["image_path"])
            except Exception as exc:
                result = {
                    "question": "",
                    "options": {},
                    "multi_select": False,
                    "error": f"Windows OCR lỗi: {exc}",
                    "model": "windows-winrt-ocr",
                    "ocr_at": datetime.now().isoformat(timespec="seconds"),
                }

        cache[sha] = result
        ocr._save_cache_atomic(cache)

        if ocr.is_ocr_record_valid(result, expected_ai_answer=item["expected_ai_answer"], strict_options=False):
            fixed_count += 1
            logger.info(
                "  ✓ Đã khắc phục %s (%s) — (%d/%d ảnh)",
                item["label"],
                result.get("model", ""),
                idx,
                len(bad_items),
            )
        else:
            still_bad_count += 1
            logger.warning(
                "  ✗ Vẫn chưa khắc phục được %s: %s",
                item["label"],
                result.get("error") or "Thiếu câu hỏi/lựa chọn",
            )

    for _raw_path, data in raw_exams:
        ok_cnt, err_cnt = ocr._write_exam_ocr_file(data, cache)
        logger.info(
            "Đã đồng bộ lại OCR đề %s: %d OK, %d lỗi/thiếu.",
            data.get("exam_name"),
            ok_cnt,
            err_cnt,
        )

    return fixed_count, still_bad_count


def run_repair(
    subject: str,
    offline_ocr: bool = False,
    headless: bool = False,
    browser_type: str | None = None,
) -> dict[str, Any]:
    """Chạy quy trình tự quét & khắc phục ảnh/OCR lỗi, sau đó gộp và xuất lại file."""
    subject = subject.strip().upper()
    config.ensure_dirs()

    raw_exams = _load_subject_raw_exams(subject)
    if not raw_exams:
        raise RuntimeError(
            f"Chưa có dữ liệu đề nào cho môn {subject} trong data/raw/. Hãy bấm Thu thập đề (scrape) trước."
        )

    logger.info("=== BẮT ĐẦU QUÉT & KHẮC PHỤC LỖI MÔN %s ===", subject)
    re_scraped = _step1_repair_missing_or_corrupt_images(
        subject=subject,
        headless=headless,
        browser_type=browser_type,
    )
    ocr_fixed, ocr_remaining = _step2_repair_bad_ocr(subject=subject, offline_ocr=offline_ocr)

    logger.info("[Bước 3/4] Đang lọc trùng & gộp lại dữ liệu môn %s...", subject)
    merge.run_merge(subject)

    logger.info("[Bước 4/4] Đang xuất lại các file ôn tập môn %s...", subject)
    export.run_export(subject)

    merged_path = config.MERGED_DIR / f"{subject}.json"
    flagged_count = 0
    if merged_path.exists():
        try:
            mdata = json.loads(merged_path.read_text(encoding="utf-8"))
            flagged_count = int(mdata.get("flagged_count") or 0)
        except Exception:
            pass

    logger.info(
        "=== TỔNG KẾT SỬA LỖI %s: tải bù=%d đề/ảnh | OCR sửa thành công=%d | OCR còn lỗi=%d | câu gắn cờ ⚠️=%d ===",
        subject,
        re_scraped,
        ocr_fixed,
        ocr_remaining,
        flagged_count,
    )
    return {
        "subject": subject,
        "rescraped": re_scraped,
        "ocr_fixed": ocr_fixed,
        "ocr_remaining": ocr_remaining,
        "flagged_count": flagged_count,
    }
