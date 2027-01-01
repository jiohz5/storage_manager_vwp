"""등급 배지 등 작은 재사용 위젯.

색상 + 텍스트 라벨을 항상 함께 쓴다 (DESIGN.md 2부 6절 "1차 채택" —
색상만으로 등급을 구분하지 않는다).
"""

from __future__ import annotations

import functools
import heapq
import re
from typing import List, Optional

from ..qt import sip
from ..qt.QtCore import (
    QEasingCurve, QEvent, QModelIndex, QObject, QRectF, QSize, Qt, QVariantAnimation, pyqtSignal,
)
from ..qt.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QSyntaxHighlighter, QTextCharFormat, QTextFormat
from ..qt.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from .. import i18n, path_fit, tiers
from ..formatting import tier_badge_text
from . import theme
from .paint_guard import safe_paint
from .overview_widgets import Chip


class CountingLabel(QLabel):
    """바뀌면 잠깐 세어 가는 큰 숫자 (홈 타일의 `96.0%`, `3`, `67%`).

    꾸밈이 아니라 **방금 새 값을 읽었다** 는 신호다. 새로고침을 눌러도 숫자가
    그대로면 눌린 건지 알 수 없다. 처음 읽을 때는 0 에서, 그 뒤로는 지난 값에서 센다.

    - 숫자가 아닌 값(`11/11(수) 새벽`, `-`)은 그 자리에서 바뀐다.
    - 숨은 동안에는 세지 않는다 (아무도 안 보는 그림을 그릴 까닭이 없다).
    - `text()` 는 **늘 마지막에 받은 값**이다. 세는 도중의 글자는 그림일 뿐 - 화면
      코드와 시험이 그 값을 읽는다 (`ElidedLabel` 과 같은 약속).
    - 세는 동안은 마지막 값의 폭을 잡아 둔다. 글자 폭이 바뀌면 옆 알약이 흔들린다.
    """

    DURATION_MS = 450
    # 앞뒤 글 없이 숫자 하나와 단위 (`96.0%`, `3`, `67%`).
    _NUMBER = re.compile(r"^(\d+(?:\.(\d+))?)(\D*)$")

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._target = text
        self._shape = (0, "")   # (소수 자리, 단위) - 세는 동안 쓸 모양
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(self.DURATION_MS)
        self._animation.setEasingCurve(QEasingCurve.OutCubic)
        self._animation.valueChanged.connect(self._show_step)
        self._animation.finished.connect(self._settle)

    def text(self) -> str:  # noqa: D401 - QLabel 과 같은 이름
        return self._target

    def setText(self, text: str) -> None:  # noqa: N802 - Qt 규약
        previous, self._target = self._target, text
        self._animation.stop()
        new = self._NUMBER.match(text)
        if new is None or not self.isVisible():
            self._settle()
            return
        old = self._NUMBER.match(previous)
        start = float(old.group(1)) if old and old.group(3) == new.group(3) else 0.0
        end = float(new.group(1))
        if start == end:
            self._settle()
            return
        self._shape = (len(new.group(2) or ""), new.group(3))
        self.setMinimumWidth(self.fontMetrics().horizontalAdvance(text))
        self._animation.setStartValue(start)
        self._animation.setEndValue(end)
        self._animation.start()

    def _show_step(self, value) -> None:
        decimals, unit = self._shape
        super().setText(f"{float(value):.{decimals}f}{unit}")

    def _settle(self) -> None:
        super().setText(self._target)
        self.setMinimumWidth(0)


class ElidedLabel(QLabel):
    """한 줄 글 - 폭이 모자라면 끝을 '…' 로 줄이고 전체는 툴팁으로 보인다.

    머리줄처럼 옆 단추들과 폭을 나눠 쓰는 자리에서 긴 경고 문장이 단추를 밀어내거나
    중간에서 잘려 뜻이 끊기지 않게 한다. `text()` 는 줄이기 전 전체를 돌려준다.

    `whole` 이면 다 들어갈 때만 쓴다 - 있으면 좋은 짧은 말('오늘 밤 · 3번째')은 '오늘…' 로 남기지 않는다.
    `set_tail` 로 준 덧말도 다 들어갈 때만 뒤에 붙는다 (표 위 설명의 '경로는 … 기준') - 못 붙으면 툴팁이 말한다.
    `setToolTip` 으로 준 설명은 줄인 글 뒤에 이어 보인다."""

    def __init__(self, text: str = "", parent=None, natural_max: int = 0, whole: bool = False):
        super().__init__(parent)
        self._full = self._tip = self._tail = ""
        self._whole = whole
        # 폭은 남는 만큼만 쓴다 - 글 길이가 머리줄 폭을 정하지 않게. `natural_max` 를 주면
        # 자리가 있을 때는 글 전체(그 폭까지)를 바라고, 모자라면 0 까지 줄어 먼저 양보한다.
        self._natural_max = natural_max
        self.setSizePolicy(QSizePolicy.Preferred if natural_max else QSizePolicy.Ignored,
                           QSizePolicy.Preferred)
        self.setText(text)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 규약
        hint = super().sizeHint()
        if self._natural_max:
            hint.setWidth(min(self.fontMetrics().horizontalAdvance(self._full) + 4, self._natural_max))
        return hint

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt 규약
        hint = super().minimumSizeHint()
        if self._natural_max:
            hint.setWidth(0)
        return hint

    def setText(self, text: str) -> None:  # noqa: N802 - Qt 규약
        self._full = text or ""
        self._elide()
        # 바라는 폭이 글을 따른다 - 다시 재 달라고 해야 한다. 좁은 폭에서 줄인 글이 그대로
        # (빈 글 그대로)면 QLabel 은 다시 재지 않아, 글이 생겨도 4px 에 갇혀 있었다.
        if self._natural_max:
            self.updateGeometry()

    def text(self) -> str:
        return self._full

    def set_tail(self, tail: str) -> None:
        self._tail = tail or ""
        self._elide()

    def setToolTip(self, tip: str) -> None:  # noqa: N802 - Qt 규약
        self._tip = tip or ""
        self._elide()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._elide()

    def _elide(self) -> None:
        metrics = self.fontMetrics()
        shown = metrics.elidedText(self._full, Qt.ElideRight, max(0, self.width()))
        # 한두 자와 '…' 만 남으면 읽을 것이 없다 - 비운다 (툴팁이 말한다).
        if shown != self._full and (
                self._whole or self.width() < metrics.horizontalAdvance(self._full[:3] + "…")):
            shown = ""
        fits = shown == self._full and metrics.horizontalAdvance(self._full + self._tail) <= self.width()
        QLabel.setText(self, self._full + self._tail if fits else shown)
        left_out = ((self._full if shown != self._full and self._full not in self._tip else "")
                    + ("" if fits else self._tail)).strip(" ·")
        QLabel.setToolTip(self, "\n\n".join(part for part in (left_out, self._tip) if part))


class SizedLabel(QLabel):
    """크기 글이면 단위를 색 알약으로 그리는 한 줄 글 (`정리하면 853.1 GB`) - 표 칸과 같은 모양.

    `text()` 는 글 그대로다. 크기가 아닌 글은 보통 라벨이다."""

    def _sized(self, hint: QSize) -> QSize:
        pieces = unit_pieces(self.text())
        if pieces is not None:
            hint.setWidth(int(sized_width(pieces, self.font())) + 3)
        return hint

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 규약
        return self._sized(super().sizeHint())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt 규약
        return self._sized(super().minimumSizeHint())

    @safe_paint
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        if unit_pieces(self.text()) is None:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(self.font())
        ink = self.palette().color(self.foregroundRole())
        right = bool(self.alignment() & Qt.AlignRight)
        if not draw_sized_text(painter, QRectF(self.rect()), self.text(), right, ink):
            painter.setPen(ink)
            painter.drawText(self.rect(), (Qt.AlignRight if right else Qt.AlignLeft) | Qt.AlignVCenter,
                             self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width()))
        painter.end()


