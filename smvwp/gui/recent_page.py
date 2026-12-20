"""상세 스캔 '최근 늘어난 곳' - 하루 · 일주일 · 한 달 사이 크기를 바꾼 폴더 · 큰 파일 (2026-12-16).

사용자 "며칠 새에 늘어난 용량을 추적하고 싶은데, 최근 용량 증가 요인을 1일 · 1주 · 1달 정도로
추려서 큰 파일이건 큰 폴더건 변화를 준 항목을 따로 보게". 상세 스캔 탭에서는 화면 머리에서 고른 계정
하나 (2026-12-17 사용자 "항상 모든 것은 선택한 계정 내에서 - 계정 상관없이 모두 합친 값은 원하던 바가
아냐") - 계정 칸은 숨고 제목 앞에 계정 이름. 계정을 안 넘기면(시험) 받은 계정 전부.

- 위: 기간(하루 · 일주일 · 한 달) · 종류(전체 · 폴더 · 큰 파일) · '줄어든 것도'.
- 계정 알약: 기간 안 마지막 바퀴와 기간 앞 마지막 바퀴의 잰 합 차이 (폴더 이력) - 늘어난 순.
- 표: 종류 알약 · 계정 · 경로 · 주인 · 지금 크기 · 변화(막대, 전 -> 지금은 툴팁) · 견준 때.
  안쪽 한 곳이 바깥 폴더 변화의 대부분이면 바깥은 접는다 (`recent_growth.fold`) - 그 줄 툴팁에
  '어느 폴더 변화의 몇 %'. 두 번 누르면 그 자리에서 터미널, 오른쪽 버튼으로 그 계정의 용량
  변화 · 큰 파일 탭 (`chosen`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtGui import QColor
from ..qt.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from .. import formatting, i18n, recent_growth
from ..scan_store import changes as changes_module
from . import path_actions, theme, widgets
from .overview_widgets import Chip
from .shell import Segmented

RECENT_COLUMN_KEYS = ["recent.col.kind", "recent.col.account", "recent.col.path", "recent.col.owner",
                      "recent.col.size", "recent.col.change", "recent.col.span"]
(RECENT_KIND, RECENT_ACCOUNT, RECENT_PATH, RECENT_OWNER, RECENT_SIZE, RECENT_CHANGE,
 RECENT_SPAN) = range(7)
RECENT_ROWS_SHOWN = 300
ACCOUNT_CHIPS_SHOWN = 6

KIND_ALL = "all"
KIND_FILTERS = (KIND_ALL, changes_module.KIND_FOLDER, changes_module.KIND_FILE)
KIND_CHIPS = {
    changes_module.KIND_FOLDER: ("recent.kind.folder", "soft"),
    changes_module.KIND_DIR: ("recent.kind.dir", "soft"),
    changes_module.KIND_FILE: ("recent.kind.file", "project"),
}
NOTE_CHIPS = {
    changes_module.NOTE_NEW: ("recent.note.new", "change_up"),
    changes_module.NOTE_GONE: ("recent.note.gone", "change_down"),
    changes_module.NOTE_UNLISTED: ("recent.note.unlisted", "soft"),
}


def kind_matches(kind_filter: str, item) -> bool:
    if kind_filter == KIND_ALL:
        return True
    if kind_filter == changes_module.KIND_FOLDER:
        return item.kind in (changes_module.KIND_FOLDER, changes_module.KIND_DIR)
    return item.kind == kind_filter


def span_text(since: Optional[str], at: str) -> str:
    """'12/09(화) 05:40 -> 12/16(화) 05:50' - 앞 바퀴가 없으면 끝만."""

    end = formatting.local_day_minute_text(at)
    if not since:
        return end
    return i18n.t("recent.span", since=formatting.local_day_minute_text(since), at=end)


class RecentPage(QWidget):
    """고른 계정의 최근 늘어난 곳."""

    # (계정 id, 상세 스캔 탭 번호) - 오른쪽 버튼 '이 계정 용량 변화 · 큰 파일'.
    chosen = pyqtSignal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subPage")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(8)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.period = Segmented([(key, i18n.t(f"recent.period.{key}")) for key in recent_growth.PERIODS])
        self.period.set_current(recent_growth.PERIOD_WEEK)
        self.period.setToolTip(i18n.t("recent.period.tip"))
        self.period.chosen.connect(lambda _key: self._draw())
        controls.addWidget(self.period)
        self.kind = Segmented([(key, i18n.t(f"recent.filter.{key}")) for key in KIND_FILTERS])
        self.kind.chosen.connect(lambda _key: self._draw())
        controls.addWidget(self.kind)
        self.shrunk_check = QCheckBox(i18n.t("recent.shrunk"))
        self.shrunk_check.setToolTip(i18n.t("recent.shrunk_tip"))
        self.shrunk_check.toggled.connect(lambda _on: self._draw())
        controls.addWidget(self.shrunk_check)
        controls.addStretch(1)
        layout.addLayout(controls)

        # 계정 알약 줄 - 기간 안 잰 합의 변화, 늘어난 순.
        self.account_row = QHBoxLayout()
        self.account_row.setSpacing(6)
        self.account_row.addStretch(1)
        self.account_chips: List[Chip] = []
        layout.addLayout(self.account_row)

        self.caption = QLabel()
        self.caption.setObjectName("muted")
        self.caption.setWordWrap(True)
        self.caption.setToolTip(i18n.t("recent.tip"))

        table = widgets.read_only_table(len(RECENT_COLUMN_KEYS), row_height=34, stretch_column=None)
        header = table.horizontalHeader()
        header.setSectionResizeMode(RECENT_PATH, QHeaderView.Stretch)
        for column in (RECENT_KIND, RECENT_ACCOUNT, RECENT_OWNER, RECENT_SIZE, RECENT_SPAN):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(RECENT_CHANGE, QHeaderView.Interactive)
        table.setColumnWidth(RECENT_CHANGE, 170)
        self.cells = widgets.CellDelegate(table)
        table.setItemDelegate(self.cells)
        self.table = table
        self.paths = path_actions.PathTable(
            table, RECENT_PATH, RECENT_OWNER, title=self.caption.text,
            file_stem=lambda: f"smvwp_recent_{self.period.current()}", size_column=RECENT_SIZE)
        self.paths.menu_actions.append(
            (lambda: i18n.t("recent.menu.account"), self._open_account, lambda row: self._row_item(row) is not None,
             "trend"))
        layout.addLayout(self.paths.bar(self.caption))
        layout.addWidget(table, 1)
        self.retranslate()

        self._history = None
        self._account = None   # 고른 계정 (`show_history`)
        self._names: Dict[str, str] = {}
        self._roots: Dict[str, str] = {}
        self._shown: List[recent_growth.Item] = []
        self.recent: Optional[recent_growth.Recent] = None
        self._now = None   # 시험이 시각을 고정한다

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in RECENT_COLUMN_KEYS])

    # -- 그리기 ---------------------------------------------------------------

    def show_history(self, history, accounts, now: Optional[datetime] = None, account=None) -> None:
        """상태 작업자가 붙인 재료(`snapshot.recent`)와 계정 목록으로 그린다. `account` 면 그 계정 것만."""

        self._history = history
        self._account = account
        self.table.setColumnHidden(RECENT_ACCOUNT, account is not None)
        self._names = {account.account_id: account.name for account in accounts}
        self._roots = {account.account_id: account.path for account in accounts}
        if now is not None:
            self._now = now
        self._draw()

    def _draw(self) -> None:
        now = self._now or datetime.now(timezone.utc)
        recent = recent_growth.view(self._history, self.period.current(), now)
        # 설정에서 빠진 계정의 줄은 보이지 않는다. 계정을 골랐으면 그 계정 것만.
        known = {self._account.account_id} if self._account is not None else set(self._names)
        recent.items = [item for item in recent.items if item.account_id in known]
        recent.accounts = [entry for entry in recent.accounts if entry.account_id in known]
        recent.quiet = [account_id for account_id in recent.quiet if account_id in known]
        self.recent = recent
        self._draw_accounts(recent)
        kind = self.kind.current()
        rows = [item for item in recent.items
                if kind_matches(kind, item) and (item.delta_kb > 0 or self.shrunk_check.isChecked())]
        self._shown = rows[:RECENT_ROWS_SHOWN]
        self._fill(self._shown)
        heading = self._heading(recent, rows)
        self.caption.setText(f"{self._account.name} · {heading}" if self._account is not None else heading)

    def _heading(self, recent, rows) -> str:
        period = i18n.t(f"recent.period.{recent.period}")
        if self._history is None or recent.never_collected:
            return i18n.t("recent.none_yet", period=period)
        if not rows:
            return i18n.t("recent.nothing", period=period)
        grown = sum(item.delta_kb for item in rows if item.delta_kb > 0)
        text = i18n.t("recent.heading", period=period, count=len(rows), grown=formatting.format_kb_delta(grown))
        if recent.folded:
            text += i18n.t("recent.heading_folded", folded=recent.folded)
        if recent.collecting_since:
            text += i18n.t("recent.heading_since", since=formatting.local_day_minute_text(recent.collecting_since))
        if recent.shallow_until:
            text += i18n.t("recent.heading_shallow", until=formatting.local_day_minute_text(recent.shallow_until))
        return text

    def _draw_accounts(self, recent) -> None:
        for chip in self.account_chips:
            self.account_row.removeWidget(chip)
            chip.deleteLater()
        self.account_chips = []
        title = Chip(i18n.t("recent.accounts"), "soft")
        title.setToolTip(i18n.t("recent.accounts_tip"))
        chips = [title]
        moved = [entry for entry in recent.accounts if entry.delta_kb is not None]
        for entry in moved[:ACCOUNT_CHIPS_SHOWN]:
            delta = entry.delta_kb
            kind = "change_up" if delta > 0 else "change_down" if delta < 0 else "soft"
            chip = Chip(f"{self._names.get(entry.account_id, entry.account_id)} "
                        f"{formatting.format_kb_delta(delta)}", kind)
            chip.setToolTip(i18n.t(
                "recent.account_tip", before=formatting.format_kb(entry.before_kb),
                after=formatting.format_kb(entry.after_kb), span=span_text(entry.since, entry.at),
                passes=entry.passes))
            chips.append(chip)
        if len(moved) > ACCOUNT_CHIPS_SHOWN:
            rest = moved[ACCOUNT_CHIPS_SHOWN:]
            chip = Chip(i18n.t("recent.accounts_more", count=len(rest)), "soft")
            chip.setToolTip("\n".join(
                f"{self._names.get(entry.account_id, entry.account_id)}  {formatting.format_kb_delta(entry.delta_kb)}"
                for entry in rest))
            chips.append(chip)
        first_pass = [entry for entry in recent.accounts if entry.delta_kb is None]
        quiet = recent.quiet + [entry.account_id for entry in first_pass]
        if quiet:
            chip = Chip(i18n.t("recent.quiet", count=len(quiet)), "unseen")
            chip.setToolTip(i18n.t("recent.quiet_tip") + "\n" + "\n".join(
                self._names.get(account_id, account_id) for account_id in quiet))
            chips.append(chip)
        for at, chip in enumerate(chips):
            self.account_row.insertWidget(at, chip)   # 끝의 늘이개 앞에
        self.account_chips = chips

    def _fill(self, rows) -> None:
        table = self.table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        self.cells.scale = max((abs(item.delta_kb) for item in rows), default=0)
        for item in rows:
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, RECENT_KIND, self._kind_item(item))
            table.setItem(row, RECENT_ACCOUNT, QTableWidgetItem(self._names.get(item.account_id, item.account_id)))
            root = self._roots.get(item.account_id, "")
            path_cell = path_actions.path_item(
                formatting.relative_path(item.path, root), item.path,
                is_file=item.kind == changes_module.KIND_FILE)
            path_cell.setData(widgets.CellDelegate.PATH_ROLE, True)
            path_cell.setToolTip(self._path_tip(item))
            table.setItem(row, RECENT_PATH, path_cell)
            size = widgets.NumericItem(formatting.format_kb(item.after_kb), item.after_kb)
            size.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row, RECENT_SIZE, size)
            table.setItem(row, RECENT_CHANGE, self._change_item(item))
            span = QTableWidgetItem(span_text(item.since, item.at))
            span.setForeground(QColor(theme.TEXT_MUTED))
            span.setToolTip(i18n.t("recent.span_tip", passes=item.passes))
            table.setItem(row, RECENT_SPAN, span)
        self.paths.start_owners()

    def _kind_item(self, item) -> QTableWidgetItem:
        key, chip = KIND_CHIPS.get(item.kind, ("recent.kind.folder", "soft"))
        cell = QTableWidgetItem(i18n.t(key))
        cell.setData(widgets.CellDelegate.CHIP_ROLE, (cell.text(), chip))
        cell.setToolTip(i18n.t(f"{key}_tip"))
        return cell

    def _change_item(self, item) -> QTableWidgetItem:
        delta = item.delta_kb
        cell = widgets.NumericItem(formatting.format_kb_delta(delta), delta)
        cell.setData(widgets.CellDelegate.VALUE_ROLE, delta)
        cell.setForeground(QColor(theme.CHANGE_UP if delta > 0 else theme.CHANGE_DOWN))
        cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        note = NOTE_CHIPS.get(item.note)
        if note is not None:
            cell.setData(widgets.CellDelegate.CHIP_ROLE, (i18n.t(note[0]), note[1]))
        before = (i18n.t("recent.before_unknown") if item.before_kb is None
                  else formatting.format_kb(item.before_kb))
        tip = [i18n.t("recent.change_tip", before=before, after=formatting.format_kb(item.after_kb))]
        if note is not None:
            tip.append(i18n.t(f"{note[0]}_tip"))
        cell.setToolTip("\n".join(tip))
        return cell

    def _path_tip(self, item) -> str:
        tip = [item.path]
        if item.explains:
            tip.append(i18n.t(
                "recent.explains", folder=formatting.relative_path(item.explains, self._roots.get(item.account_id, "")),
                pct=f"{(item.share or 0) * 100:.0f}"))
        return "\n".join(tip)

    # -- 고르기 ---------------------------------------------------------------

    def _row_item(self, row: int):
        if 0 <= row < len(self._shown):
            path = self.table.item(row, RECENT_PATH)
            full = path.data(path_actions.FULL_PATH_ROLE) if path is not None else None
            return next((item for item in self._shown if item.path == full), None)
        return None

    def _open_account(self, row: int) -> None:
        from .scan_pages import TAB_GROWTH, TAB_LARGE

        item = self._row_item(row)
        if item is None:
            return
        self.chosen.emit(item.account_id, TAB_LARGE if item.kind == changes_module.KIND_FILE else TAB_GROWTH)

    def report(self) -> str:
        """표의 줄을 글로 (자세히 보기 · 복사) - 탭으로 가른 칸."""

        lines = [self.caption.text()]
        for item in self._shown:
            lines.append("\t".join([
                i18n.t(KIND_CHIPS.get(item.kind, ("recent.kind.folder", ""))[0]),
                self._names.get(item.account_id, item.account_id), item.path,
                formatting.format_kb(item.before_kb) if item.before_kb is not None else "?",
                formatting.format_kb(item.after_kb), formatting.format_kb_delta(item.delta_kb),
                span_text(item.since, item.at),
            ]))
        return "\n".join(lines)
