"""표의 칸 폭 나누기 - 이름(경로) 칸이 늘 제 몫을 갖게.

예전에는 이름 칸이 '남는 폭' 을 받았다 (`QHeaderView.Stretch`). 나머지 칸이 넓으면 남는 것이 없어, 1280 폭 창에서 큰 폴더
표의 이름은 `…/` 만 남고 run 표는 `…/…` 이었다 - 무엇의 크기인지 모르는 표다 (2027-01 화면 점검).

폭을 주는 차례:

1. 이름 칸에 `least` (이름이 다 그보다 짧으면 그만큼).
2. 다른 칸에 제 글이 다 들어가는 폭. 모자라면 `folds` 의 차례로 양보한다:
   `BAR` 막대를 접고 숫자만 · `WORDS` 알약 옆의 말을 접고 알약만 · 숫자 N 은 그 폭까지 줄임 · `HIDE` 칸을 통째로.
3. 이름이 다 보일 만큼 이름 칸에.
4. 그래도 남으면 `grow` 칸(막대)에 - 막대는 길수록 견주기 쉽고, 이름과 숫자가 멀리 떨어지지 않는다. 나머지는 이름 칸.

접은 칸은 사라진 것이 아니다: 창을 넓히면 돌아오고, '목록 보기' 와 파일에는 늘 들어가며(`path_actions`), 이름 칸 머리의
툴팁이 무엇을 접었는지 말한다. 사람이 끌어 놓은 칸 폭은 그대로 둔다.
"""

from __future__ import annotations

import heapq
from typing import Dict, List, Optional, Sequence, Tuple, Union

from ..qt import sip
from ..qt.QtCore import QEvent, QObject, QTimer
from ..qt.QtWidgets import QHeaderView, QTableWidget

from .. import i18n
from .widgets import CellDelegate, text_bulk

BAR, WORDS, HIDE = CellDelegate.NO_BAR, CellDelegate.NO_WORDS, "hide"
How = Union[str, int]


