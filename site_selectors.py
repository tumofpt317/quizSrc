"""Tập trung toàn bộ selector ổn định cho futhanhlam.tech (đã cập nhật từ HTML thật ở Bước 0)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SubjectPageSelectors:
    """Selector cho trang danh sách đề của một môn (/subjects/<MA_MON>)."""

    login_link: str = '.fuo-navbar a[href="/account/login"]'
    logout_form: str = 'form[action="/account/logout"]'
    tab_all: str = '.fuo-tabs-bar a.fuo-tab-btn[href*="tab=exams"]'
    tab_fe: str = '.fuo-tabs-bar a.fuo-tab-btn.tab-fe, .fuo-tabs-bar a.fuo-tab-btn[href*="tab=fe"]'
    tab_pe: str = '.fuo-tabs-bar a.fuo-tab-btn.tab-pe, .fuo-tabs-bar a.fuo-tab-btn[href*="tab=pe"]'
    # Chỉ chọn các dòng đề trong khung chính, tránh hoàn toàn thẻ honeypot ẩn /trap/exam-dump-all
    exam_row: str = "main.fuo-main .fuo-card .exam-list-row"
    badge_fe: str = ".badge-fe"
    badge_pe: str = ".badge-pe"
    exam_code_link: str = 'a[href^="/exams/"]:not(.btn)'
    view_exam_link: str = 'a.btn[href^="/exams/"]'
    pagination_links: str = '.pagination a[href^="/subjects/"]'


@dataclass(frozen=True)
class ExamPageSelectors:
    """Selector cho trang chi tiết đề thi (/exams/<exam_id>)."""

    promo_modal_open: str = "#fuo-exam-promo-modal.open, #fuo-exam-promo-modal:not([hidden])"
    promo_close_button: str = "#fuo-exam-promo-modal [data-promo-close]"
    question_grid: str = "#exam-att-grid"
    question_card: str = "#exam-att-grid .fuo-att-card"
    question_number_pill: str = ".tl-qnum-pill"
    open_modal_button: str = "button.fuo-att-thumb-btn"
    report_pill_with_index: str = "button[data-question-index]"


@dataclass(frozen=True)
class ModalViewerSelectors:
    """Selector cho trình xem câu hỏi (modal)."""

    modal_open: str = "#fuo-media-lightbox.open"
    counter: str = "#fuo-lb-counter"
    title: str = "#fuo-lb-title"
    question_image: str = "#fuo-lb-img"
    prev_button: str = "#fuo-lb-prev"
    next_button: str = "#fuo-lb-next"
    close_button: str = "#fuo-lb-close-mobile"
    sidebar: str = "#fuo-media-lightbox aside.fuo-lb-sidebar"
    sidebar_toggle_button: str = "#fuo-lb-side-toggle"
    explanation_mode_button: str = "#fuo-lb-exp-mode"
    explanation_short_class: str = "is-short"
    comments_container: str = "#fuo-lb-comments"
    answer_card: str = "#fuo-lb-comments .tl-ans-cmt-card"
    answer_toggle_button: str = "#fuo-lb-comments button[data-ans-toggle]"
    ai_answer_title: str = "#fuo-lb-comments .tl-ans-cmt-title"
    ai_explanation_mode_pill: str = "#fuo-lb-comments .tl-ans-mode-pill"
    ai_explanation_body: str = "#fuo-lb-comments .tl-ans-cmt-ex-body"
    poll_card: str = "#fuo-lb-comments .tl-poll-card"
    poll_summary: str = "#fuo-lb-comments .tl-poll-sub"
    poll_option: str = "#fuo-lb-comments .tl-poll-opt"
    poll_option_key: str = ".tl-poll-key"
    poll_option_count: str = ".tl-poll-cnt"
    poll_option_percent: str = ".tl-poll-pct"


SUBJECT_PAGE = SubjectPageSelectors()
EXAM_PAGE = ExamPageSelectors()
MODAL_VIEWER = ModalViewerSelectors()
