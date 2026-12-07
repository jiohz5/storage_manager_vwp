"""계정 세트(프리셋) 고치기 - 계정관리 창의 '관리자 · 계정 세트' 카드 (2026-12-08).

`csh run.csh --userset 이름` 이 읽는 `<데이터>/usersets.conf` (`smvwp.scope`) 를 창에서 고친다.
줄마다 세트 이름 · 계정 말(이름 · 계정 id · 경로, `*` `?` 로 여럿) · 맞는 계정 수 알약. 저장은
계정관리 창의 저장 줄이 한다 (`text` 가 바뀜 세기에 쓰인다). 내 홈의 세트 파일
(`~/.storage_manager_vwp/usersets.conf`)은 손으로 고친다 - 같은 이름이면 그쪽이 먼저다.
"""

from __future__ import annotations

from typing import List, Tuple

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import i18n, scope, tiers
from . import theme
from .overview_widgets import Chip

COL_NAME, COL_WORDS, COL_MATCH = 0, 1, 2
ROWS_SHOWN = 5


class UsersetEditor(QWidget):
    """세트 표 - `sets()` / `set_sets()`, 글로는 `text()` / `set_text()` (usersets.conf 꼴)."""

    changed = pyqtSignal()

    def __init__(self, accounts=(), parent=None):
        super().__init__(parent)
        self.setObjectName("usersetEditor")
        self.setStyleSheet("QWidget#usersetEditor { background: transparent; }")
        self._accounts = list(accounts or ())
        self._filling = False
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels([i18n.t("usersets.col.name"), i18n.t("usersets.col.words"),
                                         i18n.t("usersets.col.match")])
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(COL_NAME, QHeaderView.Interactive)
        header.setSectionResizeMode(COL_WORDS, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_MATCH, QHeaderView.ResizeToContents)
        table.setColumnWidth(COL_NAME, 140)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.itemChanged.connect(self._on_item_changed)
        table.itemSelectionChanged.connect(self._on_selection)
        self.table = table
        box.addWidget(table)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.add_button = QPushButton(i18n.t("usersets.add"))
        self.add_button.setProperty("role", "quiet")
        self.add_button.clicked.connect(self.add_row)
        self.remove_button = QPushButton(i18n.t("usersets.remove"))
        self.remove_button.setProperty("role", "quiet")
        self.remove_button.setEnabled(False)
        self.remove_button.clicked.connect(self.remove_selected)
        # 어디에 저장하나는 알약 하나로 - 긴 설명(경로, 내 홈의 세트 파일)은 툴팁.
        self.where = Chip("", "soft")
        self.where.setVisible(False)
        row.addWidget(self.add_button)
        row.addWidget(self.remove_button)
        row.addStretch(1)
        row.addWidget(self.where, 0, Qt.AlignVCenter)
        box.addLayout(row)
        self._fit()

    # -- 값 --
    def sets(self) -> List[Tuple[str, List[str]]]:
        """`[(이름, [계정 말, …])]` - 이름이나 계정 말이 빈 줄은 뺀다."""

        found = []
        for row in range(self.table.rowCount()):
            name = self._text(row, COL_NAME)
            words = scope.split_names([self._text(row, COL_WORDS)])
            if name and words:
                found.append((name, words))
        return found

    def set_sets(self, sets) -> None:
        self._filling = True
        try:
            self.table.setRowCount(0)
            for name, words in sets:
                self._append(name, ", ".join(words))
        finally:
            self._filling = False
        self._fit()
        self.changed.emit()

    def text(self) -> str:
        return scope.format_usersets(self.sets())

    def set_text(self, text: str) -> None:
        self.set_sets(list(scope.parse_usersets(text).items()))

    def problems(self) -> List[str]:
        """저장 전에 볼 것 - 쓸 수 없는 이름, 겹치는 이름."""

        seen, found = set(), []
        for name, _words in self.sets():
            if not scope.valid_set_name(name):
                found.append(i18n.t("usersets.bad_name", name=name))
            elif name.lower() in seen:
                found.append(i18n.t("usersets.twice", name=name))
            seen.add(name.lower())
        return found

    def set_where(self, text: str, tip: str = "") -> None:
        self.where.setText(text)
        self.where.setToolTip(tip)
        self.where.set_kind(self.where.kind)   # 테마가 바뀌었을 수 있다 - 알약 색을 다시
        self.where.setVisible(bool(text))

    # -- 고치기 --
    def add_row(self) -> None:
        self._filling = True
        try:
            row = self._append("", "")
        finally:
            self._filling = False
        self._fit()
        self.table.setCurrentCell(row, COL_NAME)
        self.table.editItem(self.table.item(row, COL_NAME))

    def remove_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        self._fit()
        self.changed.emit()

    def _append(self, name: str, words: str) -> int:
        table = self.table
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, COL_NAME, QTableWidgetItem(name))
        table.setItem(row, COL_WORDS, QTableWidgetItem(words))
        match = QTableWidgetItem()
        match.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        table.setItem(row, COL_MATCH, match)
        self._count(row)
        return row

    def _count(self, row: int) -> None:
        item = self.table.item(row, COL_MATCH)
        if item is None:
            return
        words = scope.split_names([self._text(row, COL_WORDS)])
        chosen, unknown = scope.pick(self._accounts, words) if words else ([], [])
        if not words:
            item.setText("")
            item.setToolTip("")
            return
        item.setText(i18n.t("usersets.match", count=len(chosen)) if chosen
                     else i18n.t("usersets.no_match"))
        # 맞는 계정이 없는 세트는 주의 색 - 글자로도 '맞는 계정 없음' 이라 말한다.
        if chosen:
            item.setData(Qt.ForegroundRole, None)
        else:
            item.setForeground(QColor(theme.tier_text(tiers.WARN)))
        names = ", ".join(account.name for account in chosen[:scope.NAMES_SHOWN])
        tip = names + (f"\n{i18n.t('usersets.unknown', names=', '.join(unknown))}" if unknown else "")
        item.setToolTip(tip)

    def _text(self, row: int, column: int) -> str:
        item = self.table.item(row, column)
        return item.text().strip() if item is not None else ""

    def _on_item_changed(self, item) -> None:
        if self._filling:
            return
        if item.column() == COL_WORDS:
            self._filling = True
            try:
                self._count(item.row())
            finally:
                self._filling = False
        if item.column() != COL_MATCH:
            self.changed.emit()

    def _on_selection(self) -> None:
        self.remove_button.setEnabled(bool(self.table.selectedIndexes()))

    def _fit(self) -> None:
        """줄 수에 맞춘 높이 - 빈 표가 흰 면으로 크게 서지 않게 (많으면 스크롤)."""

        table = self.table
        rows = max(1, min(table.rowCount(), ROWS_SHOWN))
        height = (table.horizontalHeader().sizeHint().height() + 2 * table.frameWidth()
                  + rows * table.verticalHeader().defaultSectionSize() + 4)
        table.setFixedHeight(height)

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t("usersets.col.name"), i18n.t("usersets.col.words"),
                                              i18n.t("usersets.col.match")])
        self.add_button.setText(i18n.t("usersets.add"))
        self.remove_button.setText(i18n.t("usersets.remove"))
        for row in range(self.table.rowCount()):
            self._count(row)
