"""작은 선 아이콘 - 옆 메뉴, 화면 머리, 단추.

그림 파일을 싣지 않고 경로를 여기서 그린다. SVG 그림 플러그인(QtSvg)은 장비에 따라 없을 수
있어 (`theme.arrow_images` 와 같은 까닭) SVG 의 경로 글을 직접 읽어 `QPainterPath` 로 만든다.
모양은 24칸 격자, 선 두께 1.9, 끝은 둥글게 - 2026-12 시안과 같은 그림이다.

읽는 것은 아이콘에 쓰는 만큼뿐이다: `path`(M L H V C S Q A Z, 대·소문자), `circle`, `ellipse`,
`rect`(rx). 회전한 타원 호는 쓰지 않는다.
"""

from __future__ import annotations

import math
import re
from typing import Dict, List, Tuple

ICONS: Dict[str, str] = {
    "home": '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/><path d="M10 21v-6h4v6"/>',
    "moon": '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
    "sun": ('<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2"/><path d="M12 19.5v2"/>'
            '<path d="M2.5 12h2"/><path d="M19.5 12h2"/><path d="m5.3 5.3 1.4 1.4"/>'
            '<path d="m17.3 17.3 1.4 1.4"/><path d="m5.3 18.7 1.4-1.4"/><path d="m17.3 6.7 1.4-1.4"/>'),
    "doc": '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5"/><path d="M9 13h7"/><path d="M9 17h7"/>',
    "users": ('<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.8-3.6 3.4-5.5 6.5-5.5s5.7 1.9 6.5 5.5"/>'
              '<path d="M16 4.5a3.5 3.5 0 0 1 0 7"/><path d="M18 14.8c2 .7 3.2 2.5 3.6 5.2"/>'),
    "pulse": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "trend": '<path d="M4 16 10 10l4 4 6-7"/><path d="M15 7h5v5"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "db": ('<ellipse cx="12" cy="6" rx="7" ry="2.5"/><path d="M5 6v6c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5V6"/>'
           '<path d="M5 12v6c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5v-6"/>'),
    "refresh": '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
    "chev": '<path d="m9 6 6 6-6 6"/>',
    "back": '<path d="m15 6-6 6 6 6"/>',
    "down": '<path d="m6 9 6 6 6-6"/>',
    "up": '<path d="m6 15 6-6 6 6"/>',
    "warn": '<path d="M12 4 21 20H3z"/><path d="M12 10v4"/><path d="M12 17h.01"/>',
    "check": '<path d="m5 12 5 5 9-10"/>',
    "x": '<path d="M6 6l12 12M18 6 6 18"/>',
    "copy": ('<rect x="8" y="8" width="12" height="12" rx="2"/>'
             '<path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>'),
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "term": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m7 9 3 3-3 3"/><path d="M13 15h4"/>',
    "stop": '<rect x="7" y="7" width="10" height="10" rx="1.5"/>',
    "play": '<path d="M8 5.5v13l10.5-6.5z"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "layers": '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "gauge": '<path d="M4 16a8 8 0 1 1 16 0"/><path d="m12 16 4-5"/>',
    "dots": '<circle cx="5.5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="18.5" cy="12" r="1.2"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v6"/><path d="M12 7.5h.01"/>',
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
    "text": '<path d="M5 6h14"/><path d="M5 10h14"/><path d="M5 14h9"/><path d="M5 18h11"/>',
    "palette": ('<circle cx="12" cy="12" r="9"/><circle cx="8" cy="10" r="1.3"/>'
                '<circle cx="12" cy="7.5" r="1.3"/><circle cx="16" cy="10" r="1.3"/>'),
    "globe": ('<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/>'
              '<path d="M12 3c2.5 2.6 3.7 5.6 3.7 9s-1.2 6.4-3.7 9c-2.5-2.6-3.7-5.6-3.7-9S9.5 5.6 12 3z"/>'),
    "tool": '<path d="M14.5 6.5a4 4 0 0 0 5 5L12 19a2.1 2.1 0 0 1-3-3l7.5-7.5a4 4 0 0 0-2-2z"/>',
    "list": '<path d="M9 6h11"/><path d="M9 12h11"/><path d="M9 18h11"/><path d="M4.5 6h.01"/><path d="M4.5 12h.01"/><path d="M4.5 18h.01"/>',
    # 옆 메뉴 상세 스캔 쪽마다 (2026-12-20 "사이드바 메뉴가 심심해")
    "file": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4.5 21c.9-4 3.8-6.2 7.5-6.2s6.6 2.2 7.5 6.2"/>',
    "shield": '<path d="M12 3 4.5 6v5.5c0 4.6 3.1 8.2 7.5 9.5 4.4-1.3 7.5-4.9 7.5-9.5V6z"/><path d="m8.8 12.2 2.3 2.3 4.2-4.6"/>',
    "bars": '<path d="M4 20h16"/><path d="M7 16v-4"/><path d="M12 16V7"/><path d="M17 16v-7"/>',
    "noentry": '<circle cx="12" cy="12" r="9"/><path d="m5.7 5.7 12.6 12.6"/>',
    "save": '<path d="M12 4v11"/><path d="m7.5 10.8 4.5 4.5 4.5-4.5"/><path d="M5 20h14"/>',
    "listcheck": ('<path d="m3.5 7 1.8 1.8L8.5 5.5"/><path d="m3.5 15 1.8 1.8 3.2-3.3"/>'
                  '<path d="M12 7h8.5"/><path d="M12 15h8.5"/>'),
}

