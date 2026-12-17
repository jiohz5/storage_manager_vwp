"""상세 스캔 현황을 그리는 작은 위젯들 - 알약, 칸 막대, 밤 시간 막대, 이레 일정.

숫자는 `smvwp.scan_overview` 가 내고, 여기는 그리기만 한다. 색은 `theme` 의
SCAN_* / NIGHT_SLOTS / CHIPS 를 쓴다 - 등급 색과 섞이지 않는 파랑·회색 계열이다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional, Sequence, Tuple

from ..qt.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from ..qt.QtGui import QColor, QPainter, QPen
from ..qt.QtWidgets import QLabel, QSizePolicy, QToolTip, QWidget

from .. import tiers
from . import theme
from .paint_guard import safe_paint


class Chip(QLabel):
    """상태 알약 - 글자와 색을 함께 쓴다 (색만으로 상태를 말하지 않는다)."""

    def __init__(self, text: str = "", kind: str = "soft", parent=None):
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignCenter)
        self.set_kind(kind)

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        background, foreground = theme.CHIPS.get(kind, theme.CHIPS["soft"])
        border = f"1px dashed {theme.TEXT_FAINT}" if kind == "unseen" else f"1px solid {background}"
        self.setStyleSheet(
            f"background: {background}; color: {foreground}; border: {border}; "
            f"border-radius: 10px; padding: 2px 9px; font-weight: bold; "
            f"font-size: {theme.FONT_CAPTION}px;"
        )


class SegmentBar(QWidget):
    """칸 여럿을 한 줄에 - 칸마다 폭(무게)과 채운 비율.

    '모든 계정 한 바퀴' 는 계정마다 한 칸이고 폭은 디렉터리 수다. 하는 중인 계정은
    잰 만큼만 채운다. 칸 위에 마우스를 두면 그 칸의 설명(계정 이름 등)이 뜬다."""

    GAP = 3

    def __init__(self, height: int = 26, parent=None):
        super().__init__(parent)
        self._height = height
        self._segments: List[Tuple[float, float, str, str, str]] = []
        self.setMouseTracking(True)
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet("background: transparent;")

    def sizeHint(self) -> QSize:
        return QSize(400, self._height)

    def set_segments(self, segments: Sequence[Tuple[float, float, str, str, str]]) -> None:
        """`(무게, 채운 비율 0~1, 채운 색, 빈 칸 색, 설명)` 들."""

        self._segments = [segment for segment in segments if segment[0] > 0]
        self.update()

    def segments(self) -> List[Tuple[float, float, str, str, str]]:
        return list(self._segments)

    def _rects(self) -> List[QRectF]:
        total = sum(segment[0] for segment in self._segments)
        if not total:
            return []
        usable = max(0.0, self.width() - self.GAP * (len(self._segments) - 1))
        rects, left = [], 0.0
        for weight, *_rest in self._segments:
            width = max(3.0, usable * weight / total)
            rects.append(QRectF(left, 0, width, self._height))
            left += width + self.GAP
        return rects

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        for rect, (_weight, fraction, color, track, _tip) in zip(self._rects(), self._segments):
            painter.setBrush(QColor(track))
            painter.drawRoundedRect(rect, 4, 4)
            if fraction > 0:
                filled = QRectF(rect.left(), rect.top(), rect.width() * min(1.0, fraction), rect.height())
                painter.setBrush(QColor(color))
                painter.drawRoundedRect(filled, 4, 4)
        painter.end()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        for rect, segment in zip(self._rects(), self._segments):
            if rect.contains(event.pos()):
                QToolTip.showText(event.globalPos(), segment[4], self)
                return
        QToolTip.hideText()


# 눈금 글자 사이 최소 간격 (px) 과 고를 수 있는 간격 (시간).
TICK_MIN_GAP = 26
TICK_STEPS = (2, 4, 6, 12, 24)


def hour_ticks(axis, width: float, to_x) -> List[Tuple[float, str]]:
    """시간 막대의 눈금 `(x, 글)` 들 - 폭에 맞춰 두 시간, 네 시간, ... 하루마다.

    주말 이어 돌기면 한 '밤' 이 56시간이라 두 시간마다 찍으면 글자가 겹쳤다. `axis` 는
    `(시작, 끝)` 또는 None, `to_x` 는 시각 -> x."""

    if axis is None:
        return []
    start, end = axis
    hours = (end - start).total_seconds() / 3600
    if hours <= 0:
        return []
    per_hour = width / hours
    step = next((s for s in TICK_STEPS if s * per_hour >= TICK_MIN_GAP), TICK_STEPS[-1])
    tick = start.replace(minute=0, second=0, microsecond=0)
    if tick < start:
        tick += timedelta(hours=1)
    while tick.hour % step:
        tick += timedelta(hours=1)
    result = []
    while tick <= end:
        result.append((to_x(tick), f"{tick.hour:02d}"))
        tick += timedelta(hours=step)
    return result


class TimelineBar(QWidget):
    """한 밤(예: 22시~06시) 위에 구간들을 칠한다. 아래에 두 시간마다 눈금 글자.

    밤 일정(계정마다 언제부터 언제까지)과 지난 밤들(실행이 언제부터 언제까지
    돌았나)이 같은 축을 쓴다 - 둘을 나란히 놓고 견줄 수 있게."""

    def __init__(self, bar_height: int = 18, show_axis: bool = True, parent=None):
        super().__init__(parent)
        self._bar_height = bar_height
        self._show_axis = show_axis
        self._axis: Optional[Tuple[datetime, datetime]] = None
        self._spans: List[Tuple[datetime, datetime, str]] = []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(bar_height + (16 if show_axis else 0))
        self.setStyleSheet("background: transparent;")

    def sizeHint(self) -> QSize:
        return QSize(260, self.height())

    def set_timeline(self, axis_start: datetime, axis_end: datetime,
                     spans: Sequence[Tuple[datetime, datetime, str]]) -> None:
        self._axis = (axis_start, axis_end)
        self._spans = list(spans)
        self.update()

    def spans(self) -> List[Tuple[datetime, datetime, str]]:
        return list(self._spans)

    def _x(self, moment: datetime) -> float:
        start, end = self._axis
        total = (end - start).total_seconds() or 1.0
        ratio = (moment - start).total_seconds() / total
        return max(0.0, min(1.0, ratio)) * self.width()

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawRoundedRect(QRectF(0, 0, self.width(), self._bar_height), 5, 5)
        if self._axis is not None:
            for start, end, color in self._spans:
                left, right = self._x(start), self._x(end)
                if right - left < 1:
                    continue
                painter.setBrush(QColor(color))
                painter.drawRoundedRect(QRectF(left, 0, right - left - 1.5, self._bar_height), 4, 4)
            if self._show_axis:
                self._paint_axis(painter)
        painter.end()

    TICK_MIN_GAP = TICK_MIN_GAP
    TICK_STEPS = TICK_STEPS
    LABEL_WIDTH = 20

    def ticks(self) -> List[Tuple[float, str]]:
        """눈금 `(x, 글)` 들 (`hour_ticks`)."""

        return hour_ticks(self._axis, self.width(), self._x)

    def _paint_axis(self, painter: QPainter) -> None:
        painter.setPen(QPen(QColor(theme.TEXT_MUTED)))
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        top = self._bar_height + 2
        width = self.LABEL_WIDTH
        for x, label in self.ticks():
            left = min(max(0.0, x - width / 2), self.width() - width)
            painter.drawText(QRectF(left, top, width, 14), Qt.AlignCenter, label)


class RunTimeline(QWidget):
    """지난밤 - 갈래(볼륨 묶음)마다 한 줄, 시간은 가로 (`night_story`, 요약 탭).

    칸 하나가 계정 하나 - 프로젝트는 파랑, 백업은 청록 (계정관리 역할 알약과 같은 색). 칸 오른쪽 끝의 띠가
    결과 (`MARKS`) - 끝냄 · 다음에 이음 · 도는 중 · 못 읽은 곳 있음 · 오류. 축 위의 빨간 눈금은 부하
    안전장치가 멈춘 때. 칸에 마우스를 두면 설명, 누르면 `chosen(계정 id)`.

    items: `(갈래, 시작, 끝, 백업인가, 결과 표시, 이름, 설명, 계정 id)` - 시각은 현지 시각."""

    chosen = pyqtSignal(str)
    LANE = 22
    AXIS = 16
    GAP = 3
    MARK = 4
    MARKS = ("done", "carry", "running", "warn", "bad")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._axis: Optional[Tuple[datetime, datetime]] = None
        self._lanes = 1
        self._items: List[tuple] = []
        self._holds: List[datetime] = []
        self._hover = -1
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet("background: transparent;")
        self.setFixedHeight(self.LANE + self.AXIS + 2)

    def sizeHint(self) -> QSize:
        return QSize(420, self.height())

    def set_story(self, axis_start: datetime, axis_end: datetime, lanes: int, items, holds=()) -> None:
        self._axis = (axis_start, axis_end) if axis_end > axis_start else (axis_start, axis_start + timedelta(minutes=1))
        self._lanes = max(1, int(lanes))
        self._items = list(items)
        self._holds = list(holds)
        self._hover = -1
        self.setFixedHeight(self._lanes * self.LANE + self.AXIS + 2)
        self.update()

    def items(self) -> List[tuple]:
        return list(self._items)

    def holds(self) -> List[datetime]:
        return list(self._holds)

    def _x(self, moment: datetime) -> float:
        start, end = self._axis
        total = (end - start).total_seconds() or 1.0
        return max(0.0, min(1.0, (moment - start).total_seconds() / total)) * self.width()

    def rect_of(self, index: int) -> QRectF:
        lane, start, end = self._items[index][:3]
        left = self._x(start)
        right = max(left + 3.0, self._x(end))
        top = lane * self.LANE + 2
        return QRectF(left, top, right - left - 1, self.LANE - 4)

    def _mark_color(self, mark: str) -> str:
        return {
            "done": theme.GOOD_TEXT, "carry": theme.SCAN_DOING, "running": theme.ACCENT,
            "warn": theme.TIER_TEXT[tiers.ALERT], "bad": theme.DANGER,
        }.get(mark, theme.TEXT_MUTED)

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        for lane in range(self._lanes):
            if lane % 2:
                painter.setBrush(QColor(theme.SURFACE_SUNKEN))
                painter.drawRect(QRectF(0, lane * self.LANE, self.width(), self.LANE))
        if self._axis is not None:
            font = painter.font()
            font.setPixelSize(11)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            for index, item in enumerate(self._items):
                backup, mark, name = item[3], item[4], item[5]
                rect = self.rect_of(index)
                fill, text, border = ((theme.RUN_BG, theme.RUN_TEXT, theme.RUN_BORDER) if backup
                                      else (theme.OPEN_BG, theme.OPEN_TEXT, theme.OPEN_BORDER))
                painter.setBrush(QColor(fill))
                painter.setPen(QPen(QColor(theme.ACCENT if index == self._hover else border),
                                    2 if index == self._hover else 1))
                painter.drawRoundedRect(rect, 4, 4)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(self._mark_color(mark)))
                painter.drawRoundedRect(
                    QRectF(rect.right() - self.MARK, rect.top() + 1, self.MARK, rect.height() - 2), 2, 2)
                room = rect.width() - self.MARK - 8
                if room > 18:
                    painter.setPen(QColor(text))
                    painter.drawText(QRectF(rect.left() + 5, rect.top(), room, rect.height()),
                                     Qt.AlignLeft | Qt.AlignVCenter,
                                     metrics.elidedText(name, Qt.ElideRight, int(room)))
            bottom = self._lanes * self.LANE
            painter.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
            painter.drawLine(0, bottom, self.width(), bottom)
            painter.setPen(QPen(QColor(theme.DANGER), 2))
            for moment in self._holds:
                x = self._x(moment)
                painter.drawLine(int(x), bottom - 5, int(x), bottom + 3)
            painter.setPen(QPen(QColor(theme.TEXT_MUTED)))
            width = TimelineBar.LABEL_WIDTH
            for x, label in self.ticks():
                left = min(max(0.0, x - width / 2), self.width() - width)
                painter.drawText(QRectF(left, bottom + 2, width, 14), Qt.AlignCenter, label)
        painter.end()

    def ticks(self) -> List[Tuple[float, str]]:
        """눈금 - `TimelineBar` 와 같은 규칙 (`hour_ticks`).

        예전에는 `TimelineBar.ticks(self)` 를 빌려 썼는데 그 간격 값(`TICK_STEPS`)이 이 클래스에 없어
        그릴 때마다 AttributeError 였다 - PySide6 실기에서 창이 세그폴트로 꺼졌다 (2026-12-17)."""

        return hour_ticks(self._axis, self.width(), self._x)

    def _item_at(self, pos) -> int:
        for index in range(len(self._items)):
            if self.rect_of(index).contains(pos.x(), pos.y()):
                return index
        return -1

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        index = self._item_at(event.pos())
        if index != self._hover:
            self._hover = index
            self.setCursor(Qt.PointingHandCursor if index >= 0 else Qt.ArrowCursor)
            self.update()
        if index >= 0 and self._items[index][6]:
            QToolTip.showText(event.globalPos(), self._items[index][6], self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        self._hover = -1
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        index = self._item_at(event.pos())
        if event.button() == Qt.LeftButton and index >= 0 and self._items[index][7]:
            self.chosen.emit(self._items[index][7])
        super().mouseReleaseEvent(event)


class WeekPlan(QWidget):
    """이레의 스캔 일정 - 날마다 한 줄, 0~24시 막대 위에 구간 (`scan_plan.plan_week`).

    바탕은 `TimelineBar` 와 같은 `theme.BORDER`. 왼쪽에 날 글 (오늘은 굵게, 쉬는 날은 강조색),
    오늘 줄에는 지금 자리에 세로 선, 아래에 0·6·12·18·24시 눈금. 구간 위에 마우스를 두면 그
    구간의 날 · 시각 · 뜻 (`tip_of`)."""

    ROW = 14
    GAP = 7
    LABEL = 84
    AXIS = 16

    def __init__(self, color_of=None, parent=None):
        super().__init__(parent)
        self.setObjectName("weekPlan")
        self.setStyleSheet("QWidget#weekPlan { background: transparent; }")
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        # 종류 -> 색. 그릴 때마다 묻는다 - 어두운 화면으로 바꿔도 따라가게.
        self._color_of = color_of or (lambda kind: theme.ACCENT)
        self._rows: List[Tuple[str, list, bool, bool]] = []
        self._now: Optional[float] = None
        self._tip = None
        self.setFixedHeight(self._height())

    def _height(self) -> int:
        rows = max(1, len(self._rows))
        return rows * (self.ROW + self.GAP) - self.GAP + self.AXIS + 4

    def sizeHint(self) -> QSize:
        return QSize(480, self._height())

    def set_plan(self, rows, now_hours: Optional[float] = None, tip=None) -> None:
        """`rows` = `[(날 글, [(시작 시, 끝 시, 종류)], 오늘인가, 쉬는 날인가)]`. `tip(날 글, 시작,
        끝, 종류)` 이 구간 툴팁 글을 낸다."""

        self._rows = list(rows)
        self._now = now_hours
        self._tip = tip
        self.setFixedHeight(self._height())
        self.update()

    def rows(self):
        return list(self._rows)

    def _bar_width(self) -> float:
        return max(1.0, self.width() - self.LABEL)

    def _x(self, hours: float) -> float:
        return self.LABEL + self._bar_width() * max(0.0, min(24.0, hours)) / 24.0

    def tip_of(self, row: int, hours: float) -> str:
        if not 0 <= row < len(self._rows) or self._tip is None:
            return ""
        label, spans, _today, _off = self._rows[row]
        for start, end, kind in spans:
            if start <= hours < end:
                return self._tip(label, start, end, kind)
        return ""

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = painter.font()
        font.setPixelSize(theme.FONT_CAPTION)
        width = self._bar_width()
        now_row = None
        for index, (label, spans, today, off) in enumerate(self._rows):
            top = index * (self.ROW + self.GAP)
            font.setBold(today)
            painter.setFont(font)
            painter.setPen(QColor(theme.TEXT if today else (theme.ACCENT if off else theme.TEXT_MUTED)))
            painter.drawText(QRectF(0, top - 4, self.LABEL - 10, self.ROW + 8),
                             int(Qt.AlignVCenter | Qt.AlignLeft), label)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme.BORDER))
            painter.drawRoundedRect(QRectF(self.LABEL, top, width, self.ROW), 4, 4)
            for start, end, kind in spans:
                left, right = self._x(start), self._x(end)
                if right - left < 1:
                    continue
                painter.setBrush(QColor(self._color_of(kind)))
                painter.drawRoundedRect(QRectF(left, top, right - left, self.ROW), 4, 4)
            if today:
                now_row = top
        if self._now is not None and now_row is not None:
            x = self._x(self._now)
            painter.setPen(QPen(QColor(theme.TEXT), 2))
            painter.drawLine(QPointF(x, now_row - 3), QPointF(x, now_row + self.ROW + 3))
        painter.setPen(QPen(QColor(theme.TEXT_MUTED)))
        font.setBold(False)
        font.setPixelSize(11)
        painter.setFont(font)
        axis_top = len(self._rows) * (self.ROW + self.GAP) - self.GAP + 3
        for hour in (0, 6, 12, 18, 24):
            x = self._x(hour)
            left = min(max(self.LABEL, x - 10), self.width() - 20)
            painter.drawText(QRectF(left, axis_top, 20, 14), int(Qt.AlignCenter), f"{hour:02d}")
        painter.end()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        row = int(event.pos().y() // (self.ROW + self.GAP))
        hours = (event.pos().x() - self.LABEL) / self._bar_width() * 24.0
        text = self.tip_of(row, hours) if event.pos().x() >= self.LABEL else ""
        if text:
            QToolTip.showText(event.globalPos(), text, self)
        else:
            QToolTip.hideText()


class ProgressLine(QWidget):
    """글자 없는 가는 진행 막대 - 남는 폭만큼 늘고, 자리가 없으면 0 까지 줄어 사라진다.

    홈 표 '상세 스캔' 칸에서 알약과 옆 글 뒤의 남는 폭을 채운다 (넓은 화면에서 칸이 비어
    보이지 않게). 숫자는 알약이 말한다."""

    def __init__(self, fraction: float, color: str, tip: str = "", parent=None):
        super().__init__(parent)
        self.fraction = max(0.0, min(1.0, fraction))
        self._color = color
        self.setToolTip(tip)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(26)
        self.setStyleSheet("background: transparent;")

    def sizeHint(self) -> QSize:
        return QSize(0, 26)

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        width = self.width()
        if width < 24:
            return   # 너무 좁으면 그리지 않는다 - 점 하나는 읽히지 않는다
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        top = (self.height() - 6) / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawRoundedRect(QRectF(0, top, width, 6), 3, 3)
        if self.fraction > 0:
            painter.setBrush(QColor(self._color))
            painter.drawRoundedRect(QRectF(0, top, max(6.0, width * self.fraction), 6), 3, 3)


class MiniBar(QWidget):
    """칸 하나짜리 진행 막대 + 오른쪽 글자 (표 칸에 넣는다)."""

    TEXT_WIDTH = 70

    def __init__(self, fraction: float, color: str, text: str, parent=None):
        super().__init__(parent)
        self.fraction = max(0.0, min(1.0, fraction))
        self._color = color
        self.text = text
        self.setMinimumWidth(self.TEXT_WIDTH + 80)
        self.setStyleSheet("background: transparent;")

    def sizeHint(self) -> QSize:
        return QSize(self.TEXT_WIDTH + 140, 26)

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        track_width = max(0, self.width() - self.TEXT_WIDTH - 10)
        top = (self.height() - 8) / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawRoundedRect(QRectF(0, top, track_width, 8), 4, 4)
        if self.fraction > 0:
            painter.setBrush(QColor(self._color))
            painter.drawRoundedRect(QRectF(0, top, max(8.0, track_width * self.fraction), 8), 4, 4)
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(
            QRectF(track_width + 8, 0, self.TEXT_WIDTH, self.height()),
            Qt.AlignRight | Qt.AlignVCenter, self.text,
        )
        painter.end()


class Swatch(QWidget):
    """범례의 작은 색 네모. `color` 는 색이나, 그릴 때 색을 돌려주는 함수 -
    범례는 한 번 만들고 오래 남으므로, 화면 색을 바꿨을 때 따라 바뀌려면 함수를 준다."""

    def __init__(self, color, size: int = 10, parent=None):
        super().__init__(parent)
        self._color = color
        self.setFixedSize(size, size)
        self.setStyleSheet("background: transparent;")

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._color() if callable(self._color) else self._color))
        painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 2, 2)
        painter.end()


class FitBar(QWidget):
    """하루에 한 바퀴의 몇 % - 몫(밤 · 낮)을 이어 칠하고, 꼭 한 바퀴(100%) 자리에 세로 금.

    한 바퀴를 넘으면 막대가 금 너머로 가고, 모자라면 금 앞에서 멈춘다 - 글자를 읽지 않아도
    '되나 안 되나' 가 보인다 (`daily_pass`)."""

    HEIGHT = 18

    def __init__(self, parent=None):
        super().__init__(parent)
        self.parts: List[Tuple[float, str]] = []
        self.setFixedHeight(self.HEIGHT)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet("background: transparent;")

    def set_parts(self, parts: Sequence[Tuple[float, str]], tip: str = "") -> None:
        """`[(한 바퀴의 몇, 색)]`."""

        self.parts = [(max(0.0, fraction), color) for fraction, color in parts]
        self.setToolTip(tip)
        self.update()

    @property
    def scale(self) -> float:
        """막대 끝이 한 바퀴의 몇인가 - 한 바퀴보다 넉넉하게 (금이 끝에 붙지 않게)."""

        return max(1.25, sum(fraction for fraction, _color in self.parts) * 1.05)

    def marker_x(self) -> float:
        return self.width() / self.scale

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        width, height = self.width(), self.height()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        top = (height - 10) / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawRoundedRect(QRectF(0, top, width, 10), 5, 5)
        x = 0.0
        for fraction, color in self.parts:
            span = width * fraction / self.scale
            if span <= 0:
                continue
            painter.setBrush(QColor(color))
            painter.drawRect(QRectF(x, top, min(span, width - x), 10))
            x += span
        pen = QPen(QColor(theme.TEXT))
        pen.setWidthF(2.0)
        painter.setPen(pen)
        marker = self.marker_x()
        painter.drawLine(QPointF(marker, 0), QPointF(marker, height))
        painter.end()