class TierBadge(QLabel):
    """등급을 배경색 + 텍스트로 함께 보여주는 알약 모양 라벨."""

    def __init__(self, tier: str = tiers.UNKNOWN, pct: Optional[float] = None, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.set_tier(tier, pct)

    def set_tier(self, tier: str, pct: Optional[float]) -> None:
        self.setText(tier_badge_text(tier, pct))
        background, foreground = theme.tier_chip(tier)
        self.setStyleSheet(
            f"background-color: {background}; color: {foreground}; border-radius: 9px; "
            f"padding: 3px 10px; font-weight: bold; font-size: {theme.FONT_CAPTION}px;"
        )


def badge_cell(tier: str, pct: Optional[float]) -> QWidget:
    """표 칸에 넣을 배지.

    배지를 칸에 그대로 넣으면 칸 전체로 늘어나 알약 모양이 사라지고, 칸이
    좁으면 글자가 잘린다. 가운데 정렬하는 컨테이너로 감싸 원래 크기를
    유지시킨다."""

    container = QWidget()
    # 전역 QSS의 QWidget 배경(창 배경색)이 흰 표 위에 회색 사각형으로 찍히는
    # 것을 막는다. 행 강조 색도 이 칸에서만 끊기면 안 된다.
    box = QHBoxLayout(container)
    box.setContentsMargins(6, 3, 6, 3)
    box.addStretch(1)
    box.addWidget(TierBadge(tier, pct))
    box.addStretch(1)
    return container


HOVER_ALPHA = 0.07   # 마우스가 올라간 줄 (`RowHover`) - 고른 줄보다 옅게


def paint_hover(painter, option, index) -> None:
    """마우스가 올라간 줄이면 그 칸 바탕을 옅게 (고른 줄은 선택색 그대로). 칸 그리개마다 맨 먼저 부른다."""

    widget = option.widget if hasattr(option, "widget") else None
    if (widget is None or option.state & QStyle.State_Selected
            or widget.property(RowHover.PROPERTY) != index.row()):
        return
    hover = QColor(theme.ACCENT)
    hover.setAlphaF(HOVER_ALPHA)
    painter.fillRect(option.rect, hover)


class RowHover(QObject):
    """마우스가 올라간 **줄 전체**를 옅게 (2026-12-21 "테이블별로 grid 가 필요없을지").

    넓은 표(큰 파일 · run 폴더별 · 최근 늘어난 곳)는 왼쪽 긴 경로에서 오른쪽 주인 · 날짜까지 눈이 줄을
    잃었다. 세로 격자는 칸마다 선이 늘어 오히려 어지럽다 - 옅은 가로선(QSS `rowLines`)과 이 줄 강조로
    따라가게 한다. 줄 번호는 표의 속성(`PROPERTY`)에 두고 칸 그리개(`CellDelegate`)가 그 줄 바탕을 칠한다."""

    PROPERTY = "smvwpHoverRow"
    # 줄이 바뀌면 (-1 은 표 밖) - 줄 끝 단추(`path_actions.RowActions`)가 따라간다.
    changed = pyqtSignal(int)

    def __init__(self, table: QTableWidget):
        super().__init__(table)
        self._table = table
        table.setProperty(self.PROPERTY, -1)
        table.viewport().setMouseTracking(True)
        table.viewport().installEventFilter(self)
        # 마우스는 그대로인데 줄이 움직이는 때 - 굴리기 · 다시 채우기 · 정렬. 커서 밑 줄을 다시 본다.
        table.verticalScrollBar().valueChanged.connect(self.recheck)
        model = table.model()
        model.rowsRemoved.connect(self.recheck)
        model.layoutChanged.connect(self.recheck)
        model.modelReset.connect(self.recheck)

    def set_row(self, row: int, force: bool = False) -> None:
        table = self._table
        if sip.isdeleted(table) or (table.property(self.PROPERTY) == row and not force):
            return
        table.setProperty(self.PROPERTY, row)
        table.viewport().update()
        self.changed.emit(row)

    def recheck(self, *_args) -> None:
        """커서 밑의 줄을 다시 - 커서가 표 밖이거나 표가 안 보이면 -1."""

        table = self._table
        if sip.isdeleted(table):
            return
        viewport = table.viewport()
        point = viewport.mapFromGlobal(QCursor.pos())
        inside = viewport.isVisible() and viewport.rect().contains(point)
        self.set_row(table.rowAt(point.y()) if inside else -1, force=True)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt 규약
        kind = event.type()
        if kind == QEvent.MouseMove:
            # Qt6 (PySide6) 는 `position()` (QPointF), Qt5 는 `pos()`
            point = event.position() if hasattr(event, "position") else event.pos()
            self.set_row(self._table.rowAt(int(point.y())))
        elif kind == QEvent.Leave:
            self.set_row(-1)
        return False


class LastColumn(QObject):
    """표의 마지막 열이 남는 폭을 다 쓰되 제 것보다 좁아지지 않게 - 모자라면 표가 옆으로 밀린다.

    `QHeaderView.Stretch` 는 남는 폭이 없으면 끝까지 줄어, 좁은 창에서 지난밤 표의 결과 알약이 잘렸다 (2026-12-31).
    줄 수로 높이를 정해 두는 표에 쓴다 - 가로 막대가 서면 그만큼 키워 마지막 줄을 가리지 않는다."""

    def __init__(self, table: QTableWidget):
        super().__init__(table)
        self._table = table
        self._need = self._height = 0
        self._busy = False
        table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.horizontalHeader().setSectionResizeMode(table.columnCount() - 1, QHeaderView.Fixed)
        table.viewport().installEventFilter(self)

    def fit(self, need: int, height: int) -> None:
        """마지막 열이 바라는 폭과 (가로 막대 없이) 표의 높이."""

        self._need, self._height = need, height
        self._apply()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt 규약
        if event.type() == QEvent.Resize and not sip.isdeleted(self._table):
            self._apply()
        return False

    def _apply(self) -> None:
        if self._busy or not self._height:
            return
        self._busy = True
        try:
            table, header = self._table, self._table.horizontalHeader()
            last = table.columnCount() - 1
            room = table.viewport().width() - sum(header.sectionSize(column) for column in range(last))
            header.resizeSection(last, max(self._need, room))
            bar = table.horizontalScrollBar().sizeHint().height() if room < self._need else 0
            table.setFixedHeight(self._height + bar)
        finally:
            self._busy = False


def read_only_table(columns=0, headers=None, row_height: int = 30,
                    stretch_column: int = 0, row_lines: bool = True) -> QTableWidget:
    """읽기 전용 표 하나. **이 프로그램의 표는 전부 이것으로 만든다.**

    ## 왜 한 곳인가

    표 설정이 여덟 군데에 복사돼 있었고, 복사본마다 조금씩 달랐다. 경로를
    가운데에서 줄이는 설정을 상세 스캔 탭에서 고쳤는데(오른쪽을 자르면
    `run_03/BACKUP` 같은 정작 다른 뒤쪽이 사라진다), 스캔 진행·검색 결과처럼
    **똑같이 경로를 보여 주는 표**는 그 고침을 받지 못하고 여전히 뒤를 잘랐다.

    - 경로는 **가운데를** 줄인다.
    - 줄바꿈을 끈다. 켜 두면 줄임 대신 행 안에서 접히려다 잘린다.
    - 고칠 수 없다 (이 도구는 보기만 한다), 행 단위로 고른다, 격자는 없다.
    - `stretch_column` 이 남는 폭을 가져가고 나머지는 내용대로 잡는다. None 이면
      폭 정책은 부르는 쪽이 정한다.
    - 줄마다 아주 옅은 가로선 (`row_lines`, QSS `rowLines`) 과 마우스가 올라간 줄 전체 강조
      (`RowHover`) - 세로 격자는 없다 (2026-12-21).

    `columns` 는 열 수, `headers` 는 머리글 목록 (주면 열 수도 거기서 정한다).
    """

    if headers is not None:
        columns = len(headers)
    table = QTableWidget(0, columns)
    if headers is not None:
        table.setHorizontalHeaderLabels(list(headers))
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(row_height)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.ElideMiddle)
    if row_lines:
        table.setProperty("rowLines", True)
    table.row_hover = RowHover(table)
    # 크기 글의 단위 알약 - 따로 칸 그리기를 거는 표는 그것이 이긴다 (그것도 `CellDelegate`).
    table.setItemDelegate(UnitDelegate(table))
    header = table.horizontalHeader()
    header.setHighlightSections(False)
    if stretch_column is not None and columns:
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(stretch_column, QHeaderView.Stretch)
    return table


