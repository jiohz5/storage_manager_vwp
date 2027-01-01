"""오류 보고 - 옆 메뉴 '진단' 아래 단추가 여는 창.

위는 난 오류의 표(무슨 일 · 어디서 · 파일 위치 · 마지막 · 횟수), 아래는 고른 줄의 설명 (2026-12-23 사용자
"코드만 나오니까 무슨 내용을 붙여 주는지도 몰라 · 설명란도 별도로"). 이 창에서 난 것에 **스캔(cron)에서 난
것 이레 치**를 더한다 - 내용은 `error_report`. DB(NFS)는 작업 스레드가 읽는다.

- `리포트 복사`: 설명 · 파일 위치 · 원문 · 점검 결과를 글로. `오류 점검`: 지금도 나는지.
- `한 줄 복사`: 손으로 쳐서 옮길 때의 한 줄(`SM V1205.4 W-K3P9Q E-… Z-w3-e1 Gn2-1-4x8`). 숫자를 떼고 여섯
  가지에서 자른다. `Gd…` · `Gn…` 는 하루 동안 부하 안전장치가 낮 · 밤 스캔을 멈추고 낮춘 수 (`loadguard.code_token`).
- `자세히 복사`: 이 창의 기록 줄 그대로 · 부하 시험 코드 · 부하 안전장치 7일 (`feedback.detail_lines`).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from ..qt.QtCore import QObject, Qt, pyqtSignal
from ..qt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidgetItem,
    QVBoxLayout,
)

from .. import error_report, feedback, formatting, i18n, loadguard
from ..scheduler import ThreadWorker
from . import icons, theme, widgets
from .overview_widgets import Chip


# 한 줄 끝 `G…` 는 하루, '자세히 복사' 의 안전장치 절은 이레 치.
GUARD_LINE_DAYS = 1
GUARD_DETAIL_DAYS = 7


class _ScanErrors(ThreadWorker):
    THREAD_NAME = "smvwp-error-items"

    def _work(self, data_dir):
        stories = [error_report.lock_item(data_dir), error_report.strength_item(data_dir)]
        return [story for story in stories if story is not None] + error_report.scan_items(data_dir)


class _Checks(ThreadWorker):
    THREAD_NAME = "smvwp-error-check"

    def _work(self, data_dir):
        return error_report.run_checks(data_dir)


class _Speeds(ThreadWorker):
    """지난밤 계정마다 읽은 빠르기 - 스캔 DB 를 읽으므로 따로 (`error_report.speed_lines`)."""

    THREAD_NAME = "smvwp-error-speed"

    def _work(self, data_dir):
        return error_report.speed_lines(data_dir)


class ReportIssueDialog(QDialog):
    def __init__(self, log: Optional[feedback.FeedbackLog], parent=None, data_dir: Optional[Path] = None):
        super().__init__(parent)
        self._log = log
        self._data_dir = data_dir
        self.items: List[error_report.Item] = error_report.ordered(error_report.window_items(log))
        self.checks: List[error_report.Check] = []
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
        self.setMinimumWidth(820)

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

        self.table = widgets.read_only_table(headers=[
            i18n.t(f"report_issue.col.{key}") for key in ("what", "from", "place", "when", "count")])
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setMinimumHeight(190)
        self.table.itemSelectionChanged.connect(self._show_picked)
        root.addWidget(self.table, 1)
        self.explain = QPlainTextEdit()
        self.explain.setReadOnly(True)
        self.explain.setMinimumHeight(190)
        root.addWidget(self.explain, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.check_btn = QPushButton(i18n.t("report_issue.check.run"))
        self.check_btn.setToolTip(i18n.t("report_issue.check.tip"))
        self.check_btn.setEnabled(data_dir is not None)
        self.check_btn.clicked.connect(self.check)
        actions.addWidget(self.check_btn)
        self.check_label = QLabel()
        self.check_label.setWordWrap(True)
        self.check_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        actions.addWidget(self.check_label, 1)
        self.report_btn = QPushButton(i18n.t("report_issue.report"))
        self.report_btn.setObjectName("primary")
        self.report_btn.setIcon(icons.icon("copy", theme.ON_ACCENT))
        self.report_btn.setToolTip(i18n.t("report_issue.report_tip"))
        self.report_btn.clicked.connect(self.copy_report)
        actions.addWidget(self.report_btn)
        root.addLayout(actions)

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
        self.line.setStyleSheet(f"font-family: {theme.FIXED_FAMILY}; font-size: {theme.FONT_BODY}px; "
                                f"font-weight: {theme.WEIGHT_HEAVY};")
        self.line.setCursorPosition(0)
        row.addWidget(self.line, 1)
        self.copy_btn = QPushButton(i18n.t("report_issue.copy"))
        self.copy_btn.setIcon(icons.icon("copy", theme.TEXT_MUTED))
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

        self._quiet_note = self.note.text() if nothing else ""
        self._fill()
        self._scan_errors = _ScanErrors(self)
        self._scan_errors.finished.connect(self._on_scan_items)
        self._scan_errors.failed.connect(self._on_scan_failed)
        self._checker = _Checks(self)
        self._checker.finished.connect(self._on_checks)
        self._checker.failed.connect(self._on_check_failed)
        self._speed_lines: List[str] = []
        self._speeds = _Speeds(self)
        self._speeds.finished.connect(self._on_speeds)
        if data_dir is not None:
            self.explain.setPlaceholderText(i18n.t("report_issue.loading"))
            self._scan_errors.start(data_dir)
            self._speeds.start(data_dir)

    # -- 표와 설명 -----------------------------------------------------------

    def loading(self) -> bool:
        return any(worker.is_running() for worker in (self._scan_errors, self._checker, self._speeds))

    def _fill(self) -> None:
        self.table.setRowCount(len(self.items))
        for row, item in enumerate(self.items):
            source = i18n.t("report_issue.from_scan" if item.scan else "report_issue.from_window")
            values = (item.title(), source, item.place_text() + (" ?" if item.places and not item.exact else ""),
                      formatting.minute_text(item.last) if item.last else "-", str(item.count))
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 0 and item.accounts:
                    cell.setToolTip(", ".join(item.accounts))
                self.table.setItem(row, column, cell)
        empty = not self.items
        self.table.setVisible(not empty)
        self.explain.setVisible(not empty)
        self.report_btn.setEnabled(bool(self.items or self.checks))
        if self.items:
            self.note.setText(i18n.t("report_issue.how"))
            self.table.selectRow(0)
            self._show_picked()   # 이미 첫 줄이 골라져 있으면 신호가 없다 - 앞 줄의 설명이 남았다
        elif self._quiet_note:
            self.note.setText(self._quiet_note)

    def _show_picked(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self.items):
            item = self.items[row]
            self.explain.setPlainText("\n".join([item.title(), ""] + error_report.item_lines(item)))

    def _on_scan_items(self, found) -> None:
        self.items = error_report.ordered(error_report.window_items(self._log) + list(found))
        self._fill()

    def _on_scan_failed(self, message: str) -> None:
        self.check_label.setText(i18n.t("report_issue.load_failed", error=message))

    def _on_speeds(self, told) -> None:
        """한 줄 끝에 빠르기 코드를 잇는다 - 이미 복사했다면 단추의 '복사했습니다' 를 되돌려 다시 누르게."""

        token, self._speed_lines = told
        if token:
            self.line.setText(f"{self.line.text()} {token}")
            self.line.setCursorPosition(0)
            self.copy_btn.setText(i18n.t("report_issue.copy"))

    # -- 점검 · 리포트 -------------------------------------------------------

    def check(self) -> None:
        if self._data_dir is not None and self._checker.start(self._data_dir):
            self.check_btn.setEnabled(False)
            self.check_label.setText(i18n.t("report_issue.check.running"))

    def _on_checks(self, checks) -> None:
        self.checks = list(checks)
        self.check_btn.setEnabled(True)
        self.report_btn.setEnabled(True)
        self.check_label.setText("\n".join(
            f"{error_report.MARKS[check.ok][1]} {check.name}: {check.text}" for check in self.checks))

    def _on_check_failed(self, message: str) -> None:
        self.check_btn.setEnabled(True)
        self.check_label.setText(message)

    def report_text(self) -> str:
        return error_report.report_text(self.items, self.checks, self.line.text())

    def copy_report(self) -> None:
        QApplication.clipboard().setText(self.report_text())
        self.report_btn.setText(i18n.t("report_issue.copied"))

    def copy(self) -> None:
        QApplication.clipboard().setText(self.line.text())
        self.copy_btn.setText(i18n.t("report_issue.copied"))

    def detail_text(self) -> str:
        sections = []
        if self._guard_events:
            sections.append((i18n.t("report_issue.detail_guard", days=GUARD_DETAIL_DAYS),
                             [loadguard.event_text(event) for event in self._guard_events]))
        if self._speed_lines:
            sections.append((i18n.t("report_issue.detail_speed"), self._speed_lines))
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
