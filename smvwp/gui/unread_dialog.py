"""못 읽은 곳 - 단계 알약 줄과 자리마다 한 줄 (`unread`, 2026-12-16).

사용자: "권한이 어디가 없는지, 없어서 들어가질 못했는지, 어떤 단계로 실패했는지 · 그래서 뭘 못 얻은 건지".
요약 탭 '살펴볼 것' 옆의 '못 읽은 곳 N' 알약이 연다.

- 위: 단계마다 알약 (계정 입구 · 맨 위 폴더 · 안쪽 폴더 · 파일 · 시간 초과 · 모름) - 툴팁에 그 단계의 뜻.
- 표: 계정 · 단계 · 자리 · 사유 · 들어감 · 못 얻은 것. 줄 툴팁에 할 일.
- 아래 '왜 못 열었나' (2026-12-20 사용자 "권한 없어 못 열어 본 프로젝트의 사유가 무엇인지 좀 더 잘? 무슨
  의미인지도"): 고른 줄의 사유 · 단계 · 들어감 알약, 그 단계의 뜻, 권한 없음이면 그 자리의 주인 · 그룹 ·
  권한을 세 칸 그림으로 (`access_why` - stat 만, 안을 읽지 않는다) 과 이 창의 사용자가 어느 칸이라 무엇이
  막혔는지, 못 얻은 것, 할 일 + 확인 명령.
- 복사: 한 자리 한 줄 (탭으로 나눔) - 붙여 넣어 묻기 좋게.

이 창은 스토리지에 아무것도 쓰지 않는다 (읽은 기록과 stat 만).
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

from ..qt.QtCore import QLineF, QRectF, Qt
from ..qt.QtGui import QColor, QFontDatabase, QPainter, QPen
from ..qt.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import access_why, i18n, partial_read, unread
from ..scheduler import ThreadWorker
from . import theme, widgets
from .overview_widgets import Chip
from .paint_guard import safe_paint

NEWLINE = chr(10)
# 단계 -> 알약 종류 (들어가지 못한 것일수록 진하게)
STAGE_CHIPS = {
    unread.STAGE_ACCOUNT: "tier_emergency", unread.STAGE_TOP: "tier_alert", unread.STAGE_INNER: "tier_warn",
    unread.STAGE_FILE: "soft", unread.STAGE_TIMEOUT: "doing", unread.STAGE_UNKNOWN: "unseen",
}
# 사유 -> 알약 종류 (권한 없음이 가장 진하다)
REASON_CHIPS = {
    partial_read.DENIED: "tier_alert", partial_read.STALE: "tier_warn", partial_read.IO: "tier_warn",
    partial_read.GONE: "soft", partial_read.LONG: "soft", partial_read.OTHER: "soft",
    unread.REASON_EMPTY: "tier_warn", unread.REASON_TIMEOUT: "doing",
}
ENTERED_CHIPS = {True: "soft", False: "tier_warn", None: "unseen"}
COLUMNS = ("unread.col.account", "unread.col.stage", "unread.col.path", "unread.col.reason",
           "unread.col.entered", "unread.col.lost")
(COL_ACCOUNT, COL_STAGE, COL_PATH, COL_REASON, COL_ENTERED, COL_LOST) = range(len(COLUMNS))


def stage_name(stage: str) -> str:
    return i18n.t(f"unread.stage.{stage}")


def reason_name(reason: str) -> str:
    if reason in partial_read.REASONS:
        return partial_read.reason_name(reason)
    return i18n.t(f"unread.reason.{reason}")


def lost_text(place) -> str:
    return " · ".join(i18n.t(f"unread.lost.{key}") for key in place.lost)


def entered_text(entered) -> str:
    return i18n.t({True: "unread.entered.yes", False: "unread.entered.no"}.get(entered, "unread.entered.unknown"))


def todo(place) -> str:
    """그 자리에 할 일 - 단계 한 줄 + 사유 한 줄 (사유가 `partial_read` 것이면 그 글)."""

    lines = [i18n.t(f"unread.stage.{place.stage}_tip")]
    if place.reason in partial_read.REASONS:
        lines.append(i18n.t(f"partial.do.{place.reason}"))
    else:
        lines.append(i18n.t(f"unread.do.{place.reason}"))
    lines.append(i18n.t("unread.do.look", path=place.path))
    if place.detail:
        lines.append(place.detail)
    return NEWLINE.join(lines)


def who_name(who: str) -> str:
    return i18n.t(f"unread.perm.{who}") if who in (access_why.WHO_OWNER, access_why.WHO_GROUP,
                                                    access_why.WHO_OTHER) else who


def verdict_text(access) -> str:
    """이 창의 사용자가 어느 칸이라 무엇이 막혔나 - 한 줄."""

    if access is None:
        return i18n.t("unread.perm.loading")
    return i18n.t(f"unread.perm.verdict.{access.verdict}", user=access.user or "?", who=who_name(access.who),
                  owner=access.owner or "?", group=access.group or "?", blocked=access.blocked_at)


def todo_line(place, access=None) -> str:
    """할 일 한 줄 - 권한 없음이고 주인을 알면 누구에게 무엇을 받나."""

    if place.reason == partial_read.DENIED and access is not None and access.owner and access.verdict not in (
            access_why.VERDICT_OPEN_NOW, access_why.VERDICT_GONE, access_why.VERDICT_UNKNOWN):
        return i18n.t("unread.perm.ask", owner=access.owner, group=access.group or "?", user=access.user or "?")
    if place.reason in partial_read.REASONS:
        return i18n.t(f"partial.do.{place.reason}")
    return i18n.t(f"unread.do.{place.reason}")


def copy_text(places) -> str:
    return unread.report(
        list(places),
        names={stage: stage_name(stage) for stage in unread.STAGES},
        lost_names={key: i18n.t(f"unread.lost.{key}") for keys in unread.LOST_BY_STAGE.values() for key in keys},
        reason_names={key: reason_name(key) for key in
                      list(partial_read.REASONS) + [unread.REASON_EMPTY, unread.REASON_TIMEOUT]},
        head="\t".join(i18n.t(key) for key in COLUMNS) + "\t" + i18n.t("unread.col.detail"),
        entered_names={True: entered_text(True), False: entered_text(False), None: entered_text(None)},
    )


class AccessLookup(ThreadWorker):
    """그 자리의 권한을 작업 스레드에서 (`access_why.inspect` - NFS 가 느려도 창이 서지 않게)."""

    THREAD_NAME = "smvwp-access"
    COALESCE = True

    def _work(self, path: str):
        return path, access_why.inspect(path)


class PermBoxes(QWidget):
    """주인 · 그룹 · 남 세 칸 - 칸마다 r w x 불빛, 이 창의 사용자가 든 칸은 테두리와 이름."""

    BOX_W, BOX_H, GAP = 112.0, 44.0, 8.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._access: Optional[access_why.Access] = None
        self.setFixedHeight(int(self.BOX_H + 18))
        self.setMinimumWidth(int(self.BOX_W * 3 + self.GAP * 2 + 2))
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setToolTip(i18n.t("unread.perm.tip"))

    def set_access(self, access) -> None:
        self._access = access
        self.update()

    def who(self) -> str:
        return self._access.who if self._access is not None else ""

    def bits(self) -> str:
        return self._access.bits if self._access is not None else ""

    def _labels(self):
        access = self._access
        return ((access_why.WHO_OWNER, f"{who_name(access_why.WHO_OWNER)} · {access.owner or '?'}"),
                (access_why.WHO_GROUP, f"{who_name(access_why.WHO_GROUP)} · {access.group or '?'}"),
                (access_why.WHO_OTHER, who_name(access_why.WHO_OTHER)))

    @safe_paint
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        access = self._access
        if access is None or not access.bits:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = painter.font()
        for index, (who, label) in enumerate(self._labels()):
            rect = QRectF(1 + index * (self.BOX_W + self.GAP), 1, self.BOX_W, self.BOX_H)
            mine = access.who == who
            painter.setBrush(QColor(theme.SURFACE_SUNKEN))
            painter.setPen(QPen(QColor(theme.ACCENT if mine else theme.BORDER), 2 if mine else 1))
            painter.drawRoundedRect(rect, 8, 8)
            font.setPixelSize(theme.FONT_CAPTION)
            font.setBold(mine)
            painter.setFont(font)
            painter.setPen(QColor(theme.TEXT if mine else theme.TEXT_MUTED))
            painter.drawText(QRectF(rect.x() + 8, rect.y() + 2, rect.width() - 12, 18),
                             Qt.AlignVCenter | Qt.AlignLeft,
                             painter.fontMetrics().elidedText(label, Qt.ElideRight, int(rect.width() - 14)))
            part = access.allowed(who)
            font.setBold(True)
            painter.setFont(font)
            for slot, letter in enumerate("rwx"):
                cell = QRectF(rect.x() + 8 + slot * 32, rect.y() + 21, 28, 17)
                on = slot < len(part) and part[slot] != "-"
                if on:
                    background, ink, text = theme.GOOD_SOFT, theme.GOOD_TEXT, letter
                elif mine and letter in "rx":
                    background, ink, text = theme.DANGER_SOFT, theme.DANGER, letter
                else:
                    background, ink, text = theme.SURFACE, theme.TEXT_FAINT, "-"
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(background))
                painter.drawRoundedRect(cell, 5, 5)
                painter.setPen(QColor(ink))
                painter.drawText(cell, Qt.AlignCenter, text)
                if not on and mine and letter in "rx":
                    painter.setPen(QPen(QColor(theme.DANGER), 1.4))
                    painter.drawLine(QLineF(cell.left() + 7, cell.center().y(), cell.right() - 7, cell.center().y()))
            if mine:
                font.setBold(False)
                painter.setFont(font)
                painter.setPen(QColor(theme.ACCENT))
                painter.drawText(QRectF(rect.x(), rect.bottom() + 1, rect.width(), 16), Qt.AlignCenter,
                                 i18n.t("unread.perm.you", user=access.user or "?"))
        painter.end()


class WhyPanel(QFrame):
    """고른 자리 하나 - 왜 못 열었고 무슨 뜻이고 무엇을 못 얻었고 무엇을 하나."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 14, 10)
        box.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(6)
        title = QLabel(i18n.t("unread.why.title"))
        title.setObjectName("sectionTitle")
        head.addWidget(title)
        self.reason_chip = Chip("", "soft")
        self.stage_chip = Chip("", "soft")
        self.entered_chip = Chip("", "soft")
        for chip in (self.reason_chip, self.stage_chip, self.entered_chip):
            head.addWidget(chip)
        self.path = QLabel()
        self.path.setObjectName("faint")
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        head.addWidget(self.path, 1)
        box.addLayout(head)
        self.meaning = QLabel()
        self.meaning.setWordWrap(True)
        box.addWidget(self.meaning)
        perm = QHBoxLayout()
        perm.setSpacing(12)
        self.boxes = PermBoxes()
        perm.addWidget(self.boxes, 0, Qt.AlignTop)
        self.verdict = QLabel()
        self.verdict.setWordWrap(True)
        perm.addWidget(self.verdict, 1, Qt.AlignVCenter)
        self.perm_row = QWidget()
        self.perm_row.setLayout(perm)
        perm.setContentsMargins(0, 2, 0, 2)
        box.addWidget(self.perm_row)
        self.lost = QLabel()
        self.lost.setObjectName("caption")
        box.addWidget(self.lost)
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.todo = QLabel()
        self.todo.setWordWrap(True)
        foot.addWidget(self.todo, 1)
        self.look = QLabel()
        self.look.setObjectName("faint")
        self.look.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.look.setTextInteractionFlags(Qt.TextSelectableByMouse)
        foot.addWidget(self.look)
        self.copy_look = QPushButton(i18n.t("unread.why.copy"))
        self.copy_look.setProperty("role", "quiet")
        self.copy_look.clicked.connect(lambda: QApplication.clipboard().setText(self.look.text()))
        foot.addWidget(self.copy_look)
        box.addLayout(foot)
        self._place = None

    def show_place(self, place, access=None, looking: bool = False) -> None:
        self._place = place
        self.reason_chip.setText(reason_name(place.reason))
        self.reason_chip.set_kind(REASON_CHIPS.get(place.reason, "soft"))
        self.stage_chip.setText(stage_name(place.stage))
        self.stage_chip.set_kind(STAGE_CHIPS.get(place.stage, "soft"))
        self.entered_chip.setText(entered_text(place.entered))
        self.entered_chip.set_kind(ENTERED_CHIPS.get(place.entered, "soft"))
        self.path.setText(place.path)
        self.path.setToolTip(place.detail or place.path)
        self.meaning.setText(i18n.t(f"unread.stage.{place.stage}_tip"))
        self.lost.setText(i18n.t("unread.why.lost", lost=lost_text(place)))
        self.show_access(access, looking)
        self.look.setText(f"ls -ld {place.path}")

    def show_access(self, access, looking: bool = False) -> None:
        place = self._place
        if place is None:
            return
        wanted = place.reason == partial_read.DENIED
        self.perm_row.setVisible(wanted)
        self.boxes.setVisible(wanted and access is not None and bool(access.bits))
        self.boxes.set_access(access)
        if wanted:
            self.verdict.setText(verdict_text(access) if (access is not None or looking) else "")
        self.todo.setText(todo_line(place, access))


