"""상세 스캔 맨 위의 카드 - 지금 도는가, 지난번은 어떻게 끝났나, 몇으로 도나, cron 은, 그리고 단추 넷.

무슨 말을 할지는 `scan_headline` 이 고르고, 단추가 하는 일은 탭(`scan_tab.ScanTab`)이 한다 - 여기는 놓고 접기만 한다.

2026-12-21 사용자 "이용자한테 어떻게 사용성이 다가올까": 모든 쪽 맨 위에 110px 남짓한 카드가 서서 900 높이 창에서
표가 열한 줄만 보였다. 표가 있는 쪽에서는 머리 한 줄로 접고, 그 줄에 지금 세기 알약 하나와 (있으면) cron 경고만 둔다.
"""

from __future__ import annotations

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import i18n
from . import icons, now_strip, theme, widgets
from .fold_row import FoldingButton, FoldRow
from .overview_widgets import Chip, ChipRow


def _chip(kind: str) -> Chip:
    chip = Chip("", kind)
    chip.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    return chip


class StatusCard(QFrame):
    speed_asked = pyqtSignal()
    progress_asked = pyqtSignal()
    run_asked = pyqtSignal()
    stop_asked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setProperty("hue", "scan")
        self._table_page = False     # 표가 있는 쪽이면 접는다
        self._opened = False         # 사람이 펼쳐 둔 것 - 표 쪽을 옮겨 다녀도 그대로, 다시 접을 때까지
        self._cron_warning = ""
        self._view_only = False
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 14, 16, 12)
        box.setSpacing(4)
        box.addWidget(self._head())
        box.addWidget(self._details())

        # 첫 읽기 동안 계정을 몇째까지 읽었나. 그다음부터는 기억해 둔 값으로 금방 끝난다 (`ScanStatusWorker`).
        self.loading_bar = self._thin_bar()
        box.addWidget(self.loading_bar)
        # 도는 동안만 - 멈춰 있는데도 떠 있으면 '뭔가 돌고 있나' 라는 오해를 만든다.
        self.progress = self._thin_bar()
        self.progress.setVisible(False)
        box.addWidget(self.progress)
        self._fold()

    @staticmethod
    def _thin_bar() -> QProgressBar:
        bar = QProgressBar()
        bar.setTextVisible(False)
        bar.setFixedHeight(6)
        bar.setRange(0, 0)
        return bar

    def _head(self) -> FoldRow:
        """지금 상태 한 줄 + 동작. 좁으면 덜 급한 단추부터 아이콘만 - 실행이 맨 마지막이다."""

        head = FoldRow(spacing=8)
        self.headline = QLabel()
        self.headline.setObjectName("sectionTitle")
        head.addWidget(self.headline)
        # 접힌 한 줄에만 - 지금 쓰는(쓸) 세기 하나와 cron 경고.
        self.compact_speed, self.compact_warn = _chip("doing"), _chip("tier_warn")
        for chip in (self.compact_speed, self.compact_warn):
            chip.setVisible(False)
            head.addWidget(chip)
        head.addStretch(1)

        # 세기를 바꾸는 단추는 실행 단추 곁에 (2026-12-08 "실행 쪽에도 부하 설정이 보였으면 - 세팅하고 바로 실행").
        self.speed_btn = FoldingButton("gauge", always_icon=True)
        self.progress_btn, self.run_btn = FoldingButton("listcheck"), FoldingButton("play")
        self.stop_btn = FoldingButton("stop")
        for button, role in ((self.speed_btn, "open"), (self.progress_btn, "open"), (self.run_btn, "run")):
            button.setProperty("role", role)
        # 중지는 되돌릴 수 없는 성격의 동작이라 색으로 구분해 둔다 (강제 종료는 아니지만, 실수로 누르면 진행 중인
        # 밤을 날린다).
        self.stop_btn.setObjectName("danger")
        for button, signal in ((self.speed_btn, self.speed_asked), (self.progress_btn, self.progress_asked),
                               (self.run_btn, self.run_asked), (self.stop_btn, self.stop_asked)):
            button.clicked.connect(signal)
            head.addWidget(button)
        head.fold_first(self.progress_btn, self.speed_btn, self.stop_btn, self.run_btn)
        # 표가 있는 쪽에서 펼치고 접는 작은 단추 - 현황 · 요약에서는 숨는다.
        self.toggle = QToolButton()
        self.toggle.setObjectName("statusToggle")
        self.toggle.setAutoRaise(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.toggle.clicked.connect(self._toggle)
        head.addWidget(self.toggle)
        return head

    def _details(self) -> QWidget:
        """접히는 몫."""

        self.details = QWidget()
        self.details.setObjectName("statusDetails")
        box = QVBoxLayout(self.details)
        box.setContentsMargins(0, 2, 0, 0)
        box.setSpacing(6)
        # 도는 동안 - 우리가 서버에 얼마나 얹었나. 무슨 스캔이 몇으로 어디를 - 는 '진행 보기'.
        self.now_strip = now_strip.NowStrip(strength=False)
        self.now_strip.setVisible(False)
        box.addWidget(self.now_strip)
        self.facts = ChipRow()
        box.addWidget(self.facts)
        # 아직 읽는 중이거나 못 읽었을 때의 한 줄 - 읽고 나면 위 알약들이 그 자리를 받는다.
        self.note = QLabel()
        self.note.setObjectName("muted")
        box.addWidget(self.note)
        # 지금 어느 경로를 훑나 - 폴더 하나가 몇 분씩 걸릴 수 있어 '실행 중' 만으로는 멈춘 것과 구분되지 않는다.
        self.current = widgets.ElidedLabel()
        self.current.setObjectName("caption")
        self.current.setVisible(False)
        box.addWidget(self.current)

        # 세기 셋 - 평일 밤 · 주말 밤 · 낮. 지금 실행하면 쓰는 것(도는 중이면 쓰고 있는 것)에 ▶ 와 색. 그 옆이 cron -
        # 밤 스캔이 안 도는 가장 흔한 까닭이 '등록이 안 된 것' 인데, 그 사실은 아무 데도 드러나지 않았다.
        schedule = QHBoxLayout()
        schedule.setSpacing(6)
        self.speed_chips = [_chip("soft") for _row in now_strip.SPEED_ROWS]
        for chip in self.speed_chips:
            schedule.addWidget(chip)
        self.cron_label = QLabel()
        self.cron_label.setObjectName("caption")
        self.cron_label.setWordWrap(True)
        schedule.addWidget(self.cron_label, 1)
        schedule.addStretch()   # cron 글이 숨으면 남는 폭은 여기로
        box.addLayout(schedule)
        return self.details

    def retranslate(self) -> None:
        for button, key in ((self.run_btn, "scan.btn.run_now"), (self.stop_btn, "scan.btn.stop"),
                            (self.progress_btn, "scan.btn.progress")):
            button.setText(i18n.t(key))
            blocked = self._view_only and button is not self.progress_btn
            button.setToolTip(i18n.t("scan.view_only_tip" if blocked else f"{key}_tooltip"))
        self.speed_btn.setText(i18n.t("now.speed.btn"))
        self.speed_btn.setToolTip(i18n.t("now.speed.btn_tip"))
        self.compact_warn.setText(i18n.t("scan.status.cron_warn"))
        self._fold()

    # -- 접기 -------------------------------------------------------------
    def set_table_page(self, table_page: bool) -> None:
        self._table_page = bool(table_page)
        self._fold()

    def folded(self) -> bool:
        return self._table_page and not self._opened

    def _toggle(self) -> None:
        self._opened = not self._opened
        self._fold()

    def _fold(self) -> None:
        folded = self.folded()
        self.details.setVisible(not folded)
        self.toggle.setVisible(self._table_page)
        self.toggle.setText(i18n.t("scan.status.less" if self._opened else "scan.status.more"))
        self.toggle.setIcon(icons.icon("up" if self._opened else "down", theme.TEXT_MUTED, 14))
        self.toggle.setToolTip(i18n.t("scan.status.toggle_tip"))
        self.compact_speed.setVisible(folded and bool(self.compact_speed.text()))
        self.compact_warn.setVisible(folded and bool(self._cron_warning))
        self.layout().setContentsMargins(16, 10 if folded else 14, 16, 8 if folded else 12)

    # -- 보이기 -----------------------------------------------------------
    def show_loading(self, index: int, total: int) -> None:
        self.loading_bar.setRange(0, total)
        self.loading_bar.setValue(index - 1)
        self.loading_bar.setVisible(True)
        self._say(i18n.t("scan.loading_accounts", index=index, total=total))

    def show_failed(self, message: str) -> None:
        self.loading_bar.setVisible(False)
        self._say(i18n.t("scan.status_error", message=message))

    def _say(self, text: str) -> None:
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def show_headline(self, head) -> None:
        """`scan_headline.Headline` 하나."""

        self.loading_bar.setVisible(False)
        self._say("")
        self.headline.setText(head.text)
        self.facts.set_chips([(fact.text, "soft", fact.tip) for fact in head.facts])
        if head.percent is None:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(head.percent)
        self.progress.setVisible(head.running)
        self.current.setText(head.current)
        self.current.setVisible(bool(head.current))

    def show_speed(self, rows) -> None:
        """`now_strip.speed_chips` 의 셋 - 접힌 한 줄에는 지금 쓰는(쓸) 것 하나만."""

        compact = ("", "")
        for chip, (text, kind, tip) in zip(self.speed_chips, rows):
            chip.setText(text)
            chip.set_kind(kind)
            chip.setToolTip(tip)
            if kind == "doing":
                compact = (text, tip)
        self.compact_speed.setText(compact[0])
        self.compact_speed.setToolTip(compact[1])
        self._fold()

    def show_now(self, now) -> None:
        """도는 스캔의 우리 몫 (`scan_now.Now`) - 없으면 알약 줄을 숨긴다."""

        self.now_strip.setVisible(now is not None)
        if now is not None:
            self.now_strip.show_now(now)

    def show_cron(self, text: str, warn: bool = False) -> None:
        """cron 한 줄 - 빈 글이면 숨긴다. 경고는 접힌 한 줄에서도 알약으로 보인다."""

        self._cron_warning = text if warn else ""
        self.compact_warn.setToolTip(self._cron_warning)
        self.cron_label.setText(text)
        self.cron_label.setVisible(bool(text))
        name = "captionWarn" if warn else "caption"
        if self.cron_label.objectName() != name:
            # objectName 을 바꿔도 **이미 그려진 위젯**은 스타일을 다시 안 고른다.
            self.cron_label.setObjectName(name)
            style = self.cron_label.style()
            style.unpolish(self.cron_label)
            style.polish(self.cron_label)
        self._fold()

    def allow(self, run: bool, stop: bool) -> None:
        self.run_btn.setEnabled(run)
        self.stop_btn.setEnabled(stop)

    def set_view_only(self, view_only: bool) -> None:
        """보기 전용 창은 스캔을 시작 · 중지하지 않는다 (데이터 폴더에 쓸 수 없다)."""

        self._view_only = bool(view_only)
        self.allow(False, False)
        self.retranslate()
