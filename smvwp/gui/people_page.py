"""상세 스캔 탭의 '사람별' 쪽 - 고른 계정을 사람으로 나눠, 사람마다 정리 대상까지.

2026-12-17 사용자 "항상 모든 것은 선택한 계정 내에서 보여 줘야지, 계정 상관없이 모두 합친 값은 원하던
바가 아냐" - 화면 머리에서 고른 계정 하나 (`show_account`). 예전에는 모든 계정을 사람으로 모았다
(`show_people` 는 받은 계정 전부를 그대로 - 시험이 쓴다). 계정 하나면 '계정별 몫' 칸은 숨는다.

- 위 띠: 가장 많이 쓰는 사람, 사람별 몫 막대, 알약(사람 수 · 오래 안 건드린 합).
- 위 표: 사람 - 모든 계정 합(막대), 지난 스캔 대비, 계정별 몫, 오래 안 건드린 것.
- 아래 표: 고른 사람의 정리 대상 (큰 폴더·큰 파일) - 크기 막대, 계정, 마지막 수정.
  두 번 누르면 그 자리에서 터미널 (`path_actions`).
- [이 사람 리포트] / [모두 리포트]: 사람마다 상위 몇 개를 추린 글 (복사·저장).

주인과 수정 시각은 화면이 stat 해서 본다 (작업 스레드, 경로 표와 같은 기억).
오는 대로 잠깐 모아 다시 그린다.
"""

from __future__ import annotations

from typing import List, Optional

from ..qt.QtCore import Qt, QTimer
from ..qt.QtGui import QColor
from ..qt.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableWidgetItem,
    QWidget,
)

from .. import formatting, i18n, people
from . import path_actions, theme, visuals, widgets
from .scan_pages import _caption, _page_box, _table, fit_table, stack_parts

PEOPLE_COLUMN_KEYS = ["owners.col.name", "people.col.total", "owners.col.delta",
                      "people.col.accounts", "people.col.old"]
(PEOPLE_NAME, PEOPLE_TOTAL, PEOPLE_DELTA, PEOPLE_ACCOUNTS, PEOPLE_OLD) = range(5)

SPOT_COLUMN_KEYS = ["people.col.kind", "people.col.path", "people.col.account",
                    "people.col.size", "paths.col.age"]
(SPOT_KIND, SPOT_PATH, SPOT_ACCOUNT, SPOT_SIZE, SPOT_AGE) = range(5)

# 주인이 오는 대로 다시 그리되, 몰려 오면 한 번에.
REDRAW_MS = 250
# 사람 표가 세우는 줄 수 - 나머지는 스크롤 (아래 정리 대상 표에 자리를 남긴다).
PEOPLE_ROWS_SHOWN = 8
NAME_ROLE = Qt.UserRole + 50


