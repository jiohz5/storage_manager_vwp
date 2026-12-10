"""계정관리 설정 '스캔 일정' 의 공휴일 고르기 (2026-12-06 사용자 결정).

고른 날은 주말처럼 전날 22시부터 다음 날 06시까지 쭉 돈다 (`scan_window.DaysOff`).
카드 안에서는 알약 하나 - `3일 · 다음 12/25(목)`. 누르면 달력이 뜨고, 날을 누르면 넣거나
뺀다. 고른 날은 달력에서 강조 면, 아래에 다가오는 날 목록 (누르면 뺌)."""

from __future__ import annotations

from datetime import date
from typing import Iterable, List, Optional

from ..qt import sip
from ..qt.QtCore import QDate, QRectF, Qt, pyqtSignal
from ..qt.QtGui import QColor, QFont, QPainter, QTextCharFormat
from ..qt.QtWidgets import (
    QCalendarWidget,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QToolButton,
    QWidget,
    QWidgetAction,
)

from .. import i18n
from . import icons, theme


def _day(qdate) -> date:
    """QDate -> date. PyQt5 의 `toPyDate()` 는 PySide6 에 없다 (`toPython()`) - 둘 다 되는 셋으로."""

    return date(qdate.year(), qdate.month(), qdate.day())

# 메뉴에 늘어놓는 다가오는 날 수 - 넘으면 '외 N일' (달력에서는 다 보인다).
MENU_LIST_LIMIT = 12
NEWLINE = chr(10)


def day_text(day: date) -> str:
    """`12/25(목)` - 상세 스캔 밤 이름과 같은 꼴 (`scan_overview.day_text`)."""

    weekdays = i18n.t("overview.weekdays").split(",")
    return i18n.t("overview.day", month=day.month, day=day.day, weekday=weekdays[day.weekday()])


def _to_date(value) -> Optional[date]:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        return None


class _Calendar(QCalendarWidget):
    """고른 날은 칸을 직접 그린다 - 파랑 면에 흰 굵은 글.

    글 서식(`setDateTextFormat`)의 면은 커서(마지막 누른 날)가 있는 칸에서 선택 칠에 덮여,
    방금 넣은 날만 고른 것처럼 안 보였다."""

    def __init__(self, is_chosen, parent=None):
        super().__init__(parent)
        self._is_chosen = is_chosen

    def paintCell(self, painter, rect, qdate):  # noqa: N802 (Qt 이름)
        # Qt 가 부르는 그리기 안에서 예외가 새면 프로세스가 통째로 죽는다 (종료 139) - 못
        # 물으면 보통 칸으로.
        try:
            chosen = bool(self._is_chosen(_day(qdate)))
        except Exception:  # pragma: no cover - 방어
            chosen = False
        if not chosen:
            super().paintCell(painter, rect, qdate)
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.ACCENT_FILL))
        painter.drawRoundedRect(QRectF(rect).adjusted(2, 2, -2, -2), 6, 6)
        font = QFont(painter.font())
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(theme.ON_ACCENT))
        painter.drawText(rect, Qt.AlignCenter, str(qdate.day()))
        painter.restore()


