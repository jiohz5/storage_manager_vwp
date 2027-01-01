"""창 위에 뜨는 것(대화상자 · 메뉴)을 띄우고, 닫히면 치우는 한 길.

본 창을 부모로 둔 대화상자는 닫아도 지워지지 않는다 - 부모가 살아 있는 동안 숨은 채 남는다. 2027-01-02 에 재 보니
계정 관리를 한 번 여닫을 때마다 위젯이 227개, 서버 부하 142개, 보고서 84개씩 쌓였다. 이 창은 며칠씩 켜 두고, 밝게 ·
어둡게나 언어를 바꿀 때 Qt 는 숨은 것까지 모두 다시 입힌다 - 쓸수록 무거워진다.

부르는 쪽은 `dialog.exec()` 대신 `dialogs.run(dialog)` 를 쓴다 (`tests/test_dialogs.py` 가 지킨다). 닫힌 바로 뒤에는
고른 것을 그대로 꺼낼 수 있다 - 지우는 것은 조금 뒤다.
"""

from __future__ import annotations

from ..qt.QtCore import QTimer
from ..qt.QtWidgets import QWidget
from ..scheduler import ThreadWorker

# 닫고 이만큼 뒤에 지운다 (부른 쪽이 고른 것을 꺼내 간다). 창의 작업 스레드가 아직 돌면 그만큼씩 더 기다린다.
LINGER_MS = 500


def run(dialog) -> int:
    """대화상자를 띄우고 (모달) 답을 준다. 닫히면 조금 뒤에 지운다."""

    try:
        return dialog.exec()
    finally:
        dismiss(dialog)


def pop_up(menu, at):
    """메뉴를 띄우고 고른 것을 준다. 고른 뒤에 지운다."""

    try:
        return menu.exec(at)
    finally:
        dismiss(menu)


def dismiss(widget, linger: bool = True) -> None:
    """닫은 창을 놓는다. 읽는 스레드가 아직 돌면 끝난 뒤에. `linger` 가 거짓이면 꺼내 갈 것이 없는 쪽이다 (창 안에 쌓인
    쪽) - 읽는 것이 없으면 기다리지 않고 지운다.

    스레드가 결과 신호를 보내는 순간에 받는 쪽을 지우면 죽을 수 있다 (`scheduler.emit_safely` 가 막는 것은 이미
    지워진 뒤의 일이다). 그래서 일이 끝났는지가 아니라 결과가 나갔는지를 본다 - 나간 결과는 지우기보다 먼저 줄을 섰으니
    먼저 닿는다. 타이머는 그 창의 것이라, 본 창이 먼저 닫히면 함께 사라진다."""

    if not isinstance(widget, QWidget):      # 시험이 갈아 끼운 것
        return

    def settled() -> bool:
        return all(worker.is_settled() for worker in widget.findChildren(ThreadWorker))

    if not linger and settled():
        widget.deleteLater()
        return
    timer = QTimer(widget)
    timer.setInterval(LINGER_MS)

    def look() -> None:
        if settled():
            timer.stop()
            widget.deleteLater()

    timer.timeout.connect(look)
    timer.start()
