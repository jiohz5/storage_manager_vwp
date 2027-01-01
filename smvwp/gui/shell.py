"""창의 틀 - 왼쪽 옆 메뉴(`Sidebar`)와 화면 머리(`PageHeader`) (2026-12 시안 '관제실').

## 왜 옆 메뉴인가

위쪽 줄에 여덟 개가 몰려 있었다 (제목·홈/상세 탭·경고 띠·찾기·보고서·계정관리·도구·
새로고침). 상세 스캔에 들어가면 그 아래에 탭이 한 겹 더 있었다 (8개). 이동은 옆 메뉴 한
곳으로 모으고, 상세 스캔의 쪽들은 그 아래 하위 메뉴로 둔다 - 탭이 한 겹이 된다. 위에는
화면 머리(큰 아이콘·제목·한 줄 설명)와 그 화면에서 하는 일만 남는다.

## 색

구역마다 색 하나 (`theme.HUES`): 홈 파랑, 상세 스캔 보라, 보고서 청록, 계정관리 자홍. 지금
있는 메뉴는 그 색으로 물들고 아이콘 칸이 채워진다. 그림은 전부 여기서 그린다 (QSS 로는
그라데이션 위 빛나는 점 같은 것을 못 그린다) - 색은 그릴 때마다 테마에서 꺼낸다.
"""

from __future__ import annotations

import math
import os
import socket
from typing import Dict, List, Optional, Tuple

from ..qt.QtCore import (
    QEvent, QLineF, QObject, QPropertyAnimation, QRectF, QSize, Qt, QTimer, pyqtSignal,
)
from ..qt.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
from ..qt.QtWidgets import (
    QAbstractButton,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, i18n, tiers
from . import icons, theme, widgets
from .paint_guard import safe_paint
from .overview_widgets import Chip

SIDEBAR_WIDTH = 252
HOME, SCAN, REPORTS, ACCOUNTS = "home", "scan", "report", "accounts"

# 상세 스캔 쪽마다 그림 (2026-12-20 사용자 "사이드바 메뉴가 심심해 좀 더 그래픽 요소 강화") - 예전에는 점 하나.
SCAN_PAGE_ICONS = {
    "scan.tab.overview": "gauge", "scan.tab.summary": "layers", "scan.tab.recent": "trend",
    "scan.tab.accounts": "users", "scan.tab.guide": "listcheck", "scan.tab.growth": "bars",
    "scan.tab.large": "file", "scan.tab.dirs": "folder", "scan.tab.runs": "play", "scan.tab.owners": "user",
    "scan.tab.verify": "shield", "scan.tab.unread": "noentry",
}
# 도구마다 칸 색 (`hue` 가 받는 이름 - 구역 · 등급 · 변화) - 오류 보고는 경보 색.
TOOL_HUES = {
    "load": "tier_warn", "trend": "change", "search": SCAN, "data": ACCOUNTS, "diagnose": HOME,
    "report": "tier_alert",
}
TOOL_HUE_SPARE = (REPORTS, "tier_normal", "tier_emergency")


def hue(name) -> Tuple[str, str, str, str]:
    """구역 색 `(면, 글자, 짙은 면, 옅은 면)`. 등급 이름(`tier_alert`)도 받는다. 묶음이면 그대로."""

    if isinstance(name, (tuple, list)):
        return tuple(name)
    return theme.hue_table().get(name, theme.HUES["home"])


def tinted(color: str, alpha: float) -> QColor:
    value = QColor(color)
    value.setAlphaF(max(0.0, min(1.0, alpha)))
    return value


def _font(painter: QPainter, size: int, bold: bool = False) -> None:
    font = painter.font()
    font.setPixelSize(size)
    font.setBold(bold)
    painter.setFont(font)


# -- 작은 조각 -------------------------------------------------------------------

class IconTile(QWidget):
    """둥근 네모 안의 아이콘. `solid` 면 구역 색으로 채우고 흰 아이콘, 아니면 옅은 칸에 색 아이콘."""

    def __init__(self, icon: str, color="home", size: int = 28, solid: bool = False, parent=None):
        super().__init__(parent)
        self._icon = icon
        self._color = color
        self._solid = solid
        self._size = size
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def set_solid(self, solid: bool) -> None:
        if solid != self._solid:
            self._solid = solid
            self.update()

    def set_icon(self, icon: str, color=None) -> None:
        self._icon = icon
        if color is not None:
            self._color = color
        self.update()

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        paint_tile(painter, QRectF(0.5, 0.5, self._size - 1, self._size - 1),
                   self._icon, self._color, self._solid)
        painter.end()


class InfoTip(QWidget):
    """ⓘ - 제목 옆 작은 아이콘, 마우스를 올리면 긴 설명 (점검 3: 회색 설명 줄을 화면에서 뺀다).

    색은 그릴 때마다 테마에서 꺼낸다 - 흐린 글자 색, 올리면 강조색."""

    SIZE = 18

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.WhatsThisCursor)
        self.setAttribute(Qt.WA_Hover)
        self.set_text(text)

    def set_text(self, text: str) -> None:
        self.setToolTip(text)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 규약
        return QSize(self.SIZE, self.SIZE)

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = theme.ACCENT if self.underMouse() else theme.TEXT_FAINT
        icons.paint(painter, "info", QRectF(1, 1, self.SIZE - 2, self.SIZE - 2), color, 1.9)
        painter.end()


def paint_tile(painter: QPainter, rect: QRectF, icon: str, color, solid: bool) -> None:
    base, ink, deep, _soft = hue(color)
    painter.setRenderHint(QPainter.Antialiasing)
    radius = max(7.0, rect.width() / 4 + (2 if solid else 0))
    if solid:
        fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        fill.setColorAt(0, QColor(base))
        fill.setColorAt(1, QColor(deep))
        painter.setBrush(fill)
        painter.setPen(QPen(QColor(deep), 1))
        painter.drawRoundedRect(rect, radius, radius)
        # 위 테두리 한 줄을 밝게 - 올라온 칸.
        painter.setPen(QPen(tinted(theme.ON_ACCENT, 0.35), 1))
        painter.drawLine(QLineF(rect.left() + radius, rect.top() + 0.5, rect.right() - radius, rect.top() + 0.5))
        stroke = theme.ON_ACCENT
        scale = 0.5
    else:
        painter.setBrush(tinted(base, 0.16))
        painter.setPen(QPen(tinted(base, 0.42), 1))
        painter.drawRoundedRect(rect, radius, radius)
        stroke = ink
        scale = 0.56
    side = rect.width() * scale
    icons.paint(painter, icon, QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side),
                stroke, 2.0)


