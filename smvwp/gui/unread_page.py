"""상세 스캔 '못 읽은 곳 · 뺀 곳' - 고른 계정의 크기에 빠져 있는 것 전부 (`unread`, 2026-12-29).

사용자 "어디를 못 읽었는지도 좀 잘 보여 줘. 다 돌았는데 제외한 dir 이 뭔지 좀". 그때까지는 요약의 작은 알약이 여는 창
하나였고 (2026-12-16), 폴더마다 다섯 곳까지만 이름이 있었으며, 일부러 뺀 곳은 아무 데도 없었다.

- 띠: 못 읽은 곳 몇 곳 (없으면 '모두 읽음') 과 까닭 · 뺀 종류 알약. 예전 판이 잰 바퀴면 이름이 다 있지 않다고 한 줄.
- 묶음 단추 (전부 · 못 읽은 곳 · 뺀 곳 · 참고) 와 '어디에 많나' - 자리가 많은 폴더. 누르면 표가 그것만.
- 표: 자리 · 무엇 · 까닭 · 주인 · 권한. 참고(작은 · 숨김 자리)는 맨 아래 흐리게 (2026-12-21).
- 아래 '왜 못 열었나' · '왜 뺐나' (2026-12-20 사용자 "권한 없어 못 열어 본 프로젝트의 사유가 무엇인지 좀 더 잘? 무슨
  의미인지도"): 고른 줄의 뜻, 권한 없음이면 그 자리의 주인 · 그룹 · 권한을 세 칸 그림으로 (`access_why` - stat 만, 안을
  읽지 않는다) 과 이 창의 사용자가 어느 칸이라 무엇이 막혔는지, 할 일과 확인 명령.

목록은 이 쪽이 보일 때 작업 스레드에서 읽는다 (`ListingReader`). 이 쪽은 스토리지에 아무것도 쓰지 않는다."""

from __future__ import annotations

import logging
import re
import shlex
from collections import Counter
from typing import Callable, Dict, List, Optional

from ..qt.QtCore import QLineF, QRectF, Qt, QTimer
from ..qt.QtGui import QColor, QFontDatabase, QPainter, QPen
from ..qt.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import access_why, formatting, i18n, partial_read, raw_names, unread
from ..scheduler import ThreadWorker
from . import path_actions, shell, theme, visuals, widgets
from .empty_state import EmptyState
from .overview_widgets import Chip
from .page_parts import fit_table
from .paint_guard import safe_paint
from .shell import Segmented
from .table_fit import HIDE, ColumnFit

logger = logging.getLogger(__name__)

NEWLINE = chr(10)
# 단계 -> 알약 종류 (들어가지 못한 것일수록 진하게, 일부러 뺀 것은 조용하게)
STAGE_CHIPS = {
    unread.STAGE_ACCOUNT: "tier_emergency", unread.STAGE_TOP: "tier_alert", unread.STAGE_INNER: "tier_warn",
    unread.STAGE_FAILED: "tier_alert", unread.STAGE_FILE: "soft", unread.STAGE_UNKNOWN: "unseen",
    unread.STAGE_LOOSE: "stale", unread.STAGE_MORE_SKIPPED: "unseen",
}
# 사유 -> 알약 종류 (권한 없음이 가장 진하다)
REASON_CHIPS = {
    partial_read.DENIED: "tier_alert", partial_read.STALE: "tier_warn", partial_read.IO: "tier_warn",
    partial_read.GONE: "soft", partial_read.LONG: "soft", partial_read.OTHER: "soft",
    unread.REASON_EMPTY: "tier_warn", unread.REASON_TIMEOUT: "tier_warn", unread.REASON_SILENT: "tier_warn",
}
COLUMN_KEYS = ("unread.col.path", "unread.col.stage", "unread.col.reason", "paths.col.owner", "unread.col.mode")
(COL_PATH, COL_STAGE, COL_REASON, COL_OWNER, COL_MODE) = range(len(COLUMN_KEYS))
# 표의 줄이 몇째 자리인가 (`UnreadPage.shown`) - 정렬하면 줄이 옮겨 다닌다
PLACE_ROLE = Qt.UserRole + 70
ALL = "all"
FILTERS = (ALL,) + unread.GROUPS
# 표에 한꺼번에 세우는 줄 - 넘으면 묶음 · 폴더로 좁혀 본다
ROWS_SHOWN = 1500
# '어디에 많나' 에 세우는 폴더 수와, 자리가 이만큼은 되어야 세운다 (몇 줄이면 표가 곧 답이다)
FOLDERS_SHOWN = 5
FOLDERS_FROM = 8
FOLDER_NAME = 24
# 띠에 세우는 까닭 · 뺀 종류 알약 수
REASONS_SHOWN = 3
KINDS_SHOWN = 3
# 목록을 못 읽었으면 (DB 가 바쁨) 이만큼 뒤에 다시
RETRY_MS = 60_000