def read_only_tree(headers, stretch_column: int = 0, right=()) -> QTreeWidget:
    """읽기 전용 나무 표 하나 - **이 프로그램의 나무 표는 전부 이것으로** (`read_only_table` 의 짝, 2027-01).

    폴더 펼쳐 보기 · run 안 보기 · 데이터 폴더가 저마다 만들어 꾸밈이 하나도 없었다 - 각진 테두리, 18px 줄이라
    증감 막대가 글자 위 취소선처럼 보이고, 안쪽 여백이 칸 폭에 안 들어가 파일 수가 '1,899,…' 로 잘렸다.
    `right` 는 숫자 칸 - 머리글도 값과 같은 쪽에 선다."""

    tree = QTreeWidget()
    tree.setColumnCount(len(headers))
    tree.setHeaderLabels(list(headers))
    tree.setUniformRowHeights(True)   # 행 높이를 재지 않아 훨씬 가볍다
    tree.setSelectionMode(QTreeWidget.SingleSelection)
    tree.setEditTriggers(QTreeWidget.NoEditTriggers)
    tree.setTextElideMode(Qt.ElideMiddle)
    for column in right:
        tree.headerItem().setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
    tree.setItemDelegate(UnitDelegate(tree))
    header = tree.header()
    header.setStretchLastSection(False)
    # 열거값은 클래스에서 꺼낸다 - PySide6 는 인스턴스(`header.Stretch`)로는 못 꺼낸다.
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    header.setSectionResizeMode(stretch_column, QHeaderView.Stretch)
    return tree


class HangulCells(QSyntaxHighlighter):
    """고정폭 글에서 한글 한 자가 꼭 두 칸을 차지하게 (`formatting.text_width` 와 같은 셈).

    고정폭 글꼴(DejaVu Sans Mono)에는 한글이 없어 앱 글꼴이 대신 그리는데 그 폭이 두 칸보다 좁다 - '3일 전' ·
    '변화 없음' 이 든 줄부터 뒤 칸이 왼쪽으로 밀려, 띄어쓰기로 맞춘 목록과 보고서가 어긋났다 (2027-01).
    글은 그대로 두고 자간만 넓힌다 - 긁어 붙인 글은 전과 같다."""

    WIDE = re.compile("[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]+")

    def __init__(self, view):
        super().__init__(view.document())
        self._view = view

    def highlightBlock(self, text: str) -> None:  # noqa: N802 - Qt 규약
        found = list(self.WIDE.finditer(text))
        if not found:
            return
        font = QFont(self._view.font())
        cell = QFontMetrics(font).horizontalAdvance("0")
        font.setPixelSize(font.pixelSize() + 1)   # 한글을 한 치 크게 - 두 칸을 자간으로만 채우면 글이 성기다
        wide = QTextCharFormat()
        wide.setProperty(QTextFormat.FontPixelSize, font.pixelSize())
        wide.setFontLetterSpacingType(QFont.AbsoluteSpacing)
        wide.setFontLetterSpacing(2 * cell - QFontMetrics(font).horizontalAdvance("가"))
        for match in found:
            self.setFormat(match.start(), match.end() - match.start(), wide)


def clear_scroll(inner: QWidget, sideways: bool = False, area: Optional[QScrollArea] = None) -> QScrollArea:
    """`inner` 를 굴리는 자리 - 테두리도 바탕도 없이, 세로로만 (`sideways` 면 옆으로도).

    Qt 의 `setWidget` 은 안쪽 위젯이 제 바탕을 칠하게 해 둔다 - 카드에 얹으면 창 바탕색 판이 하나 더 뜬다. 여덟 곳이
    같은 꾸밈 글을 베껴 쓰고도 지난밤 그림 뒤는 회색 띠였다 (어두운 화면에서는 검은 띠)."""

    area = area or QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    if not sideways:
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setWidget(inner)
    for each in (area.viewport(), inner):
        each.setAutoFillBackground(False)
    return area


def dress_fixed(view, size: int = 0) -> None:
    """띄어쓰기로 칸을 맞춘 글을 보이는 창(`QPlainTextEdit`) - 고정폭 글꼴, 줄 바꿈 없이, 한글은 두 칸.

    앱 스타일시트의 글꼴이 위젯 글꼴을 덮으므로 위젯에 직접 준다."""

    view.setReadOnly(True)
    view.setLineWrapMode(QPlainTextEdit.NoWrap)
    view.setStyleSheet(f"font-family: {theme.FIXED_FAMILY}; font-size: {size or theme.FONT_CAPTION + 1}px;")
    view.ensurePolished()
    view.hangul = HangulCells(view)


def sort_rows(table: QTableWidget, column: int, order=Qt.DescendingOrder) -> None:
    """다 채운 표의 정렬을 켠다 - 사람이 머리글을 눌러 바꾼 차례면 그대로, 아니면 `column` 으로. 줄은 한 번만 세운다.

    `setSortingEnabled(True)` 는 그 자리에서 지금 고른 칸으로 한 번 세운다. 그 뒤에 `sortItems` 를 또 부르면 두 번이고,
    줄 견주기가 파이썬(`NumericItem.__lt__`)이라 그대로 두 배다 (2026-12-29 실기 `W-GTKZQ-6HWQ8` - run 폴더별에서
    창이 멈췄다). 정렬을 꺼 둔 동안 고른 칸만 바꿔 두면 켤 때 한 번이다."""

    header = table.horizontalHeader()
    now = (header.sortIndicatorSection(), header.sortIndicatorOrder())
    if getattr(table, "default_sort", now) == now:
        header.setSortIndicator(column, order)
    table.default_sort = (column, order)
    table.setSortingEnabled(True)


class TableHold:
    """표를 한꺼번에 채우거나 고치는 동안 정렬과 '값에 맞추는 칸' 폭 재기를 멈춘다.

    값에 맞추는 칸(`ResizeToContents`)이 있는 표는, 한 번 그려진 뒤에는 칸 **하나**만
    바뀌어도(글자 · 색 · 숨은 값 무엇이든) Qt 가 그 자리에서 모든 줄 x 모든 맞춤 칸의 크기를
    다시 잰다. 줄 N 개를 고치면 N x N 번이다 - run 80줄의 주인 칸을 채우는 데 크기 묻기 4만
    6천 번 1.2초, 모든 계정 4800줄이면 몇 분 (2026-12-08 "run 폴더별 로딩이 심했어").
    줄 수가 같은 채로 다시 채우는 것(1분마다 새로 고치는 표)도 같다 - 400줄에 14~23초.
    고치는 동안 그 칸들을 손으로 맞추는 칸(`Interactive`, 지금 폭 그대로)으로 두었다가
    되돌리면 끝에 한 번만 잰다.

    ``with widgets.TableHold(table): ...`` 로 쓰거나, 만든 뒤 `release()` 를 부른다.
    겹쳐 써도 된다 - 안쪽은 이미 멈춘 것을 보고 아무것도 바꾸지 않는다."""

    def __init__(self, table: QTableWidget):
        self.table = table
        self._outer = not getattr(table, "being_filled", False)
        table.being_filled = True
        header = table.horizontalHeader()
        self.sorting = table.isSortingEnabled()
        self.fitted = [column for column in range(header.count())
                       if header.sectionResizeMode(column) == QHeaderView.ResizeToContents]
        table.setSortingEnabled(False)
        for column in self.fitted:
            header.setSectionResizeMode(column, QHeaderView.Interactive)
        self._held = True

    def release(self) -> None:
        if not self._held:
            return
        self._held = False
        if sip.isdeleted(self.table):
            return
        header = self.table.horizontalHeader()
        # 되돌리면 그 자리에서 한 번 잰다 - 바로 뒤에 칸 폭을 읽는 쪽(홈 표의 남는 폭 나누기)도
        # 새 폭을 본다.
        for column in self.fitted:
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        # 정렬은 켜져 있던 것만 되살린다 - 채우는 쪽이 안에서 켰으면 그대로 둔다.
        if self.sorting and not self.table.isSortingEnabled():
            self.table.setSortingEnabled(True)
        if self._outer:
            self.table.being_filled = False
            fit = getattr(self.table, "column_fit", None)
            if fit is not None:
                fit.now()      # 칸 폭 나누기 (`table_fit.ColumnFit`) - 다 채운 뒤에 한 번

    def __enter__(self) -> "TableHold":
        return self

    def __exit__(self, *_exc) -> bool:
        self.release()
        return False


