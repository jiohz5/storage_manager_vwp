"""못 읽은 곳 - 단계 알약 줄과 자리마다 한 줄 (`unread`, 2026-12-16).

사용자: "권한이 어디가 없는지, 없어서 들어가질 못했는지, 어떤 단계로 실패했는지 · 그래서 뭘 못 얻은 건지".
요약 탭 '살펴볼 것' 옆의 '못 읽은 곳 N' 알약이 연다.

- 위: 단계마다 알약 (계정 입구 · 맨 위 폴더 · 안쪽 폴더 · 파일 · 시간 초과 · 모름) - 툴팁에 그 단계의 뜻.
- 표: 계정 · 단계 · 자리 · 사유 · 들어감 · 못 얻은 것. 줄 툴팁에 할 일.
- 복사: 한 자리 한 줄 (탭으로 나눔) - 붙여 넣어 묻기 좋게.

이 창은 스토리지에 아무것도 쓰지 않는다 (읽은 기록만 보인다).
"""

from __future__ import annotations

from typing import List

from ..qt.QtCore import Qt
from ..qt.QtGui import QColor
from ..qt.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidgetItem,
    QVBoxLayout,
)

from .. import i18n, partial_read, unread
from . import theme, widgets
from .overview_widgets import Chip

NEWLINE = chr(10)
# 단계 -> 알약 종류 (들어가지 못한 것일수록 진하게)
STAGE_CHIPS = {
    unread.STAGE_ACCOUNT: "tier_emergency", unread.STAGE_TOP: "tier_alert", unread.STAGE_INNER: "tier_warn",
    unread.STAGE_FILE: "soft", unread.STAGE_TIMEOUT: "doing", unread.STAGE_UNKNOWN: "unseen",
}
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


class UnreadDialog(QDialog):
    def __init__(self, places, parent=None):
        super().__init__(parent)
        self.places: List[unread.Place] = list(places)
        self.setWindowTitle(i18n.t("unread.title"))
        self.resize(980, 520)
        root = QVBoxLayout(self)
        root.setSpacing(8)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        counts = unread.stage_counts(self.places)
        self.stage_chips = {}
        for stage in unread.STAGES:
            if not counts.get(stage):
                continue
            chip = Chip(i18n.t("unread.stage_count", stage=stage_name(stage), count=counts[stage]),
                        STAGE_CHIPS.get(stage, "soft"))
            chip.setToolTip(i18n.t(f"unread.stage.{stage}_tip"))
            chips.addWidget(chip)
            self.stage_chips[stage] = chip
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
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(tip)
                if column == COL_STAGE:
                    background, foreground = theme.CHIPS.get(STAGE_CHIPS.get(place.stage, "soft"), theme.CHIPS["soft"])
                    item.setBackground(QColor(background))
                    item.setForeground(QColor(foreground))
                    item.setTextAlignment(Qt.AlignCenter)
                elif column == COL_ENTERED and place.entered is False:
                    item.setForeground(QColor(theme.DANGER))
                self.table.setItem(row, column, item)
        root.addWidget(self.table, 1)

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

    def copy(self) -> str:
        text = copy_text(self.places)
        QApplication.clipboard().setText(text)
        self.copy_button.setText(i18n.t("unread.copied"))
        return text
