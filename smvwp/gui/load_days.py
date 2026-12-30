"""서버 부하를 날짜마다 한 줄, 시간마다 막대로 - 우리 스캔과 다른 작업.

2026-12-30 사용자 "최근 며칠을 고르면 시간대만 한 번 나옴 그리고 차라리 선이나 막대로 보여줘야 알 듯 / 날짜 단위로
일 단위로 각각 보여야 맞고". 창은 7일을 골라도 7일을 섞은 표 하나였다.

- 막대 하나가 한 시간 **전체의 평균**이다 (`loadreport.HourLoad.stack`). 아래가 우리 스캔, 위가 다른 작업 - 우리 것은 늘
  바닥에서 서니 날끼리 견주기 쉽다.
- 모든 날이 **한 눈금**이다. 날마다 눈금이 다르면 조용한 날과 바쁜 날이 같아 보인다.
- 바탕이 칠해진 칸은 스캔이 세게 도는 때 (밤 · 쉬는 날), 점선 바닥은 표본이 없던 시간 - 0 이 아니라 모르는 것이다.
- 마우스를 두면 그 시간의 뜻이 뜨고 모든 날의 같은 시각이 함께 밝아진다. 누르면 그날의 시간대 표 (`day_clicked`).
"""

from __future__ import annotations

from datetime import datetime, time
from typing import Callable, List, Optional, Sequence, Set, Tuple

from ..qt.QtCore import QLineF, QRectF, Qt, pyqtSignal
from ..qt.QtGui import QColor, QPainter, QPainterPath, QPen
from ..qt.QtWidgets import QFrame, QScrollArea, QSizePolicy, QToolTip, QWidget

from .. import formatting, i18n, loadreport, scan_window
from . import theme, widgets
from .overview_widgets import blend
from .paint_guard import safe_paint

HOURS = 24


def value_text(measure: str, value: Optional[float]) -> str:
    """눈금 · 툴팁의 값 - CPU 는 %, NFS 는 초당 요청, 대기는 개."""

    if value is None:
        return i18n.t("common.unknown_value")
    if measure == loadreport.MEASURE_NFS:
        return i18n.t("load.days.scale.nfs", value=f"{value:,.0f}")
    if measure == loadreport.MEASURE_WAIT:
        return i18n.t("load.days.scale.wait", value=f"{value:,.0f}")
    return f"{value:,.0f}%"


def _percent(value: Optional[float]) -> str:
    return i18n.t("common.unknown_value") if value is None else f"{value:.1f}%"


