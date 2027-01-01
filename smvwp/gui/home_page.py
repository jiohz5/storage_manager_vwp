"""홈 쪽 하나 - 타일 넷, 계정 표, 오른쪽 카드 셋을 놓고 폭을 나눈다.

위에서부터 묻는 순서대로 (2026-11 개편). 실기에서 "어디까지 스캔되고 스토리지가 어떤 상황인지 판단이 힘들다" 고
했다: 타일 넷(가장 찬 곳, 손볼 계정, 상세 스캔 한 바퀴, 지난 스캔 대비) - 계정 표 - 오른쪽에 무엇부터 할까 ·
용량 변화 · 오늘 밤 상세 스캔. 그리는 것은 저마다의 파일이다 (`home_tiles` · `home_table` · `home_cards`).
"""

from __future__ import annotations

from ..qt.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from . import theme
from .home_cards import HomeColumn
from .home_table import VIEW_ATTENTION, AccountList
from .home_tiles import ATTENTION, HomeTiles


class HomePage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(theme.GAP_SECTION)
        self.tiles = HomeTiles()
        box.addWidget(self.tiles)
        columns = QHBoxLayout()
        columns.setSpacing(theme.GAP_SECTION)
        self.accounts = AccountList()
        columns.addWidget(self.accounts, 1)
        self.column = HomeColumn()
        columns.addWidget(self.column)
        box.addLayout(columns, 1)
        # '손볼 계정' 은 아래 표가 그 계정만 - 나머지 타일이 어디로 가는지는 창이 정한다.
        self.tiles.chosen.connect(self._on_tile)

    def show_home(self, home) -> None:
        """손에 든 값 한 벌(`home_summary.Home`)로 계정 표를. 계정이 하나도 없으면 오른쪽 카드를 걷는다 -
        '할 일 없음' 이 아니라 아직 볼 것이 없는 것이다."""

        self.column.setVisible(bool(home.config.accounts))
        self.accounts.show_home(home)

    def _on_tile(self, key: str) -> None:
        if key == ATTENTION:
            self.accounts.set_view(VIEW_ATTENTION)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().resizeEvent(event)
        self.column.setFixedWidth(HomeColumn.width_for(self.width()))
