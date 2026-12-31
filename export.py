"""Module xuất bản tổng hợp (file src ôn tập) ra Markdown tối giản (.md) và HTML tương tác (.html).

Quy tắc hiển thị:
- Chỉ giữ câu hỏi, các lựa chọn, đáp án đúng.
- Câu nghi ngờ đáp án / lỗi OCR chỉ gắn biểu tượng cờ ⚠️ (không in chữ chú thích).
- Không hiển thị số lần xuất hiện của câu ở các đề.
- Hỗ trợ chuyển trực tiếp từ file `.md` (kể cả sau khi bạn tự sửa tay) sang `.html` để học offline.
"""

from __future__ import annotations

import base64
import html
import json
import logging
import re
import webbrowser
from pathlib import Path
from typing import Any

import config

logger = logging.getLogger(__name__)

_HEADING_RE = re.compile(r"^##\s+Câu\s+(\d+)\b(.*)$", re.IGNORECASE)
_OPTION_BOLD_RE = re.compile(r"^-\s+\*\*([A-Ha-h])\.\s*(.*?)\*\*\s*(?:✅)?\s*$")
_OPTION_PLAIN_RE = re.compile(r"^-\s+([A-Ha-h])\.\s*(.*?)\s*(?:✅)?\s*$")
_ANSWER_LINE_RE = re.compile(r"^\*\*Đáp án:\*\*\s*(.*)$", re.IGNORECASE)
_TITLE_RE = re.compile(r"^#\s+(.+)$")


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
        "---",
        "",
    ]

    for item in data.get("questions", []):
        stt = item.get("stt", 0)
        flagged = bool(item.get("flagged") or item.get("flags"))
        ai_letters = set(item.get("ai_answer_letters", []))

        heading = f"## Câu {stt} ⚠️" if flagged else f"## Câu {stt}"
        lines.append(heading)
        lines.append("")
        lines.append(str(item.get("question", "")).strip())
        lines.append("")

        options: dict[str, str] = item.get("options") or {}
        if options:
            for key in sorted(options.keys()):
                text = str(options[key]).strip()
                if key in ai_letters:
                    lines.append(f"- **{key}. {text}** ✅")
                else:
                    lines.append(f"- {key}. {text}")
            lines.append("")

        ans_letter = str(item.get("ai_answer_letter_str", "")).strip()
        if ans_letter:
            lines.append(f"**Đáp án:** {ans_letter}")
        else:
            lines.append("**Đáp án:**")

        lines.append("")
        lines.append("---")
        lines.append("")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")


def parse_markdown_file(md_path: Path) -> tuple[str, list[dict[str, Any]]]:
    """Đọc file `.md` (tương thích cả bản mới tối giản lẫn bản cũ) thành danh sách câu hỏi."""
    raw = md_path.read_text(encoding="utf-8")
    title = md_path.stem
    questions: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    in_options = False

    def _flush() -> None:
        nonlocal current
        if current is None:
            return
        q_text = "\n".join(current["q_lines"]).strip()
        answers = sorted(set(current["answers"]))
        questions.append(
            {
                "stt": current["stt"],
                "flagged": bool(current["flagged"]),
                "question": q_text,
                "options": current["options"],
                "answers": answers,
                "multi": len(answers) > 1 or bool(current["multi_hint"]),
            }
        )
        current = None

    for raw_line in raw.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()

        if current is None:
            t_match = _TITLE_RE.match(stripped)
            if t_match and title == md_path.stem:
                title = t_match.group(1).strip()
                continue

        h_match = _HEADING_RE.match(stripped)
        if h_match:
            _flush()
            stt = int(h_match.group(1))
            tail = h_match.group(2) or ""
            current = {
                "stt": stt,
                "flagged": "⚠" in tail,
                "multi_hint": "chọn nhiều" in tail.lower(),
                "q_lines": [],
                "options": {},
                "answers": [],
            }
            in_options = False
            continue

        if current is None:
            continue

        if stripped == "---":
            _flush()
            in_options = False
            continue

        # Bỏ qua dòng chú thích cờ kiểu cũ nếu người dùng chuyển từ file .md cũ
        if stripped.startswith(">"):
            if "⚠" in stripped:
                current["flagged"] = True
            continue

        a_match = _ANSWER_LINE_RE.match(stripped)
        if a_match:
            ans_raw = a_match.group(1).strip().upper()
            letters = re.findall(r"\b([A-H])\b", ans_raw)
            if letters:
                current["answers"] = letters
            in_options = True
            continue

        ob_match = _OPTION_BOLD_RE.match(stripped)
        if ob_match:
            lbl = ob_match.group(1).upper()
            txt = ob_match.group(2).strip()
            current["options"][lbl] = txt
            if "✅" in stripped and lbl not in current["answers"]:
                current["answers"].append(lbl)
            in_options = True
            continue

        op_match = _OPTION_PLAIN_RE.match(stripped)
        if op_match:
            lbl = op_match.group(1).upper()
            txt = op_match.group(2).strip()
            current["options"][lbl] = txt
            if "✅" in stripped and lbl not in current["answers"]:
                current["answers"].append(lbl)
            in_options = True
            continue

        if not in_options:
            current["q_lines"].append(stripped)

    _flush()
    return title, questions


