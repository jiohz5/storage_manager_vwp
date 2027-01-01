"""옆으로 늘어선 단추 줄 - 자리가 모자라면 정한 차례로 글을 접고 아이콘만 남긴다.

글이 잘린 단추는 무엇인지 읽히지 않는다: 1280 폭 창의 영어 화면에서 'Choose accounts and scan now' 가 'accounts and scar' 였다
(2027-01 화면 점검). 같은 줄의 설명 글은 단추에 밀려 여섯 줄로 접혔다.
"""

from __future__ import annotations

from typing import List, Optional

from ..qt.QtCore import QEvent, QSize, Qt
from ..qt.QtGui import QIcon
from ..qt.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QStyle, QStyleOptionButton, QWidget

from . import icons, theme


class FoldingButton(QPushButton):
    """글을 접으면 아이콘만 남는 단추. `text()` 는 접혀 있어도 이름 그대로고, 접힌 동안은 툴팁이 이름부터 말한다."""

    FOLDED_WIDTH = 40

    def __init__(self, icon: str, text: str = "", always_icon: bool = False, parent=None):
        super().__init__(parent)
        self._icon_name, self._always_icon = icon, always_icon
        self._label, self._tip = text, ""
        self._folded = False
        self._show()

    def text(self) -> str:
        return self._label

    def setText(self, text: str) -> None:  # noqa: N802 - Qt 규약
        self._label = text or ""
        self._show()
        self.updateGeometry()      # 접혀 있으면 보이는 글은 그대로라 Qt 는 모른다

    def setToolTip(self, tip: str) -> None:  # noqa: N802 - Qt 규약
        self._tip = tip or ""
        self._show()

    def is_folded(self) -> bool:
        return self._folded

    def fold(self, folded: bool) -> None:
        if self._folded != folded:
            self._folded = folded
            self._show()

    def _show(self) -> None:
        folded = self._folded
        QPushButton.setText(self, "" if folded else self._label)
        self.setIcon(icons.icon(self._icon_name, theme.TEXT_MUTED) if folded or self._always_icon else QIcon())
        QPushButton.setToolTip(self, "\n\n".join(part for part in (self._label if folded else "", self._tip) if part))
        self.setAccessibleName(self._label)

    def full_width(self) -> int:
        """글을 다 보일 때의 폭 - 접혀 있어도 답한다 (`QPushButton::sizeHint` 와 같은 셈)."""

        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = self._label
        size = option.fontMetrics.size(Qt.TextShowMnemonic, self._label)
        if self._always_icon:
            size.setWidth(size.width() + self.iconSize().width() + 4)
        else:
            option.icon = QIcon()
        return self.style().sizeFromContents(QStyle.CT_PushButton, option, size, self).width()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 규약
        hint = super().sizeHint()
        return QSize(self.FOLDED_WIDTH, hint.height()) if self._folded else hint

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt 규약
        return self.sizeHint()

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange and getattr(self, "_icon_name", None):
            self._show()      # 밝은 화면 <-> 어두운 화면 - 아이콘의 잉크는 만들 때의 색이다


def _least(widget: QWidget) -> int:
    """그 위젯이 줄어들 수 있는 가장 좁은 폭 (`QLayout` 과 같은 셈 - `Ignored` 는 0 까지)."""

    if widget.sizePolicy().horizontalPolicy() == QSizePolicy.Ignored:
        return widget.minimumWidth()
    return max(widget.minimumSizeHint().width(), widget.minimumWidth())


class FoldRow(QWidget):
    """`FoldingButton` 과 다른 것들이 선 한 줄. `keep` 은 늘어나는 것(설명 글 등)에 늘 남겨 둘 폭.

    먼저 접히는 것은 `fold_first` 로 정한 차례, 정하지 않으면 오른쪽 것부터다. 다 접어도 모자라면 그때 잘린다."""

    def __init__(self, keep: int = 0, spacing: int = 6, parent=None):
        super().__init__(parent)
        self._keep = keep
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(spacing)
        self._first: List[FoldingButton] = []

    def addWidget(self, widget: QWidget, stretch: int = 0) -> None:  # noqa: N802 - QBoxLayout 과 같은 이름
        self._row.addWidget(widget, stretch)

    def insertWidget(self, index: int, widget: QWidget, stretch: int = 0) -> None:  # noqa: N802
        self._row.insertWidget(index, widget, stretch)

    def addStretch(self, stretch: int = 0) -> None:  # noqa: N802
        self._row.addStretch(stretch)

    def fold_first(self, *buttons: Optional[FoldingButton]) -> None:
        self._first = [button for button in buttons if button is not None]

    def _shown(self) -> List[tuple]:
        """`[(위젯, 늘어나는 몫), ...]` - 숨은 것과 빈 자리는 뺀다."""

        row = self._row
        found = [(row.itemAt(at).widget(), row.stretch(at)) for at in range(row.count())]
        return [(widget, stretch) for widget, stretch in found if widget is not None and not widget.isHidden()]

    def _order(self) -> List[FoldingButton]:
        """접는 차례."""

        here = [widget for widget, _stretch in self._shown() if isinstance(widget, FoldingButton)]
        first = [button for button in self._first if button in here]
        return first + [button for button in reversed(here) if button not in first]

    def refit(self) -> None:
        """지금 폭에 맞춰 접고 편다. 모두 편 폭에서 시작해 넘치는 만큼 차례로 접는다."""

        shown = self._shown()
        need = self._row.spacing() * max(0, len(shown) - 1)
        for widget, stretch in shown:
            if isinstance(widget, FoldingButton):
                need += widget.full_width()
            elif stretch:
                need += max(self._keep, _least(widget))
            else:
                need += max(widget.sizeHint().width(), widget.minimumWidth())
        for button in self._order():
            fold = need > self.width()
            if fold:
                need -= button.full_width() - button.FOLDED_WIDTH
            button.fold(fold)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt 규약
        """다 접었을 때의 폭 - 편 폭을 내면 창이 그보다 좁아지지 못한다."""

        shown = self._shown()
        width = self._row.spacing() * max(0, len(shown) - 1)
        for widget, _stretch in shown:
            width += widget.FOLDED_WIDTH if isinstance(widget, FoldingButton) else _least(widget)
        return QSize(width, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().resizeEvent(event)
        self.refit()

    def event(self, event) -> bool:
        done = super().event(event)
        if event.type() == QEvent.LayoutRequest and self.width() > 0:      # 단추 글이 바뀌었거나 숨었다 · 나타났다
            self.refit()
        return done
