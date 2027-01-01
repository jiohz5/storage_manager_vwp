"""상세 스캔 '최근 늘어난 곳' - 하루 · 일주일 · 한 달 사이 크기를 바꾼 폴더 · 큰 파일 (2026-12-16).

사용자 "며칠 새에 늘어난 용량을 추적하고 싶은데, 최근 용량 증가 요인을 1일 · 1주 · 1달 정도로
추려서 큰 파일이건 큰 폴더건 변화를 준 항목을 따로 보게". 화면 머리에서 고른 계정 하나의 것이다
(2026-12-17 사용자 "항상 모든 것은 선택한 계정 내에서 - 계정 상관없이 모두 합친 값은 원하던 바가 아냐").

- 맨 위: 기간(하루 · 일주일 · 한 달) · 종류(전체 · 폴더 · 큰 파일) · '줄어든 것도'.
- 띠: 그 사이 늘어난 합(안쪽 것을 두 번 세지 않는다)과 무엇이 늘렸나 막대, 계정 전체의 전 -> 지금. 알아 둘 것(접은
  폴더, 언제부터 모았나)은 알약으로.
- 표: 종류 알약 · 경로 · 주인 · 지금 크기 · 변화(막대, 전 -> 지금은 툴팁) · 견준 때.
  안쪽 한 곳이 바깥 폴더 변화의 대부분이면 바깥은 접는다 (`recent_growth.fold`) - 그 줄 툴팁에
  '어느 폴더 변화의 몇 %'. 두 번 누르면 그 자리에서 터미널, 오른쪽 버튼으로 그 계정의 용량
  변화 · 큰 파일 탭 (`chosen`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtGui import QColor
from ..qt.QtWidgets import QCheckBox, QHBoxLayout, QTableWidgetItem

from .. import formatting, i18n, recent_growth
from ..scan_store import changes as changes_module
from . import path_actions, theme, visuals, widgets
from .page_parts import (
    TAB_GROWTH, TAB_LARGE, TablePage, fit_table, list_title, page_caption, page_table, root_note, stack_parts,
)
from .shell import Segmented
from .table_fit import HIDE, ColumnFit

RECENT_COLUMN_KEYS = ["recent.col.kind", "recent.col.path", "recent.col.owner", "recent.col.size",
                      "recent.col.change", "recent.col.span"]
(RECENT_KIND, RECENT_PATH, RECENT_OWNER, RECENT_SIZE, RECENT_CHANGE, RECENT_SPAN) = range(6)
RECENT_ROWS_SHOWN = 300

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


class RecentPage(TablePage):
    """고른 계정의 최근 늘어난 곳."""

    EMPTY_ICON = "trend"
    # (계정 id, 상세 스캔 탭 번호) - 오른쪽 버튼 '이 계정 용량 변화 · 큰 파일'.
    chosen = pyqtSignal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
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

        self.stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.stack, icon="trend", hue="report")
        self.caption = page_caption()
        self.caption.setToolTip(i18n.t("recent.tip"))

        table = page_table(len(RECENT_COLUMN_KEYS))
        self.cells = widgets.ChangeBarDelegate(table)
        table.setItemDelegate(self.cells)
        ColumnFit(table, RECENT_PATH, folds=[
            (RECENT_SPAN, HIDE), (RECENT_OWNER, HIDE), (RECENT_KIND, HIDE), (RECENT_SIZE, HIDE)],
            grow={RECENT_CHANGE: 220})
        self.table = table
        self.paths = path_actions.PathTable(
            table, RECENT_PATH, RECENT_OWNER, title=self.list_title,
            file_stem=lambda: f"smvwp_recent_{self.period.current()}", size_column=RECENT_SIZE)
        self.paths.menu_actions.append(
            (lambda: i18n.t("recent.menu.account"), self._open_account, lambda row: self._row_item(row) is not None,
             "trend"))
        self.put(self.band, self.paths.bar(self.caption), table, top=controls)
        self.retranslate()

        self._history = None
        self._account = None   # 고른 계정 (`show_history`)
        self._shown: List[recent_growth.Item] = []
        self.recent: Optional[recent_growth.Recent] = None
        self._now = None   # 시험이 시각을 고정한다

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in RECENT_COLUMN_KEYS])

    def list_title(self) -> str:
        if self._account is None:
            return ""
        caption = " · ".join((self.band.caption.text() + " " + self.band.value.text(), self.caption.text()))
        return list_title(self._account.name, caption, self._account.path)

    # -- 그리기 ---------------------------------------------------------------

    def show_history(self, history, account, now: Optional[datetime] = None) -> None:
        """상태 작업자가 붙인 재료(`snapshot.recent`)에서 그 계정 것만 그린다."""

        self._history, self._account = history, account
        self.caption.set_tail(root_note(account.path) if account is not None else "")
        if now is not None:
            self._now = now
        self._draw()

    @widgets.holding(lambda self: self.table)
    def _draw(self) -> None:
        account = self._account
        recent = self.recent = recent_growth.view(
            self._history, self.period.current(), self._now or datetime.now(timezone.utc),
            () if account is None else (account.account_id,))
        kind = self.kind.current()
        rows = [item for item in recent.items
                if kind_matches(kind, item) and (item.delta_kb > 0 or self.shrunk_check.isChecked())]
        self._shown = rows[:RECENT_ROWS_SHOWN]
        self._fill(self._shown)
        if not rows:
            self.say_empty(self._nothing(recent))
            return
        self.show_body()
        self._draw_band(recent, rows)
        self.caption.setText(
            i18n.t("recent.heading", count=len(rows))
            + (" · " + i18n.t("recent.heading_cut", shown=len(self._shown)) if len(rows) > len(self._shown) else ""))

    def _period_name(self) -> str:
        return i18n.t(f"recent.period.{self.period.current()}")

    def _nothing(self, recent) -> str:
        """줄이 없는 까닭 - 아직 모으지 않았나, 그 사이 끝낸 스캔이 없나, 견줄 앞 스캔이 없나, 정말 그대로인가."""

        if self._account is None:
            return i18n.t("scan.select_account")
        if self._history is None or recent.never_collected:
            return i18n.t("recent.none_yet")
        if recent.quiet:
            last = self._history.totals.get(self._account.account_id) or [(None, 0)]
            return i18n.t("recent.quiet", period=self._period_name(), at=formatting.local_day_minute_text(last[-1][0]))
        whole = recent.accounts[0] if recent.accounts else None
        if whole is not None and whole.delta_kb is None and not recent.items:
            return i18n.t("recent.first_pass")
        hint = [self._whole_text(whole)] if whole is not None and whole.delta_kb is not None else []
        if recent.items:
            hint.append(i18n.t("recent.nothing_shown", count=len(recent.items)))
        return " - ".join(part for part in (i18n.t("recent.nothing", period=self._period_name()), " · ".join(hint)) if part)

    @staticmethod
    def _whole_text(whole) -> str:
        """계정 전체의 전 -> 지금."""

        return i18n.t("recent.band.whole", delta=formatting.format_kb_delta(whole.delta_kb),
                      before=formatting.format_kb(whole.before_kb), after=formatting.format_kb(whole.after_kb))

    def _draw_band(self, recent, rows) -> None:
        band = self.band
        grown = recent_growth.outermost([item for item in rows if item.delta_kb > 0])
        total = sum(item.delta_kb for item in grown)
        band.caption.setText(i18n.t("recent.band.title", period=self._period_name()))
        band.set_value(formatting.format_kb_delta(total) if total else "0", theme.CHANGE_UP if total else "")
        whole = recent.accounts[0] if recent.accounts else None
        known = whole is not None and whole.delta_kb is not None
        band.sub.setText(self._whole_text(whole) if known else "")
        band.sub.setToolTip(i18n.t("recent.band.whole_tip", span=span_text(whole.since, whole.at),
                                   passes=whole.passes) if known else "")
        band.sub.setVisible(known)
        root = self._account.path
        self.stack.set_parts(stack_parts([
            (item.delta_kb, "accent" if item.kind == changes_module.KIND_FILE else "scan",
             f"{formatting.relative_path(item.path, root)}  {formatting.format_kb_delta(item.delta_kb)}")
            for item in grown]), total)
        chips = []
        if recent.folded:
            chips.append((i18n.t("recent.chip.folded", count=recent.folded), "soft", i18n.t("recent.chip.folded_tip")))
        if recent.collecting_since:
            chips.append((i18n.t("recent.chip.since", since=formatting.local_day_minute_text(recent.collecting_since)),
                          "stale", i18n.t("recent.chip.since_tip")))
        if recent.shallow_until:
            chips.append((i18n.t("recent.chip.shallow", until=formatting.local_day_minute_text(recent.shallow_until)),
                          "stale", i18n.t("recent.chip.shallow_tip")))
        band.set_chips(chips)

    def _fill(self, rows) -> None:
        table = self.table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        table.setRowCount(len(rows))
        self.cells.scale = max((abs(item.delta_kb) for item in rows), default=0)
        for row, item in enumerate(rows):
            table.setItem(row, RECENT_KIND, self._kind_item(item))
            path_cell = path_actions.path_item(
                formatting.relative_path(item.path, self._account.path), item.path,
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
        fit_table(table)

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
            tip.append(i18n.t("recent.explains", folder=formatting.relative_path(item.explains, self._account.path),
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
        item = self._row_item(row)
        if item is not None:
            self.chosen.emit(item.account_id, TAB_LARGE if item.kind == changes_module.KIND_FILE else TAB_GROWTH)