class ColumnFit(QObject):
    """`name` 칸을 지키는 칸 나누기. 표를 `widgets.TableHold` 안에서 채우면 끝에 저절로 다시 나누고 (`table.column_fit`),
    창 폭이 바뀌는 것은 스스로 본다.

    - `folds` - 자리가 모자랄 때 양보하는 차례 `[(칸, 법), ...]`
    - `grow` - 남는 폭을 받는 칸과 어디까지 `{칸: 폭}`
    - `most` - 글이 길어도 이보다 넓게 바라지 않는 칸 `{칸: 폭}` (넘는 글은 줄여 그리고 툴팁이 말한다)"""

    NAME_LEAST = 260
    LAID_OUT = 200     # 이보다 좁으면 아직 자리를 못 잡은 표 - 접지 않고 기다린다

    def __init__(self, table: QTableWidget, name: int, folds: Sequence[Tuple[int, How]] = (),
                 grow: Optional[Dict[int, int]] = None, most: Optional[Dict[int, int]] = None, least: int = NAME_LEAST):
        super().__init__(table)
        self._table, self._name, self._least = table, name, least
        self._folds, self._grow, self._most = list(folds), dict(grow or {}), dict(most or {})
        self._full: Dict[int, int] = {}                   # 칸 -> 다 그리는 데 드는 폭
        self._short: Dict[Tuple[int, How], int] = {}      # (칸, 접는 법) -> 접었을 때의 폭
        self._by_hand: Dict[int, int] = {}                # 사람이 끌어 놓은 폭
        self.folded: Dict[int, How] = {}                  # 지금 접은 칸 -> 접은 법
        self._left_out = set()                            # 쪽이 뺀 칸 (`leave_out`)
        self._busy = False
        self._later = QTimer(self)      # 머리글이 바뀌면(말 바꾸기) 한꺼번에 한 번만
        self._later.setSingleShot(True)
        self._later.timeout.connect(self.now)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(name, QHeaderView.Fixed)     # 남는 것을 받는 칸 - 손으로 끌지 않는다
        header.setStretchLastSection(False)
        header.sectionResized.connect(self._on_resized)
        table.model().headerDataChanged.connect(self._on_heads)
        table.viewport().installEventFilter(self)
        table.column_fit = self

    def leave_out(self, column: int, out: bool) -> None:
        """쪽이 그 칸을 뺀다 - 줄마다 빈 칸뿐일 때. 폭이 모자라 접은 것과 달라 목록에도 없다."""

        (self._left_out.add if out else self._left_out.discard)(column)
        self.folded.pop(column, None)
        self._table.setColumnHidden(column, out)

    def now(self) -> None:
        """표를 새로 채웠거나 칸의 글이 바뀌었다 - 다시 재고 나눈다."""

        table = self._table
        if self._busy or sip.isdeleted(table):
            return
        self._busy = True
        try:
            for column in [column for column in self.folded if self.hides(column)]:
                table.setColumnHidden(column, False)      # 숨은 칸은 머리글 폭을 재지 못한다
            self.folded = {}
            self._measure()
        finally:
            self._busy = False
        self._apply()

    def hides(self, column: int) -> bool:
        """좁아서 접은 칸인가 - 목록을 넘길 때는 접은 칸도 넣는다."""

        return self.folded.get(column) == HIDE

    # -- 재기 --
    def _longest(self, column: int) -> List[int]:
        """그 칸에서 글이 긴 줄들."""

        table, sizes = self._table, []
        for row in range(table.rowCount()):
            item = table.item(row, column)
            if item is not None:
                text, chip = item.text(), item.data(CellDelegate.CHIP_ROLE)
                sizes.append((text_bulk(text) + (text_bulk(chip[0]) + 3 if chip and chip[0] != text else 0), row))
        return [row for _size, row in heapq.nlargest(CellDelegate.LONGEST, sizes)]

    def _measure(self) -> None:
        # 그 표의 칸 그리개에게 묻는다 - 그리는 쪽과 재는 쪽이 같은 셈을 쓴다
        table, cells = self._table, self._table.itemDelegate()
        header, model, font = table.horizontalHeader(), table.model(), table.font()
        self._full, self._short = {}, {}
        ways: Dict[int, List[How]] = {}
        for column, how in self._folds:
            ways.setdefault(column, []).append(how)
        for column in range(table.columnCount()):
            if table.isColumnHidden(column):
                continue      # 쪽이 숨긴 칸 (계정 하나를 볼 때의 계정 칸)
            head = header.sectionSizeHint(column)
            at = [model.index(row, column) for row in self._longest(column)]
            full = max([cells.natural_width(index, font) for index in at], default=0)
            self._full[column] = max(head, min(full, self._most.get(column, full)))
            for how in ways.get(column, ()):
                if isinstance(how, int):
                    self._short[(column, how)] = max(min(head, how), min(how, self._full[column]))
                elif how != HIDE:
                    self._short[(column, how)] = max([head] + [cells.natural_width(index, font, how) for index in at])

    # -- 나누기 --
    def _apply(self) -> None:
        if self._busy or self._name not in self._full:
            return
        self._busy = True
        try:
            self._use(*self._shares(self._table.viewport().width()))
        finally:
            self._busy = False

    def _shares(self, room: int) -> Tuple[Dict[int, int], Dict[int, How]]:
        """`(칸 -> 폭, 접은 칸 -> 법)`."""

        widths = {column: self._by_hand.get(column, width)
                  for column, width in self._full.items() if column != self._name}
        needs, folded = self._full[self._name], {}
        if room < self.LAID_OUT:
            return {**widths, self._name: needs}, folded
        least = min(self._least, needs)
        for column, how in self._folds:
            if room - sum(widths.values()) >= least:
                break
            if column in widths:
                widths[column] = 0 if how == HIDE else min(widths[column], self._short[(column, how)])
                folded[column] = how
        name = max(least, room - sum(widths.values()))
        for column, upto in self._grow.items():
            if column in widths and column not in folded and column not in self._by_hand:
                extra = max(0, min(name - needs, upto - widths[column]))
                widths[column] += extra
                name -= extra
        widths[self._name] = name
        return widths, folded

    def _use(self, widths: Dict[int, int], folded: Dict[int, How]) -> None:
        table, header = self._table, self._table.horizontalHeader()
        changed, self.folded = folded != self.folded, folded
        table.itemDelegate().folds = {column: how for column, how in folded.items() if how in (BAR, WORDS)}
        for column, width in widths.items():
            hide = folded.get(column) == HIDE
            if table.isColumnHidden(column) != hide:
                table.setColumnHidden(column, hide)
            if not hide and header.sectionSize(column) != width:
                header.resizeSection(column, width)
        if changed:
            self._say_folded()
            table.viewport().update()      # 막대 · 말을 접은 것은 칸을 다시 그려야 보인다

    def _say_folded(self) -> None:
        table = self._table
        heads = {column: table.horizontalHeaderItem(column) for column in [self._name, *self.folded]}
        names = [heads[column].text() for column, how in self.folded.items() if how == HIDE and heads[column] is not None]
        if heads[self._name] is not None:
            heads[self._name].setToolTip(i18n.t("table.folded_tip", names=" · ".join(names)) if names else "")

    # -- 바뀐 것 --
    def _on_resized(self, column: int, _old: int, width: int) -> None:
        """사람이 칸 가장자리를 끌었다 (우리가 바꾸는 동안은 `_busy`)."""

        if not self._busy and self._full and column != self._name and width > 0:
            self._by_hand[column] = width
            self._apply()

    def _on_heads(self, *_args) -> None:
        if not self._busy and self._full:
            self._later.start(0)

    def eventFilter(self, _watched, event) -> bool:  # noqa: N802 - Qt 규약
        if event.type() == QEvent.Resize and not sip.isdeleted(self._table):
            self._apply()
        return False