_TAG = re.compile(r"<(path|circle|ellipse|rect)\b([^>]*)/?>")
_ATTR = re.compile(r'([\w-]+)="([^"]*)"')
_TOKEN = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")

# 명령마다 숫자 몇 개
_ARGS = {"m": 2, "l": 2, "h": 1, "v": 1, "c": 6, "s": 4, "q": 4, "t": 2, "a": 7, "z": 0}


def parse(markup: str) -> List[Tuple[str, dict]]:
    """`<path d=".."/>` 들을 `(태그, 속성)` 으로."""

    return [(tag, dict(_ATTR.findall(attrs))) for tag, attrs in _TAG.findall(markup)]


def _arc_center(x1, y1, rx, ry, large, sweep, x2, y2):
    """SVG 끝점 호를 중심·각으로 (SVG 1.1 F.6.5, 회전 없는 타원). `(cx, cy, rx, ry, θ1, Δθ)`
    또는 반지름이 0 이면 None (그때는 곧은 선)."""

    if rx == 0 or ry == 0:
        return None
    rx, ry = abs(rx), abs(ry)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    scale = (dx * dx) / (rx * rx) + (dy * dy) / (ry * ry)
    if scale > 1:
        rx, ry = rx * math.sqrt(scale), ry * math.sqrt(scale)
    numerator = rx * rx * ry * ry - rx * rx * dy * dy - ry * ry * dx * dx
    denominator = rx * rx * dy * dy + ry * ry * dx * dx
    factor = math.sqrt(max(0.0, numerator / denominator)) if denominator else 0.0
    if large == sweep:
        factor = -factor
    cxp, cyp = factor * rx * dy / ry, -factor * ry * dx / rx
    cx, cy = cxp + (x1 + x2) / 2, cyp + (y1 + y2) / 2

    def angle(ux, uy, vx, vy):
        dot = ux * vx + uy * vy
        length = math.hypot(ux, uy) * math.hypot(vx, vy)
        value = math.acos(max(-1.0, min(1.0, dot / length))) if length else 0.0
        return -value if ux * vy - uy * vx < 0 else value

    start = angle(1, 0, (dx - cxp) / rx, (dy - cyp) / ry)
    delta = angle((dx - cxp) / rx, (dy - cyp) / ry, (-dx - cxp) / rx, (-dy - cyp) / ry)
    if not sweep and delta > 0:
        delta -= 2 * math.pi
    elif sweep and delta < 0:
        delta += 2 * math.pi
    return cx, cy, rx, ry, start, delta