class Switch(QAbstractButton):
    """켜고 끄는 작은 스위치 (어둡게 등). 켜면 구역 색 홈에 흰 손잡이가 오른쪽."""

    def __init__(self, color="home", parent=None):
        super().__init__(parent)
        self._color = color
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(44, 24)

    def sizeHint(self) -> QSize:
        return QSize(44, 24)

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        track = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        base, _ink, deep, _soft = hue(self._color)
        if self.isChecked():
            fill = QLinearGradient(track.topLeft(), track.bottomLeft())
            fill.setColorAt(0, QColor(deep))
            fill.setColorAt(1, QColor(base))
            painter.setBrush(fill)
            painter.setPen(QPen(QColor(deep), 1))
        else:
            painter.setBrush(QColor(theme.INPUT_BG))
            painter.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        knob = 18
        left = self.width() - knob - 3 if self.isChecked() else 3
        face = QLinearGradient(0, 3, 0, 3 + knob)
        face.setColorAt(0, QColor(theme.ON_ACCENT))
        face.setColorAt(1, QColor(theme.TEXT_MUTED if not theme.is_dark() else theme.TEXT))
        painter.setBrush(face)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QRectF(left, 3, knob, knob))
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(theme.ACCENT), 1.5))
            painter.drawRoundedRect(track.adjusted(-1, -1, 1, 1), 12, 12)
        painter.end()


class ThemeChoice(QFrame):
    """라이트 / 다크 - 둘 중 하나를 고른다 (가라앉은 홈 안에 올라온 칸 하나).

    예전에는 '어둡게' 켜고 끄는 스위치였다 - 고를 수 있는 것이 둘이라는 것이 보이게 둘을
    나란히 둔다. 고르면 `mode_chosen(theme.LIGHT | theme.DARK)`."""

    mode_chosen = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("segmented")
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        self.light_btn = QPushButton()
        self.dark_btn = QPushButton()
        for button, name in ((self.light_btn, theme.LIGHT), (self.dark_btn, theme.DARK)):
            button.setObjectName("segment")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, n=name: self.mode_chosen.emit(n))
            row.addWidget(button, 1)
        self.set_mode(theme.mode())

    def set_mode(self, name: str) -> None:
        """지금 화면을 칠한다 (신호는 내지 않는다)."""

        (self.dark_btn if name == theme.DARK else self.light_btn).setChecked(True)
        self.restyle()

    def mode(self) -> str:
        return theme.DARK if self.dark_btn.isChecked() else theme.LIGHT

    def restyle(self) -> None:
        """아이콘 색 - 고른 쪽은 해는 노랑, 달은 보라로 켜지고 안 고른 쪽은 흐리다."""

        sun = theme.TIER_FILL["warn"] if self.light_btn.isChecked() else theme.TEXT_FAINT
        moon = hue(SCAN)[1] if self.dark_btn.isChecked() else theme.TEXT_FAINT
        self.light_btn.setIcon(icons.icon("sun", sun))
        self.dark_btn.setIcon(icons.icon("moon", moon))



class Segmented(QFrame):
    """몇 칸 중 하나를 고르는 단추 묶음 (라이트/다크, 보고서 종류와 같은 모양).

    `options` 는 `[(열쇠, 글), ...]`. 고르면 `chosen(열쇠)` - `set_current` 는 신호를 내지 않는다."""

    chosen = pyqtSignal(str)

    def __init__(self, options, parent=None):
        super().__init__(parent)
        self.setObjectName("segmented")
        # 높이는 늘 제 것 - 가로 줄에 높이가 고정된 것(체크 상자 · 입력 칸)이 같이 서면 줄 높이가
        # 그것에 묶여 단추 위아래가 잘렸다 (최근 늘어난 곳 '줄어든 것도' 옆, 2026-12-16 실기)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        self.buttons: Dict[str, QPushButton] = {}
        for key, text in options:
            button = QPushButton(text)
            button.setObjectName("segment")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, k=key: self.chosen.emit(k))
            row.addWidget(button)
            self.buttons[key] = button
        if self.buttons:
            next(iter(self.buttons.values())).setChecked(True)

    def set_current(self, key: str) -> None:
        if key in self.buttons:
            self.buttons[key].setChecked(True)

    def current(self) -> str:
        return next((key for key, button in self.buttons.items() if button.isChecked()), "")

    def set_text(self, key: str, text: str) -> None:
        if key in self.buttons:
            self.buttons[key].setText(text)


class ArcGauge(QWidget):
    """반원 계기판 (시안 v2 - 홈 '가장 찬 스토리지') - 0~100% 를 왼쪽에서 오른쪽 반원으로.

    주의·경고·긴급 문턱(`tiers` 90·95·98)에 그 등급 색 눈금이 호를 가로지른다 - 값의 끝이
    눈금을 넘었는지가 숫자를 안 읽어도 보인다. 값의 호는 정상이면 홈 파랑, 주의부터는 그
    등급 색. 바탕 호는 가라앉은 홈. 값이 없으면 바탕만."""

    WIDTH, HEIGHT = 124, 72
    RADIUS = 48
    STROKE = 10
    TICKS = (tiers.WARN, tiers.ALERT, tiers.EMERGENCY)
    THRESHOLDS = {tiers.WARN: tiers.WARN_THRESHOLD, tiers.ALERT: tiers.ALERT_THRESHOLD,
                  tiers.EMERGENCY: tiers.EMERGENCY_THRESHOLD}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pct: Optional[float] = None
        self._tier = tiers.UNKNOWN
        self.setFixedSize(self.WIDTH, self.HEIGHT)

    def set_value(self, pct: Optional[float], tier: str) -> None:
        self._pct = None if pct is None else max(0.0, min(100.0, float(pct)))
        self._tier = tier
        ticks = i18n.t("home.gauge.ticks", warn=tiers.WARN_THRESHOLD, alert=tiers.ALERT_THRESHOLD,
                       emergency=tiers.EMERGENCY_THRESHOLD)
        self.setToolTip(chr(10).join([tiers.display_text(tier, pct), ticks]) if pct is not None else ticks)
        self.update()

    def value(self) -> Optional[float]:
        return self._pct

    def fill_color(self) -> str:
        """값의 호 색 - 정상(과 모름)은 홈 파랑, 주의부터는 등급 색."""

        if tiers.is_at_least(self._tier, tiers.WARN):
            return theme.tier_color(self._tier)
        return hue(HOME)[0]

    def center(self):
        return self.width() / 2, self.height() - self.STROKE

    @staticmethod
    def angle(pct: float) -> float:
        """퍼센트 -> 각도 (도, 3시 방향 0, 반시계 +). 0% 는 180, 100% 는 0."""

        return 180.0 - 180.0 * max(0.0, min(100.0, pct)) / 100.0

    def tick_line(self, pct: float) -> QLineF:
        cx, cy = self.center()
        rad = math.radians(self.angle(pct))
        inner, outer = self.RADIUS - self.STROKE + 2, self.RADIUS + self.STROKE - 2
        return QLineF(cx + inner * math.cos(rad), cy - inner * math.sin(rad),
                      cx + outer * math.cos(rad), cy - outer * math.sin(rad))

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        cx, cy = self.center()
        r = self.RADIUS
        arc = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        # 가라앉은 홈 - 바깥 어두운 테 위에 안쪽 면.
        for color, width in ((theme.EDGE_DARK, self.STROKE + 3), (theme.SURFACE_SUNKEN, self.STROKE)):
            pen = QPen(QColor(color), width)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.drawArc(arc, 180 * 16, -180 * 16)
        if self._pct is not None and self._pct > 0:
            base = QColor(self.fill_color())
            gradient = QLinearGradient(arc.left(), 0, arc.right(), 0)
            gradient.setColorAt(0.0, base)
            gradient.setColorAt(1.0, base.lighter(135))
            pen = QPen(gradient, self.STROKE)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.drawArc(arc, 180 * 16, -int(round(180 * 16 * self._pct / 100.0)))
        for tier in self.TICKS:
            pen = QPen(QColor(theme.tier_color(tier)), 2.5)
            painter.setPen(pen)
            painter.drawLine(self.tick_line(self.THRESHOLDS[tier]))
        painter.end()