def lost_text(place) -> str:
    return " · ".join(i18n.t(f"unread.lost.{key}") for key in place.lost)


def shell_path(path: str) -> str:
    """셸에 붙여 넣을 경로. UTF-8 이 아닌 이름의 바이트는 글로 옮길 수 없다 - 따옴표 밖의 `?` (아무 글자 하나) 로."""

    pieces = re.split("([\udc80-\udcff])", raw_names.real(path))
    return "".join("?" if index % 2 else shlex.quote(piece) for index, piece in enumerate(pieces) if piece)


def look_command(place) -> str:
    """그 자리를 직접 보는 명령 - 읽기만 한다."""

    where = shell_path(place.path)
    if place.stage == unread.STAGE_LOOSE:
        return f"ls -lhS {where} | grep -v '^d' | head -30"
    return f"ls -ld {where}"


def who_name(who: str) -> str:
    return i18n.t(f"unread.perm.{who}") if who in (access_why.WHO_OWNER, access_why.WHO_GROUP,
                                                    access_why.WHO_OTHER) else who


def verdict_text(access) -> str:
    """이 창의 사용자가 어느 칸이라 무엇이 막혔나 - 한 줄."""

    if access is None:
        return i18n.t("unread.perm.loading")
    return i18n.t(f"unread.perm.verdict.{access.verdict}", user=access.user or "?", who=who_name(access.who),
                  owner=access.owner or "?", group=access.group or "?", blocked=access.blocked_at)


def do_text(reason: str) -> str:
    """그 까닭이면 무엇을 하나 - 이 판이 모르는 까닭이면 '이름이 남은 곳부터 푸세요'."""

    if reason in partial_read.REASONS:
        return i18n.t(f"partial.do.{reason}")
    return i18n.t(f"unread.do.{reason}" if reason in unread.OWN_REASONS else "unread.do.unknown")


def todo_line(place, access=None, measured_by: str = "") -> str:
    """할 일 한 줄 - 권한 없음이고 주인을 알면 누구에게 무엇을 받나. `measured_by` 는 링크가 가리키는 곳을 재는 계정."""

    if place.skipped:
        if place.stage == unread.STAGE_LINK and measured_by:
            return i18n.t("unread.do.link_measured", account=measured_by)
        return i18n.t(f"unread.do.{place.stage}")
    if place.reason == partial_read.DENIED and access is not None and access.owner and access.verdict not in (
            access_why.VERDICT_OPEN_NOW, access_why.VERDICT_GONE, access_why.VERDICT_UNKNOWN):
        return i18n.t("unread.perm.ask", owner=access.owner, group=access.group or "?", user=access.user or "?")
    return do_text(place.reason)


def place_tip(place) -> str:
    """줄의 툴팁 - 전체 경로 · 뜻 · 남은 글."""

    lines = [place.path, i18n.t(f"unread.stage.{place.stage}_tip")]
    if place.minor:
        lines.append(i18n.t("unread.minor_tip"))
    if place.stage == unread.STAGE_FILE and place.note:
        lines.append(i18n.t("unread.file_example", name=place.note))
    if place.detail:
        lines.append(place.detail)
    return NEWLINE.join(lines)