class UnreadDialog(QDialog):
    def __init__(self, places, parent=None, inspect: Optional[Callable[[str], object]] = None):
        """`inspect` 를 주면 (시험) 그 자리에서 바로 권한을 읽는다 - 없으면 작업 스레드에서."""

        super().__init__(parent)
        # 알릴 것 먼저, 참고(작은 · 숨김 자리)는 맨 아래 - 순서는 그대로 두고 (안정 정렬)
        self.places: List[unread.Place] = sorted(places, key=lambda place: bool(place.minor))
        self._inspect = inspect
        self._access: Dict[str, object] = {}
        self._lookup: Optional[AccessLookup] = None
        self.setWindowTitle(i18n.t("unread.title"))
        self.resize(1000, 660)
        root = QVBoxLayout(self)
        root.setSpacing(8)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        # 단계 알약은 알릴 것만 센다 - 참고(작은 · 숨김)는 따로 '참고 N'
        counts = unread.stage_counts(place for place in self.places if not place.minor)
        self.stage_chips = {}
        for stage in unread.STAGES:
            if not counts.get(stage):
                continue
            chip = Chip(i18n.t("unread.stage_count", stage=stage_name(stage), count=counts[stage]),
                        STAGE_CHIPS.get(stage, "soft"))
            chip.setToolTip(i18n.t(f"unread.stage.{stage}_tip"))
            chips.addWidget(chip)
            self.stage_chips[stage] = chip
        minor = sum(1 for place in self.places if place.minor)
        if minor:
            chip = Chip(i18n.t("unread.minor_stage", count=minor), "soft")
            chip.setToolTip(i18n.t("unread.minor_tip"))
            chips.addWidget(chip)
            self.stage_chips["minor"] = chip
        more = unread.total_more(self.places)
        if more:
            extra = Chip(i18n.t("unread.more", count=f"{more:,}"), "soft")
            extra.setToolTip(i18n.t("unread.more_tip"))
            chips.addWidget(extra)
        chips.addStretch(1)
        root.addLayout(chips)

        self.table = widgets.read_only_table(headers=[i18n.t(key) for key in COLUMNS], stretch_column=COL_PATH)
        self.table.setRowCount(len(self.places))
        for row, place in enumerate(self.places):
            tip = todo(place)
            values = (place.account, stage_name(place.stage),
                      place.path + (f"  (+{place.more:,})" if place.more else ""),
                      reason_name(place.reason), entered_text(place.entered), lost_text(place))
            if place.minor:
                tip = i18n.t("unread.minor_tip") + "\n\n" + tip
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(tip)
                if column == COL_PATH:
                    item.setData(widgets.CellDelegate.PATH_ROLE, True)   # 폴더 조각 단위로 줄임
                if place.minor:
                    # 참고 - 이런 게 있었다 정도로 흐리게, 경로 앞에 '참고' 알약
                    item.setForeground(QColor(theme.TEXT_FAINT))
                    if column == COL_PATH:
                        item.setData(widgets.CellDelegate.CHIP_ROLE, (i18n.t("unread.minor_chip"), "soft"))
                    self.table.setItem(row, column, item)
                    continue
                if column == COL_STAGE:
                    background, foreground = theme.CHIPS.get(STAGE_CHIPS.get(place.stage, "soft"), theme.CHIPS["soft"])
                    item.setBackground(QColor(background))
                    item.setForeground(QColor(foreground))
                    item.setTextAlignment(Qt.AlignCenter)
                elif column == COL_REASON:
                    background, foreground = theme.CHIPS.get(REASON_CHIPS.get(place.reason, "soft"),
                                                             theme.CHIPS["soft"])
                    item.setBackground(QColor(background))
                    item.setForeground(QColor(foreground))
                    item.setTextAlignment(Qt.AlignCenter)
                elif column == COL_ENTERED and place.entered is False:
                    item.setForeground(QColor(theme.DANGER))
                self.table.setItem(row, column, item)
        root.addWidget(self.table, 1)

        self.why = WhyPanel()
        self.why.setVisible(bool(self.places))
        root.addWidget(self.why)
        self.table.itemSelectionChanged.connect(self._chosen)

        self.empty = QLabel(i18n.t("unread.empty"))
        self.empty.setObjectName("muted")
        self.empty.setVisible(not self.places)
        root.addWidget(self.empty)

        buttons = QHBoxLayout()
        hint = QLabel(i18n.t("unread.hint"))
        hint.setObjectName("caption")
        buttons.addWidget(hint, 1)
        self.copy_button = QPushButton(i18n.t("unread.copy"))
        self.copy_button.setToolTip(i18n.t("unread.copy_tip"))
        self.copy_button.clicked.connect(self.copy)
        buttons.addWidget(self.copy_button)
        close = QPushButton(i18n.t("common.close"))
        close.setProperty("role", "quiet")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        root.addLayout(buttons)
        if self.places:
            self.table.selectRow(0)

    def _chosen(self) -> None:
        row = self.table.currentRow()
        if not (0 <= row < len(self.places)):
            return
        place = self.places[row]
        if place.reason != partial_read.DENIED:
            self.why.show_place(place)
            return
        if place.path in self._access:
            self.why.show_place(place, self._access[place.path])
            return
        if self._inspect is not None:
            self._access[place.path] = self._inspect(place.path)
            self.why.show_place(place, self._access[place.path])
            return
        self.why.show_place(place, None, looking=True)
        if self._lookup is None:
            self._lookup = AccessLookup(self)
            self._lookup.finished.connect(self._found)
            self._lookup.failed.connect(self._lost)
        self._lookup.start(place.path)

    def _found(self, result) -> None:
        try:
            path, access = result
        except (TypeError, ValueError):
            return
        self._access[path] = access
        row = self.table.currentRow()
        if 0 <= row < len(self.places) and self.places[row].path == path:
            self.why.show_access(access)

    def _lost(self, _message: str) -> None:
        """읽다 넘어지면 (드묾 - `inspect` 는 OSError 를 삼킨다) '이 장비에서는 못 읽음' 으로."""

        row = self.table.currentRow()
        if 0 <= row < len(self.places):
            path = self.places[row].path
            self.why.show_access(access_why.Access(path=path, verdict=access_why.VERDICT_UNKNOWN))

    def copy(self) -> str:
        text = copy_text(self.places)
        QApplication.clipboard().setText(text)
        self.copy_button.setText(i18n.t("unread.copied"))
        return text