def _load_brand_logo_data_uri() -> str:
    """Đọc logo Extension thành data URI để nhúng thẳng vào file HTML độc lập."""
    logo_path = config.BASE_DIR / "extension" / "icons" / "icon48.png"
    try:
        if logo_path.exists():
            encoded = base64.b64encode(logo_path.read_bytes()).decode("ascii")
            return f"data:image/png;base64,{encoded}"
    except Exception as exc:  # noqa: BLE001
        logger.debug("Không nhúng được logo vào HTML: %s", exc)
    return ""


def _render_study_html(title: str, questions: list[dict[str, Any]]) -> str:
    """Sinh file HTML độc lập duy nhất (CSS + JS nhúng sẵn, mở offline mượt)."""
    safe_title = html.escape(title)
    data_json = json.dumps(questions, ensure_ascii=False).replace("</", "<\\/")
    logo_uri = _load_brand_logo_data_uri()
    favicon_tag = (
        f'\n  <link rel="icon" type="image/png" href="{logo_uri}" />' if logo_uri else ""
    )
    brand_icon_tag = (
        f'<img class="brand-icon" src="{logo_uri}" alt="" />' if logo_uri else ""
    )

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_title}</title>{favicon_tag}
  <style>
    :root {{
      --bg: #f1f5f9;
      --surface: #ffffff;
      --ink: #0f172a;
      --muted: #64748b;
      --border: #e2e8f0;
      --primary: #2563eb;
      --primary-soft: #eff6ff;
      --ok-bg: #dcfce7;
      --ok-border: #22c55e;
      --ok-ink: #14532d;
      --bad-bg: #fee2e2;
      --bad-border: #ef4444;
      --bad-ink: #7f1d1d;
      --flag-bg: #fef3c7;
      --flag-border: #f59e0b;
      --mark-bg: #fef08a;
      --mark-ink: #0f172a;
      --shadow: 0 2px 8px rgba(15, 23, 42, 0.06);
    }}
    html[data-theme="dark"] {{
      --bg: #0b1120;
      --surface: #131c31;
      --ink: #f1f5f9;
      --muted: #94a3b8;
      --border: #26324d;
      --primary: #60a5fa;
      --primary-soft: rgba(59, 130, 246, 0.16);
      --ok-bg: rgba(34, 197, 94, 0.18);
      --ok-border: #22c55e;
      --ok-ink: #bbf7d0;
      --bad-bg: rgba(239, 68, 68, 0.18);
      --bad-border: #ef4444;
      --bad-ink: #fecaca;
      --flag-bg: rgba(245, 158, 11, 0.18);
      --flag-border: #f59e0b;
      --mark-bg: #facc15;
      --mark-ink: #0f172a;
      --shadow: 0 4px 16px rgba(0, 0, 0, 0.35);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
      font-size: 15px;
      line-height: 1.55;
    }}
    .topbar {{
      position: sticky;
      top: 0;
      z-index: 50;
      background: var(--surface);
      border-bottom: 1px solid var(--border);
      box-shadow: var(--shadow);
      padding: 12px 16px;
    }}
    .topbar-inner {{
      max-width: 920px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .head-row {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }}
    .brand-head {{
      display: flex;
      align-items: center;
      gap: 10px;
      min-width: 0;
    }}
    .brand-icon {{
      width: 28px;
      height: 28px;
      border-radius: 7px;
      flex-shrink: 0;
      display: block;
    }}
    h1 {{
      margin: 0;
      font-size: 19px;
      font-weight: 800;
    }}
    .controls-row {{
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      align-items: center;
    }}
    .search-box {{
      flex: 1 1 240px;
      position: relative;
    }}
    .search-input {{
      width: 100%;
      padding: 8px 12px;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: var(--bg);
      color: var(--ink);
      font-size: 14px;
    }}
    .search-input:focus {{
      outline: none;
      border-color: var(--primary);
      box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.16);
    }}
    .seg {{
      display: inline-flex;
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 3px;
      gap: 2px;
    }}
    .btn {{
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--ink);
      border-radius: 8px;
      padding: 6px 11px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      transition: background 0.12s ease, border-color 0.12s ease;
    }}
    .seg .btn {{
      border: none;
      background: transparent;
      padding: 5px 10px;
    }}
    .btn.active {{
      background: var(--primary);
      color: #fff;
      border-color: var(--primary);
    }}
    .btn:hover:not(.active) {{
      background: var(--primary-soft);
    }}
    .score-pill {{
      font-size: 12.5px;
      font-weight: 700;
      padding: 5px 10px;
      border-radius: 999px;
      background: var(--primary-soft);
      color: var(--primary);
    }}
    .container {{
      max-width: 920px;
      margin: 18px auto 60px;
      padding: 0 16px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 16px 18px;
      box-shadow: var(--shadow);
    }}
    .card.is-flagged {{
      border-left: 4px solid var(--flag-border);
    }}
    .card-head {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 10px;
    }}
    .q-title {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-weight: 800;
      font-size: 15px;
      color: var(--primary);
    }}
    .flag-badge {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      padding: 2px 7px;
      border-radius: 999px;
      background: var(--flag-bg);
      border: 1px solid var(--flag-border);
      font-size: 13px;
      line-height: 1.2;
    }}
    .q-text {{
      margin: 0 0 12px;
      font-weight: 600;
      white-space: pre-wrap;
    }}
    .opts {{
      display: flex;
      flex-direction: column;
      gap: 8px;
    }}
    .opt {{
      display: flex;
      align-items: flex-start;
      gap: 10px;
      padding: 9px 12px;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: var(--bg);
      text-align: left;
      width: 100%;
      color: var(--ink);
      font-size: 14.5px;
      line-height: 1.45;
      cursor: default;
      transition: border-color 0.12s ease, background 0.12s ease;
    }}
    body[data-mode="practice"] .opt {{
      cursor: pointer;
    }}
    body[data-mode="practice"] .opt:hover:not(.is-locked) {{
      border-color: var(--primary);
      background: var(--primary-soft);
    }}
    .opt.is-selected {{
      border-color: var(--primary);
      background: var(--primary-soft);
    }}
    .opt.is-correct {{
      background: var(--ok-bg);
      border-color: var(--ok-border);
      color: var(--ok-ink);
      font-weight: 700;
    }}
    .opt.is-wrong {{
      background: var(--bad-bg);
      border-color: var(--bad-border);
      color: var(--bad-ink);
    }}
    .opt-key {{
      min-width: 24px;
      height: 24px;
      border-radius: 7px;
      background: var(--surface);
      border: 1px solid var(--border);
      font-size: 12.5px;
      font-weight: 800;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      margin-top: 1px;
    }}
    .opt.is-correct .opt-key {{
      background: var(--ok-border);
      border-color: var(--ok-border);
      color: #fff;
    }}
    .opt.is-wrong .opt-key {{
      background: var(--bad-border);
      border-color: var(--bad-border);
      color: #fff;
    }}
    .opt-body {{
      flex: 1;
    }}
    .opt-tick {{
      font-size: 14px;
      flex-shrink: 0;
    }}
    .card-foot {{
      margin-top: 12px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      font-size: 13.5px;
    }}
    .ans-pill {{
      font-weight: 700;
      color: var(--ok-ink);
      background: var(--ok-bg);
      border: 1px solid var(--ok-border);
      border-radius: 8px;
      padding: 3px 10px;
    }}
    .check-btn {{
      background: var(--primary);
      color: #fff;
      border: none;
      border-radius: 8px;
      padding: 6px 14px;
      font-size: 13px;
      font-weight: 700;
      cursor: pointer;
    }}
    mark {{
      background: var(--mark-bg);
      color: var(--mark-ink);
      padding: 0 2px;
      border-radius: 3px;
    }}
    .empty {{
      text-align: center;
      padding: 40px 20px;
      color: var(--muted);
      font-weight: 600;
    }}
    .to-top {{
      position: fixed;
      right: 18px;
      bottom: 18px;
      width: 40px;
      height: 40px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--ink);
      box-shadow: var(--shadow);
      cursor: pointer;
      font-size: 16px;
      font-weight: 800;
    }}
  </style>