def short_name(name: str, most: int = FOLDER_NAME) -> str:
    """긴 폴더 이름은 가운데를 줄인다 - 앞뒤가 다르다."""

    half = (most - 1) // 2
    return name if len(name) <= most else f"{name[:half]}…{name[-half:]}"


class ListingReader(ThreadWorker):
    """고른 계정의 목록 (`unread.load`) - 마지막 요청만."""

    THREAD_NAME = "smvwp-unread"
    COALESCE = True

    def _work(self, data_dir, account):
        return account.account_id, unread.load(data_dir, account)


class AccessLookup(ThreadWorker):
    """그 자리의 권한을 작업 스레드에서 (`access_why.inspect` - NFS 가 느려도 창이 서지 않게)."""

    THREAD_NAME = "smvwp-access"
    COALESCE = True

    def _work(self, path: str):
        return path, access_why.inspect(raw_names.real(path))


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
    """고른 자리 하나 - 왜 못 열었고(뺐고) 무슨 뜻이고 무엇이 빠졌고 무엇을 하나."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)     # 표가 짧을 때 남는 높이로 부풀지 않게
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 14, 10)
        box.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.title = QLabel()
        self.title.setObjectName("sectionTitle")
        head.addWidget(self.title)
        self.reason_chip = Chip("", "soft")
        self.stage_chip = Chip("", "soft")
        self.entered_chip = Chip("", "soft")
        for chip in (self.reason_chip, self.stage_chip, self.entered_chip):
            head.addWidget(chip)
        self.path = widgets.ElidedLabel()
        self.path.setObjectName("faint")
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        head.addWidget(self.path, 1)
        box.addLayout(head)

        # 왼쪽은 글 두세 줄, 오른쪽은 권한 그림. 그림이 없는 자리에서도 그 높이를 지킨다 - 줄을 옮겨 다닐 때 표가
        # 들썩이지 않게.
        middle = QHBoxLayout()
        middle.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(4)
        self.meaning = QLabel()
        self.verdict = QLabel()
        self.lost = QLabel()
        self.lost.setObjectName("caption")
        for label in (self.meaning, self.verdict, self.lost):
            label.setWordWrap(True)
            words.addWidget(label)
        words.addStretch(1)
        middle.addLayout(words, 1)
        self.boxes = PermBoxes()
        middle.addWidget(self.boxes, 0, Qt.AlignTop)
        middle.addSpacing(1)
        self.middle = QWidget()
        self.middle.setObjectName("subPage")
        self.middle.setLayout(middle)
        middle.setContentsMargins(0, 0, 0, 0)
        self.middle.setMinimumHeight(self.boxes.height())
        box.addWidget(self.middle)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.todo = QLabel()
        self.todo.setWordWrap(True)
        foot.addWidget(self.todo, 1)
        self.look = widgets.ElidedLabel(natural_max=420)
        self.look.setObjectName("faint")
        self.look.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.look.setTextInteractionFlags(Qt.TextSelectableByMouse)
        foot.addWidget(self.look, 0, Qt.AlignVCenter)
        self.copy_look = QPushButton()
        self.copy_look.setProperty("role", "quiet")
        self.copy_look.clicked.connect(lambda: QApplication.clipboard().setText(self.look.text()))
        foot.addWidget(self.copy_look)
        box.addLayout(foot)
        self._place = None
        self._measured_by = ""

    def place(self):
        return self._place

    def show_place(self, place, access=None, looking: bool = False, measured_by: str = "") -> None:
        self._place, self._measured_by = place, measured_by
        self.title.setText(i18n.t("unread.why.title_skipped" if place.skipped else "unread.why.title"))
        self.copy_look.setText(i18n.t("unread.why.copy"))
        self.reason_chip.setVisible(bool(place.reason))
        if place.reason:
            self.reason_chip.setText(unread.reason_name(place.reason))
            self.reason_chip.set_kind(REASON_CHIPS.get(place.reason, "soft"))
        self.stage_chip.setText(unread.stage_name(place.stage))
        self.stage_chip.set_kind(STAGE_CHIPS.get(place.stage, "soft"))
        self.entered_chip.setVisible(place.entered is not None)
        self.entered_chip.setText(i18n.t("unread.entered.yes" if place.entered else "unread.entered.no"))
        self.entered_chip.set_kind("soft" if place.entered else "tier_warn")
        self.path.setText(place.path if place.stage != unread.STAGE_LINK else f"{place.path} → {place.note}")
        self.meaning.setText(i18n.t(f"unread.stage.{place.stage}_tip"))
        self.lost.setText(i18n.t("unread.why.skipped" if place.skipped else "unread.why.lost", lost=lost_text(place)))
        self.show_access(access, looking)
        self.look.setText(look_command(place))

    def show_access(self, access, looking: bool = False) -> None:
        place = self._place
        if place is None:
            return
        wanted = place.reason == partial_read.DENIED
        self.boxes.setVisible(wanted and access is not None and bool(access.bits))
        self.boxes.set_access(access)
        # 권한 없음이면 누가 어느 칸에서 막혔나, 까닭이 '기타' 면 스캔이 남긴 글 그대로
        self.verdict.setText(verdict_text(access) if wanted and (access is not None or looking)
                             else place.detail if place.reason == partial_read.OTHER else "")
        self.verdict.setVisible(bool(self.verdict.text()))
        self.todo.setText(todo_line(place, access, self._measured_by))


class UnreadPage(QWidget):
    """고른 계정에서 못 읽은 곳과 뺀 곳."""

    def __init__(self, parent=None, inspect: Optional[Callable[[str], object]] = None):
        """`inspect` 를 주면 (시험) 그 자리에서 바로 권한을 읽는다 - 없으면 작업 스레드에서."""

        super().__init__(parent)
        self.setObjectName("subPage")
        self._inspect = inspect
        self._data_dir = None
        self._account = None
        self._accounts: List = []
        self._entry = None
        self._stale = False                            # 읽을 것이 있다 (보이면 읽는다)
        self._trouble = False                          # 지난 읽기가 실패했다
        self._listing: Optional[unread.Listing] = None
        self._folder = ""                              # 고른 폴더 (`unread.by_folder`)
        self._cut = False                              # 표에 다 세우지 못했다 (`ROWS_SHOWN`)
        self._sort_touched = False
        self.shown: List[unread.Place] = []            # 표에 선 자리들
        self._access: Dict[str, object] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(8)

        self.band = visuals.SummaryBand(icon="noentry", hue="tier_warn")
        layout.addWidget(self.band)
        self.note = QLabel()
        self.note.setObjectName("caption")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.empty = EmptyState("noentry", shell.SCAN)      # 아직 한 번도 안 잰 계정
        layout.addWidget(self.empty, 1)

        self.body = QWidget()
        self.body.setObjectName("subPage")
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        lead = QWidget()
        lead.setObjectName("subPage")
        row = QHBoxLayout(lead)
        row.setContentsMargins(0, 0, 0, 0)
        self.groups = Segmented([(key, "") for key in FILTERS])
        self.groups.chosen.connect(self._on_group)
        row.addWidget(self.groups)
        row.addStretch(1)
        table = widgets.read_only_table(len(COLUMN_KEYS), row_height=32, stretch_column=None)
        table.horizontalHeader().sectionClicked.connect(self._on_header)
        self.cells = widgets.CellDelegate(table)
        table.setItemDelegate(self.cells)
        ColumnFit(table, COL_PATH, folds=[
            (COL_REASON, 200), (COL_MODE, HIDE), (COL_OWNER, HIDE), (COL_REASON, HIDE), (COL_STAGE, HIDE)],
            most={COL_REASON: 340})
        self.table = table
        self.paths = path_actions.PathTable(
            table, COL_PATH, COL_OWNER, title=self.list_title,
            file_stem=lambda: f"smvwp_{self._account.name if self._account else ''}_unread")
        body.addWidget(self.paths.bar(lead))
        self.folder_row = QHBoxLayout()
        self.folder_row.setSpacing(10)
        self.folder_label = QLabel()
        self.folder_label.setObjectName("muted")
        self.folder_row.addWidget(self.folder_label)
        self.folder_row.addStretch(1)
        self.folders: Optional[Segmented] = None
        body.addLayout(self.folder_row)
        body.addWidget(table, 1)
        self.why = WhyPanel()
        body.addWidget(self.why)
        body.addStretch(0)
        table.itemSelectionChanged.connect(self._on_row)
        layout.addWidget(self.body, 1)
        layout.addStretch(0)

        self.reader = ListingReader(self)
        self.reader.finished.connect(self._on_listing)
        self.reader.failed.connect(self._on_trouble)
        self._lookup = AccessLookup(self)
        self._lookup.finished.connect(self._on_access)
        self._lookup.failed.connect(self._on_access_trouble)
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.setInterval(RETRY_MS)
        self._retry.timeout.connect(self._again)
        self.retranslate()

    # -- 받기 -------------------------------------------------------------------
    def show_account(self, data_dir, account, entry, accounts=()) -> None:
        """상세 스캔 탭이 고른 계정과 그 상태를 준다. 수는 상태에서 바로, 목록은 이 쪽이 보일 때 읽는다. `accounts` 는
        등록한 계정들 (링크가 가리키는 곳을 재는 계정을 찾는다)."""

        other = account is None or self._account is None or account.account_id != self._account.account_id
        self._data_dir, self._account, self._entry = data_dir, account, entry
        self._accounts = list(accounts)
        if other:
            self._listing, self._trouble, self._folder = None, False, ""
            self._access = {}
        self._stale = account is not None
        self._draw(keep_rows=not other)
        self._read_if_seen()

    def show_group(self, group: str) -> None:
        """그 묶음만 - 요약의 알약이 부른다."""

        self.groups.set_current(group)
        self._on_group(group)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().showEvent(event)
        self._read_if_seen()

    def _read_if_seen(self) -> None:
        if self._stale and self.isVisible():
            self.read()

    def read(self) -> None:
        """목록을 읽는다 (작업 스레드)."""

        if self._account is None or self._data_dir is None:
            return
        self._stale = False
        self._retry.stop()
        self.reader.start(self._data_dir, self._account)

    def _again(self) -> None:
        self._stale = self._account is not None
        self._read_if_seen()

    def look_again(self) -> None:
        """새로고침 - 그사이 권한을 받았을 수 있다. 기억한 권한을 잊고 다시 읽는다."""

        self._access = {}
        self._again()

    def _on_listing(self, result) -> None:
        account_id, listing = result
        if self._account is None or account_id != self._account.account_id:
            return      # 그사이 다른 계정을 골랐다 - 그것이 곧 온다
        self._listing, self._trouble = listing, False
        self._draw()

    def _on_trouble(self, message: str) -> None:
        logger.warning("못 읽은 곳 목록을 읽지 못했습니다 (1분 뒤 다시): %s", message)
        self._trouble = True
        self._retry.start()
        self._draw(keep_rows=True)

    def listed(self, account) -> List[unread.Place]:
        """그 계정의 것으로 표에 선 자리들 (새로고침이 아직 있나 본다) - 다른 계정을 보고 있으면 없다."""

        ours = account is not None and self._account is not None and account.account_id == self._account.account_id
        return self.shown if ours and self._listing is not None else []

    # -- 그리기 -----------------------------------------------------------------
    def list_title(self) -> str:
        """'목록 보기' · 파일의 첫 줄 - 어느 계정의 무엇인가."""

        if self._account is None or self._listing is None:
            return i18n.t("scan.tab.unread")
        group = self.groups.buttons[self.groups.current() or ALL].text()
        inside = f"{self._account.path}/{self._folder}" if self._folder else self._account.path
        return f"{self._account.name} · {i18n.t('scan.tab.unread')} · {group} · {inside}"

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in COLUMN_KEYS])
        self.table.horizontalHeaderItem(COL_MODE).setToolTip(i18n.t("unread.col.mode_tip"))
        self.folder_label.setText(i18n.t("unread.folders"))
        for group in FILTERS:
            self.groups.buttons[group].setToolTip(i18n.t(f"unread.group.{group}_tip"))
        self._draw()

    def retheme(self) -> None:
        """화면 색이 바뀌었다 - 표 글자색과 알약은 그릴 때 정해진다."""

        self._draw()

    def _draw(self, keep_rows: bool = False) -> None:
        """`keep_rows` - 목록은 그대로다. 띠만 새로 (표의 고른 줄 · 굴린 자리를 지킨다)."""

        account, listing = self._account, self._listing
        scanned = listing is not None or getattr(self._entry, "last_completed_generation", None) is not None \
            or bool(getattr(self._entry, "baseline_total", 0) or getattr(self._entry, "unavailable_reason", None))
        known = account is not None and scanned
        self.band.setVisible(known)
        self.empty.setVisible(not known)
        found = bool(listing is not None and listing.places)
        self.body.setVisible(found)
        if not known:
            self.note.setVisible(False)
            self.empty.say_line(i18n.t("scan.select_account" if account is None else "scan.no_baseline"))
            return
        self._draw_band()
        if found and not (keep_rows and self.shown):
            self._draw_groups()
            self._draw_folders()
            self._fill()
        self._draw_note()

    def _draw_band(self) -> None:
        account, listing, entry = self._account, self._listing, self._entry
        if listing is not None:
            known = listing.counts()
            finished, when = listing.finished, listing.scanned_at
        else:
            known = vars(unread.tally(entry, account.path))
            finished = getattr(entry, "last_completed_generation", None) is not None
            when = getattr(entry, "last_completed_at", None)
        self.band.caption.setText(
            i18n.t("unread.band.caption", account=account.name,
                   when=formatting.local_day_minute_text(when)) if finished and when
            else i18n.t("unread.band.first", account=account.name))
        many = known["unread"]
        self.band.set_value(
            i18n.t("unread.band.value", count=f"{many:,}") if many
            else i18n.t("unread.band.none_big" if known["minor"] else "unread.band.none"), "" if many else theme.GOOD_TEXT)
        self.band.set_hue("tier_warn" if many else "tier_normal")
        self.band.set_icon("noentry" if many else "check")
        nothing = not (many or known["minor"] or known["skipped"])
        self.band.sub.setText(
            i18n.t("unread.band.nothing") if nothing and listing is not None
            else i18n.t("unread.band.minor", count=f"{known['minor']:,}") if known["minor"] and not many
            else i18n.t("unread.band.root", root=account.path))
        self.band.set_chips(self._band_chips(listing.places if listing is not None else ()))

    @staticmethod
    def _band_chips(places) -> list:
        """왜 못 읽었나, 그리고 무엇을 뺐나 - 많은 것부터."""

        reasons: Counter = Counter()
        kinds: Counter = Counter()
        loose_files = loose_kb = 0
        for place in places:
            if place.stage == unread.STAGE_LOOSE:
                loose_files, loose_kb = loose_files + place.files, loose_kb + (place.size_kb or 0)
            elif place.skipped:
                kinds[place.stage] += 1 + place.more
            elif not place.minor and place.reason:
                reasons[place.reason] += 1 + place.more
        chips = [(f"{unread.reason_name(reason)} {count:,}", REASON_CHIPS.get(reason, "soft"), do_text(reason))
                 for reason, count in reasons.most_common(REASONS_SHOWN)]
        if loose_files:
            chips.append((i18n.t("unread.band.loose", count=f"{loose_files:,}", size=formatting.format_kb(loose_kb)),
                          "stale", i18n.t("unread.stage.loose_tip")))
        chips += [(f"{unread.stage_name(stage)} {count:,}", "soft", i18n.t(f"unread.stage.{stage}_tip"))
                  for stage, count in kinds.most_common(KINDS_SHOWN)]
        return chips

    def _draw_note(self) -> None:
        listing, lines = self._listing, []
        if self._trouble:
            lines.append(i18n.t("unread.note.trouble"))
        elif listing is None:
            lines.append(i18n.t("unread.note.reading"))
        if listing is not None:
            if not listing.finished:
                lines.append(i18n.t("unread.note.first"))
            if not listing.whole:
                lines.append(i18n.t("unread.note.old"))
            elif not listing.entrance:
                lines.append(i18n.t("unread.note.entrance"))
        if self._cut:
            lines.append(i18n.t("unread.note.cut", shown=f"{ROWS_SHOWN:,}"))
        self.note.setText("  ·  ".join(lines))
        self.note.setVisible(bool(lines))

    def _in_group(self) -> List[unread.Place]:
        group = self.groups.current() or ALL
        return [place for place in self._listing.places if group in (ALL, unread.group_of(place))]

    def _draw_groups(self) -> None:
        counts = {ALL: unread.number(self._listing.places)}
        for group in unread.GROUPS:
            counts[group] = unread.number(
                place for place in self._listing.places if unread.group_of(place) == group)
        for group, button in self.groups.buttons.items():
            button.setText(i18n.t(f"unread.group.{group}", count=f"{counts[group]:,}"))
            button.setEnabled(bool(counts[group]))
        if not counts.get(self.groups.current()):
            self.groups.set_current(ALL)

    def _draw_folders(self) -> None:
        """'어디에 많나' - 고른 묶음에서 자리가 여럿인 폴더. 몇 곳뿐이거나 한 폴더에 다 있으면 세우지 않는다."""

        if self.folders is not None:
            self.folder_row.removeWidget(self.folders)
            self.folders.hide()
            self.folders.deleteLater()
            self.folders = None
        places = self._in_group()
        found = unread.by_folder(places, self._account.path)
        crowded = [(folder, count) for folder, count in found[:FOLDERS_SHOWN] if count > 1]
        several = len(places) >= FOLDERS_FROM and len(found) > 1 and bool(crowded)
        self.folder_label.setVisible(several)
        if not several or self._folder not in {folder for folder, _count in crowded}:
            self._folder = ""
        if not several:
            return
        self.folders = Segmented([("", i18n.t("unread.folders.all"))] + [
            (folder, f"{short_name(folder)} {count:,}") for folder, count in crowded])
        for folder, count in crowded:
            self.folders.buttons[folder].setToolTip(i18n.t("unread.folders.tip", folder=folder, count=f"{count:,}"))
        rest = len(found) - len(crowded)
        self.folder_label.setToolTip(i18n.t("unread.folders.rest", count=f"{rest:,}") if rest else "")
        self.folders.set_current(self._folder)
        self.folders.chosen.connect(self._on_folder)
        self.folder_row.insertWidget(1, self.folders)

    def _on_group(self, _group: str) -> None:
        if self._listing is None or not self._listing.places:
            return
        self._folder = ""
        self._draw_folders()
        self._fill()
        self._draw_note()

    def _on_folder(self, folder: str) -> None:
        self._folder = folder
        self._fill()
        self._draw_note()

    def _on_header(self, _column: int) -> None:
        self._sort_touched = True

    def _fill(self) -> None:
        """표를 고른 묶음 · 폴더의 자리로."""

        root = self._account.path
        places = [place for place in self._in_group() if not self._folder or unread.is_under(place, self._folder, root)]
        chosen = self.why.place()
        self.shown = places[:ROWS_SHOWN]
        self._cut = len(places) > ROWS_SHOWN
        table = self.table
        table.blockSignals(True)
        with widgets.TableHold(table):
            table.setSortingEnabled(False)
            table.setRowCount(0)
            table.setRowCount(len(self.shown))
            for row, place in enumerate(self.shown):
                self._fill_row(row, place, root)
        self.paths.start_owners({place.path: place.owner for place in self.shown if place.owner})
        table.setSortingEnabled(True)
        if not self._sort_touched:
            table.sortItems(COL_STAGE, Qt.AscendingOrder)      # 정렬 값이 곧 `unread.arranged` 의 차례다
        table.blockSignals(False)
        fit_table(table)
        self._choose(chosen)

    def _fill_row(self, row: int, place: unread.Place, root: str) -> None:
        inside = formatting.relative_path(place.path, root, i18n.t("unread.right_here"))
        # 못 연 폴더에서는 터미널을 열 수 없다 - 그 폴더가 든 자리에서 (`path_item` 의 파일과 같다)
        shut = place.stage in (unread.STAGE_TOP, unread.STAGE_INNER, unread.STAGE_LINK)
        path = path_actions.path_item(inside, place.path, is_file=shut)
        path.setData(widgets.CellDelegate.PATH_ROLE, True)
        path.setData(PLACE_ROLE, row)
        if place.minor:
            path.setData(widgets.CellDelegate.CHIP_ROLE, (i18n.t("unread.minor_chip"), "soft"))
        stage = widgets.NumericItem(unread.stage_name(place.stage), row)
        stage.setData(widgets.CellDelegate.CHIP_ROLE, (
            stage.text(), "soft" if place.minor else STAGE_CHIPS.get(place.stage, "soft")))
        reason = QTableWidgetItem(unread.about(place))
        if place.reason and place.reason != partial_read.OTHER and not place.minor:
            reason.setData(widgets.CellDelegate.CHIP_ROLE, (reason.text(), REASON_CHIPS.get(place.reason, "soft")))
        mode = QTableWidgetItem("" if place.mode is None else access_why.bits(place.mode))
        mode.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        tip = place_tip(place)
        for column, item in ((COL_PATH, path), (COL_STAGE, stage), (COL_REASON, reason), (COL_MODE, mode)):
            item.setToolTip(tip)
            if place.minor:
                item.setForeground(QColor(theme.TEXT_FAINT))      # 이런 게 있었다 정도로
            self.table.setItem(row, column, item)

    # -- 고른 줄 ----------------------------------------------------------------
    def _choose(self, wanted: Optional[unread.Place]) -> None:
        """보던 자리를 다시 짚는다 - 없으면 맨 위 (까닭이 바로 보이게)."""

        self.why.setVisible(bool(self.shown))
        if not self.shown:
            return
        target = 0
        if wanted is not None:
            for row in range(self.table.rowCount()):
                place = self._place_at(row)
                if place is not None and (place.path, place.stage) == (wanted.path, wanted.stage):
                    target = row
                    break
        self.table.blockSignals(True)      # 아래에서 한 번만 (같은 자리의 권한을 두 번 묻지 않게)
        self.table.selectRow(target)
        self.table.blockSignals(False)
        self._on_row()

    def _place_at(self, row: int) -> Optional[unread.Place]:
        item = self.table.item(row, COL_PATH)
        index = item.data(PLACE_ROLE) if item is not None else None
        return self.shown[index] if index is not None and 0 <= index < len(self.shown) else None

    def _on_row(self) -> None:
        place = self._place_at(self.table.currentRow())
        if place is None:
            return
        measured_by = unread.measured_by(place, self._accounts)
        if place.reason != partial_read.DENIED:
            self.why.show_place(place, measured_by=measured_by)
            return
        if self._inspect is not None and place.path not in self._access:
            self._access[place.path] = self._inspect(place.path)
        if place.path in self._access:
            self.why.show_place(place, self._access[place.path])
            return
        self.why.show_place(place, None, looking=True)
        self._lookup.start(place.path)

    def _on_access(self, result) -> None:
        path, access = result
        self._access[path] = access
        place = self.why.place()
        if place is not None and place.path == path:
            self.why.show_access(access)

    def _on_access_trouble(self, _message: str) -> None:
        """읽다 넘어지면 (드묾 - `inspect` 는 OSError 를 삼킨다) '이 장비에서는 못 읽음' 으로."""

        place = self.why.place()
        if place is not None:
            self.why.show_access(access_why.Access(path=place.path, verdict=access_why.VERDICT_UNKNOWN))