# -- 옆 메뉴 항목 ----------------------------------------------------------------

class _Item(QAbstractButton):
    """옆 메뉴 한 줄의 공통 - 고르면 켜지고(체크), 오른쪽에 알약 하나를 달 수 있다."""

    HEIGHT = 40

    def __init__(self, color="home", parent=None):
        super().__init__(parent)
        self._color = color
        self._badge: Optional[Tuple[str, str]] = None
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_Hover)

    def set_badge(self, text: str = "", kind: str = "") -> None:
        """오른쪽 알약 `(글자, 알약 종류)`. 종류가 비면 흐린 숫자만. 글자가 비면 없앤다."""

        badge = (text, kind) if text else None
        if badge != self._badge:
            self._badge = badge
            self.update()

    def badge(self) -> Optional[Tuple[str, str]]:
        return self._badge

    def sizeHint(self) -> QSize:
        return QSize(200, self.HEIGHT)

    def _paint_badge(self, painter: QPainter, right: float) -> float:
        """알약을 `right` 에 붙여 그리고 그 왼쪽 끝을 돌려준다."""

        if not self._badge:
            return right
        text, kind = self._badge
        middle = self.height() / 2
        if not kind:
            _font(painter, theme.FONT_CAPTION)
            width = painter.fontMetrics().horizontalAdvance(text)
            painter.setPen(QColor(theme.TEXT_FAINT))
            painter.drawText(QRectF(right - width, 0, width, self.height()), Qt.AlignVCenter, text)
            return right - width
        # `widgets.paint_chip` 와 같은 글꼴로 재야 폭이 맞는다.
        _font(painter, theme.FONT_CAPTION, True)
        left = right - (painter.fontMetrics().horizontalAdvance(text) + 18)
        widgets.paint_chip(painter, left, middle, text, kind, 18)
        return left

    def _paint_face(self, painter: QPainter, rect: QRectF, radius: float, strong: float) -> None:
        """고른 줄의 면 - 구역 색이 왼쪽에서 오른쪽으로 옅어지고, 위 테두리가 밝다."""

        base = hue(self._color)[0]
        if self.isChecked():
            fill = QLinearGradient(rect.topLeft(), rect.topRight())
            fill.setColorAt(0, tinted(base, strong))
            fill.setColorAt(1, tinted(base, strong / 4))
            painter.setBrush(fill)
            painter.setPen(QPen(tinted(base, 0.55), 1))
            painter.drawRoundedRect(rect, radius, radius)
            painter.setPen(QPen(tinted(base, 0.85), 1))
            painter.drawLine(QLineF(rect.left() + radius, rect.top(), rect.right() - radius, rect.top()))
        elif self.underMouse():
            painter.setBrush(tinted(theme.TEXT, 0.05))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(rect, radius, radius)


class NavItem(_Item):
    """큰 메뉴 - 아이콘 칸 + 이름 (홈·보고서·계정관리 설정).

    높이 34 - 상세 스캔 하위 메뉴가 열한 칸이 되어 (최근 늘어난 곳, 2026-12-16) 900 높이 창에서
    '오류 보고' 가 굴려야 보였다. 큰 메뉴 · 머리를 4px, 묶음 사이를 2px 줄였다."""

    HEIGHT = 34

    def __init__(self, icon: str, color="home", parent=None):
        super().__init__(color, parent)
        self._icon = icon

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        self._paint_face(painter, rect, 12, 0.32)
        paint_tile(painter, QRectF(7, (self.height() - 28) / 2, 28, 28), self._icon, self._color,
                   self.isChecked())
        right = self._paint_badge(painter, self.width() - 10)
        _font(painter, theme.FONT_BODY, self.isChecked())
        painter.setPen(QColor(theme.TEXT if self.isChecked() or self.underMouse() else theme.TEXT_MUTED))
        painter.drawText(QRectF(47, 0, right - 47 - 6, self.height()), Qt.AlignVCenter, self.text())
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(theme.ACCENT), 1.5))
            painter.drawRoundedRect(rect, 12, 12)
        painter.end()