</head>
<body data-mode="study">
  <header class="topbar">
    <div class="topbar-inner">
      <div class="head-row">
        <div class="brand-head">
          {brand_icon_tag}
          <h1>{safe_title}</h1>
        </div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <span id="scorePill" class="score-pill" hidden></span>
          <button id="themeBtn" class="btn" type="button" title="Đổi giao diện Sáng / Tối">🌙 Tối</button>
        </div>
      </div>

      <div class="controls-row">
        <div class="search-box">
          <input id="searchInput" class="search-input" type="search" placeholder="🔍 Tìm nhanh câu hỏi hoặc đáp án... (phím /)" />
        </div>

        <div class="seg" role="group" aria-label="Chế độ học">
          <button id="modeStudy" class="btn active" type="button">📖 Học &amp; Tra cứu</button>
          <button id="modePractice" class="btn" type="button">✍️ Tự luyện</button>
        </div>

        <div class="seg" role="group" aria-label="Bộ lọc">
          <button id="filterAll" class="btn active" type="button">Tất cả</button>
          <button id="filterFlag" class="btn" type="button">⚠️</button>
          <button id="filterWrong" class="btn" type="button" hidden>❌ Sai</button>
        </div>

        <button id="resetBtn" class="btn" type="button" hidden>🔄 Làm lại</button>
      </div>
    </div>
  </header>

  <main id="list" class="container"></main>
  <button class="to-top" type="button" title="Lên đầu trang" onclick="window.scrollTo({{top:0,behavior:'smooth'}})">↑</button>

  <script>
    const QUESTIONS = {data_json};
    let mode = "study";      // study | practice
    let filter = "all";      // all | flag | wrong
    let query = "";
    const practiceState = new Map(); // stt -> {{ selected: Set<string>, checked: boolean, correct: boolean }}

    const els = {{
      list: document.getElementById("list"),
      search: document.getElementById("searchInput"),
      modeStudy: document.getElementById("modeStudy"),
      modePractice: document.getElementById("modePractice"),
      filterAll: document.getElementById("filterAll"),
      filterFlag: document.getElementById("filterFlag"),
      filterWrong: document.getElementById("filterWrong"),
      resetBtn: document.getElementById("resetBtn"),
      scorePill: document.getElementById("scorePill"),
      themeBtn: document.getElementById("themeBtn"),
    }};

    function esc(s) {{
      return String(s || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }}

    function highlight(text, q) {{
      const safe = esc(text);
      if (!q) return safe;
      const escapedQ = q.replace(/[.*+?^${{}}()|[\\]\\\\]/g, "\\\\$&");
      return safe.replace(new RegExp(`(${{escapedQ}})`, "gi"), "<mark>$1</mark>");
    }}

    function arraysEqual(a, b) {{
      if (a.length !== b.length) return false;
      const sa = [...a].sort();
      const sb = [...b].sort();
      return sa.every((v, i) => v === sb[i]);
    }}

    function updateCounters() {{
      const flagCount = QUESTIONS.filter((q) => q.flagged).length;
      els.filterAll.textContent = `Tất cả (${{QUESTIONS.length}})`;
      els.filterFlag.textContent = `⚠️ (${{flagCount}})`;

      if (mode === "practice") {{
        let answered = 0;
        let correct = 0;
        let wrong = 0;
        practiceState.forEach((st) => {{
          if (st.checked) {{
            answered += 1;
            if (st.correct) correct += 1;
            else wrong += 1;
          }}
        }});
        els.filterWrong.hidden = false;
        els.filterWrong.textContent = `❌ Sai (${{wrong}})`;
        els.resetBtn.hidden = false;
        els.scorePill.hidden = false;
        els.scorePill.textContent = `Đúng: ${{correct}} / ${{answered}}`;
      }} else {{
        els.filterWrong.hidden = true;
        if (filter === "wrong") filter = "all";
        els.resetBtn.hidden = true;
        els.scorePill.hidden = true;
      }}
    }}

    function render() {{
      document.body.dataset.mode = mode;
      updateCounters();

      els.modeStudy.classList.toggle("active", mode === "study");
      els.modePractice.classList.toggle("active", mode === "practice");
      els.filterAll.classList.toggle("active", filter === "all");
      els.filterFlag.classList.toggle("active", filter === "flag");
      els.filterWrong.classList.toggle("active", filter === "wrong");

      const qLower = query.trim().toLowerCase();
      const filtered = QUESTIONS.filter((item) => {{
        if (filter === "flag" && !item.flagged) return false;
        if (filter === "wrong") {{
          const st = practiceState.get(item.stt);
          if (!st || !st.checked || st.correct) return false;
        }}
        if (qLower) {{
          const optText = Object.values(item.options || {{}}).join(" ");
          const hay = `${{item.stt}} ${{item.question}} ${{optText}}`.toLowerCase();
          if (!hay.includes(qLower)) return false;
        }}
        return true;
      }});

      if (!filtered.length) {{
        els.list.innerHTML = `<div class="empty">Không có câu hỏi phù hợp.</div>`;
        return;
      }}

      els.list.innerHTML = "";
      for (const item of filtered) {{
        const card = document.createElement("article");
        card.className = "card" + (item.flagged ? " is-flagged" : "");

        const head = document.createElement("div");
        head.className = "card-head";
        const titleEl = document.createElement("div");
        titleEl.className = "q-title";
        titleEl.innerHTML = `<span>Câu ${{item.stt}}</span>` + (item.flagged ? `<span class="flag-badge">⚠️</span>` : "");
        head.appendChild(titleEl);
        card.appendChild(head);

        const qEl = document.createElement("p");
        qEl.className = "q-text";
        qEl.innerHTML = highlight(item.question, query.trim());
        card.appendChild(qEl);

        const st = practiceState.get(item.stt) || {{ selected: new Set(), checked: false, correct: false }};
        const ansSet = new Set(item.answers || []);
        const optsWrap = document.createElement("div");
        optsWrap.className = "opts";

        const keys = Object.keys(item.options || {{}}).sort();
        for (const k of keys) {{
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "opt";
          let tick = "";

          if (mode === "study") {{
            if (ansSet.has(k)) {{
              btn.classList.add("is-correct");
              tick = "✅";
            }}
          }} else {{
            if (st.checked) {{
              btn.classList.add("is-locked");
              if (ansSet.has(k)) {{
                btn.classList.add("is-correct");
                tick = "✅";
              }} else if (st.selected.has(k)) {{
                btn.classList.add("is-wrong");
                tick = "❌";
              }}
            }} else if (st.selected.has(k)) {{
              btn.classList.add("is-selected");
            }}

            btn.addEventListener("click", () => {{
              if (st.checked) return;
              if (item.multi) {{
                if (st.selected.has(k)) st.selected.delete(k);
                else st.selected.add(k);
                practiceState.set(item.stt, st);
                render();
              }} else {{
                st.selected = new Set([k]);
                st.checked = true;
                st.correct = arraysEqual([...st.selected], item.answers || []);
                practiceState.set(item.stt, st);
                render();
              }}
            }});
          }}

          btn.innerHTML =
            `<span class="opt-key">${{esc(k)}}</span>` +
            `<span class="opt-body">${{highlight(item.options[k], query.trim())}}</span>` +
            (tick ? `<span class="opt-tick">${{tick}}</span>` : "");
          optsWrap.appendChild(btn);
        }}
        card.appendChild(optsWrap);

        const foot = document.createElement("div");
        foot.className = "card-foot";
        if (mode === "study") {{
          const ansText = (item.answers || []).join(", ");
          foot.innerHTML = ansText ? `<span class="ans-pill">Đáp án: ${{esc(ansText)}}</span>` : "";
        }} else if (st.checked) {{
          const ansText = (item.answers || []).join(", ");
          foot.innerHTML = ansText ? `<span class="ans-pill">Đáp án: ${{esc(ansText)}}</span>` : "";
        }} else if (item.multi) {{
          const checkBtn = document.createElement("button");
          checkBtn.type = "button";
          checkBtn.className = "check-btn";
          checkBtn.textContent = "Kiểm tra";
          checkBtn.addEventListener("click", () => {{
            st.checked = true;
            st.correct = arraysEqual([...st.selected], item.answers || []);
            practiceState.set(item.stt, st);
            render();
          }});
          foot.appendChild(checkBtn);
        }}

        if (foot.childNodes.length > 0) {{
          card.appendChild(foot);
        }}
        els.list.appendChild(card);
      }}
    }}

    els.search.addEventListener("input", () => {{
      query = els.search.value;
      render();
    }});
    els.modeStudy.addEventListener("click", () => {{ mode = "study"; render(); }});
    els.modePractice.addEventListener("click", () => {{ mode = "practice"; render(); }});
    els.filterAll.addEventListener("click", () => {{ filter = "all"; render(); }});
    els.filterFlag.addEventListener("click", () => {{ filter = "flag"; render(); }});
    els.filterWrong.addEventListener("click", () => {{ filter = "wrong"; render(); }});
    els.resetBtn.addEventListener("click", () => {{
      practiceState.clear();
      if (filter === "wrong") filter = "all";
      render();
    }});

    function applyTheme(t) {{
      document.documentElement.dataset.theme = t;
      els.themeBtn.textContent = t === "dark" ? "☀️ Sáng" : "🌙 Tối";
      try {{ localStorage.setItem("quiz_html_theme", t); }} catch (_) {{}}
    }}
    els.themeBtn.addEventListener("click", () => {{
      const cur = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      applyTheme(cur);
    }});
    try {{
      applyTheme(localStorage.getItem("quiz_html_theme") || "light");
    }} catch (_) {{
      applyTheme("light");
    }}

    document.addEventListener("keydown", (ev) => {{
      if (ev.key === "/" && document.activeElement !== els.search) {{
        ev.preventDefault();
        els.search.focus();
      }}
    }});

    render();
  </script>
</body>
</html>
"""


def export_html_from_markdown(md_path: Path, html_path: Path | None = None) -> Path:
    """Chuyển trực tiếp file Markdown (`.md`) sang trang HTML học tập tương tác."""
    if not md_path.exists():
        raise RuntimeError(f"Không tìm thấy file Markdown: {md_path}")
    target_html = html_path or md_path.with_suffix(".html")
    title, questions = parse_markdown_file(md_path)
    content = _render_study_html(title, questions)
    target_html.parent.mkdir(parents=True, exist_ok=True)
    target_html.write_text(content, encoding="utf-8")
    return target_html


def run_html(
    subject: str | None = None,
    md_file: str | None = None,
    open_browser: bool = False,
) -> Path:
    """Chuyển file `.md` (hoặc từ dữ liệu gộp nếu chưa có `.md`) sang `.html` dễ học."""
    config.ensure_dirs()
    if md_file:
        md_path = Path(md_file).expanduser().resolve()
        html_path = md_path.with_suffix(".html")
    elif subject:
        code = subject.strip().upper()
        md_path = config.OUTPUT_DIR / f"{code}.md"
        html_path = config.OUTPUT_DIR / f"{code}.html"
        if not md_path.exists():
            data = _load_merged(code)
            _export_markdown(data, md_path)
    else:
        raise RuntimeError("Cần chỉ định --subject <MA_MON> hoặc --file <duong_dan.md>.")

    saved_html = export_html_from_markdown(md_path, html_path)
    logger.info("Đã tạo trang HTML ôn tập: %s", saved_html)

    if open_browser:
        webbrowser.open(saved_html.resolve().as_uri())

    return saved_html


def run_export(subject: str) -> None:
    """Xuất đồng thời file Markdown tối giản (.md) và trang HTML học tập (.html)."""
    subject = subject.strip().upper()
    config.ensure_dirs()
    data = _load_merged(subject)

    md_path = config.OUTPUT_DIR / f"{subject}.md"
    html_path = config.OUTPUT_DIR / f"{subject}.html"

    _export_markdown(data, md_path)
    export_html_from_markdown(md_path, html_path)

    logger.info("Đã xuất file ôn tập môn %s:", subject)
    logger.info("  Markdown: %s", md_path)
    logger.info("  HTML    : %s", html_path)
