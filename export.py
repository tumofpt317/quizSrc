"""Module xuất bản tổng hợp (file src ôn tập) ra duy nhất định dạng Markdown (.md).

Chỉ giữ: câu hỏi, các lựa chọn, đáp án in đậm, số đề xuất hiện và cờ cảnh báo ⚠️ nếu có.
Không lưu giải thích hay bình luận/bình chọn.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import config

logger = logging.getLogger(__name__)


def _load_merged(subject: str) -> dict[str, Any]:
    path = config.MERGED_DIR / f"{subject}.json"
    if not path.exists():
        raise RuntimeError(
            f"Chưa có dữ liệu đã gộp tại {path}. Hãy chạy bước Lọc trùng & Gộp (merge) trước."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def _export_markdown(data: dict[str, Any], out_path: Path) -> None:
    subject = data["subject"]
    lines: list[str] = [
        f"# Source ôn tập — {subject}",
        "",
        f"- **Số đề đã gộp:** {data.get('total_exams', 0)}",
        f"- **Tổng lượt câu gốc:** {data.get('total_raw_questions', 0)} → **Sau lọc trùng:** {data.get('total_unique_questions', 0)} câu",
        f"- **Câu có cờ cảnh báo (⚠️):** {data.get('flagged_count', 0)}",
        f"- **Cập nhật lúc:** {data.get('generated_at', '')}",
        "",
        "---",
        "",
    ]

    for item in data.get("questions", []):
        stt = item.get("stt", 0)
        flags = item.get("flags", [])
        exam_count = item.get("exam_count", 1)
        exams_str = ", ".join(item.get("exams", []))
        ai_letters = set(item.get("ai_answer_letters", []))

        meta_parts: list[str] = []
        if item.get("multi_select"):
            meta_parts.append("Chọn nhiều đáp án")
        meta_parts.append(f"Xuất hiện: {exam_count} đề — {exams_str}")
        lines.append(f"## Câu {stt} *({' · '.join(meta_parts)})*")

        if flags:
            lines.append(f"> {' · '.join(flags)}")

        lines.append("")
        lines.append(item.get("question", ""))
        lines.append("")

        options: dict[str, str] = item.get("options") or {}
        if options:
            for key in sorted(options.keys()):
                text = options[key]
                if key in ai_letters:
                    lines.append(f"- **{key}. {text}** ✅")
                else:
                    lines.append(f"- {key}. {text}")
            lines.append("")

        ans_letter = item.get("ai_answer_letter_str", "")
        if ans_letter:
            lines.append(f"**Đáp án:** {ans_letter}")
        else:
            lines.append("**Đáp án:** *(Chưa có)*")

        lines.append("")
        lines.append("---")
        lines.append("")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")


def run_export(subject: str) -> None:
    """Xuất file source ôn tập Markdown duy nhất tại output/<SUBJECT>.md."""
    subject = subject.strip().upper()
    config.ensure_dirs()
    data = _load_merged(subject)

    md_path = config.OUTPUT_DIR / f"{subject}.md"
    _export_markdown(data, md_path)

    logger.info("Đã xuất file Markdown ôn tập cho môn %s: %s", subject, md_path)