def path_from_d(d: str):
    """SVG `d` 글을 `QPainterPath` 로."""

    from ..qt.QtCore import QPointF, QRectF
    from ..qt.QtGui import QPainterPath

    path = QPainterPath()
    tokens = _TOKEN.findall(d)
    index = 0
    command = None
    x = y = 0.0
    start_x = start_y = 0.0
    last_control = None   # S·T 가 되비출 직전 조절점
    while index < len(tokens):
        token = tokens[index]
        if token.isalpha():
            command = token
            index += 1
            if command in "Zz":
                path.closeSubpath()
                x, y = start_x, start_y
                last_control = None
                continue
        if command is None:
            break
        count = _ARGS[command.lower()]
        values = [float(value) for value in tokens[index:index + count]]
        if len(values) < count:
            break
        index += count
        relative = command.islower()
        kind = command.lower()
        if kind == "m":
            x, y = (x + values[0], y + values[1]) if relative else (values[0], values[1])
            path.moveTo(x, y)
            start_x, start_y = x, y
            # 이어지는 숫자 쌍은 선이다 (SVG 규칙).
            command = "l" if relative else "L"
            last_control = None
        elif kind == "l":
            x, y = (x + values[0], y + values[1]) if relative else (values[0], values[1])
            path.lineTo(x, y)
            last_control = None
        elif kind == "h":
            x = x + values[0] if relative else values[0]
            path.lineTo(x, y)
            last_control = None
        elif kind == "v":
            y = y + values[0] if relative else values[0]
            path.lineTo(x, y)
            last_control = None
        elif kind in "cs":
            if kind == "c":
                c1x, c1y, c2x, c2y, ex, ey = values
                if relative:
                    c1x, c1y, c2x, c2y, ex, ey = c1x + x, c1y + y, c2x + x, c2y + y, ex + x, ey + y
            else:
                c2x, c2y, ex, ey = values
                if relative:
                    c2x, c2y, ex, ey = c2x + x, c2y + y, ex + x, ey + y
                c1x, c1y = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control else (x, y)
            path.cubicTo(QPointF(c1x, c1y), QPointF(c2x, c2y), QPointF(ex, ey))
            last_control = (c2x, c2y)
            x, y = ex, ey
        elif kind in "qt":
            if kind == "q":
                qx, qy, ex, ey = values
                if relative:
                    qx, qy, ex, ey = qx + x, qy + y, ex + x, ey + y
            else:
                ex, ey = values
                if relative:
                    ex, ey = ex + x, ey + y
                qx, qy = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control else (x, y)
            path.quadTo(QPointF(qx, qy), QPointF(ex, ey))
            last_control = (qx, qy)
            x, y = ex, ey
        elif kind == "a":
            rx, ry, _rotation, large, sweep, ex, ey = values
            if relative:
                ex, ey = ex + x, ey + y
            arc = _arc_center(x, y, rx, ry, int(large), int(sweep), ex, ey)
            if arc is None:
                path.lineTo(ex, ey)
            else:
                cx, cy, rx, ry, start, delta = arc
                # SVG 는 y 가 아래로 늘고 각이 시계 방향, Qt 의 arcTo 는 반시계가 양수다.
                path.arcTo(QRectF(cx - rx, cy - ry, 2 * rx, 2 * ry),
                           -math.degrees(start), -math.degrees(delta))
            x, y = ex, ey
            last_control = None
    return path


_CACHE: Dict[str, object] = {}


def shape(name: str):
    """아이콘 하나의 `QPainterPath` (24칸 격자)."""

    if name in _CACHE:
        return _CACHE[name]
    from ..qt.QtCore import QRectF
    from ..qt.QtGui import QPainterPath

    whole = QPainterPath()
    for tag, attrs in parse(ICONS[name]):
        number = lambda key, default=0.0: float(attrs.get(key, default))  # noqa: E731
        if tag == "path":
            whole.addPath(path_from_d(attrs.get("d", "")))
        elif tag == "circle":
            r = number("r")
            whole.addEllipse(QRectF(number("cx") - r, number("cy") - r, 2 * r, 2 * r))
        elif tag == "ellipse":
            rx, ry = number("rx"), number("ry")
            whole.addEllipse(QRectF(number("cx") - rx, number("cy") - ry, 2 * rx, 2 * ry))
        elif tag == "rect":
            radius = number("rx")
            whole.addRoundedRect(QRectF(number("x"), number("y"), number("width"), number("height")),
                                 radius, radius)
    _CACHE[name] = whole
    return whole


def paint(painter, name: str, rect, color, width: float = 1.9) -> None:
    """`rect`(QRectF) 안에 아이콘을 선으로 그린다. 그리는 쪽의 펜·변환은 되돌려 둔다."""

    from ..qt.QtCore import Qt
    from ..qt.QtGui import QColor, QPainter, QPen

    if name not in ICONS:
        return
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(rect.x(), rect.y())
    scale = min(rect.width(), rect.height()) / 24.0
    painter.scale(scale, scale)
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(shape(name))
    painter.restore()


def pixmap(name: str, size: int, color, width: float = 1.9, ratio: float = 1.0):
    """아이콘 그림 (`QPixmap`) - 화면 배율(`ratio`)만큼 촘촘하게."""

    from ..qt.QtCore import QRectF, Qt
    from ..qt.QtGui import QPainter, QPixmap

    image = QPixmap(int(size * ratio), int(size * ratio))
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    paint(painter, name, QRectF(0, 0, size, size), color, width)
    painter.end()
    return image


def icon(name: str, color, size: int = 16):
    """단추에 붙일 `QIcon`. 색은 그릴 때의 테마 색이다 - 화면을 바꾸면 다시 만든다."""

    from ..qt.QtGui import QGuiApplication, QIcon

    app = QGuiApplication.instance()
    ratio = app.devicePixelRatio() if app is not None else 1.0
    return QIcon(pixmap(name, size, color, ratio=max(1.0, ratio)))