def holding(table_of):
    """채우는 메서드를 `TableHold` 안에서 부른다 - ``@widgets.holding(lambda self: self.table)``.

    메서드 끝에서 칸 폭을 읽는 일이 있으면 쓰지 말고 `TableHold` 를 직접 풀 것."""

    def wrap(fill):
        @functools.wraps(fill)
        def run(self, *args, **kwargs):
            with TableHold(table_of(self)):
                return fill(self, *args, **kwargs)
        return run
    return wrap


class NumericItem(QTableWidgetItem):
    """숫자로 정렬되는 표 항목.

    기본 `QTableWidgetItem`은 **보이는 글자**로 정렬한다. 그러면 `900.0 MB`가
    `1.5 GB`보다 크게 잡히고, `9.0%`가 `10.0%`보다 뒤로 간다 - 크기를 보려고
    정렬했는데 결과가 거짓이 된다. 정렬용 숫자를 따로 들고 그걸로 비교한다.

    값이 없는 행(`-`)은 항상 아래로 보낸다. 오름차순으로 정렬했을 때 빈 칸이
    맨 위를 차지하면 정작 보려던 것이 화면 밖으로 밀린다.
    """

    def __init__(self, text: str, value=None):
        super().__init__(text)
        self._value = value

    def __lt__(self, other) -> bool:  # noqa: D105 - Qt 정렬 훅
        mine = self._value
        theirs = getattr(other, "_value", None)
        if mine is None and theirs is None:
            return self.text() < other.text()
        if mine is None:
            return False   # 값 없음은 항상 뒤로
        if theirs is None:
            return True
        return mine < theirs


def clear_layout(layout) -> None:
    """틀 안의 위젯을 모두 걷는다 - **곧바로 떼어 내고** 나중에 지운다.

    `deleteLater()` 만 부르면 이벤트 루프가 그 지우기를 처리할 때까지 옛 위젯이 창의
    자식으로 남는다. 리눅스(오프스크린)의 시험에서는 `processEvents()` 가 그 지우기를
    처리하지 않아, 어두운 화면으로 바꾼 뒤에도 옛 알약(밝은 색)이 창 안에 남아 있었다
    (CI 가 잡았다). 떼어 내면 그 순간부터 창의 일부가 아니다."""

    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


def bar_color(kind: str) -> str:
    """칸 막대·알약 옆 막대의 색 이름 -> 지금 화면의 색. 그릴 때마다 묻는다 (어두운
    화면으로 바꾸면 따라 바뀌어야 한다)."""

    if kind == "accent":
        return theme.ACCENT
    if kind == "good":
        return theme.GOOD_TEXT
    if kind == "neutral":
        return theme.TEXT_FAINT
    if kind == "ours":
        # 서버 부하 - 우리 스캔과 다른 작업은 어느 그림에서나 같은 색 (`load_days` · 지금 도는 스캔 띠 · 부하 시험)
        return theme.SCAN_DONE
    if kind == "others":
        return theme.OTHER_LOAD
    if kind == "attention":
        return theme.tier_color(tiers.ALERT)
    if kind in theme.HUES:
        # 구역 색 - 계정마다 다른 색이 필요한 막대 (계정별 찾은 용량 몫).
        return theme.HUES[kind][0]
    if kind.startswith("share") and kind[5:].isdigit():
        # 몫의 열기 (`share_level`) - share3 이 가장 짙다
        return theme.SHARE_HEAT[3 - int(kind[5:])][2]
    return theme.tier_color(kind)


def share_level(share: float) -> int:
    """몫(0~1) -> 열기 0~3 (`theme.SHARE_HEAT` 의 하한 5% · 20% · 50%)."""

    for level, (floor, _tint, _bar) in zip((3, 2, 1), theme.SHARE_HEAT):
        if share >= floor:
            return level
    return 0


def share_tint(level: int) -> str:
    """열기의 줄 바탕 (0 이면 빈 글 - 칠하지 않는다)."""

    return theme.SHARE_HEAT[3 - level][1] if level else ""


def paint_chip(painter, left: float, middle: float, text: str, kind: str,
               height: float = 20) -> float:
    """`left` 에서 시작하는 알약 하나를 그리고 그 폭을 돌려준다 (`Chip` 과 같은 색).
    줄이 낮은 표(폴더 펼쳐 보기)는 `height` 를 줄여 준다 - 알약이 줄 밖으로 넘친다."""

    background, foreground = theme.CHIPS.get(kind, theme.CHIPS["soft"])
    font = painter.font()
    font.setPixelSize(theme.FONT_CAPTION if height >= 18 else theme.FONT_CAPTION - 1)
    font.setBold(True)
    painter.setFont(font)
    width = painter.fontMetrics().horizontalAdvance(text) + (18 if height >= 18 else 12)
    rect = QRectF(left, middle - height / 2, width, height)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(background))
    painter.drawRoundedRect(rect, height / 2, height / 2)
    painter.setPen(QColor(foreground))
    painter.drawText(rect, Qt.AlignCenter, text)
    return width


# 크기 단위 알약 - `3.2 TB` 의 단위를 색 알약으로 (2026-12-18 사용자 "표현에서 항상 단위 GB · TB · MB 별
# 컬러 알약 아이콘을 적용해 눈에 띄게"). `1.2 TB` 와 `1.2 GB` 는 글자로는 한 자 차이라 훑을 때 같아 보였다.
# 색은 단위마다 다른 색조 (`theme.CHIPS` 의 unit_*).
UNIT_LED = re.compile(r"^[+-]?\d[\d,.]*\s(?:KB|MB|GB|TB|PB)\b")
UNIT_LAST = re.compile(r"\d\s(?:KB|MB|GB|TB|PB)$")
UNIT_MIDDLE = re.compile(r" · [+-]?\d[\d,.]*\s(?:KB|MB|GB|TB|PB)\s")
UNIT_INSIDE = re.compile(r"(?<=\d)\s(KB|MB|GB|TB|PB)\b")
UNIT_KINDS = {"KB": "unit_kb", "MB": "unit_mb", "GB": "unit_gb", "TB": "unit_tb", "PB": "unit_pb"}
UNIT_HEIGHT = 15
UNIT_GAP = 4


def text_bulk(text: str) -> int:
    """글이 차지하는 자리의 어림 - 한글은 두 칸이다. 긴 것만 골라 정말로 재려고 쓴다 (칸마다 재면 300줄 표에 수십 ms)."""

    return len(text.encode("euc-kr", "replace"))


def chip_width(text: str, font, height: float = 20) -> float:
    """`paint_chip` 이 그 글로 그리는 폭."""

    bold = QFont(font)
    bold.setPixelSize(theme.FONT_CAPTION if height >= 18 else theme.FONT_CAPTION - 1)
    bold.setBold(True)
    return QFontMetrics(bold).horizontalAdvance(text) + (18 if height >= 18 else 12)


def unit_pieces(text) -> Optional[List[tuple]]:
    """크기 글을 `[(글, 단위), ...]` 로 - 단위마다 알약이 된다. 크기 글이 아니면 None.

    크기로 시작하거나 끝나거나, 가운뎃점 뒤에 크기가 서는 글이다 (`'drc.sum · 1.2 GB 외 2'`). 뒤에 말이 붙은 칸(`'22.0 TB · 그 뒤 +40.0 GB · df 16.1 TB'`)은 전에 마지막
    단위만 알약이 되어 앞의 큰 값이 묻혔고, 말로 끝나면(`'900 GB · 그 뒤 변화 없음'`) 알약이 없었다 (2026-12-30)."""

    if not isinstance(text, str) or not (UNIT_LED.match(text) or UNIT_LAST.search(text) or UNIT_MIDDLE.search(text)):
        return None
    pieces, start = [], 0
    for match in UNIT_INSIDE.finditer(text):
        pieces.append((text[start:match.start()], match.group(1)))
        start = match.end()
    if start < len(text):
        pieces.append((text[start:], ""))
    return pieces


def _unit_font(font) -> QFont:
    font = QFont(font)
    font.setPixelSize(theme.FONT_CAPTION - 1)
    font.setBold(True)
    return font


