"""오류 보고 - 옆 메뉴 '진단' 아래 단추가 여는 작은 창 (2026-12-05).

전체 내용은 보이지 않는다 - 넘길 **한 줄**(`SM V1205.4 W-K3P9Q E-… Z-w3-e1 G2-1-4x8`)과 복사 단추,
경고·오류·느림 · 부하 안전장치 알약, 그리고 자세한 줄이 쌓이는 파일 이름뿐. 그 파일
(`<데이터>/logs/feedback-<호스트>.log`)에는 줄마다 시각·코드·말이 남는다 (`feedback.FeedbackLog`).

한 줄은 숫자를 떼고 여섯 가지에서 자른다 - 그것으로 모자라면 **자세히 복사** (2026-12-16 사용자 "오류 복사에
좀 더 자세한 복사 버튼도"): 숫자 · 시각 · 말 그대로의 줄, 코드마다 몇 번, 부하 시험 코드, 부하 안전장치 7일
기록 (`feedback.detail_lines`). 한 줄 끝의 `G…` 는 하루 동안 안전장치가 멈추고 낮춘 수다 (`loadguard.code_token`).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from ..qt.QtCore import QObject, Qt, pyqtSignal
from ..qt.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from .. import feedback, i18n, loadguard
from . import icons, theme
from .overview_widgets import Chip


# 한 줄 끝 `G…` 는 하루, '자세히 복사' 의 안전장치 절은 이레 치.
GUARD_LINE_DAYS = 1
GUARD_DETAIL_DAYS = 7


class ReportIssueDialog(QDialog):
    def __init__(self, log: Optional[feedback.FeedbackLog], parent=None, data_dir: Optional[Path] = None):
        super().__init__(parent)
        self._log = log
        # 부하 안전장치 기록 (`loadguard` - cron 스캔도 남긴다, 모든 장비). 못 읽으면 없는 것으로.
        try:
            self._guard_events = loadguard.read_events(data_dir, days=GUARD_DETAIL_DAYS) if data_dir else []
        except Exception:  # pragma: no cover - 방어적 처리
            self._guard_events = []
        day = [event for event in self._guard_events
               if event["_at"] >= _days_ago(GUARD_LINE_DAYS)]
        self._guard_token = loadguard.code_token(day)
        guard_holds = sum(1 for event in day if event.get("kind") == loadguard.KIND_HOLD)
        self.setWindowTitle(i18n.t("report_issue.title"))
        self.setMinimumWidth(560)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        counts = log.counts if log is not None else {"W": 0, "E": 0}
        slow = log.slow if log is not None else 0
        self.chips = [
            Chip(i18n.t("report_issue.chip.error", count=counts["E"]),
                 "tier_emergency" if counts["E"] else "soft"),
            Chip(i18n.t("report_issue.chip.warn", count=counts["W"]),
                 "tier_warn" if counts["W"] else "soft"),
            Chip(i18n.t("report_issue.chip.slow", count=slow), "stale" if slow else "soft"),
        ]
        if self._guard_token:
            guard = Chip(i18n.t("report_issue.chip.guard", count=guard_holds), "tier_warn")
            guard.setToolTip("\n".join([i18n.t("report_issue.chip.guard_tip")]
                                       + [loadguard.event_text(event) for event in day[-8:]]))
            self.chips.append(guard)
        for chip in self.chips:
            chips.addWidget(chip)
        chips.addStretch(1)
        root.addLayout(chips)

        self.note = QLabel()
        self.note.setWordWrap(True)
        nothing = (log is None or not log.seen_codes()) and not self._guard_token
        self.note.setText(i18n.t("report_issue.none" if nothing else "report_issue.how"))
        self.note.setObjectName("muted" if nothing else "")
        root.addWidget(self.note)

        # 넘길 한 줄 - 고를 수 있게 QLineEdit (읽기만). 터미널 끝 줄과 같은 글.
        row = QHBoxLayout()
        row.setSpacing(8)
        text = feedback.hand_over_text(log) if log is not None else _empty_line()
        if self._guard_token:
            text += " " + self._guard_token
        self.line = QLineEdit(text)
        self.line.setReadOnly(True)
        self.line.setObjectName("commandBox")
        self.line.setMinimumHeight(36)
        self.line.setStyleSheet(f"font-family: monospace; font-size: {theme.FONT_BODY}px; "
                                f"font-weight: {theme.WEIGHT_HEAVY};")
        self.line.setCursorPosition(0)
        row.addWidget(self.line, 1)
        self.copy_btn = QPushButton(i18n.t("report_issue.copy"))
        self.copy_btn.setObjectName("primary")
        self.copy_btn.setIcon(icons.icon("copy", theme.ON_ACCENT))
        self.copy_btn.clicked.connect(self.copy)
        row.addWidget(self.copy_btn)
        root.addLayout(row)

        # 자세히 - 한 줄로 모자랄 때 (숫자 · 시각 · 말 그대로, 부하 안전장치 기록)
        more = QHBoxLayout()
        more.setSpacing(8)
        self.detail_note = QLabel(i18n.t("report_issue.detail_note"))
        self.detail_note.setObjectName("faint")
        self.detail_note.setWordWrap(True)
        more.addWidget(self.detail_note, 1)
        self.detail_btn = QPushButton(i18n.t("report_issue.detail"))
        self.detail_btn.setIcon(icons.icon("copy", theme.TEXT_MUTED))
        self.detail_btn.setToolTip(i18n.t("report_issue.detail_tip"))
        self.detail_btn.clicked.connect(self.copy_detail)
        more.addWidget(self.detail_btn)
        root.addLayout(more)

        where = log.path if log is not None else None
        self.path_label = QLabel(i18n.t("report_issue.file", path=str(where)) if where is not None
                                 else i18n.t("report_issue.no_file"))
        self.path_label.setObjectName("faint")
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.path_label.setToolTip(i18n.t("report_issue.file_tip"))
        root.addWidget(self.path_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.close_btn = QPushButton(i18n.t("report_issue.close"))
        self.close_btn.clicked.connect(self.accept)
        buttons.addWidget(self.close_btn)
        root.addLayout(buttons)

    def copy(self) -> None:
        QApplication.clipboard().setText(self.line.text())
        self.copy_btn.setText(i18n.t("report_issue.copied"))

    def detail_text(self) -> str:
        sections = []
        if self._guard_events:
            sections.append((i18n.t("report_issue.detail_guard", days=GUARD_DETAIL_DAYS),
                             [loadguard.event_text(event) for event in self._guard_events]))
        if self._log is not None:
            lines = feedback.detail_lines(self._log, self.line.text(), sections)
        else:
            lines = [self.line.text()] + [line for title, body in sections for line in [f"== {title}"] + body]
        return "\n".join(lines)

    def copy_detail(self) -> None:
        text = self.detail_text()
        QApplication.clipboard().setText(text)
        self.detail_btn.setText(i18n.t("report_issue.detail_copied", lines=len(text.splitlines())))


def _empty_line() -> str:
    return f"SM V{feedback.version_code()} Z-w0-e0"


def _days_ago(days: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


class LogBridge(QObject):
    """기록을 남긴 스레드에서 화면 스레드로 - 옆 메뉴 숫자를 바꾸라는 알림만 넘긴다."""

    changed = pyqtSignal()

    def __init__(self, log: Optional[feedback.FeedbackLog], parent=None):
        super().__init__(parent)
        self._log = log
        if log is not None:
            log.add_listener(self._heard)

    def _heard(self) -> None:
        try:
            self.changed.emit()
        except RuntimeError:   # 창이 먼저 사라졌다 - 알릴 곳이 없다
            self.release()

    def release(self) -> None:
        if self._log is not None:
            self._log.remove_listener(self._heard)
            self._log = None
