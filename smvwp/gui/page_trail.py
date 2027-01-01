"""큰 창 안에 쌓인 쪽 (계정 상세 -> 폴더 펼쳐 보기 ...) - `(쪽, 온 곳)` 차례대로.

예전에는 창 위에 창이 떴다 (2026-12-06 사용자 결정 '한 창 안에서 오가기'). 쌓고 치우는 것은 여기서, 화면 머리에
무엇이라고 적을지는 본 창이 정한다 (`changed`).
"""

from __future__ import annotations

from typing import List

from ..qt.QtCore import QObject, Qt, pyqtSignal
from . import dialogs


class PageTrail(QObject):
    changed = pyqtSignal()   # 쌓이거나 치워졌거나 지금 쪽의 이름이 바뀌었다

    def __init__(self, tabs, parent=None):
        super().__init__(parent)
        self._tabs = tabs
        self._trail: List[tuple] = []

    def __len__(self) -> int:
        return len(self._trail)

    def __contains__(self, page) -> bool:
        return any(item is page for item, _origin in self._trail)

    @property
    def root(self):
        """맨 처음 떠나온 곳 (홈이나 상세 스캔) - 쌓인 것이 없으면 None."""

        return self._trail[0][1] if self._trail else None

    def origin_of(self, page):
        return next((origin for item, origin in self._trail if item is page), None)

    def push(self, page) -> None:
        """대화상자를 큰 창 안의 쪽으로 연다 - 창 위에 창을 쌓지 않는다.

        화면 머리에 온 곳 이름(누르면 돌아감)과 '뒤로'. 쪽의 '닫기' 는 숨기고, 쪽이 스스로
        닫히면(Esc · `finished`) 뒤로 간 것과 같다. 옆 메뉴로 다른 곳에 가면 쌓인 쪽은 모두
        치운다 (`leave_if_outside`)."""

        page.setWindowFlags(Qt.Widget)
        page.use_as_page()
        self._trail.append((page, self._tabs.currentWidget()))
        page.finished.connect(lambda _result, page=page: self.close(page))
        page.windowTitleChanged.connect(lambda _title, page=page: self._on_title(page))
        self._tabs.addTab(page, "")
        self._tabs.setCurrentWidget(page)
        self.changed.emit()

    def back(self) -> None:
        """맨 위 쪽을 치우고 온 곳으로."""

        if not self._trail:
            return
        page, origin = self._trail.pop()
        self._tabs.setCurrentWidget(origin)
        self._drop(page)
        self.changed.emit()

    def close(self, page) -> None:
        """쪽이 스스로 닫혔다 (Esc, 상세 스캔으로 가기) - 그 쪽까지 뒤로, 이미 치웠으면 그만."""

        while page in self:
            self.back()

    def close_all(self) -> None:
        """맨 처음 떠나온 곳으로 돌아간다."""

        while self._trail:
            self.back()

    def leave_if_outside(self) -> None:
        """쌓인 쪽 밖(홈 · 상세 스캔)으로 옮겨 왔으면 쌓인 쪽은 모두 치운다 - 옆 메뉴, 타일, '상세 스캔에서 보기' 어느
        길로 왔든."""

        if self._tabs.currentWidget() in self:
            return
        while self._trail:
            page, _origin = self._trail.pop()
            self._drop(page)

    def _drop(self, page) -> None:
        index = self._tabs.indexOf(page)
        if index >= 0:
            self._tabs.removeTab(index)
        page.hide()
        dialogs.dismiss(page, linger=False)   # 읽는 중이면 결과가 나간 뒤에 지운다

    def _on_title(self, page) -> None:
        if self._tabs.currentWidget() is page:
            self.changed.emit()
