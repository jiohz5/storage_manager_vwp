"""'진단' 창 - 점검은 자식 프로세스가 하고 (`diagnostics.run_in_child`), 창은 결과만 보인다.

2026-12-16 실기 (PySide6): 옆 메뉴 '진단' 을 누르자 창이 `Segmentation fault (core dumped)` 로
꺼졌다. 예전에는 화면 스레드에서 점검을 다 하고 (`run_diagnostics` - Qt 를 한 번 더 띄우는 자식
시험, NFS 위 DB 두 개 열기, 데이터 폴더 쓰기 시험) `QMessageBox` 로 띄웠다. 리눅스 X(Xvfb) ·
PySide6 6.9.3 · gtk3 테마 · 접근성 버스를 켠 경우까지 재현되지 않아 실기에서만 생기는 조건이다.
그래서 점검이 창을 해칠 길을 다 끊었다.

- 점검은 작업 스레드가 **자식 프로세스**로 돌린다 - 창은 굳지 않고, 점검이 죽어도 창은 산다
  ('점검 프로세스가 신호 11 로 끝남' 한 줄이 된다).
- 모달이 아니다 (`show`) - 결과를 보며 다른 화면을 볼 수 있다. 다시 누르면 같은 창이 앞으로
  오고 다시 점검한다.
- 이 창 자신의 것 (쓰고 있는 화면 라이브러리 · 판 · 지난번 비정상 종료 `applog.catch_crashes`)은
  맨 위에 - 자식은 모르는 것이다.
"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Optional

from ..qt.QtCore import Qt
from ..qt.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .. import __version__, applog, diagnostics, i18n, qt
from ..scheduler import ThreadWorker
from . import icons, theme
from .overview_widgets import Chip


class DiagnosticsRunner(ThreadWorker):
    """자식 프로세스 진단을 작업 스레드에서 기다린다 (화면 플러그인 시험만 30초까지)."""

    THREAD_NAME = "smvwp-diagnose"

    def __init__(self, data_dir: Optional[Path], parent=None):
        super().__init__(parent)
        self._data_dir = data_dir

    def _work(self):
        return diagnostics.run_in_child(self._data_dir)


class DiagnosticsDialog(QDialog):
    def __init__(self, data_dir: Optional[Path], parent=None, runner: Optional[ThreadWorker] = None):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("diagnostics.title"))
        self.setMinimumSize(640, 460)
        self._report: Optional[diagnostics.ChildReport] = None
        self._runner = runner if runner is not None else DiagnosticsRunner(data_dir, self)
        self._runner.finished.connect(self._on_ready)
        self._runner.failed.connect(self._on_failed)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.state_chip = Chip("", "soft")
        self.time_chip = Chip("", "soft")
        self.time_chip.hide()
        chips.addWidget(self.state_chip)
        chips.addWidget(self.time_chip)
        chips.addStretch(1)
        root.addLayout(chips)

        self.note = QLabel(i18n.t("diagnostics.note"))
        self.note.setObjectName("faint")
        self.note.setWordWrap(True)
        root.addWidget(self.note)

        # 이 창 자신 - 자식은 모르는 것 (쓰고 있는 화면 라이브러리 · 판 · 지난번 비정상 종료)
        self.self_label = QLabel(self.self_text())
        self.self_label.setObjectName("muted")
        self.self_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.self_label)
        crash = applog.last_seen_crash()
        self.crash_label = QLabel(self.crash_text(crash))
        self.crash_label.setObjectName("captionWarn" if crash is not None else "caption")
        self.crash_label.setWordWrap(True)
        self.crash_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        where = applog.crash_log()
        if where is not None:
            self.crash_label.setToolTip(i18n.t("diagnostics.crash_tip", path=str(where)))
        root.addWidget(self.crash_label)

        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.body.setStyleSheet(f"font-family: monospace; font-size: {theme.FONT_CAPTION + 1}px;")
        root.addWidget(self.body, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.rerun_btn = QPushButton(i18n.t("diagnostics.rerun"))
        self.rerun_btn.setIcon(icons.icon("refresh", theme.TEXT_MUTED))
        self.rerun_btn.clicked.connect(self.start)
        buttons.addWidget(self.rerun_btn)
        buttons.addStretch(1)
        self.copy_btn = QPushButton(i18n.t("diagnostics.copy"))
        self.copy_btn.setIcon(icons.icon("copy", theme.TEXT_MUTED))
        self.copy_btn.clicked.connect(self.copy)
        buttons.addWidget(self.copy_btn)
        self.close_btn = QPushButton(i18n.t("diagnostics.close"))
        self.close_btn.setObjectName("primary")
        self.close_btn.clicked.connect(self.close)
        buttons.addWidget(self.close_btn)
        root.addLayout(buttons)

    # -- 이 창 자신 --------------------------------------------------------

    @staticmethod
    def self_text() -> str:
        host = socket.gethostname().split(".")[0] or "host"
        return i18n.t("diagnostics.self", binding=qt.describe(), version=__version__, host=host)

    @staticmethod
    def crash_text(crash: Optional[applog.Crash]) -> str:
        if crash is None:
            return i18n.t("diagnostics.no_crash")
        return i18n.t("diagnostics.crash", text=crash.text())

    # -- 점검 ---------------------------------------------------------------

    def running(self) -> bool:
        return self._runner.is_running()

    def start(self) -> bool:
        """점검을 (다시) 시작한다 - 도는 중이면 그대로 둔다."""

        if not self._runner.start():
            return False
        self._report = None
        self.state_chip.setText(i18n.t("diagnostics.running"))
        self.state_chip.set_kind("doing")
        self.time_chip.hide()
        self.rerun_btn.setEnabled(False)
        self.body.setPlainText("")
        return True

    def _on_ready(self, report: diagnostics.ChildReport) -> None:
        self._report = report
        self.rerun_btn.setEnabled(True)
        problems = report.problems
        if report.ok is None:
            self.state_chip.setText(i18n.t("diagnostics.unfinished"))
            self.state_chip.set_kind("tier_emergency")
        elif problems or not report.ok:
            self.state_chip.setText(i18n.t("diagnostics.problems", count=max(1, len(problems))))
            self.state_chip.set_kind("tier_warn")
        else:
            self.state_chip.setText(i18n.t("diagnostics.ok"))
            self.state_chip.set_kind("tier_normal")
        self.time_chip.setText(i18n.t("diagnostics.seconds", seconds=f"{report.seconds:.1f}"))
        self.time_chip.show()
        self.body.setPlainText(report.text)

    def _on_failed(self, message: str) -> None:
        self.rerun_btn.setEnabled(True)
        self.state_chip.setText(i18n.t("diagnostics.unfinished"))
        self.state_chip.set_kind("tier_emergency")
        self.body.setPlainText(i18n.t("diagnostics.failed", message=message))

    # -- 넘기기 -------------------------------------------------------------

    def text(self) -> str:
        """복사할 글 - 이 창 줄 둘과 점검 결과."""

        return "\n".join([self.self_label.text(), self.crash_label.text(), self.body.toPlainText()]).rstrip()

    def copy(self) -> None:
        QApplication.clipboard().setText(self.text())
        self.copy_btn.setText(i18n.t("diagnostics.copied"))
