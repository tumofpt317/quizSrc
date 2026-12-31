"""Module lọc trùng và gộp câu hỏi giữa các đề của cùng một môn (tạo file src ôn tập).

Quy tắc:
- Chỉ giữ câu hỏi, các lựa chọn và đáp án (không lưu giải thích hay bình luận/bình chọn).
- Chuẩn hoá Unicode NFC, chữ thường, bỏ ký tự ẩn Cf, bỏ dấu câu và khoảng trắng thừa.
- Khoá so sánh = câu hỏi chuẩn hoá + tập lựa chọn ĐÃ SẮP XẾP (không phụ thuộc thứ tự A/B/C/D).
- Gần trùng: rapidfuzz `token_set_ratio` >= FUZZY_THRESHOLD (mặc định 90) cho CẢ câu hỏi VÀ tập lựa chọn.
- Khi gộp: quy đổi đáp án từ chữ cái về NỘI DUNG lựa chọn để đối chiếu chính xác giữa các đề.
- Gắn cờ ⚠️ nếu: đáp án mâu thuẫn giữa các đề, thiếu dữ liệu OCR, lỗi OCR, thiếu đáp án,
  hoặc chữ cái đáp án không khớp với lựa chọn OCR.
- Sắp xếp giảm dần theo số đề xuất hiện để câu hay gặp nằm lên đầu file src.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import config

logger = logging.getLogger(__name__)


def _require_rapidfuzz():
    try:
        from rapidfuzz import fuzz
    except ImportError as exc:
        raise SystemExit(
            "Chưa cài đặt rapidfuzz. Hãy chạy:\n"
            "  pip install -r requirements.txt"
        ) from exc
    return fuzz


def normalize_text(raw: str) -> str:
    """Chuẩn hoá Unicode NFC, bỏ ký tự ẩn Cf, chữ thường, bỏ dấu câu và khoảng trắng thừa."""
    if not raw:
        return ""
    text = unicodedata.normalize("NFC", raw)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    text = text.lower()
    cleaned_chars = [ch if (ch.isalnum() or ch.isspace()) else " " for ch in text]
    return re.sub(r"\s+", " ", "".join(cleaned_chars)).strip()


_LEADING_QUESTION_NUM_RE = re.compile(r"^\s*question\s*:?\s*\d+\s*[\r\n]+", re.IGNORECASE)


def clean_question_text(raw: str) -> str:
    """Loại bỏ dòng rác dạng 'Question: 13' đứng riêng ở đầu câu hỏi."""
    if not raw:
        return ""
    cleaned = _LEADING_QUESTION_NUM_RE.sub("", raw).strip()
    return cleaned


def clean_option_text(letter: str, raw: str) -> str:
    """Loại bỏ tiền tố nhãn bị OCR lặp lại ở đầu lựa chọn (ví dụ 'c.Single instrumental')."""
    text = (raw or "").strip()
    if not text or not letter:
        return text
    ltr = re.escape(letter.strip())
    pattern = re.compile(rf"^{ltr}\s*[.)]\s*", re.IGNORECASE)
    return pattern.sub("", text).strip() or text


def _compute_sha256_safe(file_path: Path | None) -> str:
    if not file_path or not file_path.exists():
        return ""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_ocr_cache() -> dict[str, dict[str, Any]]:
    if not config.OCR_CACHE_FILE.exists():
        return {}
    try:
        data = json.loads(config.OCR_CACHE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _load_subject_occurrences(subject: str) -> list[dict[str, Any]]:
    """Nạp toàn bộ câu hỏi từ data/raw/ và ghép kết quả OCR từ data/ocr/ hoặc ocr_cache.json."""
    target = subject.strip().upper()
    raw_files = sorted(config.RAW_DIR.glob("*.json"))
    cache = _load_ocr_cache()
    occurrences: list[dict[str, Any]] = []

    for raw_file in raw_files:
        try:
            raw_data = json.loads(raw_file.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Bỏ qua file raw lỗi %s: %s", raw_file, exc)
            continue
        if str(raw_data.get("subject", "")).upper() != target:
            continue

        exam_id = raw_data["exam_id"]
        exam_name = raw_data.get("exam_name", exam_id)
        ocr_map_by_idx: dict[int, dict[str, Any]] = {}

        ocr_file = config.OCR_DIR / f"{exam_id}.json"
        if ocr_file.exists():
            try:
                ocr_payload = json.loads(ocr_file.read_text(encoding="utf-8"))
                for oq in ocr_payload.get("questions", []):
                    if isinstance(oq, dict) and oq.get("index") is not None:
                        ocr_map_by_idx[int(oq["index"])] = oq
            except Exception as exc:
                logger.warning("Không đọc được file OCR %s: %s", ocr_file, exc)

        for q in raw_data.get("questions", []):
            idx = int(q.get("index", 0))
            img_rel = q.get("image_file", "")
            img_path = config.BASE_DIR / img_rel if img_rel else None

            ocr_record: dict[str, Any] | None = None
            ocr_entry = ocr_map_by_idx.get(idx)
            if ocr_entry and isinstance(ocr_entry.get("ocr"), dict):
                ocr_record = ocr_entry["ocr"]
            else:
                sha = _compute_sha256_safe(img_path)
                if sha and isinstance(cache.get(sha), dict):
                    ocr_record = cache[sha]

            question_text = clean_question_text(str((ocr_record or {}).get("question") or "").strip())
            options_raw = (ocr_record or {}).get("options") or {}
            options: dict[str, str] = {}
            for k, v in options_raw.items():
                lbl = str(k).strip().upper()
                if not lbl:
                    continue
                options[lbl] = clean_option_text(lbl, str(v))
            multi_select = bool((ocr_record or {}).get("multi_select", False))
            ocr_error = str((ocr_record or {}).get("error") or "").strip()
            ocr_status = "missing"
            if ocr_record is not None:
                ocr_status = "error" if ocr_error else "ok"

            ai_letters = [tok.strip().upper() for tok in str(q.get("ai_answer") or "").split(",") if tok.strip()]

            occurrences.append(
                {
                    "exam_id": exam_id,
                    "exam_name": exam_name,
                    "exam_type": raw_data.get("exam_type", ""),
                    "index": idx,
                    "media_id": q.get("media_id", ""),
                    "image_file": img_rel,
                    "question": question_text,
                    "options": options,
                    "multi_select": multi_select,
                    "ocr_status": ocr_status,
                    "ocr_error": ocr_error,
                    "ai_letters": ai_letters,
                    "ai_answer": ",".join(ai_letters),
                }
            )

    return occurrences


def _build_norm_options_tuple(options: dict[str, str]) -> tuple[str, ...]:
    vals = [normalize_text(v) for v in options.values() if normalize_text(v)]
    return tuple(sorted(vals))


def _save_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def _finalize_group(group: dict[str, Any], fuzz: Any | None = None, threshold: float = 90.0) -> dict[str, Any]:
    """Tổng hợp câu hỏi duy nhất, quy đổi đáp án theo nội dung và gắn cờ ⚠️."""
    occs: list[dict[str, Any]] = group["occurrences"]
    rep = max(
        occs,
        key=lambda o: (
            1 if o["ocr_status"] == "ok" else 0,
            len(o["options"]),
            len(o["question"]),
        ),
    )

    rep_options: dict[str, str] = rep["options"]
    rep_norm_by_letter = {k: normalize_text(v) for k, v in rep_options.items() if normalize_text(v)}
    flags: list[str] = []

    if all(o["ocr_status"] == "missing" for o in occs):
        flags.append("⚠️ Thiếu dữ liệu OCR")
    elif any(o["ocr_status"] == "error" for o in occs) and rep["ocr_status"] != "ok":
        flags.append("⚠️ Lỗi đọc ảnh OCR")

    exam_names: list[str] = []
    exam_ids: list[str] = []
    for o in occs:
        if o["exam_id"] not in exam_ids:
            exam_ids.append(o["exam_id"])
            exam_names.append(o["exam_name"])

    def _map_to_canonical_option(norm_val: str, display_val: str) -> tuple[str, str]:
        """Ánh xạ lựa chọn về bản đại diện (chính xác hoặc fuzzy) để tránh cờ mâu thuẫn giả do OCR."""
        if not norm_val:
            return norm_val, display_val
        for rk, r_norm in rep_norm_by_letter.items():
            if norm_val == r_norm:
                return r_norm, rep_options[rk]
        if fuzz is not None and rep_norm_by_letter:
            best_key = ""
            best_score = 0.0
            for rk, r_norm in rep_norm_by_letter.items():
                score = float(fuzz.token_set_ratio(norm_val, r_norm))
                if score > best_score:
                    best_score = score
                    best_key = rk
            if best_key and best_score >= threshold:
                return rep_norm_by_letter[best_key], rep_options[best_key]
        return norm_val, display_val

    # Quy đổi đáp án từng đề về nội dung lựa chọn chuẩn hoá để so sánh xuyên đề
    answer_key_counts: Counter[tuple[str, ...]] = Counter()
    answer_display_by_key: dict[tuple[str, ...], list[str]] = {}
    ai_letter_missing = False
    ai_letter_unmatched = False

    for o in occs:
        opts = o["options"]
        norm_by_letter = {k: normalize_text(v) for k, v in opts.items()}

        if not o["ai_letters"]:
            ai_letter_missing = True
        else:
            norm_contents: list[str] = []
            display_contents: list[str] = []
            for letter in o["ai_letters"]:
                if letter in opts and opts[letter].strip():
                    c_norm, c_disp = _map_to_canonical_option(norm_by_letter[letter], opts[letter].strip())
                    norm_contents.append(c_norm)
                    display_contents.append(c_disp)
                else:
                    if opts:
                        ai_letter_unmatched = True
                    norm_contents.append(f"__letter_{letter.lower()}__")
                    display_contents.append(f"[Đáp án {letter}]")
            key = tuple(sorted(set(norm_contents)))
            answer_key_counts[key] += 1
            if key not in answer_display_by_key:
                answer_display_by_key[key] = list(dict.fromkeys(display_contents))

    if len(answer_key_counts) > 1:
        conflict_parts = [
            f"{' | '.join(answer_display_by_key[k])}: {cnt} đề"
            for k, cnt in answer_key_counts.most_common()
        ]
        flags.append(f"⚠️ Đáp án mâu thuẫn giữa các đề ({' vs '.join(conflict_parts)})")
    if ai_letter_missing and not answer_key_counts:
        flags.append("⚠️ Thiếu đáp án AI")
    if ai_letter_unmatched:
        flags.append("⚠️ Chữ cái đáp án không khớp với lựa chọn OCR")
    rep_q_lower = (rep["question"] or "").lower()
    if not rep_options and any(
        marker in rep_q_lower for marker in ("cần bổ sung đề gốc", "chưa trích xuất được từ đề gốc")
    ):
        flags.append("⚠️ Đề gốc trên web thiếu phương án lựa chọn")

    primary_ai_key: tuple[str, ...] = ()
    primary_ai_contents: list[str] = []
    if answer_key_counts:
        primary_ai_key = answer_key_counts.most_common(1)[0][0]
        primary_ai_contents = answer_display_by_key[primary_ai_key]

    rep_norm_to_letter = {normalize_text(v): k for k, v in rep_options.items() if normalize_text(v)}
    ai_answer_letters_rep: list[str] = []
    for norm_val in primary_ai_key:
        if norm_val in rep_norm_to_letter:
            ai_answer_letters_rep.append(rep_norm_to_letter[norm_val])
        elif norm_val.startswith("__letter_") and norm_val.endswith("__"):
            ai_answer_letters_rep.append(norm_val[len("__letter_") : -2].upper())
    ai_answer_letters_rep = sorted(set(ai_answer_letters_rep))
    if not ai_answer_letters_rep and rep["ai_letters"]:
        ai_answer_letters_rep = sorted(set(rep["ai_letters"]))

    unique_flags = list(dict.fromkeys(flags))

    return {
        "question": rep["question"] or f"[Chưa OCR - {rep['exam_name']} Câu {rep['index']}]",
        "options": rep_options,
        "multi_select": bool(rep["multi_select"] or len(ai_answer_letters_rep) > 1),
        "ocr_status": rep["ocr_status"],
        "exam_count": len(exam_ids),
        "occurrence_count": len(occs),
        "exams": exam_names,
        "exam_ids": exam_ids,
        "sample_image": rep["image_file"],
        "ai_answer_letters": ai_answer_letters_rep,
        "ai_answer_letter_str": ",".join(ai_answer_letters_rep),
        "ai_answer_contents": primary_ai_contents,
        "ai_answer_content_str": " | ".join(primary_ai_contents),
        "flags": unique_flags,
        "flagged": bool(unique_flags),
    }


def run_merge(subject: str) -> None:
    """Chuẩn hoá, lọc trùng và gộp toàn bộ câu hỏi của một môn thành data/merged/<SUBJECT>.json."""
    subject = subject.strip().upper()
    fuzz = _require_rapidfuzz()
    config.ensure_dirs()

    threshold = float(config.FUZZY_THRESHOLD)
    occurrences = _load_subject_occurrences(subject)
    if not occurrences:
        raise RuntimeError(
            f"Không tìm thấy dữ liệu nào cho môn {subject} trong data/raw/. Hãy chạy bước Thu thập đề (scrape) trước."
        )

    logger.info("Đang gộp %d lượt câu hỏi môn %s (ngưỡng fuzzy=%.1f)...", len(occurrences), subject, threshold)

    groups: list[dict[str, Any]] = []
    exact_index: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    ungroupable_id = 0

    for occ in occurrences:
        norm_q = normalize_text(occ["question"])
        norm_opts = _build_norm_options_tuple(occ["options"])

        if not norm_q:
            ungroupable_id += 1
            groups.append(
                {
                    "norm_q": "",
                    "norm_opts": (),
                    "norm_opts_str": "",
                    "occurrences": [occ],
                    "uid": f"no_ocr_{ungroupable_id}",
                }
            )
            continue

        exact_key = (norm_q, norm_opts)
        if exact_key in exact_index:
            exact_index[exact_key]["occurrences"].append(occ)
            continue

        norm_opts_str = " | ".join(norm_opts)
        matched_group: dict[str, Any] | None = None

        for grp in groups:
            if not grp["norm_q"]:
                continue
            q_score = fuzz.token_set_ratio(norm_q, grp["norm_q"])
            if q_score < threshold:
                continue

            if norm_opts_str and grp["norm_opts_str"]:
                opt_score = fuzz.token_set_ratio(norm_opts_str, grp["norm_opts_str"])
                if opt_score >= threshold:
                    matched_group = grp
                    break
            elif not norm_opts_str and not grp["norm_opts_str"]:
                matched_group = grp
                break

        if matched_group is not None:
            matched_group["occurrences"].append(occ)
        else:
            new_group = {
                "norm_q": norm_q,
                "norm_opts": norm_opts,
                "norm_opts_str": norm_opts_str,
                "occurrences": [occ],
            }
            groups.append(new_group)
            exact_index[exact_key] = new_group

    merged_items = [_finalize_group(grp, fuzz=fuzz, threshold=threshold) for grp in groups]
    merged_items.sort(
        key=lambda item: (item["exam_count"], item["occurrence_count"]),
        reverse=True,
    )

    for idx, item in enumerate(merged_items, start=1):
        item["stt"] = idx

    exam_count_total = len({occ["exam_id"] for occ in occurrences})
    flagged_count = sum(1 for item in merged_items if item["flagged"])

    out_path = config.MERGED_DIR / f"{subject}.json"
    payload = {
        "subject": subject,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "fuzzy_threshold": threshold,
        "total_exams": exam_count_total,
        "total_raw_questions": len(occurrences),
        "total_unique_questions": len(merged_items),
        "flagged_count": flagged_count,
        "questions": merged_items,
    }
    _save_json_atomic(out_path, payload)

    logger.info(
        "Hoàn tất gộp môn %s: %d lượt câu (%d đề) -> %d câu duy nhất (%d câu gắn cờ ⚠️) -> %s",
        subject,
        len(occurrences),
        exam_count_total,
        len(merged_items),
        flagged_count,
        out_path,
    )