class DayChart(QWidget):
    """날짜마다 한 줄 (새 날이 위). 시각 글은 `axis()` 가 따로 그린다 - 줄을 굴려도 머리에 남게."""

    SHORTEST, TALLEST = 64, 110     # 한 날의 높이 - 자리가 남으면 키운다 (`set_room`)
    TOP = 12            # 줄 위 끝에서 눈금 끝까지
    FOOT = 9            # 바닥에서 다음 줄까지
    LABEL = 112         # 왼쪽 날짜 칸
    SCALE = 78          # 오른쪽 눈금 글 칸
    BAR = 22.0          # 막대의 가장 넓은 폭
    GAP = 2.0           # 아래위 두 막대 사이
    ROUND = 3.0         # 막대 끝

    day_clicked = pyqtSignal(str)      # 날짜 (ISO)
    view_changed = pyqtSignal()        # 폭 · 가리킨 칸이 바뀜 - 머리의 시각도 다시 그린다

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("dayChart")
        self.setStyleSheet("QWidget#dayChart { background: transparent; }")
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(self.LABEL + self.SCALE + HOURS * 14)
        self.days: List[loadreport.DayLoad] = []
        self.measure = loadreport.MEASURE_CPU
        self.scale = 1.0
        self.hover: Optional[Tuple[int, int]] = None      # (줄, 시)
        self._now: Optional[datetime] = None
        self._cpus: Optional[int] = None
        self._window: Set[Tuple[int, int]] = set()
        self._axis: Optional[HourAxis] = None
        self._room = 0
        self.row_height = self.SHORTEST
        self.setFixedHeight(self.row_height)

    # -- 넣기 ----------------------------------------------------------
    def set_days(self, days: Sequence["loadreport.DayLoad"], now: datetime,
                 in_window: Optional[Callable[[datetime], bool]] = None, cpu_count: Optional[int] = None) -> None:
        """`now` 는 이 장비 시각(시간대 없는), `in_window(시각)` 은 스캔이 세게 도는 때인가."""

        self.days = sorted(days, key=lambda item: item.day, reverse=True)
        self._now, self._cpus = now, cpu_count
        self._window = {(row, hour) for row, item in enumerate(self.days) for hour in range(HOURS)
                        if in_window is not None and in_window(datetime.combine(item.day, time(hour)))}
        self.hover = None
        self._rescale()
        self.set_room(self._room)
        self.view_changed.emit()

    def set_room(self, height: int) -> None:
        """그림이 설 자리의 높이 - 날이 몇 안 되면 줄을 키워 채우고, 많으면 가장 낮은 줄로 굴린다."""

        self._room = height
        count = max(1, len(self.days))
        self.row_height = max(self.SHORTEST, min(self.TALLEST, height // count))
        self.setFixedHeight(count * self.row_height)
        self.update()

    def set_measure(self, measure: str) -> None:
        self.measure = measure
        self._rescale()
        self.update()

    def _rescale(self) -> None:
        tops = [sum(stack) for item in self.days for load in item.hours.values()
                for stack in (load.stack(self.measure),) if stack[0] is not None]
        self.scale = loadreport.round_scale(max(tops, default=0.0))

    def axis(self) -> "HourAxis":
        """머리의 시각 글 - 이 그림 바로 위에, 같은 왼쪽 끝에 놓는다."""

        if self._axis is None:
            self._axis = HourAxis(self)
        return self._axis

    # -- 자리 ----------------------------------------------------------
    def column(self) -> float:
        return max(1.0, (self.width() - self.LABEL - self.SCALE) / HOURS)

    def hour_rect(self, row: int, hour: int) -> QRectF:
        """그 시간의 칸 (막대가 서는 곳 전체)."""

        width = self.column()
        return QRectF(self.LABEL + hour * width, row * self.row_height + self.TOP, width,
                      self.row_height - self.TOP - self.FOOT)

    def at(self, x: float, y: float) -> Tuple[Optional[int], Optional[int]]:
        """`(줄, 시)` - 날짜 칸이면 시는 None, 그림 밖이면 둘 다 None."""

        row = int(y // self.row_height)
        if not 0 <= row < len(self.days):
            return None, None
        hour = int((x - self.LABEL) // self.column())
        return row, hour if 0 <= hour < HOURS else None

    def bar_rects(self, row: int, hour: int) -> Tuple[Optional[QRectF], Optional[QRectF]]:
        """그 시간의 두 막대 `(아래 - 우리, 위 - 다른 작업)`. 없으면 None.

        스캔이 돈 시간의 우리 막대는 값이 작아도 2px 은 선다 - 돌았다는 것은 보여야 한다."""

        load = self.days[row].hours.get(hour)
        ours, others = load.stack(self.measure) if load is not None else (None, None)
        if ours is None:
            return None, None
        cell = self.hour_rect(row, hour)
        width = min(self.BAR, max(3.0, cell.width() - 4.0))
        left = cell.center().x() - width / 2
        unit = cell.height() / self.scale
        low = max(2.0, ours * unit) if load.with_scan.samples else 0.0
        high = max(1.0, others * unit) if others > 0 else 0.0
        base = cell.bottom()
        first = QRectF(left, base - low, width, low) if low else None
        if not high:
            return first, None
        if first is None:
            return None, QRectF(left, base - high, width, high)
        # 둘을 더한 끝이 제 높이에 오게, 사이의 틈은 위 막대에서 뺀다
        high = max(1.0, high - self.GAP)
        return first, QRectF(left, base - low - self.GAP - high, width, high)

    # -- 글 ------------------------------------------------------------
    def _cores(self, percent: Optional[float]) -> str:
        """`(코어 9.6개)` - `top` 은 코어 하나를 100% 로 적어, 장비 전체의 % 만으로는 작아 보인다."""

        if percent is None or not self._cpus:
            return ""
        return i18n.t("load.days.tip.cores", cores=f"{percent / 100 * self._cpus:.1f}")

    def tip_of(self, row: int, hour: int) -> str:
        """한 시간의 뜻 - 고른 것이 무엇이든 셋을 다 적는다."""

        if not 0 <= row < len(self.days):
            return ""
        item = self.days[row]
        lines = [f"{formatting.day_text(item.day)} {i18n.t('load.days.hour', hour=f'{hour:02d}')}"]
        load = item.hours.get(hour)
        if load is None:
            return "\n".join(lines + [i18n.t("load.days.tip.no_samples")])
        ours, others = load.cpu()
        if load.with_scan.samples:
            during = load.with_scan.mean("ours_cpu")
            lines.append(i18n.t("load.days.tip.ours", avg=_percent(ours), during=_percent(during),
                                cores=self._cores(during), minutes=max(1, round(load.share * load.whole / 60))))
        else:
            lines.append(i18n.t("load.days.tip.no_scan"))
        bucket = load.bucket()
        lines.append(i18n.t("load.days.tip.others", avg=_percent(others), peak=_percent(bucket.others_cpu.peak)))
        requests = load.stack(loadreport.MEASURE_NFS)
        if requests[0] is not None:
            lines.append(i18n.t("load.days.tip.nfs", ops=f"{sum(requests):,.0f}"))
        waiting = load.stack(loadreport.MEASURE_WAIT)
        if waiting[0] is not None:
            lines.append(i18n.t("load.days.tip.wait", ours=f"{waiting[0]:.1f}", others=f"{waiting[1]:.1f}"))
        lines.append(i18n.t("load.days.tip.samples", count=load.samples))
        return "\n".join(lines)

    def day_tip(self, row: int) -> str:
        """그날 하루 - 스캔이 얼마나 돌았고, 다른 작업은 언제 가장 바빴나."""

        item = self.days[row]
        lines = [formatting.day_text(item.day)]
        if not item.hours:
            return "\n".join(lines + [i18n.t("load.days.tip.no_samples")])
        during = item.scan_cpu()
        if item.scan_seconds:
            lines.append(i18n.t("load.days.tip.day_scan", hours=f"{item.scan_seconds / 3600:.1f}",
                                during=_percent(during), cores=self._cores(during)))
        else:
            lines.append(i18n.t("load.days.tip.no_scan"))
        average, hour, peak = item.others()
        if average is not None:
            lines.append(i18n.t("load.days.tip.day_others", avg=_percent(average), peak=_percent(peak),
                                hour=i18n.t("load.days.hour", hour=f"{hour:02d}")))
        return "\n".join(lines + [i18n.t("load.days.tip.open")])

    def _caption(self, item: "loadreport.DayLoad") -> str:
        if not item.hours:
            return i18n.t("load.days.no_samples")
        if not item.scan_seconds:
            return i18n.t("load.days.no_scan")
        return i18n.t("load.days.scan_hours", hours=f"{item.scan_seconds / 3600:.1f}")

    # -- 그리기 --------------------------------------------------------
    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().resizeEvent(event)
        self.view_changed.emit()

    @safe_paint
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        # 90일이면 줄이 아흔 - 보이는 줄만 그린다
        first = max(0, event.rect().top() // self.row_height)
        last = min(len(self.days) - 1, event.rect().bottom() // self.row_height)
        for row in range(first, last + 1):
            self._paint_row(painter, row)
        painter.end()

    def _paint_row(self, painter: QPainter, row: int) -> None:
        item = self.days[row]
        today = self._now is not None and item.day == self._now.date()
        left, right = self.hour_rect(row, 0).left(), self.hour_rect(row, HOURS - 1).right()
        top, base = self.hour_rect(row, 0).top(), self.hour_rect(row, 0).bottom()

        # 바탕 - 세게 도는 때, 그리고 가리킨 시각 (모든 날의 같은 시각)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(blend(theme.SCAN_DONE, 0.10, theme.BG)))
        for start, end in self._spans(row):
            cell, tail = self.hour_rect(row, start), self.hour_rect(row, end)
            painter.drawRect(QRectF(cell.left(), top, tail.right() - cell.left(), base - top))
        if self.hover is not None:
            painter.setBrush(QColor(blend(theme.TEXT, 0.14 if row == self.hover[0] else 0.07, theme.BG)))
            painter.drawRect(self.hour_rect(row, self.hover[1]))

        painter.setPen(QPen(QColor(theme.BORDER), 1))
        painter.drawLine(QLineF(left, top, right, top))
        self._paint_base(painter, row, base)

        for hour in range(HOURS):
            ours, others = self.bar_rects(row, hour)
            if ours is not None:
                self._bar(painter, ours, widgets.bar_color("ours"), rounded=others is None)
            if others is not None:
                self._bar(painter, others, widgets.bar_color("others"), rounded=True)

        if today:
            x = left + (self._now.hour + self._now.minute / 60) * self.column()
            painter.setPen(QPen(QColor(theme.TEXT), 1.5))
            painter.drawLine(QLineF(x, top - 4, x, base + 3))
        self._paint_text(painter, item, today, right, top, base)

    def _spans(self, row: int) -> List[Tuple[int, int]]:
        """세게 도는 칸이 이어진 구간들 - 칸마다 칠하면 이음새가 보인다."""

        spans: List[Tuple[int, int]] = []
        for hour in range(HOURS):
            if (row, hour) not in self._window:
                continue
            if spans and spans[-1][1] == hour - 1:
                spans[-1] = (spans[-1][0], hour)
            else:
                spans.append((hour, hour))
        return spans

    def _paint_base(self, painter: QPainter, row: int, base: float) -> None:
        """바닥 - 표본이 있던 시간은 실선, 없던 시간은 점선, 아직 안 온 시간은 없다."""

        item = self.days[row]
        solid, dotted = QPen(QColor(theme.TEXT_FAINT), 1), QPen(QColor(theme.TEXT_FAINT), 1, Qt.DotLine)
        for hour in range(HOURS):
            if self._now is not None and datetime.combine(item.day, time(hour)) > self._now:
                break
            cell = self.hour_rect(row, hour)
            painter.setPen(solid if hour in item.hours else dotted)
            painter.drawLine(QLineF(cell.left(), base + 0.5, cell.right(), base + 0.5))

    def _bar(self, painter: QPainter, rect: QRectF, color: str, rounded: bool) -> None:
        """막대 하나 - 바닥은 네모, 끝만 둥글게."""

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        radius = min(self.ROUND, rect.height() / 2) if rounded else 0.0
        if radius < 1.0:
            painter.drawRect(rect)
            return
        path = QPainterPath()
        path.moveTo(rect.left(), rect.bottom())
        path.lineTo(rect.left(), rect.top() + radius)
        path.quadTo(rect.left(), rect.top(), rect.left() + radius, rect.top())
        path.lineTo(rect.right() - radius, rect.top())
        path.quadTo(rect.right(), rect.top(), rect.right(), rect.top() + radius)
        path.lineTo(rect.right(), rect.bottom())
        path.closeSubpath()
        painter.drawPath(path)

    def _paint_text(self, painter: QPainter, item, today: bool, right: float, top: float, base: float) -> None:
        font = painter.font()
        font.setPixelSize(theme.FONT_CAPTION + 1)
        font.setBold(today)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        y = (top + base) / 2 - 20
        painter.drawText(QRectF(4, y, self.LABEL - 12, 20), int(Qt.AlignLeft | Qt.AlignVCenter),
                         formatting.day_text(item.day))
        font.setPixelSize(theme.FONT_CAPTION)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT_MUTED if item.scan_seconds else theme.TEXT_FAINT))
        painter.drawText(QRectF(4, y + 19, self.LABEL - 12, 18), int(Qt.AlignLeft | Qt.AlignVCenter),
                         self._caption(item))
        painter.setPen(QColor(theme.TEXT_FAINT))
        painter.drawText(QRectF(right + 6, top - 9, self.SCALE - 6, 18), int(Qt.AlignLeft | Qt.AlignVCenter),
                         value_text(self.measure, self.scale))

    # -- 마우스 --------------------------------------------------------
    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        row, hour = self.at(event.pos().x(), event.pos().y())
        self._point_at((row, hour) if row is not None and hour is not None else None)
        text = "" if row is None else (self.day_tip(row) if hour is None else self.tip_of(row, hour))
        if text:
            QToolTip.showText(event.globalPos(), text, self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        self._point_at(None)
        super().leaveEvent(event)

    def _point_at(self, cell: Optional[Tuple[int, int]]) -> None:
        if cell != self.hover:
            self.hover = cell
            self.update()
            self.view_changed.emit()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        row, _hour = self.at(event.pos().x(), event.pos().y())
        if row is not None and self.days[row].hours:
            self.day_clicked.emit(self.days[row].day.isoformat())


class DayScroll(QScrollArea):
    """그림을 담는 자리 - 창이 커지면 줄도 커진다. 석 달을 고르면 굴린다."""

    def __init__(self, chart: DayChart, parent=None):
        super().__init__(parent)
        self._chart = chart
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignTop)
        self.setStyleSheet("QScrollArea { background: transparent; }")
        self.viewport().setStyleSheet("background: transparent;")
        self.setWidget(chart)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().resizeEvent(event)
        self._chart.set_room(self.viewport().height())


class HourAxis(QWidget):
    """머리의 시각 글 - 세 시간마다, 그리고 가리킨 시각. 자리는 그림(`DayChart`)의 칸을 그대로 쓴다."""

    HEIGHT = 18
    EVERY = 3

    def __init__(self, chart: DayChart, parent=None):
        super().__init__(parent)
        self.setObjectName("hourAxis")
        self.setStyleSheet("QWidget#hourAxis { background: transparent; }")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(self.HEIGHT)
        self._chart = chart
        chart.view_changed.connect(self.update)

    def labels(self) -> List[Tuple[int, bool]]:
        """`(시, 가리킨 시각인가)` - 가리킨 시각과 닿는 이웃 글은 뺀다."""

        pointed = self._chart.hover[1] if self._chart.hover is not None else None
        shown = [(hour, False) for hour in range(0, HOURS, self.EVERY)
                 if pointed is None or abs(hour - pointed) > 1]
        return shown + ([(pointed, True)] if pointed is not None else [])

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        font = painter.font()
        font.setPixelSize(theme.FONT_CAPTION)
        for hour, pointed in self.labels():
            font.setBold(pointed)
            painter.setFont(font)
            painter.setPen(QColor(theme.TEXT if pointed else theme.TEXT_MUTED))
            cell = self._chart.hour_rect(0, hour)
            painter.drawText(QRectF(cell.center().x() - 30, 0, 60, self.HEIGHT), int(Qt.AlignCenter),
                             i18n.t("load.days.hour", hour=hour))
        painter.end()


def full_strength(settings) -> Callable[[datetime], bool]:
    """그 시각에 상세 스캔이 밤 세기로 도나 - 밤 구간과 쉬는 날. 쉬는 날은 한 번만 모은다 (칸이 90일 x 24)."""

    off = scan_window.weekend_through(settings)
    start, end = settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour
    return lambda moment: scan_window.is_within_window(moment, start, end, off)