def unit_width(unit: str, font) -> float:
    """단위 알약의 폭 - `paint_chip` 이 낮은 알약(18 아래)에 주는 여백과 같게."""

    return QFontMetrics(_unit_font(font)).horizontalAdvance(unit) + 12


def sized_width(pieces, font) -> float:
    """`unit_pieces` 를 그린 폭."""

    metrics = QFontMetrics(QFont(font))
    return sum(metrics.horizontalAdvance(words) + (UNIT_GAP + unit_width(unit, font) if unit else 0)
               for words, unit in pieces)


def draw_sized_text(painter, rect: QRectF, text: str, right: bool, ink) -> bool:
    """크기 글이면 숫자와 단위 알약을 그리고 True, 아니면 아무것도 안 하고 False. 칸이 좁으면 False
    (부르는 쪽이 글을 줄여 그린다)."""

    pieces = unit_pieces(text)
    if pieces is None:
        return False
    font = QFont(painter.font())
    metrics = QFontMetrics(font)
    total = sized_width(pieces, font)
    if total > rect.width() + 1:
        return False
    left = rect.right() - total if right else rect.left()
    for words, unit in pieces:
        width = metrics.horizontalAdvance(words)
        painter.setPen(ink)
        painter.drawText(QRectF(left, rect.top(), width + 2, rect.height()), Qt.AlignLeft | Qt.AlignVCenter, words)
        left += width
        if unit:
            left += UNIT_GAP
            left += paint_chip(painter, left, rect.center().y(), unit, UNIT_KINDS[unit], UNIT_HEIGHT)
            painter.setFont(font)
    return True