class SectionHead(_Item):
    """하위 메뉴를 거느린 머리 (상세 스캔) - 누르면 첫 쪽(현황)으로 간다. 오른쪽은 흐린 글."""

    HEIGHT = 34

    def __init__(self, icon: str, color="scan", parent=None):
        super().__init__(color, parent)
        self._icon = icon
        self.setCheckable(False)
        self._active = False
        self._note = ""
        self._progress: Optional[int] = None

    def set_progress(self, percent: Optional[int]) -> None:
        """오른쪽 작은 고리 - 이번 바퀴 몇 % (None 이면 고리 없이 글만)."""

        value = None if percent is None else max(0, min(100, int(percent)))
        if value != self._progress:
            self._progress = value
            self.update()

    def progress(self) -> Optional[int]:
        return self._progress

    def _paint_ring(self, painter: QPainter, right: float) -> float:
        """`right` 에 붙여 고리를 그리고 그 왼쪽 끝을 돌려준다."""

        if self._progress is None:
            return right
        side = 16.0
        rect = QRectF(right - side, (self.height() - side) / 2, side, side)
        base = hue(self._color)[0]
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(tinted(theme.TEXT, 0.12), 3))
        painter.drawEllipse(rect.adjusted(1.5, 1.5, -1.5, -1.5))
        if self._progress:
            pen = QPen(QColor(base), 3)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.drawArc(rect.adjusted(1.5, 1.5, -1.5, -1.5), 90 * 16, -int(360 * 16 * self._progress / 100))
        return rect.left() - 6

    def set_active(self, active: bool) -> None:
        if active != self._active:
            self._active = active
            self.update()

    def set_note(self, text: str) -> None:
        if text != self._note:
            self._note = text
            self.update()

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.underMouse() and not self._active:
            painter.setBrush(tinted(theme.TEXT, 0.05))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 12, 12)
        paint_tile(painter, QRectF(7, (self.height() - 28) / 2, 28, 28), self._icon, self._color,
                   self._active)
        right = self._paint_ring(painter, self.width() - 10)
        if self._note:
            _font(painter, theme.FONT_CAPTION)
            width = painter.fontMetrics().horizontalAdvance(self._note)
            painter.setPen(QColor(theme.TEXT_FAINT))
            painter.drawText(QRectF(right - width, 0, width, self.height()), Qt.AlignVCenter, self._note)
            right -= width + 6
        _font(painter, theme.FONT_BODY, self._active)
        painter.setPen(QColor(theme.TEXT if self._active or self.underMouse() else theme.TEXT_MUTED))
        painter.drawText(QRectF(47, 0, right - 47, self.height()), Qt.AlignVCenter, self.text())
        painter.end()


class SubItem(_Item):
    """하위 메뉴 한 줄 - 왼쪽 줄기 위의 작은 그림 칸 (쪽마다 다른 그림), 지금 있는 곳이면 꽉 차 빛난다.

    2026-12-20 사용자 "사이드바 메뉴가 심심해" - 예전에는 점 하나였다."""

    # 1080 화면(창 900px)에서 진단·오류 보고까지 굴리지 않고 보이게 줄인 높이 (2026-12-05).
    # 2026-12-06 '검색' 이 다시 보여 한 번 더 (28 -> 24, 도구 29 -> 27).
    # 2026-12-13 '검증별' 이 한 줄 늘어 도구 27 -> 26, 묶음 사이 8 -> 7.
    # 2026-12-29 '못 읽은 곳 · 뺀 곳' 이 늘어 줄 사이 1 -> 0, 도구 26 -> 25, 묶음 사이 5 -> 4, 위 여백 12 -> 10.
    HEIGHT = 24
    # 그림 칸 - 줄기(`SubList`, x=21)가 칸 가운데를 지난다.
    NODE = QRectF(12.5, 3, 18, 18)

    def __init__(self, color="home", icon: str = "", parent=None):
        super().__init__(color, parent)
        self._icon = icon

    def icon(self) -> str:
        return self._icon

    def set_icon(self, name: str) -> None:
        if name != self._icon:
            self._icon = name
            self.update()

    def _paint_node(self, painter: QPainter) -> None:
        base, ink, deep, _soft = hue(self._color)
        node = self.NODE
        if self.isChecked():
            painter.setPen(Qt.NoPen)
            painter.setBrush(tinted(base, 0.28))
            painter.drawRoundedRect(node.adjusted(-2.5, -2.5, 2.5, 2.5), 8, 8)
            paint_tile(painter, node, self._icon or "dots", self._color, True)
            return
        # 줄기를 가리게 바탕을 먼저 (옆 메뉴 면) - 그 위에 구역 색을 옅게.
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.SIDEBAR_BOTTOM))
        painter.drawRoundedRect(node, 6, 6)
        strong = self.underMouse()
        painter.setBrush(tinted(base, 0.22 if strong else 0.12))
        painter.setPen(QPen(tinted(base, 0.55 if strong else 0.32), 1))
        painter.drawRoundedRect(node, 6, 6)
        if self._icon:
            side = 11.0
            icons.paint(painter, self._icon,
                        QRectF(node.center().x() - side / 2, node.center().y() - side / 2, side, side),
                        ink if strong else tinted(ink, 0.8), 2.1)

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        self._paint_face(painter, rect, 9, 0.26)
        self._paint_node(painter)
        right = self._paint_badge(painter, self.width() - 10)
        _font(painter, theme.FONT_CAPTION + 1, self.isChecked())
        painter.setPen(QColor(theme.TEXT if self.isChecked() or self.underMouse() else theme.TEXT_MUTED))
        painter.drawText(QRectF(40, 0, right - 40 - 6, self.height()), Qt.AlignVCenter, self.text())
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(theme.ACCENT), 1.5))
            painter.drawRoundedRect(rect, 9, 9)
        painter.end()


class ToolItem(_Item):
    """도구 - 창을 여는 것. 고른 상태가 없다. 아이콘은 도구마다 색 칸에 (`TOOL_HUES`, 2026-12-20)."""

    HEIGHT = 25

    def __init__(self, icon: str, color="home", parent=None):
        super().__init__(color, parent)
        self._icon = icon
        self.setCheckable(False)

    def hue_name(self):
        return self._color

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        self._paint_face(painter, rect, 9, 0.2)
        color = theme.TEXT if self.underMouse() else theme.TEXT_MUTED
        paint_tile(painter, QRectF(11, (self.height() - 20) / 2, 20, 20), self._icon, self._color,
                   self.underMouse())
        # 오른쪽 알약 (오류 보고의 빨간 숫자) - 이름은 그 왼쪽까지만.
        right = self._paint_badge(painter, self.width() - 8)
        _font(painter, theme.FONT_CAPTION + 1)
        painter.setPen(QColor(color))
        painter.drawText(QRectF(42, 0, max(0.0, right - 48), self.height()), Qt.AlignVCenter, self.text())
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(theme.ACCENT), 1.5))
            painter.drawRoundedRect(rect, 9, 9)
        painter.end()


class SubList(QWidget):
    """하위 메뉴 묶음 - 머리 그림 칸에서 내려오는 줄기가 줄마다 그림 칸을 꿴다. 지금 있는 칸까지는 구역 색."""

    def __init__(self, color="scan", parent=None):
        super().__init__(parent)
        self._color = color
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(0)

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        x = 21.5
        items = [self.box.itemAt(index).widget() for index in range(self.box.count())]
        items = [item for item in items if item is not None and item.isVisible()]
        bottom = items[-1].geometry().center().y() if items else self.height() - 6
        lit = max((item.geometry().center().y() for item in items
                   if getattr(item, "isChecked", lambda: False)()), default=None)
        painter.setPen(QPen(QColor(theme.BORDER), 1.5))
        painter.drawLine(QLineF(x, 0, x, bottom))
        if lit is not None:
            fill = QLinearGradient(0, 0, 0, max(1.0, lit))
            base = hue(self._color)[0]
            fill.setColorAt(0, tinted(base, 0.25))
            fill.setColorAt(1, tinted(base, 0.85))
            painter.setPen(QPen(QBrush(fill), 2))
            painter.drawLine(QLineF(x, 0, x, lit))
        painter.end()


