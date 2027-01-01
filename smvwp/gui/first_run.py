"""최초 실행 안내 (DESIGN.md 2부 6절의 '이후 후보' 중 마법사 항목).

기존 구현에서는 README를 따라가며 데이터 경로 지정 -> 진단 -> 계정 등록을
사용자가 각각 수동으로 해야 했다. 여기서는 계정이 하나도 없을 때 딱 한 번,
"지금 무엇을 해야 하는지"를 한 화면에 모아 보여준다.

일부러 단계별 여러 페이지로 만들지 않았다. 실제로 해야 할 일이 두 가지
(진단 확인, 계정 등록)뿐이라 페이지를 나누면 클릭만 늘어난다 - 클릭 수를
줄이자는 같은 절의 다른 항목과도 어긋난다.
"""

from __future__ import annotations

from pathlib import Path

from ..qt.QtCore import Qt
from ..qt.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .. import config as config_module
from .. import diagnostics, i18n
from . import widgets
from .overview_widgets import ChipRow


class FirstRunDialog(QDialog):
    """계정이 없을 때 뜨는 시작 안내. '계정 등록'을 누르면 계정 다이얼로그로
    바로 넘어간다."""

    PROBLEMS_SHOWN = 4

    def __init__(self, data_dir: Path, config: config_module.AppConfig, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._config = config
        self.open_accounts = False
        self.setWindowTitle(i18n.t("firstrun.title"))
        self.resize(560, 300)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        heading = QLabel(i18n.t("firstrun.heading"))
        heading.setObjectName("title")
        heading.setWordWrap(True)
        root.addWidget(heading)

        root.setContentsMargins(24, 22, 24, 18)
        root.setSpacing(10)
        body = QLabel(i18n.t("firstrun.body"))
        body.setWordWrap(True)
        root.addWidget(body)
        facts = ChipRow(self)
        root.addWidget(facts)
        where = QLabel(i18n.t("firstrun.data", path=self._data_dir))
        where.setObjectName("caption")
        where.setWordWrap(True)
        where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(where)

        # 진단 결과를 미리 한 번 보여준다 - 여기서 막히면 계정을 등록해도
        # 수집이 안 되므로, 먼저 확인하는 편이 낫다. 답(이상 없음 · 확인할 것 N)은 알약으로, 손볼 줄만 펼쳐 두고
        # 점검 글 전체는 접어 둔다 - 스무 줄이 넘는 글벽이 첫 화면이었다 (2027-01-02).
        result = diagnostics.run_diagnostics(self._data_dir)
        report = diagnostics.ChildReport(ok=result["ok"], text=diagnostics.format_report(result))
        self.problems = report.problems
        facts.set_chips([
            (i18n.t("diagnostics.ok"), "tier_normal") if result["ok"] and not self.problems
            else (i18n.t("diagnostics.problems", count=max(1, len(self.problems))), "tier_warn"),
            (i18n.t("firstrun.safe"), "soft"),
        ])
        trouble = QLabel("\n".join(self.problems[:self.PROBLEMS_SHOWN]))
        trouble.setObjectName("captionWarn")
        trouble.setWordWrap(True)
        trouble.setVisible(bool(self.problems))
        root.addWidget(trouble)
        self.detail = QPlainTextEdit(report.text)
        widgets.dress_fixed(self.detail)
        self.detail.setMinimumHeight(220)
        self.detail.hide()
        root.addWidget(self.detail, 1)
        root.addStretch(1)

        buttons = QHBoxLayout()
        self.detail_btn = QPushButton(i18n.t("firstrun.detail"))
        self.detail_btn.setProperty("role", "quiet")
        self.detail_btn.clicked.connect(self._toggle_detail)
        buttons.addWidget(self.detail_btn)
        buttons.addStretch(1)
        later_btn = QPushButton(i18n.t("firstrun.later"))
        later_btn.setProperty("role", "quiet")
        later_btn.clicked.connect(self.reject)
        add_btn = QPushButton(i18n.t("firstrun.add_account"))
        add_btn.setObjectName("primary")
        add_btn.setDefault(True)
        add_btn.clicked.connect(self._accept_and_open_accounts)
        buttons.addWidget(later_btn)
        buttons.addWidget(add_btn)
        root.addLayout(buttons)

    def _toggle_detail(self) -> None:
        shown = self.detail.isHidden()
        self.detail.setVisible(shown)
        self.detail_btn.setText(i18n.t("firstrun.detail_hide" if shown else "firstrun.detail"))
        self.resize(self.width(), max(self.height() if shown else 0, self.sizeHint().height()))

    def _accept_and_open_accounts(self) -> None:
        self.open_accounts = True
        self.accept()