class CellDelegate(QStyledItemDelegate):
    """표 칸 하나를 글자와 그림으로 - 증감 막대, 비중 막대, 알약, 두 색 경로.

    용량을 보는 표(용량 변화·큰 파일·폴더 펼쳐 보기)가 흰 바탕에 글자만 가득했다.
    `+3.2 TB` 와 `+307.2 GB` 는 한 줄 차이로 보이지만 열 배이고, `5.7%` 와 `0.3%`
    도 글자로는 비슷하다. 같은 뜻을 막대 길이·알약으로 보이면 읽지 않고도 보인다.
    칸 위젯으로 얹지 않는 것은 Qt 정렬을 켜 두기 위해서다 - 칸 위젯은 정렬해도
    행을 따라가지 않는다.

    칸의 역할(role)로 무엇을 그릴지 정한다:

    - `VALUE_ROLE` - 부호 있는 증감(KB). 칸 뒤에 옅은 막대를 깐다 - 늘면 주의 색,
      줄면 회청 (`theme.CHANGE_*`). 가장 큰 변화가 칸을 다 채운다 (`scale`, 표를 채울 때 정한다).
    - `BAR_ROLE` - `(비율 0~1, 색 이름)`. 글자 왼쪽에 가는 막대 (비중·크기).
    - `CHIP_ROLE` - `(글, 알약 종류)`. 글자 앞에 알약 (새 폴더, 없어짐). 알약 글이 칸의
      글과 같으면 알약만 그린다 (`지난번 못 잼`, `목록에 없던 파일`).
    - `PATH_ROLE` - 참이면 경로의 마지막 조각만 굵게, 앞의 폴더는 흐리게, run 조각은 또렷이.
      칸보다 길면 폴더 조각을 통째로 뺀다 (`path_fit` - 글자 가운데에서 자르지 않는다).
    - `SPARK_ROLE` - 값 목록 (오래된 것부터). 칸 안에 작은 추세선, 끝점에 점.
    - `OWNER_ROLE` - 참이면 주인 이름을 그 사람의 색(`theme.owner_color`) 알약으로 - 아직 찾는
      중(`…`)이거나 없어진 것은 글자 그대로.
    - 글이 크기(`3.2 TB`)면 단위를 색 알약으로 (`draw_sized_text`).

    글자색은 칸의 전경색을 따른다 (`setForeground`) - 시험과 다른 화면이 그 값을 읽는다."""

    VALUE_ROLE = Qt.UserRole + 7
    BAR_ROLE = Qt.UserRole + 8
    CHIP_ROLE = Qt.UserRole + 9
    PATH_ROLE = Qt.UserRole + 10
    SPARK_ROLE = Qt.UserRole + 11   # [값, ...] 오래된 것부터 - 칸 안의 작은 추세선
    OWNER_ROLE = Qt.UserRole + 12   # 참이면 글(주인 이름)을 그 사람의 색 알약으로 (`paint_owner`)
    INSET = 6
    ALPHA = 0.22
    PAD = 8
    BAR_HEIGHT = 6
    BAR_MIN = 48
    BAR_GAP = 10
    CHIP_GAP = 8
    SPARK_LEAST = 64
    LONGEST = 6        # 정말로 재 보는 긴 글의 수 (`text_bulk` 로 고른다)
    # 좁은 표에서 칸을 접는 법 (`table_fit.ColumnFit` 이 `folds` 에 적는다)
    NO_BAR, NO_WORDS = "bar", "words"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scale = 0
        self.folds = {}         # 칸 -> 접은 법
        self._model = None      # 막대 옆 글의 폭(`_beside`)을 잰 표
        self._beside = {}

    # -- 폭 재기 (`table_fit.ColumnFit`) --
    def natural_width(self, index, font, how: str = "") -> int:
        """그 칸을 줄이지 않고 그리는 데 드는 폭 - `paint` 가 늘어놓는 차례대로 더한다. `how` 는 접는 법."""

        text, chip = index.data(Qt.DisplayRole) or "", index.data(self.CHIP_ROLE)
        width = 2.0 * self.PAD
        if chip:
            width += chip_width(chip[0], font)
            if chip[0] == text or how == self.NO_WORDS:
                text = ""
            elif text:
                width += self.CHIP_GAP
        if text:
            width += self._text_width(index, text, font)
            if index.data(self.BAR_ROLE) and how != self.NO_BAR:
                width += self.BAR_MIN + self.BAR_GAP
        if index.data(self.SPARK_ROLE):
            width = max(width, self.SPARK_LEAST + 2 * self.PAD)
        return int(width) + 3

    def _text_width(self, index, text: str, font) -> float:
        if index.data(self.PATH_ROLE):
            strong = QFont(font)
            strong.setBold(True)
            plain, bold = QFontMetrics(QFont(font)).horizontalAdvance, QFontMetrics(strong).horizontalAdvance
            return path_fit.width(path_fit.fit(text, float("inf"), plain), plain, bold)
        pieces = None if index.data(self.OWNER_ROLE) else unit_pieces(text)
        width = sized_width(pieces, font) if pieces is not None else QFontMetrics(QFont(font)).horizontalAdvance(text)
        if index.data(self.OWNER_ROLE) and is_person(text):
            width += OWNER_PAD * 2 + OWNER_DOT + OWNER_GAP
        return width

    def bar_track(self, rect: QRectF, index, text: str, font) -> QRectF:
        """막대가 깔릴 길 - 한 칸(열)에서는 어느 줄이나 같은 길이다.

        줄마다 제 글이 쓰고 남은 만큼이면 길이 저마다 달라, 꽉 찬 `1.2 TB` 의 막대가 꽉 찬 `900.0 GB` 보다 짧았다 - 막대를
        견주려고 나란히 세운 것인데 견줄 수 없었다 (2027-01)."""

        room = max(self._text_width(index, text, font), self._widest_beside_bars(index, font))
        return QRectF(rect.left(), rect.center().y() - self.BAR_HEIGHT / 2,
                      max(0.0, rect.width() - room - self.BAR_GAP), self.BAR_HEIGHT)

    def _widest_beside_bars(self, index, font) -> float:
        """그 열에서 막대 옆에 서는 가장 긴 글의 폭. 표가 바뀔 때까지 기억한다."""

        model = index.model()
        if model is not self._model:
            self._watch(model)
        column = index.column()
        if column not in self._beside:
            longest = heapq.nlargest(self.LONGEST, self._beside_bars(model, column), key=lambda found: found[0])
            self._beside[column] = max((self._text_width(at, text, font) for _bulk, _row, text, at in longest), default=0.0)
        return self._beside[column]

    def _beside_bars(self, model, column: int):
        """막대가 있는 칸마다 `(글의 부피, 번호, 글, 자리)` - 나무 표는 펼쳐 읽어 둔 가지까지."""

        parents, number = [QModelIndex()], 0
        while parents:
            parent = parents.pop()
            for row in range(model.rowCount(parent)):
                at = model.index(row, column, parent)
                text = at.data(Qt.DisplayRole)
                if text and at.data(self.BAR_ROLE):
                    number += 1
                    yield text_bulk(text), number, text, at
                child = at if column == 0 else model.index(row, 0, parent)
                if model.rowCount(child):      # `hasChildren` 은 표 모델에서 부를 수 없다 (PyQt 는 사유 메서드로 본다)
                    parents.append(child)

    def _watch(self, model) -> None:
        self._model, self._beside = model, {}
        for changed in (model.dataChanged, model.rowsInserted, model.rowsRemoved, model.modelReset):
            changed.connect(self._forget_widths)

    def _forget_widths(self, *_args) -> None:
        self._beside.clear()

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 - Qt 규약
        size = super().sizeHint(option, index)
        extra = 0
        chip = index.data(self.CHIP_ROLE)
        if chip:
            text = index.data(Qt.DisplayRole) or ""
            # 알약이 칸의 말 전부면 알약만 그린다 (`paint`) - 글자 몫은 빼고 알약 몫만 잡는다.
            # 둘 다 잡으면 칸이 두 배로 넓어 작은 창에서 표가 옆으로 밀렸다 (계정별 성격 칸).
            text_width = QFontMetrics(QFont(option.font)).horizontalAdvance(text) if chip[0] == text else 0
            font = QFont(option.font)
            font.setPixelSize(theme.FONT_CAPTION)
            font.setBold(True)
            extra += QFontMetrics(font).horizontalAdvance(chip[0]) + 26 - text_width
        if index.data(self.BAR_ROLE):
            extra += self.BAR_MIN + 10
        if index.data(self.OWNER_ROLE):
            # 알약의 안쪽 여백 · 점 · 틈, 그리고 칸 여백(`PAD`) 양쪽 - Qt 의 글 폭에는 없는 몫
            extra += OWNER_PAD * 2 + OWNER_DOT + OWNER_GAP + self.PAD
        pieces = unit_pieces(index.data(Qt.DisplayRole))
        if pieces is not None:
            # 글자 ' TB' 대신 틈 + 알약
            plain = QFontMetrics(QFont(option.font)).horizontalAdvance(index.data(Qt.DisplayRole))
            extra += max(0, int(sized_width(pieces, option.font) - plain) + 2)
        return QSize(size.width() + extra, size.height())

    def paint(self, painter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        selected = bool(opt.state & QStyle.State_Selected)
        # 바탕·선택·초점은 스타일이 그대로 그린다 (QSS 의 선택색). 글자만 비워 둔다.
        opt.text = ""
        backdrop = index.data(Qt.BackgroundRole)
        if backdrop is not None and not selected:
            painter.fillRect(option.rect, backdrop)   # QSS 로 `::item` 을 꾸미면 Qt 는 이것을 그리지 않는다
        paint_hover(painter, option, index)
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        value = index.data(self.VALUE_ROLE)
        if value and self.scale > 0 and not selected:
            edge = min(7, max(2, (opt.rect.height() - 14) // 2))   # 낮은 줄에서도 글자보다 낮지 않게
            back = opt.rect.adjusted(self.INSET, edge, -self.INSET, -edge)
            width = max(2.0, back.width() * min(1.0, abs(value) / self.scale))
            # 옅은 면 색은 어두운 화면에서 바탕과 거의 같아 막대가 안 보였다. 변화 색을
            # 비쳐 보이게 깔면 두 화면 모두에서 읽힌다 (등급 색은 쓰지 않는다 - 위험이 아니다).
            color = QColor(theme.CHANGE_UP_FILL if value > 0 else theme.CHANGE_DOWN_FILL)
            color.setAlphaF(self.ALPHA)
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(
                QRectF(back.right() - width, back.top(), width, back.height()), 3, 3
            )

        rect = QRectF(opt.rect.adjusted(self.PAD, 0, -self.PAD, 0))
        middle = rect.center().y()
        spark = index.data(self.SPARK_ROLE)
        if spark and len(spark) >= 2:
            self._paint_spark(painter, rect.adjusted(0, 8, 0, -8), spark)
        alignment = index.data(Qt.TextAlignmentRole)
        right = bool(int(alignment or 0) & Qt.AlignRight)
        chip = index.data(self.CHIP_ROLE)
        if chip and chip[0] == text:
            # 알약이 칸의 말 전부면 알약만 그린다 (`지난번 못 잼`, `목록에 없던 파일`).
            text = ""
        fold = self.folds.get(index.column())
        if chip and fold == self.NO_WORDS:
            text = ""      # 좁아서 말은 접었다 - 툴팁에 있다
        if chip:
            chip_text, kind = chip
            height = max(14.0, min(20.0, opt.rect.height() - 4.0))
            if right and not text:
                font = painter.font()
                font.setPixelSize(theme.FONT_CAPTION if height >= 18 else theme.FONT_CAPTION - 1)
                font.setBold(True)
                width = QFontMetrics(font).horizontalAdvance(chip_text) + (18 if height >= 18 else 12)
                paint_chip(painter, rect.right() - width, middle, chip_text, kind, height)
            else:
                width = paint_chip(painter, rect.left(), middle, chip_text, kind, height)
                rect.setLeft(rect.left() + width + self.CHIP_GAP)

        painter.setFont(opt.font)
        brush = index.data(Qt.ForegroundRole)
        ink = brush.color() if hasattr(brush, "color") else QColor(theme.TEXT)
        metrics = painter.fontMetrics()
        bar = index.data(self.BAR_ROLE)
        if bar and text:
            fraction, kind = bar
            track = self.bar_track(rect, index, text, opt.font)
            if track.width() >= 12 and fold != self.NO_BAR:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(theme.BORDER))
                painter.drawRoundedRect(track, 3, 3)
                filled = track.width() * max(0.0, min(1.0, fraction or 0.0))
                if filled > 0:
                    painter.setBrush(QColor(bar_color(kind)))
                    painter.drawRoundedRect(
                        QRectF(track.left(), track.top(), max(filled, self.BAR_HEIGHT),
                               track.height()), 3, 3)
            rect.setLeft(rect.right() - min(rect.width(), self._text_width(index, text, opt.font)))
            right = True

        if text and index.data(self.PATH_ROLE):
            self._paint_path(painter, rect, text, opt.font, ink)
        elif text and index.data(self.OWNER_ROLE) and is_person(text):
            paint_owner(painter, rect, text, opt.font, ink, right)
        elif text and draw_sized_text(painter, rect, text, right, ink):
            pass
        elif text:
            painter.setPen(ink)
            # 들어가는 글은 줄이지 않는다. 막대 옆 숫자는 칸을 글 폭에 딱 맞춰 그리는데,
            # 폭을 정수로 넘기면 Qt 가 '1.2 TB' 를 '1.2 T…' 로 줄였다 (단위가 잘렸다).
            fits = metrics.horizontalAdvance(text) <= rect.width() + 1
            painter.drawText(
                rect, (Qt.AlignRight if right else Qt.AlignLeft) | Qt.AlignVCenter,
                text if fits else metrics.elidedText(text, opt.textElideMode, int(rect.width())),
            )
        painter.restore()


# 주인 알약 - 앞에 그 사람 색 점, 바탕은 같은 색을 옅게 (글자는 늘 글자색 - 색 글씨는 읽기 어렵다).
OWNER_PAD = 8
OWNER_DOT = 7
OWNER_GAP = 6
OWNER_FILL_ALPHA = 0.18
OWNER_WAITING = "…"


def is_person(text: str) -> bool:
    """주인 칸의 글이 사람 이름인가 - 찾는 중(`…`) · 없어짐 · 빈 칸이 아니면."""

    text = (text or "").strip()
    return bool(text) and text != OWNER_WAITING and text != i18n.t("paths.owner.gone")


def paint_owner(painter, rect, text: str, font, ink, right: bool = False) -> float:
    """주인 이름을 그 사람의 색 알약으로 (`theme.owner_color`). 그린 폭을 돌려준다."""

    color = QColor(theme.owner_color(text))
    metrics = QFontMetrics(font)
    width = min(rect.width(), OWNER_PAD * 2 + OWNER_DOT + OWNER_GAP + metrics.horizontalAdvance(text))
    height = max(14.0, min(22.0, rect.height() - 8))
    left = rect.right() - width if right else rect.left()
    pill = QRectF(left, rect.center().y() - height / 2, width, height)
    fill = QColor(color)
    fill.setAlphaF(OWNER_FILL_ALPHA)
    painter.setPen(Qt.NoPen)
    painter.setBrush(fill)
    painter.drawRoundedRect(pill, height / 2, height / 2)
    painter.setBrush(color)
    painter.drawEllipse(QRectF(pill.left() + OWNER_PAD, pill.center().y() - OWNER_DOT / 2, OWNER_DOT, OWNER_DOT))
    text_left = pill.left() + OWNER_PAD + OWNER_DOT + OWNER_GAP
    room = max(0.0, pill.right() - OWNER_PAD - text_left + 1)
    painter.setFont(font)
    painter.setPen(ink)
    shown = text if metrics.horizontalAdvance(text) <= room else metrics.elidedText(text, Qt.ElideRight, int(room))
    painter.drawText(QRectF(text_left, pill.top(), room + 1, pill.height()), Qt.AlignLeft | Qt.AlignVCenter, shown)
    return width


def _paint_path(self, painter, rect, text, font, ink) -> None:
    """경로를 폴더 조각으로 (`path_fit`) - 앞 폴더는 흐리게, run 은 또렷이, 이름은 굵게."""

    bold = QFont(font)
    bold.setBold(True)
    plain_metrics, bold_metrics = QFontMetrics(font), QFontMetrics(bold)
    parts = path_fit.fit(text, rect.width(), plain_metrics.horizontalAdvance, bold_metrics.horizontalAdvance)
    plain_ink = ink == QColor(theme.TEXT)
    colors = {
        path_fit.DIR: QColor(theme.TEXT_MUTED) if plain_ink else ink,
        path_fit.RUN: ink,
        path_fit.LEAF: ink,
        path_fit.SEP: QColor(theme.TEXT_FAINT),
        path_fit.ELIDED: QColor(theme.TEXT_FAINT),
    }
    left = rect.left()
    for part in parts:
        strong = part.kind == path_fit.LEAF
        metrics = bold_metrics if strong else plain_metrics
        room = rect.right() - left
        if room <= 0:
            break
        shown = part.text
        if metrics.horizontalAdvance(shown) > room:
            shown = metrics.elidedText(shown, Qt.ElideMiddle, int(room))
        painter.setFont(bold if strong else font)
        painter.setPen(colors.get(part.kind, ink))
        painter.drawText(QRectF(left, rect.top(), room, rect.height()), Qt.AlignLeft | Qt.AlignVCenter, shown)
        left += metrics.horizontalAdvance(shown)
    painter.setFont(font)


CellDelegate._paint_path = _paint_path


# 추세선의 세로 폭은 그 폴더의 최저~최고지만, 최고값의 이만큼보다 좁히지 않는다 -
# 5.0 -> 4.9 -> 5.0 TB 가 칸을 꽉 채운 출렁임으로 보이면 '평평하다' 를 못 읽는다.
SPARK_MIN_SPAN = 0.10


def _spark_points(rect, values):
    low, high = min(values), max(values)
    real = high - low
    span = max(real, abs(high) * SPARK_MIN_SPAN) or 1
    low -= (span - real) / 2
    step = rect.width() / (len(values) - 1)
    return [
        (rect.left() + i * step, rect.bottom() - (value - low) / span * rect.height())
        for i, value in enumerate(values)
    ]


def _paint_spark(self, painter, rect, values) -> None:
    """칸 안의 작은 추세선 - 축 없이 모양만 (오르나, 평평한가, 꺾였나).

    세로는 그 폴더 자신의 최저~최고라, 작은 폴더의 출렁임도 모양으로 보인다. 크기는
    옆 칸의 숫자와 막대가 말한다."""

    from ..qt.QtCore import QPointF
    from ..qt.QtGui import QPainterPath, QPen

    points = _spark_points(rect, values)
    path = QPainterPath(QPointF(*points[0]))
    for x, y in points[1:]:
        path.lineTo(x, y)
    color = QColor(theme.ACCENT)
    painter.setPen(QPen(color, 1.6))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(path)
    painter.setPen(Qt.NoPen)
    painter.setBrush(color)
    x, y = points[-1]
    painter.drawEllipse(QRectF(x - 2.5, y - 2.5, 5, 5))


CellDelegate._paint_spark = _paint_spark


class ChangeBarDelegate(CellDelegate):
    """증감 칸 - `CellDelegate` 의 증감 막대를 쓰는 칸 (예전 이름을 그대로 둔다)."""


class UnitDelegate(CellDelegate):
    """표의 기본 칸 그리기 (`read_only_table`) - 크기 글이면 단위 알약 (`CellDelegate`), 아니면 Qt 그대로.

    그림 역할이 있는 칸도 `CellDelegate` 로. 아이콘 · 확인 칸이 있는 칸은 Qt 그대로 (글을 아이콘 위에
    겹쳐 그리지 않게)."""

    _ROLES = (CellDelegate.VALUE_ROLE, CellDelegate.BAR_ROLE, CellDelegate.CHIP_ROLE,
              CellDelegate.PATH_ROLE, CellDelegate.SPARK_ROLE, CellDelegate.OWNER_ROLE)

    def _ours(self, index) -> bool:
        if index.data(Qt.DecorationRole) is not None or index.data(Qt.CheckStateRole) is not None:
            return False
        return unit_pieces(index.data(Qt.DisplayRole)) is not None or any(
            index.data(role) for role in self._ROLES)

    def natural_width(self, index, font, how: str = "") -> int:
        width = CellDelegate.natural_width(self, index, font, how)
        # Qt 가 그리는 칸은 글 양옆에 초점 여백을 더 둔다 (`PM_FocusFrameHMargin`)
        return width if self._ours(index) else width + 8

    def paint(self, painter, option, index) -> None:
        if self._ours(index):
            CellDelegate.paint(self, painter, option, index)
        else:
            paint_hover(painter, option, index)   # 글자만인 칸도 줄 강조는 같이
            QStyledItemDelegate.paint(self, painter, option, index)

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 - Qt 규약
        if self._ours(index):
            return CellDelegate.sizeHint(self, option, index)
        return QStyledItemDelegate.sizeHint(self, option, index)


class TierRowDelegate(UnitDelegate):
    """등급이 주의 이상인 행의 배경을 옅게 칠한다 (칸은 `UnitDelegate` 그대로 - 단위 알약).

    `QTableWidgetItem.setBackground()`을 쓰지 않는 이유: QSS로 `::item`을
    스타일링하면 Qt가 항목 배경을 스타일시트 기준으로 그려서 setBackground이
    무시된다(Qt의 알려진 동작). 델리게이트에서 직접 칠하면 두 방식이
    충돌하지 않는다.

    색은 등급을 전달하는 유일한 수단이 아니라 보조 수단이다 - 등급은 같은 행의
    배지에 글자로도 항상 보인다."""

    def __init__(self, tint_for_row, parent=None):
        super().__init__(parent)
        self._tint_for_row = tint_for_row

    def paint(self, painter, option, index) -> None:
        color = self._tint_for_row(index.row())
        # 선택된 행은 선택색이 우선이다 - 그 위에 등급색을 덧칠하면 어느 행을
        # 고른 것인지 알 수 없게 된다.
        if color and not (option.state & QStyle.State_Selected):
            painter.fillRect(option.rect, QColor(color))
        super().paint(painter, option, index)


class UsageBar(QWidget):
    """사용률을 숫자 + 막대로 함께 보여준다.

    숫자만 있으면 여러 계정을 훑을 때 서로 비교가 안 된다. 막대를 옆에 두면
    어느 쪽이 더 찼는지 읽지 않고도 보인다. 색은 등급 색을 그대로 쓰므로
    표의 다른 등급 표시와 어긋나지 않는다."""

    BAR_HEIGHT = 7
    TEXT_WIDTH = 52
    PILL_WIDTH = 46
    BAR_LEAST = 24
    # 알약을 붙이는 등급 - 정상에는 붙이지 않는다 (색은 눈이 가야 할 곳에만).
    PILL_TIERS = {
        tiers.WARN: "tier_warn", tiers.ALERT: "tier_alert",
        tiers.EMERGENCY: "tier_emergency", tiers.FULL: "tier_full",
    }

    def __init__(self, pct: Optional[float], tier: str, parent=None, show_tier: bool = False):
        super().__init__(parent)
        self._pct = pct
        self._tier = tier
        # 홈 표는 막대 오른쪽에 등급 글자를 알약으로 붙인다 - 색만으로는 경계값이
        # 어느 쪽인지 말해 주지 못한다.
        self._pill = self.PILL_TIERS.get(tier) if show_tier else None
        # 좁은 표에서는 막대를 접고 숫자와 알약만 남는다 (`paintEvent`).
        self.setMinimumWidth(self.TEXT_WIDTH + (self.PILL_WIDTH if self._pill else 0))
        # 칸 위젯은 표 배경 위에 얹히므로 자기 배경을 그리면 안 된다.

    def sizeHint(self) -> QSize:
        return QSize(self.TEXT_WIDTH + 90, 26)

    @safe_paint
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        text = f"{self._pct:.1f}%" if self._pct is not None else i18n.t("common.none")
        text_rect = self.rect().adjusted(0, 0, -(self.width() - self.TEXT_WIDTH), 0)
        painter.setPen(QColor(theme.TEXT))
        font = painter.font()
        font.setWeight(QFont.Bold)  # 숫자가 표에서 먼저 읽혀야 한다 (Qt 5 는 75, Qt 6 은 700)
        painter.setFont(font)
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, text)

        if self._pct is None:
            painter.end()
            return

        track_left = self.TEXT_WIDTH + 4
        reserve = self.PILL_WIDTH + 6 if self._pill else 0
        track_width = max(0, self.width() - track_left - 6 - reserve)
        room_for_bar = track_width >= self.BAR_LEAST
        if self._pill:
            background, foreground = theme.CHIPS[self._pill]
            pill = QRectF(self.width() - self.PILL_WIDTH - 2 if room_for_bar else track_left,
                          (self.height() - 18) / 2, self.PILL_WIDTH, 18)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(background))
            painter.drawRoundedRect(pill, 9, 9)
            painter.setPen(QColor(foreground))
            small = painter.font()
            small.setPixelSize(theme.FONT_CAPTION - 1)
            painter.setFont(small)
            painter.drawText(pill, Qt.AlignCenter, tiers.label(self._tier))
        if not room_for_bar:
            painter.end()   # 토막 막대는 읽히지 않는다
            return
        top = (self.height() - self.BAR_HEIGHT) / 2
        radius = self.BAR_HEIGHT / 2

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawRoundedRect(
            QRectF(track_left, top, track_width, self.BAR_HEIGHT), radius, radius
        )

        ratio = max(0.0, min(1.0, self._pct / 100.0))
        filled = track_width * ratio
        if filled > 0:
            # 아주 작은 값도 보이도록 최소 폭을 준다 (0.5%가 아예 안 보이면
            # "측정이 안 된 것"과 구분되지 않는다).
            filled = max(filled, self.BAR_HEIGHT)
            painter.setBrush(QColor(theme.tier_color(self._tier)))
            painter.drawRoundedRect(
                QRectF(track_left, top, filled, self.BAR_HEIGHT), radius, radius
            )
        painter.end()