class GroupLabel(QLabel):
    """묶음 이름 (한눈에 · 관리 · 도구) - 작고 흐리게, 오른쪽으로 옅어지는 구분선 (2026-12-20)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("navGroup")
        self.setContentsMargins(10, 0, 10, 2)

    def draws_rule(self) -> bool:
        return True

    @safe_paint
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width = self.fontMetrics().horizontalAdvance(self.text())
        left = self.contentsMargins().left() + width + 8
        right = self.width() - self.contentsMargins().right()
        if right - left > 12:
            middle = self.contentsRect().center().y() + 0.5
            fill = QLinearGradient(left, 0, right, 0)
            fill.setColorAt(0, tinted(theme.TEXT_FAINT, 0.45))
            fill.setColorAt(1, tinted(theme.TEXT_FAINT, 0.0))
            painter.setPen(QPen(QBrush(fill), 1))
            painter.drawLine(QLineF(left, middle, right, middle))
        painter.end()


# -- 옆 메뉴 아래 - 상세 스캔 상태 ------------------------------------------------

class ScanStatusCard(QFrame):
    """옆 메뉴 맨 아래의 가라앉은 칸 - 밤 스캔이 언제 도나 / 지금 도는 중인가.

    어느 화면에 있든 스캔 상태가 보인다 (예전에는 상세 스캔 탭 머리에만 있었다). 도는 중이면
    진행 막대와 '진행 보기'·'안전 중지' 가 선다."""

    open_progress = pyqtSignal()
    stop_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("well")
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(7)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.mark = IconTile("moon", "scan", 20)
        head.addWidget(self.mark)
        self.title = widgets.ElidedLabel()
        self.title.setObjectName("navStatusTitle")
        head.addWidget(self.title, 1)
        self.clock = QLabel()
        self.clock.setObjectName("faint")
        head.addWidget(self.clock)
        box.addLayout(head)
        from .overview_widgets import SegmentBar

        self.cells = SegmentBar(8)
        box.addWidget(self.cells)
        self.caption = QLabel()
        self.caption.setObjectName("caption")
        self.caption.setWordWrap(True)
        box.addWidget(self.caption)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.progress_btn = QPushButton()
        self.progress_btn.clicked.connect(self.open_progress)
        self.stop_btn = QPushButton()
        self.stop_btn.setObjectName("danger")
        self.stop_btn.clicked.connect(self.stop_requested)
        buttons.addWidget(self.progress_btn, 1)
        buttons.addWidget(self.stop_btn)
        self.buttons = QWidget()
        self.buttons.setLayout(buttons)
        buttons.setContentsMargins(0, 0, 0, 0)
        self.buttons.setStyleSheet("background: transparent;")
        self.buttons.setVisible(False)
        box.addWidget(self.buttons)
        self._running = False

    def retranslate(self) -> None:
        self.progress_btn.setText(i18n.t("shell.status.progress"))
        self.stop_btn.setText(i18n.t("scan.btn.stop"))
        self.stop_btn.setToolTip(i18n.t("scan.btn.stop_tooltip"))

    def show_state(self, overview, banner, start_hour: int, view_only: bool = False) -> None:
        """현황(`scan_overview.Overview`, 없으면 None)과 지금 도는가(`BannerState`)."""

        from .. import scan_overview
        from .overview_page import state_colors

        running = bool(getattr(banner, "running", False) or getattr(overview, "running", False))
        self._running = running
        self.mark.set_solid(running)
        if running:
            from ..scan_headline import kind_text

            # 무슨 스캔인가 - 낮에 '밤 스캔 도는 중' 이 떠서 등록만 된 것인지 헷갈렸다 (2026-12-08).
            self.title.setText(i18n.t("shell.status.running", kind=kind_text(getattr(banner, "kind", ""))))
            done, total = getattr(banner, "done", 0), getattr(banner, "total", 0)
            if overview is not None and not total:
                total = len([item for item in overview.accounts if item.state != scan_overview.UNSEEN])
                done = overview.count(scan_overview.DONE)
            self.caption.setText(i18n.t("shell.status.running_detail", done=done, total=total))
        elif overview is not None and overview.next_start is not None:
            # 다 돌았다 - 휴일 구간이면 오늘 밤 cron 이 떠도 잴 것이 없으니 '밤 스캔 시작' 이 아니라 다음 바퀴를
            self.title.setText(i18n.t("shell.status.next_short", when=scan_overview.next_start_text(overview)))
            total = sum(1 for item in overview.accounts if item.state != scan_overview.UNSEEN)
            self.caption.setText(i18n.t("shell.status.running_detail", done=overview.count(scan_overview.DONE), total=total))
        else:
            self.title.setText(i18n.t("shell.status.next", hour=f"{int(start_hour):02d}:00"))
            if overview is not None and overview.percent is None:
                self.caption.setText(i18n.t("shell.status.nothing"))
            elif overview is not None:
                visible = [item for item in overview.accounts if item.state != scan_overview.UNSEEN]
                finish = (scan_overview.when_text(overview.finish_at)
                          if overview.remaining and not overview.beyond and overview.finish_at is not None
                          else scan_overview.finish_text(overview))
                self.caption.setText(i18n.t(
                    "shell.status.lap", done=overview.count(scan_overview.DONE), total=len(visible),
                    finish=finish))
            else:
                self.caption.setText("")
        known = overview is not None and overview.percent is not None
        self.clock.setText(f"{overview.percent}%" if known else "")
        self.cells.setVisible(known)
        if overview is not None:
            self.cells.set_segments([
                (1, 1.0 if item.state in (scan_overview.DONE, scan_overview.UNSEEN) else item.fraction,
                 *state_colors(item.state), item.name)
                for item in overview.accounts
            ])
        self.buttons.setVisible(running and not view_only)

    def is_running(self) -> bool:
        return self._running


# -- 옆 메뉴 ---------------------------------------------------------------------

class Sidebar(QFrame):
    """왼쪽 옆 메뉴. 고르면 `page_chosen(구역, 상세 스캔 쪽 번호)`, 도구는 `tool_chosen(이름)`."""

    page_chosen = pyqtSignal(str, int)
    tool_chosen = pyqtSignal(str)

    def __init__(self, scan_pages: List[str], tools: List[Tuple[str, str]], parent=None):
        """`scan_pages` 는 상세 스캔 쪽의 말 열쇠들 (순서가 곧 쪽 번호), `tools` 는 `(이름, 아이콘)`."""

        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(SIDEBAR_WIDTH)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 세로가 모자라면(1080 화면에 창 띠) 메뉴만 굴린다 - 아래 상태 칸은 늘 보인다.
        scroll = QScrollArea()
        scroll.setObjectName("sidebarScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setObjectName("sidebarBody")
        body = QVBoxLayout(holder)
        body.setContentsMargins(12, 10, 12, 4)
        body.setSpacing(4)
        scroll.setWidget(holder)
        scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(scroll, 1)

        # 상표
        brand = QHBoxLayout()
        brand.setSpacing(10)
        brand.setContentsMargins(6, 0, 6, 0)
        brand.addWidget(IconTile("db", "home", 32, solid=True))
        names = QVBoxLayout()
        names.setSpacing(0)
        self.brand_name = QLabel()
        self.brand_name.setObjectName("brandName")
        # 상표 밑은 이 창의 모드 - 관리자 / 보기 전용 (`set_mode`, 2026-12-16 사용자 "관리자로 접속해도
        # 쓰기가 없지 않나" - 고르는 팝업 대신 무엇이 되는지를 늘 보이게).
        self.mode_chip = Chip("", "soft")
        self.mode_chip.setVisible(False)
        names.addWidget(self.brand_name)
        names.addWidget(self.mode_chip, 0, Qt.AlignLeft)
        brand.addLayout(names, 1)
        body.addLayout(brand)

        # 한눈에
        self.glance_label = GroupLabel()
        self.home_item = NavItem("home", HOME)
        self.home_item.clicked.connect(lambda: self.page_chosen.emit(HOME, -1))
        body.addLayout(self._group(self.glance_label, [self.home_item]))

        # 상세 스캔 + 하위 메뉴
        self.scan_head = SectionHead("moon", SCAN)
        self.scan_head.clicked.connect(lambda: self.page_chosen.emit(SCAN, 0))
        self._scan_keys = list(scan_pages)
        self.scan_items: List[SubItem] = []
        sub = SubList(SCAN)
        for index, key in enumerate(self._scan_keys):
            item = SubItem(SCAN, SCAN_PAGE_ICONS.get(key, ""))
            item.clicked.connect(lambda _checked=False, i=index: self.page_chosen.emit(SCAN, i))
            sub.box.addWidget(item)
            self.scan_items.append(item)
        scan_group = QVBoxLayout()
        scan_group.setSpacing(2)
        scan_group.addWidget(self.scan_head)
        scan_group.addWidget(sub)
        body.addLayout(scan_group)

        # 관리
        self.manage_label = GroupLabel()
        self.reports_item = NavItem("doc", REPORTS)
        self.reports_item.setCheckable(False)
        self.reports_item.clicked.connect(lambda: self.page_chosen.emit(REPORTS, -1))
        self.accounts_item = NavItem("users", ACCOUNTS)
        self.accounts_item.setCheckable(False)
        self.accounts_item.clicked.connect(lambda: self.page_chosen.emit(ACCOUNTS, -1))
        body.addLayout(self._group(self.manage_label, [self.reports_item, self.accounts_item]))

        # 도구
        self.tools_label = GroupLabel()
        self.tool_items: Dict[str, ToolItem] = {}
        items = []
        spare = iter(TOOL_HUE_SPARE)
        for name, icon in tools:
            item = ToolItem(icon, TOOL_HUES.get(name) or next(spare, HOME))
            item.clicked.connect(lambda _checked=False, n=name: self.tool_chosen.emit(n))
            self.tool_items[name] = item
            items.append(item)
        body.addLayout(self._group(self.tools_label, items, spacing=1))
        body.addStretch(1)

        # 아래 - 스캔 상태와 이 장비·판·어둡게·언어
        foot = QWidget()
        foot.setObjectName("sidebarFoot")
        foot_box = QVBoxLayout(foot)
        foot_box.setContentsMargins(12, 5, 12, 9)
        foot_box.setSpacing(6)
        self.status_card = ScanStatusCard()
        foot_box.addWidget(self.status_card)
        line = QHBoxLayout()
        line.setSpacing(8)
        line.setContentsMargins(6, 0, 0, 0)
        facts = QVBoxLayout()
        facts.setSpacing(0)
        self.host_label = QLabel(_host())
        self.host_label.setObjectName("faint")
        self.version_label = QLabel()
        self.version_label.setObjectName("faint")
        facts.addWidget(self.host_label)
        facts.addWidget(self.version_label)
        line.addLayout(facts, 1)
        self.language_btn = QToolButton()
        self.language_btn.setObjectName("footButton")
        self.language_btn.setPopupMode(QToolButton.InstantPopup)
        self.language_btn.setIcon(icons.icon("globe", theme.TEXT_MUTED))
        line.addWidget(self.language_btn)
        foot_box.addLayout(line)
        # 라이트 / 다크 - 고른 것은 이 PC 사용자의 env 파일에 남는다 (`theme.save_mode`).
        self.theme_choice = ThemeChoice()
        foot_box.addWidget(self.theme_choice)
        outer.addWidget(foot)

        self._current = (HOME, -1)
        self.set_current(HOME)

    @staticmethod
    def _group(label: QLabel, items, spacing: int = 3) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(spacing)
        box.addWidget(label)
        for item in items:
            box.addWidget(item)
        return box

    # -- 지금 어디 ----------------------------------------------------------
    def set_current(self, page: str, index: int = -1) -> None:
        """지금 보이는 화면을 메뉴에 칠한다 (누른 것이 아니어도 - 예: 홈 타일을 눌러 옮겨 갔을 때)."""

        self._current = (page, index)
        self.home_item.setChecked(page == HOME)
        self.scan_head.set_active(page == SCAN)
        for position, item in enumerate(self.scan_items):
            item.setChecked(page == SCAN and position == index)
        if self.scan_items:
            self.scan_items[0].parentWidget().update()   # 줄기의 빛나는 데까지

    def current(self) -> Tuple[str, int]:
        return self._current

    # -- 글 -----------------------------------------------------------------
    def retranslate(self) -> None:
        self.brand_name.setText(i18n.t("shell.brand"))
        self.glance_label.setText(i18n.t("shell.group.glance"))
        self.manage_label.setText(i18n.t("shell.group.manage"))
        self.tools_label.setText(i18n.t("shell.group.tools"))
        self.home_item.setText(i18n.t("tab.home"))
        self.scan_head.setText(i18n.t("tab.scan"))
        for item, key in zip(self.scan_items, self._scan_keys):
            item.setText(i18n.t(key))
        self.reports_item.setText(i18n.t("shell.reports"))
        self.accounts_item.setText(i18n.t("shell.accounts"))
        self.version_label.setText(i18n.t("shell.version", version=__version__))
        self.theme_choice.light_btn.setText(i18n.t("shell.theme.light"))
        self.theme_choice.dark_btn.setText(i18n.t("shell.theme.dark"))
        self.set_theme_tip()
        self.language_btn.setToolTip(i18n.t("menu.language"))
        self.status_card.retranslate()

    def set_tool_text(self, name: str, text: str) -> None:
        if name in self.tool_items:
            self.tool_items[name].setText(text)

    def set_theme_tip(self) -> None:
        """라이트 / 다크 툴팁 - 어디에 남나, 환경변수가 정해 두었으면 그것이 먼저라는 것."""

        tip = i18n.t("shell.theme.tip", path=str(theme.env_file()), name=theme.THEME_ENV)
        override = theme.env_override()
        if override:
            tip += "\n" + i18n.t("shell.theme.tip_env", name=theme.THEME_ENV, value=override)
        self.theme_choice.setToolTip(tip)

    def set_mode(self, text: str, kind: str, tip: str) -> None:
        """상표 밑 모드 알약 - `관리자 · jioh` / `보기 전용`, 툴팁은 이 창이 하는 것."""

        self.mode_chip.setText(text)
        self.mode_chip.set_kind(kind)
        self.mode_chip.setToolTip(tip)
        self.mode_chip.setVisible(bool(text))

    def restyle(self) -> None:
        """화면 색을 바꾼 뒤 - 그림을 다시 그리고 아이콘을 새 색으로."""

        self.language_btn.setIcon(icons.icon("globe", theme.TEXT_MUTED))
        self.theme_choice.set_mode(theme.mode())
        for widget in self.findChildren(QWidget):
            QWidget.update(widget)   # PySide6 의 표 · 목록은 update(index) 만 받는다


def _host() -> str:
    try:
        return socket.gethostname().split(".")[0]
    except Exception:  # noqa: BLE001 - 이름은 꾸밈일 뿐
        return ""


# -- 화면 머리 -------------------------------------------------------------------

class StatusDot(QWidget):
    """빛나는 점 하나 - 둘레에 같은 색이 옅게 번진다."""

    def __init__(self, size: int = 8, parent=None):
        super().__init__(parent)
        self._size = size
        self._color = ""
        self.setFixedSize(size + 8, size + 8)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def set_color(self, color: str) -> None:
        self._color = color
        self.update()

    def color(self) -> str:
        return self._color

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        color = self._color or theme.TEXT_FAINT
        center = QRectF(self.rect()).center()
        radius = self._size / 2
        painter.setBrush(tinted(color, 0.22))
        painter.drawEllipse(center, radius + 4.0, radius + 4.0)
        painter.setBrush(QColor(color))
        painter.drawEllipse(center, radius, radius)
        painter.end()


class DfChip(QFrame):
    """화면 머리의 '지금 값' 칩 - 점, 마지막으로 df 를 읽은 시각과 나이, 늦으면 따로 알약.

    예전에는 '마지막 수집 14:32 · 3분 전' 회색 글이었고, 수집이 멈추면 그 자리가 주황 경고
    문장으로 바뀌어 시각이 사라졌다 (점검 10). 시각은 늘 보통 색으로 두고 '늦음' 은 알약
    하나로 따로 세운다 - 긴 문장은 툴팁에. 점은 살아 있으면 초록, 늦으면 주황, 아직 한
    번도 못 읽었으면 흐리다."""

    FRESH, LATE, NEVER = "fresh", "late", "never"
    HEIGHT = 34

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("dfChip")
        self.setFixedHeight(self.HEIGHT)
        self._row = QHBoxLayout(self)
        self._row.setSpacing(6)
        self.dot = StatusDot()
        self._row.addWidget(self.dot, 0, Qt.AlignVCenter)
        self.label = QLabel()
        self.label.setObjectName("dfText")
        self._row.addWidget(self.label, 0, Qt.AlignVCenter)
        self.late = Chip("", "tier_alert")
        self.late.setVisible(False)
        self._row.addWidget(self.late, 0, Qt.AlignVCenter)
        self._state = self.NEVER
        self.show_state("", self.NEVER)

    def show_state(self, text: str, state: str, late: str = "", tip: str = "") -> None:
        """`state` 는 FRESH / LATE / NEVER. `late` 는 늦을 때 알약 글, `tip` 은 툴팁 전부."""

        self._state = state
        self.label.setText(text)
        self.late.setText(late)
        showing = state == self.LATE and bool(late)
        self.late.setVisible(showing)
        self._row.setContentsMargins(8, 3, 5 if showing else 14, 3)
        self.setToolTip(tip)
        self.restyle()

    def restyle(self) -> None:
        """점의 색 - 화면 색을 바꾼 뒤에도 부른다."""

        self.dot.set_color({
            self.FRESH: theme.tier_color(tiers.NORMAL),
            self.LATE: theme.tier_color(tiers.ALERT),
        }.get(self._state, theme.TEXT_FAINT))

    def state(self) -> str:
        return self._state

    def text(self) -> str:
        return self.label.text()


class PageHeader(QWidget):
    """화면 머리 - 큰 구역 아이콘, (상세 스캔이면) 위에 '상세 스캔 ›', 제목, 한 줄 설명, 오른쪽 동작.

    오른쪽 동작은 화면마다 다르다 (`set_actions`) - 홈은 df 칩·찾기·새로고침, 상세 스캔은
    계정 고르기·폴더 펼쳐 보기 등. 위젯은 부르는 쪽이 만든 것을 옮겨 단다."""

    crumb_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("pageHeader")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        self.tile = IconTile("home", HOME, 48, solid=True)
        row.addWidget(self.tile, 0, Qt.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.crumb = QPushButton()
        self.crumb.setObjectName("crumb")
        self.crumb.setVisible(False)
        self.crumb.clicked.connect(self.crumb_clicked)
        crumb_row = QHBoxLayout()
        crumb_row.setSpacing(0)
        crumb_row.addWidget(self.crumb)
        crumb_row.addStretch(1)
        words.addLayout(crumb_row)
        self.title = QLabel()
        self.title.setObjectName("pageTitle")
        words.addWidget(self.title)
        self.subtitle = widgets.ElidedLabel()
        self.subtitle.setObjectName("muted")
        words.addWidget(self.subtitle)
        row.addLayout(words, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        row.addLayout(self.actions)
        self._shown: List[QWidget] = []
        self._hue = HOME

    def set_page(self, color, icon: str, title: str, subtitle: str = "", crumb: str = "") -> None:
        self._hue = color
        self.tile.set_icon(icon, color)
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.subtitle.setVisible(bool(subtitle))
        self.crumb.setText(f"{crumb}  ›" if crumb else "")
        self.crumb.setVisible(bool(crumb))
        self.crumb.setProperty("hue", color if isinstance(color, str) else "")
        self.crumb.style().unpolish(self.crumb)
        self.crumb.style().polish(self.crumb)

    def set_subtitle(self, text: str) -> None:
        self.subtitle.setText(text)
        self.subtitle.setVisible(bool(text))

    def set_actions(self, widgets_: List[QWidget]) -> None:
        """오른쪽 동작을 바꾼다. 내려놓는 위젯은 숨기기만 한다 (다시 쓴다)."""

        for widget in self._shown:
            if widget not in widgets_:
                widget.setVisible(False)
        for widget in widgets_:
            if self.actions.indexOf(widget) < 0:
                self.actions.addWidget(widget)
            widget.setVisible(True)
        # 순서를 맞춘다.
        for position, widget in enumerate(widgets_):
            self.actions.removeWidget(widget)
            self.actions.insertWidget(position, widget)
        self._shown = list(widgets_)

    def shown_actions(self) -> List[QWidget]:
        return list(self._shown)


class Toast(QFrame):
    """화면 오른쪽 아래에 잠깐 떴다 사라지는 알림 (시안 v2 7단계).

    새로고침·보고서 만들기처럼 **누른 사람이 끝났는지 궁금한 일**에만 쓴다 - 아래 상태 줄의
    글자는 눈이 안 가는 곳이라 끝난 줄 모르고 또 눌렀다. 몇 초 뒤 저절로 사라지고 X 로 바로
    닫는다. 창 크기가 바뀌면 그 모서리에 따라 붙는다. 나타나고 사라질 때 짧게 흐려진다
    (`motion_enabled` 가 꺼져 있으면 바로)."""

    SHOW_MS = 4500
    FADE_MS = 180
    MARGIN = 24
    KINDS = {"done": ("check", "tier_normal"), "error": ("warn", "tier_emergency")}

    def __init__(self, host: QWidget, bottom: int = MARGIN):
        super().__init__(host)
        # 아래 여백 - 대화상자는 아래 단추 줄(닫기) 위에 뜨게 더 띄운다.
        self.bottom = bottom
        self.setObjectName("toast")
        self.setAttribute(Qt.WA_StyledBackground, True)
        box = QHBoxLayout(self)
        box.setContentsMargins(12, 10, 8, 10)
        box.setSpacing(12)
        self.badge = IconTile("check", "tier_normal", 26)
        box.addWidget(self.badge, 0, Qt.AlignVCenter)
        self.label = QLabel()
        self.label.setObjectName("toastText")
        box.addWidget(self.label, 1, Qt.AlignVCenter)
        self.close_button = QToolButton()
        self.close_button.setObjectName("toastClose")
        self.close_button.setIcon(icons.icon("x", theme.TEXT_MUTED))
        self.close_button.setCursor(Qt.PointingHandCursor)
        self.close_button.setToolTip(i18n.t("common.close"))
        self.close_button.clicked.connect(self.dismiss)
        box.addWidget(self.close_button, 0, Qt.AlignVCenter)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(1.0)
        self.setGraphicsEffect(self._effect)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setDuration(self.FADE_MS)
        self._fade.finished.connect(self._faded)
        host.installEventFilter(self)
        self.hide()

    def text(self) -> str:
        return self.label.text()

    def show_text(self, text: str, kind: str = "done") -> None:
        icon, color = self.KINDS.get(kind, self.KINDS["done"])
        self.badge.set_icon(icon, color)
        self.label.setText(text)
        self._fade.stop()
        if not self.isVisible():
            self._effect.setOpacity(0.0)
        self.adjustSize()
        self._place()
        self.raise_()
        self.show()
        self._fade_to(1.0)
        self._timer.start(self.SHOW_MS)

    def dismiss(self) -> None:
        self._timer.stop()
        if self.isVisible():
            self._fade_to(0.0)

    def _fade_to(self, target: float) -> None:
        if not motion_enabled():
            self._effect.setOpacity(target)
            self._faded()
            return
        self._fade.stop()
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(target)
        self._fade.start()

    def _faded(self) -> None:
        if self._effect.opacity() <= 0.01:
            self.hide()
            self._effect.setOpacity(1.0)

    def _place(self) -> None:
        host = self.parentWidget()
        if host is None:
            return
        size = self.sizeHint().expandedTo(self.minimumSizeHint())
        width = min(size.width(), max(120, host.width() - 2 * self.MARGIN))
        self.setGeometry(host.width() - width - self.MARGIN, host.height() - size.height() - self.bottom,
                         width, size.height())

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt 규약
        if watched is self.parentWidget() and event.type() == QEvent.Resize and self.isVisible():
            self._place()
        return False


def motion_enabled() -> bool:
    """흐려지기·쪽 바꿈 같은 움직임을 쓸까. `STORAGE_MANAGER_MOTION=off` 면 끈다.

    원격 화면(VNC · X 전달)에서는 움직임 한 번이 화면 전체를 몇 번 다시 보내 오히려 느리다."""

    return os.environ.get("STORAGE_MANAGER_MOTION", "").strip().lower() not in ("off", "0", "no", "false")


class PageFade(QObject):
    """쪽을 바꿀 때 새 쪽이 짧게 떠오른다 (`QStackedWidget`/`QTabWidget` 의 currentChanged).

    끝나면 흐림 효과를 뗀다 - 표가 큰 쪽에 효과가 붙어 있으면 그리기마다 한 번 더 그린다."""

    FADE_MS = 140

    def __init__(self, stack, parent=None):
        super().__init__(parent or stack)
        self._stack = stack
        self._animation = None
        stack.currentChanged.connect(self._changed)

    def _changed(self, _index: int) -> None:
        page = self._stack.currentWidget()
        if page is None or not motion_enabled() or not page.isVisible():
            return
        if self._animation is not None:
            self._animation.stop()
            self._finish()
        effect = QGraphicsOpacityEffect(page)
        effect.setOpacity(0.0)
        page.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(self.FADE_MS)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.finished.connect(self._finish)
        self._animation = animation
        self._page = page
        animation.start()

    def running(self) -> bool:
        return self._animation is not None

    def _finish(self) -> None:
        if self._animation is None:
            return
        self._animation = None
        page = getattr(self, "_page", None)
        self._page = None
        if page is not None:
            page.setGraphicsEffect(None)