class HolidayPicker(QWidget):
    """고른 공휴일. `dates()` 는 `"YYYY-MM-DD"` 글의 목록 (차례대로) - 설정에 그대로 쓴다."""

    changed = pyqtSignal()

    def __init__(self, values: Iterable[str] = (), today: Optional[date] = None, parent=None):
        super().__init__(parent)
        # 카드 면이 비치게 (색 없음). 이 위젯에만 - 이름 없이 걸면 자식인 메뉴 · 달력까지 번져
        # 날짜 칸이 투명(검정)이 됐다.
        self.setObjectName("holidayPicker")
        self.setStyleSheet("QWidget#holidayPicker { background: transparent; }")
        self._today = today
        self._days = set()
        self.calendar: Optional[QCalendarWidget] = None
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.button = QPushButton()
        self.button.setObjectName("chipButton")
        self.button.setProperty("tone", "plain")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.clicked.connect(self.open_menu)
        row.addWidget(self.button)
        self.set_dates(values)

    # -- 값 ---------------------------------------------------------------
    def today(self) -> date:
        return self._today or date.today()

    def dates(self) -> List[str]:
        return [day.isoformat() for day in sorted(self._days)]

    def set_dates(self, values: Iterable[str]) -> None:
        days = {_to_date(value) for value in values or ()}
        days.discard(None)
        if days == self._days and self.button.text():
            return
        self._days = days
        self._refresh()
        self.changed.emit()

    def toggle(self, day: date) -> None:
        """그날을 넣거나 (이미 있으면) 뺀다."""

        days = set(self._days)
        if day in days:
            days.discard(day)
        else:
            days.add(day)
        self.set_dates(item.isoformat() for item in days)

    def remove_past(self) -> None:
        self.set_dates(day.isoformat() for day in self.upcoming())

    def upcoming(self) -> List[date]:
        return sorted(day for day in self._days if day >= self.today())

    def past(self) -> List[date]:
        return sorted(day for day in self._days if day < self.today())

    # -- 보이기 -----------------------------------------------------------
    def _refresh(self) -> None:
        upcoming, past = self.upcoming(), self.past()
        if upcoming:
            text = i18n.t("accounts.holidays.summary", count=len(upcoming), next=day_text(upcoming[0]))
        elif past:
            text = i18n.t("accounts.holidays.past_only", count=len(past))
        else:
            text = i18n.t("accounts.holidays.none")
        self.button.setText(text + "  ▾")
        lines = [i18n.t("accounts.holidays.tip_pick")]
        if upcoming:
            lines.append(" · ".join(day_text(day) for day in upcoming))
        if past:
            lines.append(i18n.t("accounts.holidays.tip_past", count=len(past)))
        self.button.setToolTip(NEWLINE.join(lines))
        if self.calendar is not None and not sip.isdeleted(self.calendar):
            self._paint_calendar()

    def _paint_calendar(self) -> None:
        """고른 날 - 면과 글은 `_Calendar.paintCell` 이 그리고, 서식에는 굵게만 (읽는 쪽 · 시험용).
        다시 칠하기 전에 예전 서식을 지운다."""

        calendar = self.calendar
        calendar.setDateTextFormat(QDate(), QTextCharFormat())
        chosen = QTextCharFormat()
        chosen.setFontWeight(QFont.Bold)
        for day in self._days:
            calendar.setDateTextFormat(QDate(day.year, day.month, day.day), chosen)
        calendar.updateCells()

    def build_menu(self) -> QMenu:
        """달력 하나와 (있으면) 다가오는 날 목록 · 지난 날 빼기."""

        menu = QMenu(self)
        calendar = _Calendar(lambda day: day in self._days)
        calendar.setGridVisible(False)
        calendar.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        calendar.setFirstDayOfWeek(Qt.Sunday)
        upcoming = self.upcoming()
        page = upcoming[0] if upcoming else self.today()
        calendar.setSelectedDate(QDate(page.year, page.month, page.day))
        calendar.setToolTip(i18n.t("accounts.holidays.tip_pick"))
        # 앞뒤 달 단추 - Qt 기본은 초록 화살표 그림이다.
        for name, icon in (("qt_calendar_prevmonth", "back"), ("qt_calendar_nextmonth", "chev")):
            button = calendar.findChild(QToolButton, name)
            if button is not None:
                button.setIcon(icons.icon(icon, theme.TEXT))
        self.calendar = calendar
        self._paint_calendar()
        calendar.clicked.connect(lambda picked: self.toggle(_day(picked)))
        holder = QWidgetAction(menu)
        holder.setDefaultWidget(calendar)
        menu.addAction(holder)
        if upcoming:
            menu.addSeparator()
            for day in upcoming[:MENU_LIST_LIMIT]:
                action = menu.addAction(i18n.t("accounts.holidays.remove_one", day=day_text(day)))
                action.triggered.connect(lambda _checked=False, day=day: self.toggle(day))
            if len(upcoming) > MENU_LIST_LIMIT:
                more = menu.addAction(i18n.t("accounts.holidays.more", count=len(upcoming) - MENU_LIST_LIMIT))
                more.setEnabled(False)
        past = self.past()
        if past:
            menu.addSeparator()
            menu.addAction(i18n.t("accounts.holidays.remove_past", count=len(past)), self.remove_past)
        return menu

    def open_menu(self) -> None:
        menu = self.build_menu()
        menu.exec(self.button.mapToGlobal(self.button.rect().bottomLeft()))
        menu.deleteLater()
