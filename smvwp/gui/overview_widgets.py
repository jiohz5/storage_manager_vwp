"""상세 스캔 현황을 그리는 작은 위젯들 - 알약, 칸 막대, 밤 시간 막대, 이레 일정.

숫자는 `smvwp.scan_overview` 가 내고, 여기는 그리기만 한다. 색은 `theme` 의
SCAN_* / ACCOUNT_COLORS / CHIPS 를 쓴다 - 등급 색과 섞이지 않는 파랑·회색 계열이다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional, Sequence, Tuple

from ..qt.QtCore import QEvent, QPointF, QRectF, QSize, Qt, pyqtSignal
from ..qt.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from ..qt.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolTip, QWidget

from .. import formatting, tiers
from . import theme
from .paint_guard import safe_paint


def paint_fill(painter: QPainter, rect: QRectF, color: str, radius: float = 4.0,
               hatch: Optional[QRectF] = None) -> None:
    """계정 색으로 둥근 네모를 칠한다 - 빗금 계정(`theme.AccountColor.hatched`)이면 흰 빗금을 얹는다.
    `hatch` 를 주면 그 자리에만 (글자가 놓이는 곳은 비워 두게)."""

    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    painter.drawRoundedRect(rect, radius, radius)
    if not getattr(color, "hatched", False):
        return
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    painter.save()
    painter.setClipPath(clip)
    painter.fillRect(rect if hatch is None else hatch, QBrush(QColor(255, 255, 255, 200), Qt.BDiagPattern))
    painter.restore()


def swatch_mark(color: str, size: int = 16):
    """표의 이름 칸 앞에 놓을 색 네모 (`Qt.DecorationRole`) - 빗금 계정이면 빗금을 그린 그림, 아니면 색 그대로."""

    if not getattr(color, "hatched", False):
        return QColor(color)
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    paint_fill(painter, QRectF(0, 0, size, size), color, 2)
    painter.end()
    return pixmap


class Chip(QLabel):
    """상태 알약 - 글자와 색을 함께 쓴다 (색만으로 상태를 말하지 않는다).

    색은 **그릴 때** 테마에서 꺼낸다 (2027-01-02). 전에는 만들 때 스타일시트로 굳혀 두어, 어두운 화면으로
    바꾸면 화면마다 손으로 다시 입혀 준 알약만 바뀌고 빠뜨린 것은 밝은 색으로 남았다. 자리가 모자라면 양쪽이
    잘리는 대신 끝을 '…' 로 줄인다."""

    PAD_X, PAD_Y, RADIUS = 10, 3, 10.0

    def __init__(self, text: str = "", kind: str = "soft", parent=None):
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignCenter)
        self.set_kind(kind)

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.update()

    def _font(self) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(theme.FONT_CAPTION)
        font.setBold(True)
        return font

    def sizeHint(self) -> QSize:
        metrics = QFontMetrics(self._font())
        return QSize(metrics.horizontalAdvance(self.text()) + 2 * self.PAD_X,
                     metrics.height() + 2 * self.PAD_Y)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def event(self, event) -> bool:
        """줄어든 알약('…')에 마우스를 두면 온 글을 먼저 말한다."""

        if event.type() == QEvent.ToolTip and self.width() < self.sizeHint().width():
            QToolTip.showText(event.globalPos(), "\n".join(filter(None, (self.text(), self.toolTip()))), self)
            return True
        return super().event(event)

    @safe_paint
    def paintEvent(self, _event) -> None:
        background, foreground = theme.CHIPS.get(self.kind, theme.CHIPS["soft"])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        unseen = self.kind == "unseen"
        # 조용한 알약은 창 바탕과 색이 같아 테두리가 없으면 글자만 떠 보인다.
        edge = theme.TEXT_FAINT if unseen else theme.BORDER if self.kind == "soft" else background
        painter.setPen(QPen(QColor(edge), 1,
                            Qt.DashLine if unseen else Qt.SolidLine))
        painter.setBrush(QColor(background))
        radius = min(self.RADIUS, rect.height() / 2)
        painter.drawRoundedRect(rect, radius, radius)
        font = self._font()
        painter.setFont(font)
        painter.setPen(QColor(foreground))
        room = self.width() - self.PAD_X
        painter.drawText(self.rect(), Qt.AlignCenter,
                         QFontMetrics(font).elidedText(self.text(), Qt.ElideRight, room))


class ChipRow(QWidget):
    """알약 한 줄. 자리가 모자랄 때 할 일은 `spare` 로 고른다.

    - `"shrink"` - 저마다 조금씩 줄어든다 ('…'). 창의 최소 폭을 키우지 않는다.
    - `"drop"` - 뒤의 것부터 숨기고, 줄의 툴팁이 모두를 말한다 (좁은 숫자 카드).
    - `"keep"` - 줄이지 않는다. 그만큼의 폭을 달라고 한다 (옆으로 굴리는 부하 시험).

    전에는 숫자 카드 · 요약 띠 · 지금 줄 · 부하 시험이 저마다 만들어, 같은 알약이 좁을 때 어디는 잘리고 어디는
    창을 넓혔다 (2027-01-02)."""

    LEAST = 44
    SHRINK, DROP, KEEP = "shrink", "drop", "keep"

    def __init__(self, parent=None, spare: str = "shrink", spacing: int = 6):
        super().__init__(parent)
        self._spare = spare
        self.setSizePolicy(QSizePolicy.Preferred if spare == self.KEEP else QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(spacing)
        self._row.addStretch(1)
        self.chips: List[Chip] = []

    def texts(self) -> List[str]:
        return [chip.text() for chip in self.chips]

    def set_chips(self, specs: Sequence[Tuple[str, ...]]) -> None:
        """`(글, 알약 종류[, 툴팁])` 들. 있던 알약은 다시 쓴다 (몇 초마다 부른다). 없으면 줄이 사라진다."""

        while len(self.chips) > len(specs):
            chip = self.chips.pop()
            self._row.removeWidget(chip)
            chip.hide()
            chip.deleteLater()
        while len(self.chips) < len(specs):
            chip = Chip(parent=self)
            if self._spare == self.SHRINK:
                chip.setMinimumWidth(self.LEAST)
            chip.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            self._row.insertWidget(len(self.chips), chip)
            self.chips.append(chip)
        for chip, (text, kind, *tip) in zip(self.chips, specs):
            chip.setText(text)
            chip.set_kind(kind)
            chip.setToolTip(tip[0] if tip else "")
        self.setVisible(bool(specs))
        if self._spare == self.DROP:
            self._drop()
        self.updateGeometry()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().resizeEvent(event)
        if self._spare == self.DROP:
            self._drop()

    def _drop(self) -> None:
        """드는 알약만 앞에서부터 보인다. 하나가 안 들면 그 뒤는 모두 숨긴다."""

        used, fits = 0, True
        for chip in self.chips:
            used += chip.sizeHint().width() + (self._row.spacing() if used else 0)
            fits = fits and used <= self.width()
            chip.setVisible(fits)
        self.setToolTip("" if fits else "  ·  ".join(self.texts()))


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


class LaneSpan:
    """갈래 그림의 칸 하나 - 어느 갈래에서 언제부터 언제까지 어느 계정."""

    __slots__ = ("lane", "start", "end", "color", "name", "account_id", "tip", "carries", "resumes", "bad")

    def __init__(self, lane: int, start: datetime, end: datetime, color: str, name: str, account_id: str = "",
                 tip: str = "", carries: bool = False, resumes: bool = False, bad: bool = False):
        self.lane = lane
        self.start = start
        self.end = end
        self.color = color
        self.name = name
        self.account_id = account_id
        self.tip = tip
        self.carries = carries      # 창이 닫힐 때까지 못 끝나 다음 밤으로 (오른쪽 끝이 화살촉)
        self.resumes = resumes      # 앞 밤에서 이어 온 것 (왼쪽 끝이 파임)
        self.bad = bad              # 오류 · 끊김으로 끝남 (오른쪽 끝에 빨간 띠)


class LaneChart(QWidget):
    """갈래마다 한 줄, 시간은 가로 - 칸 하나가 계정 하나, 색은 그 계정의 색 (`theme.account_colors`).

    2026-12-24 사용자 "지금 밤 휴일에 걸어 놓은 프로젝트 계정 전부가 어떻게 도느냐가 보여 줘야 함" · "완료 일정에도 색상
    구분". 예전 완료 일정은 막대 하나에 갈래들을 겹쳐 칠해, 함께 도는 계정은 맨 위의 것만 보였다.

    다음 밤으로 넘어가는 칸은 오른쪽 끝이 화살촉, 오류로 끝난 칸은 빨간 띠. 칸에 이름이 들어가면 적고, 모자라면 툴팁이
    말한다. 축은 정시마다, 자정에는 날짜. `compact` 는 낮은 줄 · 이름 없이 (완료 일정의 밤 칸).

    `rests` 는 돌지 않은 때 `(시작, 끝, 글)` - 줄 바탕을 걷어 내고 글을 적는다. 예전 '최근 7밤' 은 막대가 일부만 차 있어도
    왜 비었는지 말이 없었다 (2026-12-24 사용자 "막대가 일부만 차 있는데 끝까지 완주라고만 되어 있고")."""

    chosen = pyqtSignal(str)
    AXIS = 18
    TIP = 7        # 화살촉의 길이

    def __init__(self, compact: bool = False, parent=None):
        super().__init__(parent)
        self.compact = compact
        self.sunken = compact       # 가라앉은 칸 위에 얹히나 - 줄 바탕 색이 갈린다
        self.row_height = 11 if compact else 26
        self.label_width = 0 if compact else 62
        self._axis: Optional[Tuple[datetime, datetime]] = None
        self._lanes = 1
        self._lane_name = lambda lane: str(lane + 1)
        self._spans: List[LaneSpan] = []
        self._rests: List[Tuple[datetime, datetime, str]] = []
        self._now: Optional[datetime] = None
        self._hover = -1
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(self._height())

    def _height(self) -> int:
        return self._lanes * self.row_height + self.AXIS + 2

    def sizeHint(self) -> QSize:
        return QSize(260 if self.compact else 640, self._height())

    def set_plan(self, axis_start: datetime, axis_end: datetime, lanes: int, spans: Sequence[LaneSpan],
                 lane_name=None, now: Optional[datetime] = None,
                 rests: Sequence[Tuple[datetime, datetime, str]] = ()) -> None:
        """`lane_name(갈래) -> 글` 은 왼쪽 이름, `now` 는 세로 선 (도는 중인 밤), `rests` 는 돌지 않은 때."""

        self._axis = (axis_start, axis_end if axis_end > axis_start else axis_start + timedelta(hours=1))
        self._lanes = max(1, int(lanes))
        self._spans = list(spans)
        self._rests = list(rests)
        if lane_name is not None:
            self._lane_name = lane_name
        self._now = now
        self._hover = -1
        self.setFixedHeight(self._height())
        self.update()

    def spans(self) -> List[LaneSpan]:
        return list(self._spans)

    def rests(self) -> List[Tuple[datetime, datetime, str]]:
        return list(self._rests)

    @property
    def lanes(self) -> int:
        return self._lanes

    def _x(self, moment: datetime) -> float:
        start, end = self._axis
        ratio = (moment - start).total_seconds() / ((end - start).total_seconds() or 1.0)
        return self.label_width + max(0.0, min(1.0, ratio)) * max(1.0, self.width() - self.label_width)

    def rect_of(self, span: LaneSpan) -> QRectF:
        left, right = self._x(span.start), self._x(span.end)
        pad = 1.5 if self.compact else 3.0
        # 옆 칸과 2px 틈 - 테두리로 가르지 않는다
        return QRectF(left, span.lane * self.row_height + pad, max(3.0, right - left - 2.0),
                      self.row_height - 2 * pad)

    def _shape(self, rect: QRectF, carries: bool) -> QPainterPath:
        path = QPainterPath()
        radius = min(4.0, rect.height() / 2, rect.width() / 2)
        if not carries or rect.width() <= self.TIP + 3:
            path.addRoundedRect(rect, radius, radius)
            return path
        body = rect.right() - self.TIP
        path.moveTo(rect.left() + radius, rect.top())
        path.lineTo(body, rect.top())
        path.lineTo(rect.right(), rect.center().y())
        path.lineTo(body, rect.bottom())
        path.lineTo(rect.left() + radius, rect.bottom())
        path.quadTo(rect.left(), rect.bottom(), rect.left(), rect.bottom() - radius)
        path.lineTo(rect.left(), rect.top() + radius)
        path.quadTo(rect.left(), rect.top(), rect.left() + radius, rect.top())
        return path

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bottom = self._lanes * self.row_height
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        for lane in range(self._lanes):
            top = lane * self.row_height
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme.BORDER if self.sunken else theme.SURFACE_SUNKEN))
            pad = 1.5 if self.compact else 3.0
            painter.drawRoundedRect(QRectF(self.label_width, top + pad, self.width() - self.label_width,
                                           self.row_height - 2 * pad), 3, 3)
            if self.label_width:
                painter.setPen(QColor(theme.TEXT_MUTED))
                painter.drawText(QRectF(0, top, self.label_width - 8, self.row_height),
                                 Qt.AlignLeft | Qt.AlignVCenter, self._lane_name(lane))
        if self._axis is not None:
            self._paint_rests(painter, bottom)
            self._paint_ticks(painter, bottom)
            self._paint_rests(painter, bottom, texts=True)
            for index, span in enumerate(self._spans):
                rect = self.rect_of(span)
                shape = self._shape(rect, span.carries)
                painter.fillPath(shape, QColor(span.color))
                hatched = getattr(span.color, "hatched", False)
                if hatched:
                    # 이름이 놓일 자리는 비워 두고 앞머리에만 - 빗금 위의 글자는 안 읽힌다
                    band = rect if self.compact else QRectF(rect.left(), rect.top(), 12, rect.height())
                    painter.save()
                    painter.setClipPath(shape)
                    painter.fillRect(band, QBrush(QColor(255, 255, 255, 200), Qt.BDiagPattern))
                    painter.restore()
                if span.bad:
                    painter.save()
                    painter.setClipPath(shape)
                    painter.fillRect(QRectF(rect.right() - 5, rect.top(), 5, rect.height()), QColor(theme.DANGER))
                    painter.restore()
                if index == self._hover:
                    painter.setPen(QPen(QColor(theme.TEXT), 1.5))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawPath(shape)
                if not self.compact:
                    inset = 16.0 if hatched else 7.0
                    room = rect.width() - inset - (self.TIP + 4 if span.carries else 6)
                    if metrics.horizontalAdvance(span.name) <= room:
                        painter.setPen(QColor(theme.ink_on(span.color)))
                        painter.drawText(QRectF(rect.left() + inset, rect.top(), room + 2, rect.height()),
                                         Qt.AlignLeft | Qt.AlignVCenter, span.name)
            if self._now is not None and self._axis[0] <= self._now <= self._axis[1]:
                x = self._x(self._now)
                painter.setPen(QPen(QColor(theme.TEXT), 1.5))
                painter.drawLine(QPointF(x, 0), QPointF(x, bottom))
        painter.end()

    def _paint_rests(self, painter: QPainter, bottom: int, texts: bool = False) -> None:
        """돌지 않은 때 - 줄 바탕을 덮는다. `texts` 면 눈금을 그린 뒤 가운데에 글을 (자리가 있으면) - 눈금 줄이 글을
        가로지르지 않게 글 자리만 바탕색으로."""

        ground, metrics = QColor(theme.SURFACE_SUNKEN if self.sunken else theme.SURFACE), painter.fontMetrics()
        for start, end, text in self._rests:
            left, right = self._x(start) + 1, self._x(end)
            if not texts:
                if right - left >= 2:
                    painter.fillRect(QRectF(left, 0, right - left, bottom), ground)
                continue
            width = metrics.horizontalAdvance(text) + 12
            if not text or bottom < 14 or width > right - left:
                continue
            room = QRectF((left + right - width) / 2, (bottom - 14) / 2, width, 14)
            painter.fillRect(room, ground)
            painter.setPen(QColor(theme.TEXT_MUTED))
            painter.drawText(room, Qt.AlignCenter, text)

    def ticks(self) -> List[Tuple[float, str, bool]]:
        """`(x, 글, 자정인가)` - 자정은 날짜로 (연휴 구간은 사나흘이다)."""

        width = self.width() - self.label_width
        out, last = [], None
        for x, text in hour_ticks(self._axis, width, self._x):
            midnight = text == "00"
            if midnight:
                start = self._axis[0]
                hours = (x - self.label_width) / max(1.0, width) * (self._axis[1] - start).total_seconds() / 3600
                text = (start + timedelta(hours=hours, minutes=30)).strftime("%m/%d")
            need = 34 if midnight else 20
            if last is not None and x - last < need:
                if not midnight:
                    continue
                out.pop()
            out.append((x, text, midnight))
            last = x
        return out

    def _paint_ticks(self, painter: QPainter, bottom: float) -> None:
        for x, label, midnight in self.ticks():
            painter.setPen(QPen(QColor(theme.BORDER_STRONG if midnight else theme.BORDER), 1))
            painter.drawLine(QPointF(x, 0), QPointF(x, bottom + 3))
            painter.setPen(QColor(theme.TEXT if midnight else theme.TEXT_MUTED))
            width = 38 if midnight else 22
            left = min(max(float(self.label_width), x - width / 2), self.width() - width)
            painter.drawText(QRectF(left, bottom + 3, width, 14), Qt.AlignCenter, label)

    def _at(self, pos) -> int:
        for index, span in enumerate(self._spans):
            # 누를 자리는 줄 높이 전체 - 칸보다 넉넉하게
            rect = self.rect_of(span)
            if QRectF(rect.left(), span.lane * self.row_height, rect.width() + 2, self.row_height).contains(
                    pos.x(), pos.y()):
                return index
        return -1

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        index = self._at(event.pos())
        if index != self._hover:
            self._hover = index
            clickable = index >= 0 and bool(self._spans[index].account_id)
            self.setCursor(Qt.PointingHandCursor if clickable else Qt.ArrowCursor)
            self.update()
        if index >= 0 and self._spans[index].tip:
            QToolTip.showText(event.globalPos(), self._spans[index].tip, self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        self._hover = -1
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        index = self._at(event.pos())
        if event.button() == Qt.LeftButton and index >= 0 and self._spans[index].account_id:
            self.chosen.emit(self._spans[index].account_id)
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
        self.setMinimumWidth(self.TEXT_WIDTH + 10)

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

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        paint_fill(painter, QRectF(0, 0, self.width(), self.height()),
                   self._color() if callable(self._color) else self._color, 2)
        painter.end()


class SwatchChip(QFrame):
    """범례 알약 - 색 견본과 글. `color` 는 `Swatch` 와 같다. 면은 앱 QSS (`QFrame#legendChip`)."""

    def __init__(self, color, text: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("legendChip")
        box = QHBoxLayout(self)
        box.setContentsMargins(9, 3, 11, 3)
        box.setSpacing(6)
        box.addWidget(Swatch(color), 0, Qt.AlignVCenter)
        self.label = QLabel(text)
        self.label.setObjectName("caption")
        box.addWidget(self.label, 0, Qt.AlignVCenter)

    def set_text(self, text: str) -> None:
        self.label.setText(text)

    def text(self) -> str:
        return self.label.text()


class FitBar(QWidget):
    """하루에 한 바퀴의 몇 % - 몫(밤 · 낮)을 이어 칠하고, 꼭 한 바퀴(100%) 자리에 세로 금.

    한 바퀴를 넘으면 막대가 금 너머로 가고, 모자라면 금 앞에서 멈춘다 - 글자를 읽지 않아도
    '되나 안 되나' 가 보인다 (`daily_pass`). `thin` 은 표의 칸 안에 - 기대한 빠르기를 금으로 (`read_speed`)."""

    HEIGHT = 18
    THICK = 10

    def __init__(self, parent=None, thin: bool = False):
        super().__init__(parent)
        self.parts: List[Tuple[float, str]] = []
        self.thick = 5 if thin else self.THICK
        self.setFixedHeight(11 if thin else self.HEIGHT)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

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
        top = (height - self.thick) / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawRoundedRect(QRectF(0, top, width, self.thick), self.thick / 2, self.thick / 2)
        x = 0.0
        for fraction, color in self.parts:
            span = width * fraction / self.scale
            if span <= 0:
                continue
            painter.setBrush(QColor(color))
            painter.drawRect(QRectF(x, top, min(span, width - x), self.thick))
            x += span
        pen = QPen(QColor(theme.TEXT))
        pen.setWidthF(2.0)
        painter.setPen(pen)
        marker = self.marker_x()
        painter.drawLine(QPointF(marker, 0), QPointF(marker, height))
        painter.end()


def blend(color: str, alpha: float, ground: Optional[str] = None) -> str:
    """`color` 를 바탕(`ground`, 기본은 눌린 면) 위에 `alpha` 만큼 - 칸 글자색을 고르려면 섞은 색이 있어야 한다."""

    top, base = QColor(color), QColor(ground or theme.SURFACE_SUNKEN)
    alpha = max(0.0, min(1.0, alpha))
    mixed = QColor(
        round(base.red() * (1 - alpha) + top.red() * alpha),
        round(base.green() * (1 - alpha) + top.green() * alpha),
        round(base.blue() * (1 - alpha) + top.blue() * alpha),
    )
    return mixed.name()


class PassBar(QWidget):
    """한 바퀴 - 앞서 잰 몫은 계정 색을 옅게, 그 실행에서 잰 몫은 짙게 (사이 2px 틈) + 오른쪽 글자.

    2026-12-18 사용자 "계정별로 색상 구분해서 몇 % 돌았는지 · 하루 만에 몇 % 돌았는지". `stacked` 면 글이 막대 위에
    (칸이 많은 표에서 폭을 아낀다)."""

    TEXT_WIDTH = 138

    def __init__(self, before: float, tonight: float, color: str, text: str, parent=None, stacked: bool = False):
        super().__init__(parent)
        self.stacked = stacked
        self.before = max(0.0, min(1.0, before))
        self.tonight = max(0.0, min(1.0 - self.before, tonight))
        self._color = color
        self.text = text
        self.setMinimumWidth(self.TEXT_WIDTH + (4 if stacked else 90))

    def sizeHint(self) -> QSize:
        if not self.stacked:
            return QSize(self.TEXT_WIDTH + 130, 26)
        # `100% · 지난 주말 +100%` - 말에 따라 글이 막대보다 길다
        return QSize(max(self.TEXT_WIDTH, self.fontMetrics().horizontalAdvance(self.text)) + 4, 34)

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        track = max(0, self.width() - (4 if self.stacked else self.TEXT_WIDTH + 10))
        top = self.height() / 2 + 6 if self.stacked else (self.height() - 8) / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawRoundedRect(QRectF(0, top, track, 8), 4, 4)
        before = track * self.before
        if before > 0:
            painter.setBrush(QColor(blend(self._color, 0.4, theme.SURFACE)))
            painter.drawRoundedRect(QRectF(0, top, max(4.0, before), 8), 4, 4)
        if self.tonight > 0:
            gap = 2.0 if before > 0 else 0.0
            painter.setBrush(QColor(self._color))
            painter.drawRoundedRect(QRectF(before + gap, top, max(4.0, track * self.tonight - gap), 8), 4, 4)
        painter.setPen(QColor(theme.TEXT))
        if self.stacked:
            painter.drawText(QRectF(0, 0, self.width(), top - 2), Qt.AlignLeft | Qt.AlignBottom, self.text)
        else:
            painter.drawText(QRectF(track + 8, 0, self.TEXT_WIDTH, self.height()),
                             Qt.AlignRight | Qt.AlignVCenter, self.text)
        painter.end()


class HourRow:
    """시간대별 표의 한 줄 - 계정 하나. `cells` 는 `{칸 번호: (파일, KB)}` - 파일 수를 모르는 실행이면 폴더. 재지 않은
    시간은 칸이 없고, 몇 개를 읽었는지 모르는 시간은 파일이 None 이다. `zero` 는 0 대신 적을 말 (백업의 '그대로')."""

    def __init__(self, account_id: str, name: str, color: str, cells, total: str, total_sub: str, tip: str = "",
                 zero: str = ""):
        self.account_id = account_id
        self.name = name
        self.color = color
        self.cells = dict(cells)
        self.total = total
        self.total_sub = total_sub
        self.tip = tip
        self.zero = zero


class HourGrid(QWidget):
    """시간대별로 어느 계정이 얼마나 - 줄은 계정 (색 · 이름), 칸은 시간 (파일 수 · 크기), 오른쪽은 계정의 합,
    아래는 시간의 합. 칸은 그 계정 색으로, 많이 잰 칸일수록 짙게.

    2026-12-18 사용자 "상세 스캔 한 바퀴가 눈에 잘 안 들어와 - 22시부터 07시까지 시간대별로 무슨 계정을
    얼마나 했는지 숫자나 계정명을 잘 써서". 글자는 늘 칸 색 위에서 읽히는 쪽 (`theme.ink_on`)."""

    NAME_WIDTH = 150
    CELL_WIDTH = 60
    TOTAL_WIDTH = 150
    HEAD_HEIGHT = 22
    ROW_HEIGHT = 36
    GAP = 2

    account_clicked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hours: List[datetime] = []
        self.rows: List[HourRow] = []
        self.sums: List[Tuple[Optional[int], int]] = []      # 시간마다 (파일 - 다 모르면 None, KB)
        self.sum_label = ""
        self.sum_total = ("", "")
        self.now_index: Optional[int] = None
        self.tips = {}
        self.amount_text = formatting.format_count
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set_grid(self, hours: Sequence[datetime], rows: Sequence[HourRow], sum_label: str,
                 sum_total: Tuple[str, str], cell_tip, now_index: Optional[int] = None) -> None:
        """`cell_tip(줄, 시각, 칸 또는 None) -> 글` 이 칸마다 툴팁을 만든다."""

        self.hours = list(hours)
        self.rows = list(rows)
        self.sum_label = sum_label
        self.sum_total = sum_total
        self.now_index = now_index
        self.sums = [self._sum(i) for i in range(len(self.hours))]
        self.tips = {(r, i): cell_tip(row, hour, row.cells.get(i))
                     for r, row in enumerate(self.rows) for i, hour in enumerate(self.hours)}
        self.setFixedSize(self.sizeHint())
        self.update()

    def sizeHint(self) -> QSize:
        width = self.NAME_WIDTH + self.CELL_WIDTH * max(1, len(self.hours)) + self.TOTAL_WIDTH
        return QSize(width, self.HEAD_HEIGHT + self.ROW_HEIGHT * (len(self.rows) + 1) + 4)

    def _sum(self, column: int) -> Tuple[Optional[int], int]:
        cells = [row.cells[column] for row in self.rows if column in row.cells]
        known = [count for count, _kb in cells if count is not None]
        return sum(known) if known or not cells else None, sum(kb for _count, kb in cells)

    def _peak(self) -> int:
        return max([count or 0 for row in self.rows for count, _kb in row.cells.values()] or [0])

    def cell_texts(self, row: int, column: int) -> Tuple[str, str]:
        """칸의 두 줄 `(164만, 1.0TB)`. 하나도 안 바뀌었으면 `(그대로, 1.0TB)`, 모르면 크기만, 재지 않았으면 빈 글."""

        cell = self.rows[row].cells.get(column)
        return ("", "") if cell is None else self._texts(cell, self.rows[row].zero)

    def _texts(self, cell: Tuple[Optional[int], int], zero: str = "") -> Tuple[str, str]:
        count, kb = cell
        amount = "" if count is None else self.amount_text(count) if count or not zero else zero
        return amount, formatting.format_kb(kb).replace(" ", "")

    def cell_rect(self, row: int, column: int) -> QRectF:
        return QRectF(self.NAME_WIDTH + column * self.CELL_WIDTH + self.GAP / 2,
                      self.HEAD_HEIGHT + row * self.ROW_HEIGHT + self.GAP / 2,
                      self.CELL_WIDTH - self.GAP, self.ROW_HEIGHT - self.GAP)

    def at(self, x: float, y: float) -> Tuple[Optional[int], Optional[int]]:
        """`(줄, 칸)` - 이름 칸이면 칸은 -1, 합계 칸이면 칸 수. 표 밖이면 None."""

        row = int((y - self.HEAD_HEIGHT) // self.ROW_HEIGHT) if y >= self.HEAD_HEIGHT else None
        if row is None or row >= len(self.rows):
            return None, None
        if x < self.NAME_WIDTH:
            return row, -1
        column = int((x - self.NAME_WIDTH) // self.CELL_WIDTH)
        return row, min(column, len(self.hours))

    @staticmethod
    def _two_lines(painter: QPainter, rect: QRectF, first: str, second: str, ink: str, faint: str,
                   align=Qt.AlignHCenter) -> None:
        half = rect.height() / 2
        font = painter.font()
        font.setPixelSize(theme.FONT_CAPTION)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(ink))
        painter.drawText(QRectF(rect.left() + 3, rect.top() + 1, rect.width() - 6, half),
                         align | Qt.AlignBottom, first)
        font.setBold(False)
        font.setPixelSize(theme.FONT_CAPTION - 1)
        painter.setFont(font)
        painter.setPen(QColor(faint))
        painter.drawText(QRectF(rect.left() + 3, rect.top() + half, rect.width() - 6, half - 1),
                         align | Qt.AlignTop, second)

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = painter.font()
        font.setPixelSize(theme.FONT_CAPTION)
        painter.setFont(font)
        right = self.NAME_WIDTH + self.CELL_WIDTH * len(self.hours)
        # 머리 - 시각 (날이 바뀌는 0시는 날짜)
        painter.setPen(QColor(theme.TEXT_MUTED))
        for i, hour in enumerate(self.hours):
            label = hour.strftime("%m/%d") if hour.hour == 0 and i else hour.strftime("%H")
            painter.drawText(QRectF(self.NAME_WIDTH + i * self.CELL_WIDTH, 0, self.CELL_WIDTH, self.HEAD_HEIGHT),
                             Qt.AlignCenter, label)
        peak = max(1, self._peak())
        for r, row in enumerate(self.rows):
            y = self.HEAD_HEIGHT + r * self.ROW_HEIGHT
            paint_fill(painter, QRectF(4, y + (self.ROW_HEIGHT - 12) / 2, 12, 12), row.color, 3)
            painter.setPen(QColor(theme.TEXT))
            font.setBold(True)
            font.setPixelSize(theme.FONT_CAPTION + 1)
            painter.setFont(font)
            name = painter.fontMetrics().elidedText(row.name, Qt.ElideRight, self.NAME_WIDTH - 28)
            painter.drawText(QRectF(22, y, self.NAME_WIDTH - 26, self.ROW_HEIGHT), Qt.AlignLeft | Qt.AlignVCenter, name)
            for i in range(len(self.hours)):
                rect = self.cell_rect(r, i)
                cell = row.cells.get(i)
                # 재기만 하고 읽은 것이 없는 칸도 가장 옅은 계정 색 - 비워 두면 '재지 않음' 으로 보인다
                fill = theme.SURFACE_SUNKEN if cell is None else blend(row.color, 0.18 + 0.67 * (cell[0] or 0) / peak)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(fill))
                painter.drawRoundedRect(rect, 4, 4)
                if cell is not None:
                    ink = theme.ink_on(fill)
                    self._two_lines(painter, rect, *self.cell_texts(r, i), ink, ink)
            self._two_lines(painter, QRectF(right + 8, y, self.TOTAL_WIDTH - 8, self.ROW_HEIGHT),
                            row.total, row.total_sub, theme.TEXT, theme.TEXT_MUTED, Qt.AlignLeft)
        # 합계 줄
        y = self.HEAD_HEIGHT + len(self.rows) * self.ROW_HEIGHT
        pen = QPen(QColor(theme.BORDER_STRONG))
        pen.setWidthF(1.0)
        painter.setPen(pen)
        painter.drawLine(QPointF(0, y + 1), QPointF(right + self.TOTAL_WIDTH, y + 1))
        font.setBold(True)
        font.setPixelSize(theme.FONT_CAPTION)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT_MUTED))
        painter.drawText(QRectF(4, y, self.NAME_WIDTH - 8, self.ROW_HEIGHT), Qt.AlignLeft | Qt.AlignVCenter,
                         self.sum_label)
        for i, total in enumerate(self.sums):
            if any(i in row.cells for row in self.rows):
                rect = QRectF(self.NAME_WIDTH + i * self.CELL_WIDTH, y, self.CELL_WIDTH, self.ROW_HEIGHT)
                self._two_lines(painter, rect, *self._texts(total), theme.TEXT, theme.TEXT_MUTED)
        self._two_lines(painter, QRectF(right + 8, y, self.TOTAL_WIDTH - 8, self.ROW_HEIGHT),
                        self.sum_total[0], self.sum_total[1], theme.TEXT, theme.TEXT_MUTED, Qt.AlignLeft)
        # 지금 시각 칸
        if self.now_index is not None and 0 <= self.now_index < len(self.hours):
            pen = QPen(QColor(theme.ACCENT))
            pen.setWidthF(2.0)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(self.NAME_WIDTH + self.now_index * self.CELL_WIDTH + 1, 1,
                                           self.CELL_WIDTH - 2, y + self.ROW_HEIGHT - 2), 5, 5)
        painter.end()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        row, column = self.at(event.pos().x(), event.pos().y())
        if row is None:
            QToolTip.hideText()
            return
        if column == -1 or column == len(self.hours):
            text = self.rows[row].tip
        else:
            text = self.tips.get((row, column), "")
        if text:
            QToolTip.showText(event.globalPos(), text, self)
        else:
            QToolTip.hideText()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        row, _column = self.at(event.pos().x(), event.pos().y())
        if row is not None:
            self.account_clicked.emit(self.rows[row].account_id)
