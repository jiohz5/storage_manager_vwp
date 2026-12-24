"""지금 잴 계정을 고르는 창 - 상세 스캔의 '지금 실행' 이 연다 (`smvwp.pick_scan`).

2026-12-24 사용자 "지금 낮 스캔을 수동 실행해도 뭔지 모르겠음 - 타겟을 잡아서 실행하게". 계정마다 한 줄 (마지막 완료 ·
이번 바퀴 · 걸릴 시간 어림 · 볼륨), 고르면 아래에 얼마나 걸리고 언제쯤 끝나는지. 화면에서 보던 계정이 미리 골라져 있다."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional, Sequence

from ..qt.QtCore import Qt
from ..qt.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .. import i18n, pick_scan, run_history, scan_overview
from . import theme, widgets
from .overview_widgets import Chip, swatch_mark

ACCOUNT_ROLE = Qt.UserRole + 1
C_PICK, C_ACCOUNT, C_KIND, C_LAST, C_PASS, C_NEED, C_VOLUME = range(7)
COLUMN_KEYS = ("pick.col.pick", "pick.col.account", "pick.col.kind", "pick.col.last", "pick.col.pass",
               "pick.col.need", "pick.col.volume")
ROWS_SHOWN = 14
ROW_HEIGHT = 32


class PickScanDialog(QDialog):
    """`exec()` 이 받아들여지면 `picked()` 가 고른 계정 id 들 (고른 차례)."""

    def __init__(self, choices: Sequence["pick_scan.Choice"], settings, preselected: str = "",
                 colors: Optional[Dict[str, str]] = None, makes_way: bool = False, now: Optional[datetime] = None,
                 parent=None):
        super().__init__(parent)
        self._choices = {choice.account_id: choice for choice in choices}
        self._settings = settings
        self._now = now
        self._picked: List[str] = []          # 고른 차례
        colors = colors or {}
        self.setWindowTitle(i18n.t("pick.title"))
        self.resize(940, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.strength_chip = Chip("", "doing")
        self.strength_chip.setToolTip(i18n.t("live.mode_tip"))
        head.addWidget(self.strength_chip, 0, Qt.AlignTop)
        self.note = QLabel()
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        head.addWidget(self.note, 1)
        root.addLayout(head)
        # 낮 스캔이 돌고 있으면 그것을 멈추고 고른 것을 먼저 - 다음 정시에 cron 이 다시 잇는다
        self.way_note = QLabel(i18n.t("pick.makes_way"))
        self.way_note.setObjectName("muted")
        self.way_note.setWordWrap(True)
        self.way_note.setVisible(makes_way)
        root.addWidget(self.way_note)

        quick = QHBoxLayout()
        quick.setSpacing(6)
        self.quick_buttons: Dict[str, QPushButton] = {}
        for key, ids in (("oldest", pick_scan.oldest(choices)), ("unfinished", pick_scan.unfinished(choices)),
                         ("none", [])):
            button = QPushButton(i18n.t(f"pick.quick.{key}", count=len(ids)))
            button.setProperty("role", "quiet")
            button.setToolTip(i18n.t(f"pick.quick.{key}_tip"))
            button.setEnabled(bool(ids) or key == "none")
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, chosen=tuple(ids): self.set_picked(chosen))
            self.quick_buttons[key] = button
            quick.addWidget(button)
        quick.addStretch(1)
        root.addLayout(quick)

        self.table = widgets.read_only_table(headers=[i18n.t(key) for key in COLUMN_KEYS], row_height=ROW_HEIGHT,
                                             stretch_column=C_ACCOUNT)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(C_VOLUME, QHeaderView.ResizeToContents)
        now = now or datetime.now()
        self.table.setRowCount(len(choices))
        for row, choice in enumerate(choices):
            self._fill_row(row, choice, colors.get(choice.account_id, theme.ACCOUNT_OTHER), now)
        self.table.setMinimumHeight(self.table.horizontalHeader().sizeHint().height()
                                    + min(len(choices), ROWS_SHOWN) * ROW_HEIGHT + 8)
        self.table.cellClicked.connect(lambda row, _column: self._toggle(row))
        root.addWidget(self.table, 1)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet(f"font-weight: {theme.WEIGHT_BOLD};")
        root.addWidget(self.summary)
        self.window_note = QLabel(i18n.t("live.note.window"))
        self.window_note.setObjectName("caption")
        self.window_note.setWordWrap(True)
        root.addWidget(self.window_note)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_btn = QPushButton(i18n.t("common.close"))
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_btn)
        self.run_btn = QPushButton(i18n.t("pick.run"))
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self.accept)
        buttons.addWidget(self.run_btn)
        root.addLayout(buttons)

        choice = self._choices.get(preselected)
        self.set_picked([preselected] if choice is not None and not choice.blocked else [])

    def _fill_row(self, row: int, choice: "pick_scan.Choice", color: str, now: datetime) -> None:
        table = self.table
        mark = QTableWidgetItem()
        mark.setTextAlignment(Qt.AlignCenter)
        mark.setData(ACCOUNT_ROLE, choice.account_id)
        table.setItem(row, C_PICK, mark)
        name = QTableWidgetItem(choice.name)
        name.setData(Qt.DecorationRole, swatch_mark(color))
        table.setItem(row, C_ACCOUNT, name)
        chip = widgets.CellDelegate.CHIP_ROLE
        kind = QTableWidgetItem(i18n.t("night.share.backup" if choice.backup else "night.share.project"))
        kind.setData(chip, (kind.text(), "backup" if choice.backup else "project"))
        table.setItem(row, C_KIND, kind)
        text, tone = scan_overview.age_level(choice.last_completed_at, now)
        last = QTableWidgetItem(text)
        last.setData(chip, (text, tone))
        table.setItem(row, C_LAST, last)
        passed = i18n.t("pick.pass.resumes", percent=int(round(100 * choice.fraction))) if choice.resumes else "-"
        table.setItem(row, C_PASS, QTableWidgetItem(passed))
        need = "-" if choice.seconds <= 0 else run_history.length_text(choice.seconds)
        cell = QTableWidgetItem(i18n.t("pick.need.guess", length=need) if choice.guessed and choice.seconds > 0 else need)
        table.setItem(row, C_NEED, cell)
        table.setItem(row, C_VOLUME, QTableWidgetItem(choice.volume))
        if choice.blocked or choice.unseen:
            tip = i18n.t(f"pick.block.{choice.blocked}" if choice.blocked else "pick.unseen")
            warn = QTableWidgetItem(i18n.t("pick.cannot" if choice.blocked else "overview.state.unseen"))
            warn.setData(chip, (warn.text(), "soft" if choice.blocked else "tier_alert"))
            table.setItem(row, C_LAST, warn)
            for column in range(table.columnCount()):
                table.item(row, column).setToolTip(tip)
                if choice.blocked:
                    table.item(row, column).setFlags(Qt.NoItemFlags)

    # -- 고르기 --
    def picked(self) -> List[str]:
        return list(self._picked)

    def set_picked(self, account_ids: Sequence[str]) -> None:
        self._picked = [account_id for account_id in dict.fromkeys(account_ids) if account_id in self._choices]
        self._show()

    def _toggle(self, row: int) -> None:
        account_id = self.table.item(row, C_PICK).data(ACCOUNT_ROLE)
        if self._choices[account_id].blocked:
            return
        if account_id in self._picked:
            self._picked.remove(account_id)
        else:
            self._picked.append(account_id)
        self._show()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        if event.key() == Qt.Key_Space and self.table.currentRow() >= 0:
            self._toggle(self.table.currentRow())
            return
        super().keyPressEvent(event)

    def _show(self) -> None:
        """고른 차례를 번호로 (그 차례로 잰다) 적고, 아래에 어림을."""

        for row in range(self.table.rowCount()):
            item = self.table.item(row, C_PICK)
            account_id = item.data(ACCOUNT_ROLE)
            chosen = account_id in self._picked
            item.setText(str(self._picked.index(account_id) + 1) if chosen else "")
            item.setData(widgets.CellDelegate.CHIP_ROLE, (item.text(), "doing") if chosen else None)
        chosen = [self._choices[account_id] for account_id in self._picked]
        result = pick_scan.estimate(chosen, self._settings, self._now)
        self.strength_chip.setText(pick_scan.strength_text(result))
        self.note.setText(pick_scan.mode_text(result))
        self.summary.setText(pick_scan.summary_text(chosen, result))
        self.run_btn.setEnabled(bool(chosen))
