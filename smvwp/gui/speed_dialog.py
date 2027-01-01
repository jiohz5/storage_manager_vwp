"""스캔 세기 창 - 서버 부하 창의 '스캔 세기' 단추가 연다 (`scan_speed`).

한 줄에 하나씩: 계정 안 동시 작업(4·8·16·32 단추), 평일·주말 밤 동시 볼륨, 낮 볼륨·스레드,
볼륨마다 프로세스. 위에는 이 장비 코어·계정·볼륨 알약, 값 옆에는 그 값이 만드는 '동시 요청'
어림 알약. 그 아래 부하 안전장치가 이레 동안 한 일 (낮 · 밤 · 주말마다 멈춤 · 낮춤 · 가장 낮게 - `loadguard`
기록 파일), 맨 아래는 8·16·32 로 재 보는 명령(읽기만)과 복사. 설명은 툴팁에 둔다.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional

from ..qt.QtCore import QSize, Qt
from ..qt.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .. import config as config_module
from .. import i18n, loadguard, scan_speed
from . import icons, theme
from .overview_widgets import Chip

# 줄 순서 - (설정 이름, 묶음). 묶음마다 '동시 요청' 알약 하나.
ROWS = (
    ("checkpoint_workers", "night"),
    ("nightly_parallel_accounts", "night"),
    ("night_volume_accounts", "night"),
    ("weekend_parallel_accounts", "weekend"),
    ("daytime_parallel_volumes", "day"),
    ("daytime_walk_workers", "day"),
)
# 안전장치 기록을 며칠 치 보이나.
GUARD_DAYS = 7
GUARD_MODES = ("day", "night", "weekend")
REACH_PARTS = {
    "night": ("nightly_parallel_accounts", "checkpoint_workers"),
    "weekend": ("weekend_parallel_accounts", "checkpoint_workers"),
    "day": ("daytime_parallel_volumes", "daytime_walk_workers"),
}


class SpeedDialog(QDialog):
    LEAST_WIDTH = 640

    def __init__(self, data_dir: Path, view_only: bool = False, parent=None,
                 suggested: Optional[Dict[str, int]] = None):
        super().__init__(parent)
        self._data_dir = Path(data_dir)
        self._view_only = view_only
        config = config_module.load_config(self._data_dir)
        self._settings = config.settings
        self._volumes = scan_speed.volume_count(config.accounts)
        self._accounts = list(config.accounts)
        enabled = [account for account in config.accounts if account.enabled]
        self.setWindowTitle(i18n.t("speed.title"))

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        # 이 장비 - 코어 · 계정 · 볼륨 · 엔진
        facts = QHBoxLayout()
        facts.setSpacing(6)
        self.cores_chip = Chip(i18n.t("speed.chip.cores", count=os.cpu_count() or "?"), "done")
        self.cores_chip.setToolTip(i18n.t("speed.chip.cores_tip"))
        self.volumes_chip = Chip(i18n.t("speed.chip.volumes", accounts=len(enabled), volumes=self._volumes),
                                 "soft")
        self.volumes_chip.setToolTip(i18n.t("speed.chip.volumes_tip"))
        self.engine_chip = Chip(i18n.t("speed.chip.engine", engine=self._settings.scan_engine), "soft")
        for chip in (self.cores_chip, self.volumes_chip, self.engine_chip):
            facts.addWidget(chip)
        facts.addStretch(1)
        root.addLayout(facts)

        # 값들 - 한 줄에 하나.
        card = QFrame()
        card.setObjectName("card")
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.spins: Dict[str, QSpinBox] = {}
        self.preset_buttons: Dict[int, QPushButton] = {}
        self.reach_chips: Dict[str, Chip] = {}
        shown_reach = set()
        for row, (name, part) in enumerate(ROWS):
            label = QLabel(i18n.t(f"speed.field.{name}"))
            label.setToolTip(i18n.t(f"speed.field.{name}.tip"))
            grid.addWidget(label, row, 0)
            spin = QSpinBox()
            low, high = scan_speed.limits(name)
            spin.setRange(low, high)
            spin.setValue(int(getattr(self._settings, name)))
            spin.setToolTip(label.toolTip())
            spin.valueChanged.connect(self._show_reach)
            self.spins[name] = spin
            grid.addWidget(spin, row, 1)
            if name == "checkpoint_workers":
                presets = QHBoxLayout()
                presets.setSpacing(4)
                for value in scan_speed.PRESETS:
                    button = QPushButton(str(value))
                    button.setFixedWidth(58)
                    button.setToolTip(i18n.t("speed.preset_tip", count=value))
                    button.clicked.connect(lambda _checked=False, v=value: self.spins["checkpoint_workers"].setValue(v))
                    self.preset_buttons[value] = button
                    presets.addWidget(button)
                presets.addStretch(1)
                grid.addLayout(presets, row, 2)
            if part not in shown_reach:
                shown_reach.add(part)
                chip = Chip("", "doing" if part == "night" else "soft")
                chip.setToolTip(i18n.t("speed.reach_tip"))
                self.reach_chips[part] = chip
                grid.addWidget(chip, row, 3, Qt.AlignVCenter | Qt.AlignLeft)
        self.processes_check = QCheckBox(i18n.t("speed.field.scan_in_processes"))
        self.processes_check.setToolTip(i18n.t("speed.field.scan_in_processes.tip"))
        self.processes_check.setChecked(bool(self._settings.scan_in_processes))
        grid.addWidget(self.processes_check, len(ROWS), 0, 1, 3)
        grid.setColumnStretch(2, 1)
        root.addWidget(card)

        # 부하 안전장치가 한 일 - 자주 멈추거나 낮췄으면 그 세기를 처음부터 낮춰 두는 편이 낫다 (2026-12-16)
        guard_row = QHBoxLayout()
        guard_row.setSpacing(6)
        guard_head = QLabel(i18n.t("speed.guard.head", days=GUARD_DAYS))
        guard_head.setObjectName("statLabel")
        guard_head.setToolTip(i18n.t("speed.guard.tip"))
        guard_row.addWidget(guard_head)
        try:
            events = loadguard.read_events(self._data_dir, days=GUARD_DAYS)
        except Exception:  # pragma: no cover - 기록을 못 읽어도 창은 뜬다
            events = []
        self.guard_chips = guard_chips(events)
        for chip in self.guard_chips:
            guard_row.addWidget(chip)
        guard_row.addStretch(1)
        root.addLayout(guard_row)

        # 재 보기 - 8·16·32 로 (읽기만)
        probe_head = QLabel(i18n.t("speed.probe"))
        probe_head.setObjectName("statLabel")
        probe_head.setToolTip(i18n.t("speed.probe_tip"))
        root.addWidget(probe_head)
        row = QHBoxLayout()
        row.setSpacing(8)
        target = enabled[0].path if enabled else "<계정 경로>"
        self.probe_line = QLineEdit(scan_speed.probe_command(target))
        self.probe_line.setReadOnly(True)
        self.probe_line.setObjectName("commandBox")
        self.probe_line.setStyleSheet(f"font-family: {theme.FIXED_FAMILY}; font-size: {theme.FONT_CAPTION + 1}px;")
        self.probe_line.setCursorPosition(0)
        self.probe_line.setToolTip(self.probe_line.text() + "\n\n" + i18n.t("speed.probe_tip"))
        row.addWidget(self.probe_line, 1)
        self.copy_btn = QPushButton(i18n.t("speed.copy"))
        self.copy_btn.setIcon(icons.icon("copy", theme.TEXT_MUTED))
        self.copy_btn.clicked.connect(self.copy_probe)
        row.addWidget(self.copy_btn)
        root.addLayout(row)

        buttons = QHBoxLayout()
        self.note = QLabel(i18n.t("speed.view_only") if view_only else i18n.t("speed.when"))
        self.note.setObjectName("faint")
        buttons.addWidget(self.note, 1)
        self.cancel_btn = QPushButton(i18n.t("common.close"))
        self.cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_btn)
        self.save_btn = QPushButton(i18n.t("speed.save"))
        self.save_btn.setObjectName("primary")
        self.save_btn.setEnabled(not view_only)
        self.save_btn.clicked.connect(self._save_and_close)
        buttons.addWidget(self.save_btn)
        root.addLayout(buttons)

        # 부하 시험의 추천 (`loadtest_dialog.open_speed`) - 칸에 채우기만, 저장은 사람이.
        filled = False
        for name, value in (suggested or {}).items():
            spin = self.spins.get(name)
            if spin is not None:
                spin.setValue(int(value))
                filled = True
        if filled and not view_only:
            self.note.setText(i18n.t("speed.suggested"))

        self._show_reach()
        # 최소 폭을 손으로 못박으면 안의 것이 요구하는 폭이 무시된다 - 단추와 알약이 겹치고 영어 이름이 잘렸다.
        self.resize(self.sizeHint().expandedTo(QSize(self.LEAST_WIDTH, 0)))

    def values(self) -> Dict[str, object]:
        out: Dict[str, object] = {name: spin.value() for name, spin in self.spins.items()}
        out["scan_in_processes"] = self.processes_check.isChecked()
        return out

    def _show_reach(self) -> None:
        for part, (parallel, workers) in REACH_PARTS.items():
            room = self._volumes
            if part != "day":   # 밤 · 주말은 한 볼륨에서도 몇 갈래 (`nightly_scan.night_per_volume`)
                room = scan_speed.lane_room(self._accounts, self.spins["night_volume_accounts"].value())
            reach = scan_speed.reach(self.spins[parallel].value(), self.spins[workers].value(), room)
            self.reach_chips[part].setText(i18n.t(
                f"speed.reach.{part}", volumes=reach.volumes, workers=reach.workers, requests=reach.requests))

    def copy_probe(self) -> None:
        QApplication.clipboard().setText(self.probe_line.text())
        self.copy_btn.setText(i18n.t("speed.copied"))

    def save(self) -> bool:
        if self._view_only:
            return False
        try:
            scan_speed.apply(self._data_dir, self.values())
        except (config_module.ConfigError, ValueError) as exc:
            QMessageBox.critical(self, i18n.t("accounts.save_failed"), str(exc))
            return False
        return True

    def _save_and_close(self) -> None:
        if self.save():
            self.accept()


def guard_chips(events) -> List[Chip]:
    """낮 · 밤 · 주말마다 알약 하나 - 멈춤 · 낮춤 · 가장 낮게. 낮췄으면 주황, 멈추기만 했으면 옅게. 기록이 없으면
    '멈춘 적 없음' 하나. 툴팁은 그때의 마지막 몇 줄 (`loadguard.event_text`)."""

    tallies = loadguard.tally(events)
    chips: List[Chip] = []
    for mode in GUARD_MODES:
        item = tallies.get(mode)
        if item is None or not (item.holds or item.downs or item.waits):
            continue
        text = i18n.t("speed.guard.chip", mode=loadguard.MODE_NAMES[mode], holds=item.holds, downs=item.downs)
        if item.lowest:
            text += i18n.t("speed.guard.lowest", level=item.lowest)
        chip = Chip(text, "tier_warn" if item.downs else "soft")
        mine = [event for event in events if event.get("mode") == mode]
        chip.setToolTip("\n".join([i18n.t("speed.guard.chip_tip", top=item.top or "?")]
                                  + [loadguard.event_text(event) for event in mine[-6:]]))
        chips.append(chip)
    if not chips:
        chip = Chip(i18n.t("speed.guard.none"), "done")
        chip.setToolTip(i18n.t("speed.guard.tip"))
        chips.append(chip)
    return chips
