"""오류 보고 - 옆 메뉴 '진단' 아래 단추가 여는 작은 창 (2026-12-05).

전체 내용은 보이지 않는다 - 넘길 **한 줄**(`SM V1205.4 W-K3P9Q E-… Z-w3-e1`)과 복사 단추,
경고·오류·느림 알약, 그리고 자세한 줄이 쌓이는 파일 이름뿐. 그 파일
(`<데이터>/logs/feedback-<호스트>.log`)에는 줄마다 시각·코드·말이 남는다 (`feedback.FeedbackLog`).
"""

from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from .. import feedback, i18n
from . import icons, theme
from .overview_widgets import Chip


class ReportIssueDialog(QDialog):
    def __init__(self, log: Optional[feedback.FeedbackLog], parent=None):
        super().__init__(parent)
        self._log = log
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
        for chip in self.chips:
            chips.addWidget(chip)
        chips.addStretch(1)
        root.addLayout(chips)

        self.note = QLabel()
        self.note.setWordWrap(True)
        nothing = log is None or not log.seen_codes()
        self.note.setText(i18n.t("report_issue.none" if nothing else "report_issue.how"))
        self.note.setObjectName("muted" if nothing else "")
        root.addWidget(self.note)

        # 넘길 한 줄 - 고를 수 있게 QLineEdit (읽기만). 터미널 끝 줄과 같은 글.
        row = QHBoxLayout()
        row.setSpacing(8)
        self.line = QLineEdit(feedback.hand_over_text(log) if log is not None else _empty_line())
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


def _empty_line() -> str:
    return f"SM V{feedback.version_code()} Z-w0-e0"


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
