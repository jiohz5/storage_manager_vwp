"""그리기(`paintEvent`) 안의 예외가 창을 죽이지 않게 (`safe_paint`).

2026-12-17 실기 (PySide6) - 지난밤 시간 막대의 눈금 셈이 AttributeError 를 냈다. 그것이 `paintEvent`
안이라 PySide6 는 'Error calling Python override of QWidget::paintEvent()' 를 찍고 넘어갔는데, 예외의
트레이스백이 그리던 프레임을 쥐어 열린 QPainter 가 닫히지 않았고, 위젯을 지울 때 'QPaintDevice: Cannot
destroy paint device that is being painted' 뒤 세그폴트로 창이 꺼졌다. PyQt5 는 같은 예외에 qFatal 로
프로세스를 끝낸다. 어느 쪽이든 막대 하나의 잘못이 창 전체를 죽였다.

덮개는 예외를 잡아 그리던 프레임의 열린 painter 를 닫고, 위젯 종류 · 자리마다 **한 번만** 오류로 남긴다
(초에 수십 번 그린다 - 남길 때마다 남기면 기록이 넘친다). 오류 기록은 `[SM E-…]` 코드로 터미널에도 뜬다.
모든 `paintEvent` 가 이것을 쓴다 (`tests/test_safe_paint.py` 가 지킨다).
"""

from __future__ import annotations

import functools
import logging
from typing import Set, Tuple

from ..qt.QtGui import QPainter

logger = logging.getLogger(__name__)

# 남긴 것 `(위젯 종류, 예외 종류, 자리)` - 같은 것은 다시 남기지 않는다.
_reported: Set[Tuple[str, str, str]] = set()


def _close_painters(traceback) -> None:
    """트레이스백의 프레임마다 열린 QPainter 를 닫는다."""

    while traceback is not None:
        for value in list(traceback.tb_frame.f_locals.values()):
            if isinstance(value, QPainter):
                try:
                    if value.isActive():
                        value.end()
                except RuntimeError:  # pragma: no cover - 이미 지워진 painter
                    pass
        traceback = traceback.tb_next


def _site(traceback) -> str:
    last = None
    while traceback is not None:
        last = traceback
        traceback = traceback.tb_next
    if last is None:  # pragma: no cover - 트레이스백 없는 예외
        return ""
    return f"{last.tb_frame.f_code.co_filename}:{last.tb_lineno}"


def safe_paint(method):
    """`paintEvent` 덮개 - 예외는 잡아 painter 를 닫고 한 번만 남긴다."""

    @functools.wraps(method)
    def paint_event(self, event):
        try:
            method(self, event)
        except Exception as exc:
            traceback = exc.__traceback__
            _close_painters(traceback)
            key = (type(self).__name__, type(exc).__name__, _site(traceback))
            if key not in _reported:
                _reported.add(key)
                logger.error("그리기 오류 - %s (그 위젯만 덜 그려지고 창은 그대로)", key[0], exc_info=exc)
            del traceback, exc

    return paint_event
