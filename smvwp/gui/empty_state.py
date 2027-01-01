"""보여 줄 것이 없을 때의 자리 - 아이콘, 한 줄, 까닭, (있으면) 다음에 할 일 단추.

빈 표나 흰 바탕만 두면 고장인지, 아직 안 모은 것인지, 정말 없는 것인지 읽히지 않는다. 계정이 하나도 없는 창은
'상세 스캔 100% · 이번 바퀴를 다 돌았습니다' 라고까지 말했다 (2027-01 화면 점검).

- `EmptyState`: 자리 하나를 통째로 (홈의 계정 목록, 상세 스캔, 대화상자의 결과 칸).
- `TableNote`: 줄이 없는 표의 한가운데에 한두 줄 (표의 머리글은 그대로 보인다).
"""

from __future__ import annotations

from ..qt.QtCore import QEvent, Qt, pyqtSignal
from ..qt.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTableWidget, QVBoxLayout, QWidget

from . import shell


class EmptyState(QWidget):
    """`action` 은 단추를 눌렀을 때. 글은 `say` 로 - 단추 글이 비면 단추를 두지 않는다."""

    action = pyqtSignal()

    def __init__(self, icon: str = "info", hue: str = shell.HOME, parent=None):
        super().__init__(parent)
        self.setObjectName("emptyState")
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 24, 24, 24)
        box.setSpacing(8)
        box.addStretch(2)
        self.icon = shell.IconTile(icon, hue, 44)
        box.addWidget(self.icon, 0, Qt.AlignHCenter)
        self.title = QLabel()
        self.title.setObjectName("sectionTitle")
        self.title.setAlignment(Qt.AlignCenter)
        box.addSpacing(4)
        box.addWidget(self.title)
        self.hint = QLabel()
        self.hint.setObjectName("muted")
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setWordWrap(True)
        box.addWidget(self.hint)
        row = QHBoxLayout()
        row.addStretch(1)
        self.button = QPushButton()
        self.button.setObjectName("primary")
        self.button.clicked.connect(self.action)
        row.addWidget(self.button)
        row.addStretch(1)
        box.addSpacing(6)
        box.addLayout(row)
        box.addStretch(3)
        self.say("")

    def say_line(self, text: str) -> None:
        """'무엇이 없다 - 언제 생긴다' 한 줄 - 앞은 크게, 뒤는 그 아래에."""

        title, _dash, hint = text.partition(" - ")
        self.say(title, hint)

    def say(self, title: str, hint: str = "", button: str = "") -> None:
        self.title.setText(title)
        self.hint.setText(hint)
        self.hint.setVisible(bool(hint))
        self.button.setText(button)
        self.button.setVisible(bool(button))


class TableNote(QLabel):
    """줄이 없는 표의 한가운데에 까닭을 적는다 - 줄이 생기면 스스로 숨는다."""

    WIDTH = 460

    def __init__(self, table: QTableWidget):
        super().__init__(table.viewport())
        self._table = table
        self.setObjectName("muted")
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        table.viewport().installEventFilter(self)
        model = table.model()
        for changed in (model.rowsInserted, model.rowsRemoved, model.modelReset):
            changed.connect(self._place)
        self.hide()

    def say(self, text: str) -> None:
        self.setText(text)
        self._place()

    def _bare(self) -> bool:
        """보이는 줄이 하나도 없나 (거르기로 숨긴 줄은 없는 것이다)."""

        table = self._table
        return all(table.isRowHidden(row) for row in range(table.rowCount()))

    def _place(self, *_args) -> None:
        area = self._table.viewport().rect()
        shown = bool(self.text()) and self._bare()
        self.setVisible(shown)
        if shown:
            width = min(self.WIDTH, max(0, area.width() - 32))
            height = self.heightForWidth(width)
            # 한가운데보다 조금 위 - 눈이 먼저 가는 높이.
            self.setGeometry((area.width() - width) // 2, max(12, (area.height() - height) * 2 // 5), width, height)

    def eventFilter(self, _watched, event) -> bool:  # noqa: N802 - Qt 규약
        if event.type() == QEvent.Resize:
            self._place()
        return False