class StatCard(QFrame):
    """숫자 하나를 크게 세우는 작은 카드.

    표를 읽고 스스로 요약을 만들게 하는 대신 **답을 먼저 보여 주기** 위한
    것이다. 한 카드에 값 하나만 둔다 - 둘을 넣으면 어느 쪽이 답인지 흐려진다.

    값이 없으면 '-' 를 세운다. 0 을 세우면 "없다"가 되는데 "아직 모른다"와는
    다른 이야기다.

    `icon` 을 주면 이름 오른쪽에 아이콘 칸, `set_hue` 로 카드가 그 색으로 옅게 물든다
    (홈 타일과 같은 QSS `[hue=...]`). 값 옆의 알약(`set_chips`)은 값을 거드는 짧은 말 -
    상태 하나, 늘어난/줄어든 계정 수 같은 것.
    """

    def __init__(self, label: str = "", parent=None, icon: str = "", hue: str = ""):
        super().__init__(parent)
        self.setObjectName("card")
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 14, 10)
        box.setSpacing(1)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.label = QLabel(label)
        self.label.setObjectName("statLabel")
        head.addWidget(self.label, 1)
        self._icon = icon
        self.icon_tile = None
        if icon:
            # shell 이 이 모듈을 가져온다 - 거꾸로는 쓸 때 가져온다 (돌림 가져오기).
            from .shell import IconTile

            self.icon_tile = IconTile(icon, hue or "home", 24)
            head.addWidget(self.icon_tile, 0, Qt.AlignTop)
        box.addLayout(head)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.value = QLabel("-")
        self.value.setObjectName("statValue")
        row.addWidget(self.value, 0, Qt.AlignVCenter)
        # 알약은 남는 폭만 쓴다 - 모자라면 뒤의 것부터 숨긴다 (`_fit_chips`). 알약이 카드를
        # 넓히면 카드 넷의 폭이 들쭉날쭉해지고 창 최소 폭이 커졌다.
        self.chip_box = QWidget()
        self.chip_box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.chips = QHBoxLayout(self.chip_box)
        self.chips.setContentsMargins(0, 0, 0, 0)
        self.chips.setSpacing(4)
        self.chip_box.installEventFilter(self)
        row.addWidget(self.chip_box, 1)
        box.addLayout(row)

        self.detail = QLabel("")
        self.detail.setObjectName("caption")
        self.detail.setWordWrap(True)
        box.addWidget(self.detail)
        self.set_hue(hue)

    def set_label(self, text: str) -> None:
        self.label.setText(text)

    def set_hue(self, name: str) -> None:
        """물들 색 - 구역 이름(`scan`)이나 등급 알약 이름(`tier_alert`). 빈 글이면 물들지 않는다."""

        if self.property("hue") != name:
            self.setProperty("hue", name)
            self.style().unpolish(self)
            self.style().polish(self)
        if self.icon_tile is not None and name:
            self.icon_tile.set_icon(self._icon, name)

    def set_icon(self, icon: str) -> None:
        self._icon = icon
        if self.icon_tile is not None:
            self.icon_tile.set_icon(icon)

    def set_chips(self, chips) -> None:
        """`[(글, 알약 종류[, 툴팁]), ...]` - 지난 것은 지운다."""

        clear_layout(self.chips)
        for chip_spec in chips:
            chip = Chip(chip_spec[0], chip_spec[1])
            if len(chip_spec) > 2:
                chip.setToolTip(chip_spec[2])
            self.chips.addWidget(chip, 0, Qt.AlignVCenter)
        self.chips.addStretch(1)
        self._fit_chips()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt 규약
        if watched is self.chip_box and event.type() == QEvent.Resize:
            self._fit_chips()
        return super().eventFilter(watched, event)

    def _fit_chips(self) -> None:
        """남는 폭에 드는 알약만 보인다 - 앞에서부터, 하나가 안 들면 그 뒤는 모두 숨긴다."""

        room = self.chip_box.width()
        used = 0
        hidden = False
        for index in range(self.chips.count()):
            chip = self.chips.itemAt(index).widget()
            if chip is None:
                continue
            need = chip.sizeHint().width() + (self.chips.spacing() if used else 0)
            fits = room >= 0 and used + need <= room
            chip.setVisible(fits)
            if fits:
                used += need
            else:
                room = -1
                hidden = True
        # 숨은 것이 있으면 알약 자리에 마우스를 두면 전부 보인다.
        self.chip_box.setToolTip("  ·  ".join(self.chip_texts()) if hidden else "")

    def chip_texts(self) -> list:
        return [
            self.chips.itemAt(index).widget().text()
            for index in range(self.chips.count())
            if self.chips.itemAt(index).widget() is not None
        ]

    def show_value(self, value: str, detail: str = "", color: Optional[str] = None):
        """값과 그 밑의 한 줄을 세운다. `color` 를 주면 값만 물들인다.

        설명까지 같이 물들이면 카드 전체가 경고처럼 보여서, 정작 급한 카드와
        구분이 안 된다."""

        self.value.setText(value if value else "-")
        self.detail.setText(detail)
        self.value.setStyleSheet(f"color: {color};" if color else "")