class PeoplePage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = _page_box(self)
        self.stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.stack)
        self.band.setVisible(False)
        layout.addWidget(self.band)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.caption = _caption()
        self.caption.setToolTip(i18n.t("people.tip", days=people.OLD_DAYS))
        row.addWidget(self.caption, 1)
        self.one_btn = QPushButton(i18n.t("people.btn.one"))
        self.one_btn.setProperty("role", "open")
        self.one_btn.setToolTip(i18n.t("people.btn.one_tip", count=people.TOP_SHOWN))
        self.one_btn.clicked.connect(lambda: self.show_report(everyone=False))
        self.all_btn = QPushButton(i18n.t("people.btn.all"))
        self.all_btn.setProperty("role", "open")
        self.all_btn.setToolTip(i18n.t("people.btn.all_tip", count=people.TOP_SHOWN))
        self.all_btn.clicked.connect(lambda: self.show_report(everyone=True))
        row.addWidget(self.one_btn)
        row.addWidget(self.all_btn)
        layout.addLayout(row)

        table = _table(len(PEOPLE_COLUMN_KEYS))
        header = table.horizontalHeader()
        header.setSectionResizeMode(PEOPLE_NAME, QHeaderView.ResizeToContents)
        for column, width in ((PEOPLE_TOTAL, 170), (PEOPLE_DELTA, 150)):
            header.setSectionResizeMode(column, QHeaderView.Interactive)
            table.setColumnWidth(column, width)
        header.setSectionResizeMode(PEOPLE_ACCOUNTS, QHeaderView.Stretch)
        header.setSectionResizeMode(PEOPLE_OLD, QHeaderView.ResizeToContents)
        self.cells = widgets.ChangeBarDelegate(table)
        table.setItemDelegate(self.cells)
        table.setSortingEnabled(True)
        table.currentCellChanged.connect(lambda *_: self._show_spots())
        # 계정별 몫은 앞(큰 계정)이 중요하다 - 가운데를 줄이면 숫자가 잘린다.
        table.setTextElideMode(Qt.ElideRight)
        self.table = table
        # 위에 사람, 아래에 고른 사람의 정리 대상 - 좌우로 나누면 작은 창(886px)에서 두 표
        # 모두 옆으로 밀렸다. 사람 표는 줄 수에 맞추되 `PEOPLE_ROWS_SHOWN` 줄까지.
        layout.addWidget(table)
        self.spots_caption = _caption()
        layout.addWidget(self.spots_caption)
        spots = _table(len(SPOT_COLUMN_KEYS))
        header = spots.horizontalHeader()
        for column in (SPOT_KIND, SPOT_ACCOUNT, SPOT_AGE):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(SPOT_PATH, QHeaderView.Stretch)
        header.setSectionResizeMode(SPOT_SIZE, QHeaderView.Interactive)
        spots.setColumnWidth(SPOT_SIZE, 150)
        spots.setItemDelegate(widgets.ChangeBarDelegate(spots))
        spots.setSortingEnabled(True)
        self.spots = spots
        layout.addWidget(spots, 1)
        layout.addStretch(0)

        # 아래 표 - 두 번 누르면 터미널, 오른쪽 버튼으로 경로 복사. 이미 한 사람 것이라
        # 주인 칸은 없다.
        self.spot_paths = path_actions.PathTable(
            spots, SPOT_PATH, None, title=self.spots_caption.text,
            file_stem=lambda: f"smvwp_people_{self.selected_name() or ''}")
        self.lookup = path_actions.OwnerLookup(self)
        self.lookup.found.connect(self._on_found)
        self._redraw_timer = QTimer(self)
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.setInterval(REDRAW_MS)
        self._redraw_timer.timeout.connect(self._redraw)
        self._accounts: list = []
        # 다른 쪽에서 고른 사람 (`select_person`) - 주인이 아직 다 안 와 그 사람이 없으면 올 때 고른다.
        self._wanted = ""
        self.table.cellClicked.connect(lambda *_: setattr(self, "_wanted", ""))   # 사람이 직접 고르면 잊는다
        self._root = ""   # 계정 하나를 볼 때 그 경로 - 정리 대상 경로를 그 기준으로
        self.scope = ""   # 고른 계정 이름 (`show_account`)
        self.people: List[people.Person] = []
        self.pending = 0
        self.viewer: Optional[path_actions.ListViewer] = None

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in PEOPLE_COLUMN_KEYS])
        self.spots.setHorizontalHeaderLabels([i18n.t(key) for key in SPOT_COLUMN_KEYS])

    # -- 받기 --
    def show_account(self, snapshot, account=None) -> None:
        """화면 머리에서 고른 계정 하나 (없으면 스냅샷의 계정 전부)."""

        entries = list(getattr(snapshot, "accounts", None) or [])
        if account is not None:
            entries = [entry for entry in entries if entry.account_id == account.account_id]
        # 계정 하나면 정리 대상 경로를 그 계정 기준으로 (다른 쪽 표와 같이 - 앞머리는 설명에 한 번만)
        self._root = getattr(account, "path", "") if account is not None else ""
        self.show_people(entries, account.name if account is not None else "")

    def show_people(self, accounts, scope: str = "") -> None:
        """`scope` 는 계정 하나의 이름 - 그 계정 안의 사람별이면 계정 칸을 숨긴다."""

        self._accounts = list(accounts)
        self.scope = scope
        self.table.setColumnHidden(PEOPLE_ACCOUNTS, bool(scope))
        self.spots.setColumnHidden(SPOT_ACCOUNT, bool(scope))
        self.lookup.request(people.candidate_paths(self._accounts))
        self._redraw()

    def _on_found(self, _path: str, _name: str) -> None:
        if not self._redraw_timer.isActive():
            self._redraw_timer.start()

    def selected_name(self) -> Optional[str]:
        row = self.table.currentRow()
        item = self.table.item(row, PEOPLE_NAME) if row >= 0 else None
        return item.data(NAME_ROLE) if item is not None else None

    def select_person(self, name: str) -> None:
        """그 사람 줄을 고른다 - 다른 쪽 주인 알약에서 왔을 때 (`path_actions.PathTable.on_owner`)."""

        self._wanted = name or ""
        self._redraw()

    def selected_person(self) -> Optional[people.Person]:
        name = self.selected_name()
        return next((who for who in self.people if who.name == name), None)

    # -- 그리기 --
    def _redraw(self) -> None:
        facts = self.lookup.facts(people.candidate_paths(self._accounts))
        self.people, self.pending = people.gather(self._accounts, facts)
        keep = self._wanted or self.selected_name()
        self._draw_band()
        self._draw_people(keep)
        if self._wanted and self.selected_name() == self._wanted:
            self._wanted = ""
        self._show_spots()

    def _draw_band(self) -> None:
        band = self.band
        everyone = self.people
        sized = [who for who in everyone if who.total_kb]
        if not everyone:
            band.setVisible(False)
            self.caption.setText(i18n.t("people.none"))
            self.one_btn.setEnabled(False)
            self.all_btn.setEnabled(False)
            return
        self.one_btn.setEnabled(True)
        self.all_btn.setEnabled(True)
        self.caption.setText(i18n.t("people.caption_account", account=self.scope) if self.scope
                             else i18n.t("people.caption", count=len(self._accounts)))
        band.setVisible(True)
        band.caption.setText(i18n.t("people.band.title"))
        total = sum(who.total_kb for who in sized)
        top = sized[0] if sized else everyone[0]
        band.set_value(top.name)
        # 몫은 고른 계정 안에서만 - 계정을 가로지르는 % 는 내지 않는다 (2026-12-21 사용자 "등록한 계정이
        # 여러 파트 것일 수 있어 이들을 통계 내는 과정이 필요 없다").
        if self.scope and total:
            band.sub.setText(i18n.t("people.band.sub", size=formatting.format_kb(top.total_kb),
                                    pct=f"{(top.total_kb or 0) / total * 100:.0f}"))
        else:
            band.sub.setText(i18n.t("people.band.sub_plain", size=formatting.format_kb(top.total_kb)))
        self.stack.set_parts(stack_parts([
            (who.total_kb, "accent" if index == 0 else "neutral",
             f"{who.name} · {formatting.format_kb(who.total_kb)}")
            for index, who in enumerate(sized)
        ]), total or None)
        old = sum(who.old_kb() for who in everyone)
        chips = [(i18n.t("owners.chip.count", count=len(everyone)), "soft", "")]
        if old:
            chips.append((i18n.t("people.chip.old", size=formatting.format_kb(old)), "stale",
                          i18n.t("people.old_tip", days=people.OLD_DAYS)))
        if self.pending:
            chips.append((i18n.t("people.chip.pending", count=self.pending), "soft",
                          i18n.t("people.chip.pending_tip")))
        band.set_chips(chips)

    def _draw_people(self, keep: Optional[str]) -> None:
        table = self.table
        table.blockSignals(True)
        hold = widgets.TableHold(table)
        table.setRowCount(len(self.people))
        biggest = max((who.total_kb or 0 for who in self.people), default=0) or 1
        changes = [abs(who.delta_kb) for who in self.people if who.delta_kb is not None]
        self.cells.scale = max(changes, default=0)
        dash = i18n.t("common.none")
        for row, who in enumerate(self.people):
            name = QTableWidgetItem(who.name)
            name.setData(NAME_ROLE, who.name)
            # 다른 표의 주인 칸과 같은 색 알약 - 같은 사람은 어디서나 같은 색 (2026-12-21).
            name.setData(widgets.CellDelegate.OWNER_ROLE, True)
            table.setItem(row, PEOPLE_NAME, name)
            total = widgets.NumericItem(
                formatting.format_kb(who.total_kb) if who.total_kb is not None else dash, who.total_kb)
            if who.total_kb:
                total.setData(widgets.CellDelegate.BAR_ROLE, (who.total_kb / biggest, "accent"))
            table.setItem(row, PEOPLE_TOTAL, total)
            if who.delta_kb is None:
                delta = widgets.NumericItem(dash, None)
            else:
                delta = widgets.NumericItem(formatting.format_kb_delta(who.delta_kb), who.delta_kb)
                delta.setData(widgets.CellDelegate.VALUE_ROLE, who.delta_kb)
                delta.setForeground(QColor(
                    theme.CHANGE_UP if who.delta_kb > 0 else theme.CHANGE_DOWN if who.delta_kb < 0
                    else theme.TEXT_MUTED))
            table.setItem(row, PEOPLE_DELTA, delta)
            shares = " · ".join(f"{account} {formatting.format_kb(kb)}" for account, kb in who.accounts)
            accounts = QTableWidgetItem(shares or dash)
            accounts.setToolTip("\n".join(
                f"{account}  {formatting.format_kb(kb)}" for account, kb in who.accounts))
            table.setItem(row, PEOPLE_ACCOUNTS, accounts)
            old_kb = who.old_kb()
            old = widgets.NumericItem(formatting.format_kb(old_kb) if old_kb else dash,
                                      old_kb or None)
            if old_kb:
                old.setData(widgets.CellDelegate.CHIP_ROLE, (old.text(), "stale"))
                old.setToolTip(i18n.t("people.old_tip", days=people.OLD_DAYS))
            table.setItem(row, PEOPLE_OLD, old)
            for column in (PEOPLE_TOTAL, PEOPLE_DELTA, PEOPLE_OLD):
                table.item(row, column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        table.setSortingEnabled(True)
        table.sortItems(PEOPLE_TOTAL, Qt.DescendingOrder)
        hold.release()
        chosen = 0
        for row in range(table.rowCount()):
            if table.item(row, PEOPLE_NAME).data(NAME_ROLE) == keep:
                chosen = row
        if table.rowCount():
            table.setCurrentCell(chosen, PEOPLE_NAME)
        table.blockSignals(False)
        path_actions.fit_text_column(table, PEOPLE_TOTAL, widgets.CellDelegate.BAR_MIN + 10)
        path_actions.fit_text_column(table, PEOPLE_DELTA)
        fit_table(table, PEOPLE_ROWS_SHOWN)

    def _show_spots(self) -> None:
        spots_table = self.spots
        spots_table.setSortingEnabled(False)
        spots_table.setRowCount(0)
        who = self.selected_person()
        if who is None:
            self.spots_caption.setText("")
            fit_table(spots_table)
            return
        if not who.spots:
            self.spots_caption.setText(i18n.t("people.spots.none", name=who.name))
            fit_table(spots_table)
            return
        caption = i18n.t("people.spots.caption", name=who.name, count=len(who.spots))
        root = self._root
        if root:
            caption += "  ·  " + i18n.t("scan.paths_under", root=root)
        self.spots_caption.setText(caption)
        biggest = who.spots[0].size_kb or 1
        spots_table.setRowCount(len(who.spots))
        for row, spot in enumerate(who.spots):
            is_dir = spot.kind == people.KIND_DIR
            kind = QTableWidgetItem(i18n.t("people.kind.dir" if is_dir else "people.kind.file"))
            kind.setData(widgets.CellDelegate.CHIP_ROLE, (kind.text(), "soft" if is_dir else "done"))
            kind.setToolTip(i18n.t("people.kind.dir_tip" if is_dir else "people.kind.file_tip"))
            spots_table.setItem(row, SPOT_KIND, kind)
            path = path_actions.path_item(formatting.relative_path(spot.path, root) if root else spot.path,
                                          spot.path, is_file=not is_dir)
            path.setData(widgets.CellDelegate.PATH_ROLE, True)
            path.setToolTip(spot.path)
            spots_table.setItem(row, SPOT_PATH, path)
            spots_table.setItem(row, SPOT_ACCOUNT, QTableWidgetItem(spot.account_name))
            size = widgets.NumericItem(formatting.format_kb(spot.size_kb), spot.size_kb)
            size.setData(widgets.CellDelegate.BAR_ROLE, (spot.size_kb / biggest, "accent"))
            size.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            spots_table.setItem(row, SPOT_SIZE, size)
            spots_table.setItem(row, SPOT_AGE, path_actions.age_item(spot.path, spot.mtime))
        spots_table.setSortingEnabled(True)
        spots_table.sortItems(SPOT_SIZE, Qt.DescendingOrder)
        path_actions.fit_text_column(spots_table, SPOT_SIZE, widgets.CellDelegate.BAR_MIN + 10)
        fit_table(spots_table)

    # -- 리포트 --
    def report_text(self, everyone: bool = True) -> str:
        chosen = self.people if everyone else [who for who in [self.selected_person()] if who]
        return people.report_text(chosen, self.pending if everyone else 0, scope=self.scope)

    def show_report(self, everyone: bool = True) -> Optional[path_actions.ListViewer]:
        from .. import usage_log

        if not self.people or (not everyone and self.selected_person() is None):
            return None
        usage_log.note(usage_log.PEOPLE_REPORTED, "all" if everyone else "one")
        base = (i18n.t("people.report.title_account", account=self.scope) if self.scope
                else i18n.t("people.report.title"))
        title = base if everyone else f"{base} - {self.selected_name()}"
        stem = f"smvwp_people_{self.scope}" if self.scope else "smvwp_people"
        if not everyone:
            stem += f"_{self.selected_name()}"
        if self.viewer is not None:
            self.viewer.close()
        self.viewer = path_actions.ListViewer(self.report_text(everyone), title, stem, self.window())
        self.viewer.show()
        self.viewer.raise_()
        return self.viewer

