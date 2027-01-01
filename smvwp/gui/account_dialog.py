"""계정 등록/설정 다이얼로그 (옆 메뉴 '계정관리 설정').

DESIGN.md 2부 6절 결정: 계정 등록/설정처럼 자주 쓰지 않는 동작은
대시보드가 아니라 별도 다이얼로그로 분리한다.

## 시안 v2 5단계 (2026-12, 점검 4 · 5 · 6 · 13)

- 계정 목록은 카드 하나 - 성격과 연결 백업은 칸마다 흰 콤보 상자 대신 **누르면 고르는 알약**
  (`ChipButton`), 경로는 한 줄(가운데 줄임)에 툴팁.
- 표 아래 전체 폭 빨간 '선택한 계정 삭제' 띠는 파일을 지우는 말로 읽혔다. 행 끝 ⋯(그리고
  오른쪽 누름) 메뉴 안의 **'목록에서 빼기'** 로 옮기고, 폴더와 파일은 그대로라고 같이 말한다
  - 이 도구는 사용자 파일을 지우지 않는다.
- 상세 설정 18줄짜리 한 줄 폼은 **묶음 카드 다섯** (스캔 일정 · 동시 작업 · 수집·보관·표시 ·
  측정 방법 · 알림·연동). 켜고 끄는 것은 스위치, 숫자 칸은 짧게, 긴 설명은 ⓘ.
- 펼치면 창이 1000px 을 넘어 1080 화면에서 '저장' 이 화면 밖으로 나갔다. 내용은 스크롤 안,
  **저장 줄은 창 아래에 붙여** 두고 바뀐 설정 수와 무엇이 바뀌었는지, '되돌리기' 를 둔다.

알림 command와 quota command는 JSON 배열로 입력받는다. shell 문자열이 아니라
argv 배열이어야 특수문자가 재해석되지 않기 때문이고, 잘못된 JSON은 저장 시점에
막아 나중에 cron에서 조용히 실패하는 일을 방지한다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List

from ..qt.QtCore import Qt, QTimer
from ..qt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import config as config_module
from .. import admin_user, formatting, i18n, readability, scan_store, scope
from ..scheduler import ThreadWorker
from . import dialogs, icons, theme
from .holiday_picker import HolidayPicker
from .userset_editor import UsersetEditor
from .shell import IconTile, InfoTip, Switch

# 계정 경로의 관례 접두사. 이름을 입력하면 `<접두사><이름>`으로 경로를 채워
# 준다. 사내 관례가 다른 곳에 반입한다면 이 한 줄만 고치면 된다 (설정 항목으로
# 빼지 않은 이유: 한 장비에서 두 관례를 섞어 쓸 일이 없고, 설정이 하나 늘면
# 최초 설치 때 사용자가 판단할 것도 하나 는다).
ACCOUNT_PATH_PREFIX = "/user/"

# 계정 표의 열. "누가 언제 넣었고 마지막 스캔이 언제인가"까지 한눈에 보이도록
# 이름/경로만 있던 목록을 표로 바꿨다. 마지막 열은 행 메뉴(⋯) - 머리글이 없다.
ACCOUNT_COLUMN_KEYS = [
    "accounts.col.name",
    "accounts.col.kind",
    "accounts.col.backup_link",
    "accounts.col.path",
    "accounts.col.owner",
    "accounts.col.added",
    "accounts.col.scanned",
    "",
]
(
    ACCOUNT_COL_NAME,
    ACCOUNT_COL_KIND,
    ACCOUNT_COL_BACKUP,
    ACCOUNT_COL_PATH,
    ACCOUNT_COL_OWNER,
    ACCOUNT_COL_ADDED,
    ACCOUNT_COL_SCANNED,
    ACCOUNT_COL_MENU,
) = range(8)

# 성격/연결은 표 안에서 바로 고칠 수 있게 칸에 알약 단추를 넣는다. 별도
# 편집 다이얼로그를 하나 더 만드는 것보다, 여러 계정의 성격을 한 화면에서
# 훑으며 고치는 쪽이 실제 사용 흐름(등록해 놓고 나중에 분류)에 맞다.
#
# Qt 내장 정렬(`setSortingEnabled`)과는 절대 함께 쓰지 않는다 - 항목만 옮기고
# 칸 위젯은 제자리에 남아 행과 어긋난다. 이 표는 정렬을 켜지 않는다.
ACCOUNT_KIND_ORDER = (
    config_module.ACCOUNT_KIND_UNSET,
    config_module.ACCOUNT_KIND_PROJECT,
    config_module.ACCOUNT_KIND_BACKUP,
)
# 성격 알약의 색 (QSS `QPushButton#chipButton[tone=...]`).
KIND_TONES = {
    config_module.ACCOUNT_KIND_UNSET: "unset",
    config_module.ACCOUNT_KIND_PROJECT: "project",
    config_module.ACCOUNT_KIND_BACKUP: "backup",
}


def kind_label(kind: str) -> str:
    return i18n.t(f"account.kind.{kind}")

# 칸 위젯이 든 열들. 여기에 열을 더하면서 `_fit_cell_widgets` 를 잊으면 그 열은
# 다시 잘린다 - 그래서 목록을 한 곳에만 둔다.
WIDGET_COLUMNS = (ACCOUNT_COL_KIND, ACCOUNT_COL_BACKUP, ACCOUNT_COL_MENU)

# 머리글 글자 좌우 여백. 정렬 표시가 들어갈 자리까지 본다.
HEADER_PADDING_PX = 28

# 위젯 위아래로 남길 여유. 칸 높이가 위젯보다 **1px 이라도 작으면** Qt 는
# 위젯을 칸에 욱여넣고 글자가 세로로 잘린다. 가로 잘림보다 알아채기 어렵다 -
# 글자가 아예 안 보이는 것이 아니라 위아래가 깎여 획 일부만 남기 때문이다.
ROW_PADDING_PX = 6

# 칸 위젯이 없는 표에서도 쓰는 바닥값 (계정이 하나도 없을 때).
ROW_HEIGHT_MIN = 34

# 표는 이만큼의 줄까지 제 높이로 다 보이고, 넘으면 표 안에서 스크롤한다.
TABLE_ROWS_SHOWN = 10

# 숫자 칸은 이보다 넓어지지 않는다 (점검 5: 15분 칸이 800px 로 늘어졌다).
SPIN_MAX_WIDTH = 150

ACCOUNT_ID_ROLE = Qt.UserRole


def _short_date(iso_text) -> str:
    """ISO 시각을 `YYYY-MM-DD`로 줄인다. 값이 없으면 빈 문자열.

    이 표에서 필요한 것은 "언제쯤"이지 초 단위가 아니다. 시각까지 보여주면
    열만 넓어지고 읽기는 더 어렵다."""

    if not iso_text:
        return ""
    return formatting.local_date_text(iso_text, fallback="")


class _ScanTimesReader(ThreadWorker):
    """계정별 마지막 기준선 완주 시각을 작업 스레드에서 읽는다.

    화면 스레드에서 읽으면 야간 스캔이 스캔 DB 에 쓰는 동안(NFS 위에서는 잠금
    대기가 최대 10초) 창이 그만큼 굳는다. 못 읽으면 그 칸이 비어 있을 뿐이다 -
    참고 정보이지 계정 등록·삭제의 전제가 아니다 (실패는 작업 스레드가 남긴다)."""

    THREAD_NAME = "smvwp-scan-times"

    def __init__(self, data_dir: Path, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir

    def _work(self):
        with scan_store.session(self._data_dir) as conn:
            return scan_store.last_baseline_times(conn)


class ChipButton(QPushButton):
    """표 칸의 알약 단추 - 누르면 고르는 메뉴가 열린다 (점검 13: 칸마다 흰 콤보 상자).

    색은 `tone` (unset 점선 · project 파랑 · backup 청록 · plain), 면과 ▾ 는 앱 QSS."""

    def __init__(self, text: str, tone: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName("chipButton")
        self.setProperty("tone", tone)
        self.setCursor(Qt.PointingHandCursor)


def _card(icon: str, hue: str, title: str, tip: str = ""):
    """`(카드, 안쪽 세로 줄)` - 머리에 아이콘 칸 · 제목 · (있으면) ⓘ."""

    card = QFrame()
    card.setObjectName("card")
    box = QVBoxLayout(card)
    box.setContentsMargins(16, 12, 16, 14)
    box.setSpacing(6)
    head = QHBoxLayout()
    head.setSpacing(10)
    head.addWidget(IconTile(icon, hue, 28), 0, Qt.AlignVCenter)
    label = QLabel(title)
    label.setObjectName("sectionTitle")
    head.addWidget(label, 0, Qt.AlignVCenter)
    if tip:
        head.addWidget(InfoTip(tip), 0, Qt.AlignVCenter)
    head.addStretch(1)
    box.addLayout(head)
    return card, box


def _setting_row(box: QVBoxLayout, label: str, widget: QWidget, tip: str = "") -> QLabel:
    """설정 한 줄 - 왼쪽 이름(과 ⓘ), 오른쪽 값. 이름 라벨을 돌려준다."""

    row = QHBoxLayout()
    row.setSpacing(8)
    caption = QLabel(label)
    row.addWidget(caption, 0, Qt.AlignVCenter)
    if tip:
        row.addWidget(InfoTip(tip), 0, Qt.AlignVCenter)
    row.addStretch(1)
    row.addWidget(widget, 0, Qt.AlignVCenter)
    box.addLayout(row)
    return caption


def _spin(low: int, high: int, value: int, suffix: str = "", tip: str = "") -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(low, high)
    if suffix:
        spin.setSuffix(suffix)
    spin.setValue(value)
    if tip:
        spin.setToolTip(tip)
    spin.setMaximumWidth(SPIN_MAX_WIDTH)
    return spin


class AccountDialog(QDialog):
    """계정 목록 관리 + 수집 주기/알림/quota 등 전역 설정."""

    def __init__(self, data_dir: Path, config: config_module.AppConfig, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._config = config
        self.setWindowTitle(i18n.t("accounts.title"))
        # 1080 화면에 들어간다 (점검 6) - 넘치는 것은 스크롤 안에서, 저장 줄은 늘 아래.
        self.resize(1120, 840)
        # 칸 위젯을 코드로 채우는 동안에는 변경 신호를 무시한다. 안 그러면
        # 목록을 다시 그리는 것만으로 설정이 바뀐 것처럼 처리된다.
        self._loading = False
        # 마지막 스캔 시각. 처음엔 비어 있고 작업 스레드가 읽어 오면 그 칸만 채운다.
        self._last_scans: dict = {}
        self._scan_times = _ScanTimesReader(data_dir, self)
        self._scan_times.finished.connect(self._on_scan_times)
        self._build_ui()
        self._reload_list()
        self._remember_settings()
        self._scan_times.start()

    # -- UI 구성 -----------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        body.setObjectName("accountsBody")
        box = QVBoxLayout(body)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(14)
        box.addWidget(self._build_accounts_card())
        heading = QLabel(i18n.t("accounts.advanced_settings"))
        heading.setObjectName("sectionTitle")
        box.addWidget(heading)
        box.addLayout(self._build_setting_cards())
        box.addStretch(1)
        self.scroll.setWidget(body)
        root.addWidget(self.scroll, 1)
        root.addWidget(self._build_save_bar())

    def _build_accounts_card(self) -> QFrame:
        card, box = _card("users", "accounts", i18n.t("accounts.registered"))
        card.setProperty("hue", "accounts")
        box.setSpacing(10)
        self.count_label = QLabel()
        self.count_label.setObjectName("muted")
        box.itemAt(0).layout().insertWidget(2, self.count_label, 0, Qt.AlignVCenter)

        # 한 줄짜리 목록에서 표로 바꿨다. 파트별 담당자가 계정을 나눠 관리하는
        # 형태라 "누가 언제 넣었고 마지막으로 언제 스캔됐나"가 이 화면에서 바로
        # 보여야 한다 - 안 그러면 남이 등록한 계정을 볼 때마다 물어봐야 한다.
        self.account_table = QTableWidget(0, len(ACCOUNT_COLUMN_KEYS))
        # 이 표는 칸에 위젯을 넣는다. `::item` 의 세로 패딩이 위젯 기하까지
        # 밀어 넣어 글자를 잘라먹으므로, 그 규칙에서 빠지는 이름을 단다.
        self.account_table.setObjectName(theme.TABLE_WITH_WIDGETS)
        self.account_table.setHorizontalHeaderLabels(
            [i18n.t(key) if key else "" for key in ACCOUNT_COLUMN_KEYS]
        )
        header = self.account_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(ACCOUNT_COL_PATH, QHeaderView.Stretch)
        # 칸 위젯이 든 열은 **`ResizeToContents` 에서 빼야 한다.**
        #
        # 그 모드는 칸 위젯(`setCellWidget`)을 보지 않는다 - 칸의 항목은 비어 있어
        # "아주 좁아도 된다"는 답이 돌아오고, 위젯은 그 좁은 칸에 잘린다. 위젯을
        # 넓히는 것으로는 해결되지 않는다 - 칸이 잘라 낸다. 행을 다 채운 뒤
        # `_fit_cell_widgets` 가 실제 위젯을 재서 **열** 폭을 직접 지정한다.
        for column in WIDGET_COLUMNS:
            header.setSectionResizeMode(column, QHeaderView.Interactive)
        header.setMinimumSectionSize(40)
        header.setHighlightSections(False)
        self.account_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.account_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.account_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.account_table.verticalHeader().setVisible(False)
        self.account_table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT_MIN)
        self.account_table.setShowGrid(False)
        # 경로는 한 줄 - 길면 가운데를 줄이고 툴팁에 다 (점검 13: 두 줄로 잘림).
        self.account_table.setWordWrap(False)
        self.account_table.setTextElideMode(Qt.ElideMiddle)
        self.account_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.account_table.customContextMenuRequested.connect(self._on_table_menu)
        box.addWidget(self.account_table)

        add = QFrame()
        add.setObjectName("addRow")
        add_row = QHBoxLayout(add)
        add_row.setContentsMargins(12, 10, 12, 10)
        add_row.setSpacing(8)
        add_title = QLabel(i18n.t("accounts.add_title"))
        add_title.setObjectName("addRowTitle")
        add_row.addWidget(add_title)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(i18n.t("accounts.name_placeholder"))
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(i18n.t("accounts.path_placeholder"))
        # 이름을 치면 경로를 관례대로 채워 준다. 대부분의 계정이
        # `<접두사>/<이름>` 형태라 매번 같은 것을 두 번 입력하게 되기 때문.
        # `textEdited`는 사용자가 직접 친 경우에만 발생하므로(setText로는 안
        # 울린다) 자동 채움이 자기 자신을 다시 트리거하지 않는다.
        self._path_touched = False
        self.name_edit.textEdited.connect(self._autofill_path)
        self.path_edit.textEdited.connect(self._on_path_edited)
        browse_btn = QPushButton(i18n.t("accounts.btn.browse"))
        browse_btn.setProperty("role", "open")
        browse_btn.clicked.connect(self._browse_path)
        # 성격을 등록 시점에 고르게 한다. 나중에 표에서도 고칠 수 있지만,
        # 등록할 때가 그 계정이 무엇인지 가장 확실히 아는 순간이다.
        self.kind_combo = QComboBox()
        for kind in ACCOUNT_KIND_ORDER:
            self.kind_combo.addItem(kind_label(kind), kind)
        self.kind_combo.setToolTip(i18n.t("accounts.kind_hint"))
        self.kind_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        add_btn = QPushButton(i18n.t("accounts.btn.add"))
        add_btn.setObjectName("primary")
        add_btn.clicked.connect(self._add_account)
        add_row.addWidget(self.name_edit, 1)
        add_row.addWidget(self.path_edit, 2)
        add_row.addWidget(browse_btn)
        add_row.addWidget(QLabel(i18n.t("accounts.kind")))
        add_row.addWidget(self.kind_combo)
        add_row.addWidget(add_btn)
        box.addWidget(add)
        return card

    def _build_setting_cards(self) -> QGridLayout:
        """묶음 카드 다섯 (점검 5) - 두 줄로, 알림·연동은 아래 한 줄을 다 쓴다."""

        settings = self._config.settings
        suffix_accounts = i18n.t("accounts.suffix.accounts")
        self.setting_cards = {}

        # 스캔 일정 - 언제 도나.
        card, box = _card("moon", "scan", i18n.t("accounts.card.schedule"))
        self.auto_scan_check = Switch("scan")
        self.auto_scan_check.setChecked(settings.gui_auto_nightly_scan)
        _setting_row(box, i18n.t("accounts.auto_scan"), self.auto_scan_check, i18n.t("accounts.auto_scan_hint"))
        self.weekend_through_check = Switch("scan")
        self.weekend_through_check.setChecked(settings.detail_scan_weekend_through)
        _setting_row(box, i18n.t("accounts.weekend_through"), self.weekend_through_check,
                     i18n.t("accounts.weekend_through_hint"))
        self.legal_holidays_check = Switch("scan")
        self.legal_holidays_check.setChecked(settings.detail_scan_legal_holidays)
        _setting_row(box, i18n.t("accounts.legal_holidays"), self.legal_holidays_check,
                     i18n.t("accounts.legal_holidays_hint"))
        self.holiday_picker = HolidayPicker(settings.detail_scan_holidays)
        _setting_row(box, i18n.t("accounts.holidays"), self.holiday_picker,
                     i18n.t("accounts.holidays_hint"))
        self.daytime_check = Switch("scan")
        self.daytime_check.setChecked(settings.daytime_scan)
        _setting_row(box, i18n.t("accounts.daytime"), self.daytime_check, i18n.t("accounts.daytime_hint"))
        self.day_cpu_spin = _spin(1, 100, settings.daytime_max_others_cpu_pct, " %",
                                  i18n.t("accounts.day_limits_hint"))
        self.day_rtt_spin = _spin(1, 100000, settings.daytime_max_nfs_rtt_ms, " ms",
                                  i18n.t("accounts.day_limits_hint"))
        limits = QWidget()
        limits.setStyleSheet("background: transparent;")   # 카드 면이 비치게 (색 없음)
        limits_row = QHBoxLayout(limits)
        limits_row.setContentsMargins(0, 0, 0, 0)
        limits_row.setSpacing(6)
        for caption, spin in ((i18n.t("accounts.day_cpu"), self.day_cpu_spin),
                              (i18n.t("accounts.day_rtt"), self.day_rtt_spin)):
            label = QLabel(caption)
            label.setObjectName("muted")
            limits_row.addWidget(label)
            limits_row.addWidget(spin)
        _setting_row(box, i18n.t("accounts.day_limits"), limits, i18n.t("accounts.day_limits_hint"))
        self.setting_cards["schedule"] = card

        # 동시 작업 - 얼마나 세게. 평일/주말을 나란히 둔다 - 두 값의 관계(주말이 더
        # 크다)가 한눈에 보여야 "주말에는 세게 돈다"는 규칙이 설명 없이 읽힌다.
        card, box = _card("layers", "scan", i18n.t("accounts.card.parallel"))
        self.parallel_weekday_spin = _spin(1, 16, settings.nightly_parallel_accounts, suffix_accounts)
        _setting_row(box, i18n.t("accounts.parallel_weekday"), self.parallel_weekday_spin,
                     i18n.t("accounts.parallel_hint"))
        self.parallel_weekend_spin = _spin(1, 16, settings.weekend_parallel_accounts, suffix_accounts)
        _setting_row(box, i18n.t("accounts.parallel_weekend"), self.parallel_weekend_spin,
                     i18n.t("accounts.parallel_hint"))
        # 계정 하나 안에서 동시에 도는 폴더 수 - 큰 계정 하나가 밤을 다 먹을 때 듣는 쪽.
        self.checkpoint_workers_spin = _spin(1, 32, settings.checkpoint_workers, suffix_accounts)
        _setting_row(box, i18n.t("accounts.checkpoint_workers"), self.checkpoint_workers_spin,
                     i18n.t("accounts.checkpoint_workers_hint"))
        # 밤 안전장치 - 과부하가 이어지면 동시 볼륨을 한 단계씩 낮추고 되돌린다 (2026-12-07).
        self.night_guard_check = Switch("scan")
        self.night_guard_check.setChecked(settings.night_load_guard)
        _setting_row(box, i18n.t("accounts.night_guard"), self.night_guard_check,
                     i18n.t("accounts.night_guard_hint"))
        self.setting_cards["parallel"] = card

        # 수집·보관·표시.
        card, box = _card("clock", "home", i18n.t("accounts.card.collect"))
        self.interval_spin = _spin(1, 24 * 60, settings.collector_interval_seconds // 60,
                                   i18n.t("accounts.suffix.minutes"))
        _setting_row(box, i18n.t("accounts.interval"), self.interval_spin)
        self.retention_spin = _spin(1, 3650, settings.sample_retention_days, i18n.t("accounts.suffix.days"))
        _setting_row(box, i18n.t("accounts.retention"), self.retention_spin)
        self.language_combo = QComboBox()
        for code in i18n.available_languages():
            self.language_combo.addItem(i18n.language_name(code), code)
        self.language_combo.setCurrentIndex(max(0, self.language_combo.findData(settings.language)))
        _setting_row(box, i18n.t("accounts.language"), self.language_combo)
        self.setting_cards["collect"] = card

        # 측정 방법.
        card, box = _card("gauge", "report", i18n.t("accounts.card.engine"))
        self.engine_combo = QComboBox()
        for engine, key in (
            (config_module.SCAN_ENGINE_PYTHON, "accounts.engine.python"),
            (config_module.SCAN_ENGINE_DU, "accounts.engine.du"),
        ):
            self.engine_combo.addItem(i18n.t(key), engine)
        current = self.engine_combo.findData(settings.scan_engine)
        self.engine_combo.setCurrentIndex(current if current >= 0 else 0)
        # 선택지 전체 기준으로 폭을 깐다 - Qt 는 현재 항목만 보고 폭을 정해서, 짧은
        # 쪽이 골라져 있으면 긴 쪽이 잘린 채로 보인다.
        self.engine_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        _setting_row(box, i18n.t("accounts.engine"), self.engine_combo, i18n.t("accounts.engine_hint"))
        readonly = QLabel(i18n.t("accounts.engine_readonly"))
        readonly.setObjectName("caption")
        readonly.setWordWrap(True)
        box.addWidget(readonly)
        self.setting_cards["engine"] = card

        # 알림·연동 - 처음 한 번 정하면 몇 달 안 건드리는 것.
        card, box = _card("globe", "home", i18n.t("accounts.card.notify"))
        self.mode_combo = QComboBox()
        for mode, key in (
            (config_module.NOTIFY_MODE_OUTBOX, "notify.mode.outbox"),
            (config_module.NOTIFY_MODE_COMMAND, "notify.mode.command"),
            (config_module.NOTIFY_MODE_WEBHOOK, "notify.mode.webhook"),
            (config_module.NOTIFY_MODE_DISABLED, "notify.mode.disabled"),
        ):
            self.mode_combo.addItem(i18n.t(key), mode)
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(settings.notification_mode)))
        self.mode_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        _setting_row(box, i18n.t("accounts.notification_mode"), self.mode_combo)
        self.cooldown_spin = _spin(0, 24 * 60, settings.notification_cooldown_minutes,
                                   i18n.t("accounts.suffix.minutes"))
        _setting_row(box, i18n.t("accounts.cooldown"), self.cooldown_spin)
        self.command_edit = QLineEdit(json.dumps(settings.notification_command, ensure_ascii=False))
        self.command_edit.setPlaceholderText('["/opt/company/bin/send", "storage-alert"]')
        self.webhook_edit = QLineEdit(settings.notification_webhook_url)
        self.webhook_edit.setPlaceholderText("https://internal.example/message/storage")
        self.quota_edit = QLineEdit(json.dumps(settings.quota_command, ensure_ascii=False))
        self.quota_edit.setPlaceholderText('["/opt/company/bin/quota-json", "{account}", "{path}"]')
        for label_key, edit in (("accounts.notification_command", self.command_edit),
                                ("accounts.notification_webhook", self.webhook_edit),
                                ("accounts.quota_command", self.quota_edit)):
            edit.setMinimumWidth(360)
            _setting_row(box, i18n.t(label_key), edit)
        self.setting_cards["notify"] = card

        # 관리자 · 계정 세트 (2026-12-08) - 누가 바꾸나(`admin_user`), 그리고 `--userset` 으로 띄울
        # 계정 묶음(`scope`, <데이터>/usersets.conf). 둘 다 저장 줄이 함께 센다.
        card, box = _card("users", "home", i18n.t("accounts.card.access"), i18n.t("accounts.access_tip"))
        self.admin_edit = QLineEdit(settings.admin_users)
        self.admin_edit.setPlaceholderText(admin_user.DEFAULT_ADMINS)
        self.admin_edit.setMinimumWidth(260)
        _setting_row(box, i18n.t("accounts.admin_users"), self.admin_edit,
                     i18n.t("accounts.admin_users_hint"))
        self.admin_note = QLabel()
        self.admin_note.setObjectName("caption")
        self.admin_note.setWordWrap(True)
        box.addWidget(self.admin_note)
        self.admin_edit.textChanged.connect(self._show_admin_note)
        self._show_admin_note()
        sets_title = QLabel(i18n.t("accounts.usersets"))
        box.addWidget(sets_title)
        self.userset_editor = UsersetEditor(self._config.accounts)
        self.userset_editor.set_sets(scope.read_shared(self._data_dir))
        self.userset_editor.set_where(i18n.t("accounts.usersets_where"), i18n.t(
            "accounts.usersets_where_tip", path=str(scope.shared_file(self._data_dir))))
        box.addWidget(self.userset_editor)
        self.setting_cards["access"] = card

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        cards = self.setting_cards
        grid.addWidget(cards["schedule"], 0, 0)
        grid.addWidget(cards["parallel"], 0, 1)
        grid.addWidget(cards["collect"], 1, 0)
        grid.addWidget(cards["engine"], 1, 1)
        grid.addWidget(cards["access"], 2, 0, 1, 2)
        grid.addWidget(cards["notify"], 3, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        for row in range(4):
            grid.setRowStretch(row, 0)
        return grid

    def _admins_typed(self) -> List[str]:
        return admin_user.parse(self.admin_edit.text()) or admin_user.parse(admin_user.DEFAULT_ADMINS)

    def _show_admin_note(self, *_args) -> None:
        """관리자 칸 아래 한 줄 - 지금 계정이 이 목록에 드나 (빠지면 저장 뒤 이 계정은 보기 전용)."""

        user = admin_user.current_user()
        admins = self._admins_typed()
        inside = admin_user.is_admin(admins, user)
        self.admin_note.setText(
            i18n.t("accounts.admin_note_ok", user=user or "?", count=len(admins)) if inside
            else i18n.t("accounts.admin_note_out", user=user or "?"))
        self.admin_note.setObjectName("caption" if inside else "captionWarn")
        self.admin_note.style().unpolish(self.admin_note)
        self.admin_note.style().polish(self.admin_note)

    def _build_save_bar(self) -> QFrame:
        """창 아래에 붙은 저장 줄 (점검 6) - 바뀐 설정 수, 무엇이, 되돌리기 · 취소 · 저장."""

        bar = QFrame()
        bar.setObjectName("saveBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(18, 10, 18, 12)
        row.setSpacing(10)
        self.changes_label = QLabel()
        self.changes_label.setObjectName("changesLabel")
        row.addWidget(self.changes_label, 0, Qt.AlignVCenter)
        self.changes_detail = QLabel()
        self.changes_detail.setObjectName("muted")
        row.addWidget(self.changes_detail, 1, Qt.AlignVCenter)
        self.revert_button = QPushButton(i18n.t("accounts.changes.revert"))
        self.revert_button.setProperty("role", "quiet")
        self.revert_button.clicked.connect(self._revert_settings)
        cancel_btn = QPushButton(i18n.t("common.cancel"))
        cancel_btn.setProperty("role", "quiet")
        cancel_btn.clicked.connect(self.reject)
        self.save_button = QPushButton(i18n.t("common.save"))
        self.save_button.setObjectName("primary")
        self.save_button.setIcon(icons.icon("check", theme.ON_ACCENT))
        self.save_button.clicked.connect(self._save_and_close)
        row.addWidget(self.revert_button)
        row.addWidget(cancel_btn)
        row.addWidget(self.save_button)
        return bar

    # -- 바뀐 설정 ---------------------------------------------------------
    def _setting_fields(self):
        """`[(이름 열쇠, 읽기, 쓰기, 바뀜 신호), ...]` - 저장 줄이 세는 설정 전부."""

        def combo(widget):
            return (widget.currentData,
                    lambda value, widget=widget: widget.setCurrentIndex(max(0, widget.findData(value))),
                    widget.currentIndexChanged)

        def spin(widget):
            return widget.value, widget.setValue, widget.valueChanged

        def switch(widget):
            return widget.isChecked, widget.setChecked, widget.toggled

        def edit(widget):
            return widget.text, widget.setText, widget.textChanged

        return [
            ("accounts.auto_scan", *switch(self.auto_scan_check)),
            ("accounts.weekend_through", *switch(self.weekend_through_check)),
            ("accounts.legal_holidays", *switch(self.legal_holidays_check)),
            ("accounts.holidays", self.holiday_picker.dates, self.holiday_picker.set_dates,
             self.holiday_picker.changed),
            ("accounts.daytime", *switch(self.daytime_check)),
            ("accounts.day_cpu", *spin(self.day_cpu_spin)),
            ("accounts.day_rtt", *spin(self.day_rtt_spin)),
            ("accounts.parallel_weekday", *spin(self.parallel_weekday_spin)),
            ("accounts.parallel_weekend", *spin(self.parallel_weekend_spin)),
            ("accounts.checkpoint_workers", *spin(self.checkpoint_workers_spin)),
            ("accounts.night_guard", *switch(self.night_guard_check)),
            ("accounts.interval", *spin(self.interval_spin)),
            ("accounts.retention", *spin(self.retention_spin)),
            ("accounts.language", *combo(self.language_combo)),
            ("accounts.engine", *combo(self.engine_combo)),
            ("accounts.notification_mode", *combo(self.mode_combo)),
            ("accounts.cooldown", *spin(self.cooldown_spin)),
            ("accounts.notification_command", *edit(self.command_edit)),
            ("accounts.notification_webhook", *edit(self.webhook_edit)),
            ("accounts.quota_command", *edit(self.quota_edit)),
            ("accounts.admin_users", *edit(self.admin_edit)),
            ("accounts.usersets", self.userset_editor.text, self.userset_editor.set_text,
             self.userset_editor.changed),
        ]

    def _remember_settings(self) -> None:
        self._initial = {}
        for key, read, _write, changed in self._setting_fields():
            self._initial[key] = read()
            changed.connect(self._show_changes)
        self._show_changes()

    def changed_settings(self) -> List[str]:
        """처음 열었을 때와 값이 다른 설정의 이름 열쇠들."""

        return [key for key, read, _write, _changed in self._setting_fields() if read() != self._initial.get(key)]

    def _show_changes(self, *_args) -> None:
        changed = self.changed_settings()
        if not changed:
            self.changes_label.setText(i18n.t("accounts.changes.none"))
            self.changes_detail.setText("")
        else:
            self.changes_label.setText(i18n.t("accounts.changes.count", count=len(changed)))
            names = [i18n.t(key) for key in changed]
            shown = " · ".join(names[:3]) + (" …" if len(names) > 3 else "")
            self.changes_detail.setText(shown)
            self.changes_detail.setToolTip("\n".join(names))
        self.changes_label.setProperty("changed", bool(changed))
        self.changes_label.style().unpolish(self.changes_label)
        self.changes_label.style().polish(self.changes_label)
        self.revert_button.setEnabled(bool(changed))

    def _revert_settings(self) -> None:
        for key, _read, write, _changed in self._setting_fields():
            write(self._initial[key])
        self._show_changes()

    # -- 동작 ---------------------------------------------------------
    def _reload_list(self) -> None:
        last_scans = self._last_scans
        dash = i18n.t("common.none")
        backups = config_module.backup_accounts(self._config, enabled_only=False)
        # 행 수를 0으로 줄였다 늘려 칸 위젯을 확실히 정리한다.
        # `clearContents()`는 항목만 지우고 칸 위젯은 남겨 두어, 다시 그릴 때
        # 이전 계정의 위젯이 살아 있는 상태가 된다.
        self._loading = True
        try:
            self.account_table.setRowCount(0)
            self.account_table.setRowCount(len(self._config.accounts))
            for row, account in enumerate(self._config.accounts):
                path_item = QTableWidgetItem(account.path)
                path_item.setToolTip(account.path)
                cells = {
                    ACCOUNT_COL_NAME: QTableWidgetItem(account.name),
                    ACCOUNT_COL_PATH: path_item,
                    ACCOUNT_COL_OWNER: QTableWidgetItem(account.created_by or dash),
                    ACCOUNT_COL_ADDED: QTableWidgetItem(_short_date(account.created_at) or dash),
                    ACCOUNT_COL_SCANNED: QTableWidgetItem(
                        _short_date(last_scans.get(account.account_id)) or dash
                    ),
                }
                # 계정 식별자는 이름이 아니라 account_id다 (이름은 겹칠 수 있다).
                cells[ACCOUNT_COL_NAME].setData(ACCOUNT_ID_ROLE, account.account_id)
                for column, item in cells.items():
                    self.account_table.setItem(row, column, item)
                self.account_table.setCellWidget(row, ACCOUNT_COL_KIND, self._make_kind_chip(account))
                self.account_table.setCellWidget(
                    row, ACCOUNT_COL_BACKUP, self._make_backup_chip(account, backups)
                )
                self.account_table.setCellWidget(row, ACCOUNT_COL_MENU, self._make_menu_button(account))
        finally:
            self._loading = False
        self.count_label.setText(i18n.t("accounts.count", count=len(self._config.accounts)))
        # 열 폭은 위젯을 다 만든 **뒤에** 맞춘다.
        self._fit_cell_widgets()

    def _fit_cell_widgets(self) -> None:
        """칸 위젯이 든 칸의 **폭과 높이**를 실제 위젯에 맞춘다.

        행을 다 채운 **뒤에** 불러야 한다 - 그전에는 잴 위젯이 없다.

        폭은 `ResizeToContents` 가 칸 위젯을 안 보기 때문에 직접 정해야 하고(칸 안쪽
        좌우 여백 `theme.CELL_WIDGET_PAD` 만큼 위젯이 좁아지는 것까지 더한다), 높이는
        행이 위젯보다 낮으면 **글자가 세로로 잘리기** 때문이다. 숫자를 손으로 정하지
        않고 위젯에게 묻는다 - 글꼴이나 테마 여백이 바뀌면 같이 따라가야 한다."""

        table = self.account_table
        metrics = table.horizontalHeader().fontMetrics()
        tallest = 0
        for column in WIDGET_COLUMNS:
            item = table.horizontalHeaderItem(column)
            header_text = item.text() if item is not None else ""
            widest = metrics.horizontalAdvance(header_text) + HEADER_PADDING_PX
            for row in range(table.rowCount()):
                widget = table.cellWidget(row, column)
                if widget is not None:
                    # 테마가 굵은 글자·여백을 입힌 뒤에 잰다 (입히기 전 폭은 좁다).
                    widget.ensurePolished()
                    widest = max(widest, widget.sizeHint().width() + 2 * theme.CELL_WIDGET_PAD)
                    tallest = max(tallest, widget.sizeHint().height())
            table.setColumnWidth(column, widest)

        height = max(ROW_HEIGHT_MIN, tallest + ROW_PADDING_PX)
        # 기본값과 행마다 **둘 다** 지정한다. 기본값만 바꾸면 이미 만들어진
        # 행에는 안 먹는 경우가 있다.
        table.verticalHeader().setDefaultSectionSize(height)
        for row in range(table.rowCount()):
            table.setRowHeight(row, height)
        # 표는 열 줄까지 제 높이로 (스크롤 안의 스크롤을 줄인다), 넘으면 표 안에서.
        shown = max(3, min(TABLE_ROWS_SHOWN, table.rowCount()))
        table.setFixedHeight(table.horizontalHeader().sizeHint().height() + height * shown + 4)

    def _make_kind_chip(self, account: config_module.Account) -> ChipButton:
        chip = ChipButton(kind_label(account.kind), KIND_TONES.get(account.kind, "unset"))
        chip.setToolTip(i18n.t("accounts.kind_hint"))
        chip.setMenu(self._kind_menu(account, chip))
        return chip

    def _kind_menu(self, account: config_module.Account, parent) -> QMenu:
        menu = QMenu(parent)
        account_id = account.account_id
        for kind in ACCOUNT_KIND_ORDER:
            action = menu.addAction(kind_label(kind))
            action.setData(kind)
            action.setCheckable(True)
            action.setChecked(kind == account.kind)
            action.triggered.connect(
                lambda _checked=False, kind=kind: self._on_kind_changed(account_id, kind))
        return menu

    def _make_backup_chip(
        self, account: config_module.Account, backups: List[config_module.Account]
    ) -> ChipButton:
        """프로젝트 계정에만 의미가 있는 연결이라, 그 외에는 꺼 둔다.

        칸을 비워 두지 않고 꺼진 알약을 두는 이유: 빈 칸은 "연결 안 됨"으로
        읽히지만 실제로는 "이 성격에는 해당 없음"이다. 둘은 다른 상태다."""

        if account.kind_is_backup:
            return self._make_roots_chip(account)
        linked = (config_module.find_account(self._config, account.backup_account_id)
                  if account.backup_account_id else None)
        text = linked.name if linked is not None else i18n.t("accounts.backup_link_none")
        chip = ChipButton(text, "plain" if linked is not None else "unset")
        if not account.kind_is_project:
            chip.setEnabled(False)
            return chip
        if not backups:
            chip.setEnabled(False)
            chip.setToolTip(i18n.t("accounts.backup_link_needs_backup_account"))
            return chip
        chip.setMenu(self._backup_menu(account, backups, chip))
        return chip

    def _make_roots_chip(self, account: config_module.Account) -> ChipButton:
        """백업 계정 - '담기는 위치' 알약. 누르면 위치를 적는 창 (`edit_roots`).

        백업 계정은 계정 전체가 아니라 이 위치 아래만, 새로 쓰인 것만 잰다 (2026-12-18).
        위치가 없으면 재지 않는다 - 그래서 비어 있으면 점선 알약으로 눈에 띄게."""

        roots = list(account.backup_roots or [])
        text = (i18n.t("accounts.roots.chip", count=len(roots)) if roots
                else i18n.t("accounts.roots.none"))
        chip = ChipButton(text, "backup" if roots else "unset")
        chip.setToolTip("\n".join([i18n.t("accounts.roots.tip")] + roots))
        account_id = account.account_id
        chip.clicked.connect(lambda _checked=False: self.edit_roots(account_id))
        return chip

    def edit_roots(self, account_id: str, ask=None) -> bool:
        """담기는 위치를 적는 창 - 한 줄에 하나. 바뀌었으면 True. `ask` 는 시험이 창 대신 넣는다
        (`(글, 눌렀나)` 를 돌려주는 함수)."""

        account = config_module.find_account(self._config, account_id)
        if account is None or not account.kind_is_backup:
            return False
        current = "\n".join(account.backup_roots or []) or account.path.rstrip("/") + "/"
        ask = ask or (lambda text: QInputDialog.getMultiLineText(
            self, i18n.t("accounts.roots.title", name=account.name),
            i18n.t("accounts.roots.label", path=account.path), text))
        text, ok = ask(current)
        if not ok:
            return False
        try:
            changed = config_module.set_backup_roots(self._config, account_id, str(text).splitlines())
        except config_module.ConfigError as exc:
            QMessageBox.critical(self, i18n.t("accounts.save_failed"), str(exc))
            return False
        if changed:
            QTimer.singleShot(0, self._reload_list)
        return changed

    def _backup_menu(self, account, backups, parent) -> QMenu:
        menu = QMenu(parent)
        account_id = account.account_id
        current = account.backup_account_id or ""
        for label, backup_id in [(i18n.t("accounts.backup_link_none"), "")] + [
                (backup.name, backup.account_id) for backup in backups]:
            action = menu.addAction(label)
            action.setData(backup_id)
            action.setCheckable(True)
            action.setChecked(backup_id == current)
            action.triggered.connect(
                lambda _checked=False, backup_id=backup_id: self._on_backup_changed(account_id, backup_id))
        return menu

    def _make_menu_button(self, account: config_module.Account) -> QToolButton:
        button = QToolButton()
        button.setObjectName("rowMenu")
        button.setIcon(icons.icon("dots", theme.TEXT_MUTED))
        button.setToolTip(i18n.t("accounts.menu.tip"))
        button.setCursor(Qt.PointingHandCursor)
        account_id = account.account_id
        button.clicked.connect(lambda _checked=False, button=button: self._show_row_menu(account_id, button))
        return button

    def row_menu(self, account_id: str) -> QMenu:
        """행 메뉴 - 성격 바꾸기 · 연결 백업 고르기 · (금 뒤) 목록에서 빼기 (점검 4)."""

        account = config_module.find_account(self._config, account_id)
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        if account is None:
            return menu
        kind = self._kind_menu(account, menu)
        kind.setTitle(i18n.t("accounts.menu.kind"))
        menu.addMenu(kind)
        backups = config_module.backup_accounts(self._config, enabled_only=False)
        if account.kind_is_project and backups:
            link = self._backup_menu(account, backups, menu)
            link.setTitle(i18n.t("accounts.menu.backup"))
            menu.addMenu(link)
        if account.kind_is_backup:
            roots = menu.addAction(i18n.t("accounts.menu.roots"))
            roots.setData("roots")
            roots.triggered.connect(lambda _checked=False: self.edit_roots(account_id))
        menu.addSeparator()
        remove = menu.addAction(icons.icon("x", theme.DANGER), i18n.t("accounts.menu.remove"))
        remove.setData("remove")
        remove.setToolTip(i18n.t("accounts.menu.remove_keeps"))
        remove.triggered.connect(lambda _checked=False: self._remove_account(account_id))
        return menu

    def _show_row_menu(self, account_id: str, anchor: QWidget) -> None:
        dialogs.pop_up(self.row_menu(account_id), anchor.mapToGlobal(anchor.rect().bottomLeft()))

    def _on_table_menu(self, position) -> None:
        row = self.account_table.rowAt(position.y())
        item = self.account_table.item(row, ACCOUNT_COL_NAME) if row >= 0 else None
        if item is None:
            return
        dialogs.pop_up(self.row_menu(item.data(ACCOUNT_ID_ROLE)),
                       self.account_table.viewport().mapToGlobal(position))

    def _on_kind_changed(self, account_id: str, kind: str) -> None:
        if self._loading:
            return
        try:
            changed = config_module.set_account_kind(self._config, account_id, kind)
        except config_module.ConfigError as exc:  # pragma: no cover - 방어적 처리
            QMessageBox.critical(self, i18n.t("accounts.save_failed"), str(exc))
            return
        if not changed:
            return
        # 성격이 바뀌면 다른 행의 '연결 백업 계정' 선택지도 달라진다. 다만
        # **신호 처리 중에 그 신호를 낸 위젯을 지우면 안 되므로**(Qt에서 흔한
        # 크래시 원인) 이벤트 루프로 한 번 넘겨 다시 그린다.
        QTimer.singleShot(0, self._reload_list)

    def _on_backup_changed(self, account_id: str, backup_account_id: str) -> None:
        if self._loading:
            return
        try:
            config_module.set_backup_link(self._config, account_id, backup_account_id or "")
        except config_module.ConfigError as exc:
            QMessageBox.critical(self, i18n.t("accounts.save_failed"), str(exc))
        # 알약 글자가 고른 이름으로 바뀌게 다시 그린다 (위와 같은 까닭으로 한 번 넘겨).
        QTimer.singleShot(0, self._reload_list)

    def _on_scan_times(self, times: dict) -> None:
        """읽어 온 시각으로 '최근 스캔일' 칸만 채운다 (목록은 이미 그려져 있다)."""

        self._last_scans = times or {}
        dash = i18n.t("common.none")
        self._loading = True
        try:
            for row in range(self.account_table.rowCount()):
                name_item = self.account_table.item(row, ACCOUNT_COL_NAME)
                scanned = self.account_table.item(row, ACCOUNT_COL_SCANNED)
                if name_item is None or scanned is None:
                    continue
                account_id = name_item.data(ACCOUNT_ID_ROLE)
                scanned.setText(_short_date(self._last_scans.get(account_id)) or dash)
        finally:
            self._loading = False

    def _browse_path(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, i18n.t("accounts.browse_title"))
        if selected:
            self.path_edit.setText(selected)

    def _autofill_path(self, name: str) -> None:
        """이름에서 관례 경로를 만들어 경로 칸에 채운다.

        사용자가 경로를 한 번이라도 직접 고쳤으면 더 이상 건드리지 않는다 -
        입력한 것을 앱이 덮어쓰는 것만큼 짜증나는 동작이 없다. 경로를 비우면
        "관례대로 해 달라"는 뜻으로 보고 자동 채움을 다시 켠다."""

        if self._path_touched:
            return
        name = name.strip()
        self.path_edit.setText(f"{ACCOUNT_PATH_PREFIX}{name}" if name else "")

    def _on_path_edited(self, text: str) -> None:
        self._path_touched = bool(text.strip())

    def _add_account(self) -> None:
        name = self.name_edit.text().strip()
        path = self.path_edit.text().strip()
        if not name or not path:
            QMessageBox.warning(
                self,
                i18n.t("accounts.input_required_title"),
                i18n.t("accounts.input_required_body"),
            )
            return
        # 읽기 권한은 등록하는 이 자리에서 알려준다. 최상위만 R_OK로 보고
        # 넘기면, 하위가 막혀 크기가 축소 측정된다는 사실이 며칠 뒤 야간 스캔
        # 이후에야 드러난다.
        if not self._confirm_readability(path):
            return

        try:
            config_module.add_account(
                self._config,
                name,
                path,
                data_dir=self._data_dir,
                kind=self.kind_combo.currentData(),
            )
        except config_module.ConfigError as exc:
            QMessageBox.critical(self, i18n.t("accounts.add_failed"), str(exc))
            return
        self.name_edit.clear()
        self.path_edit.clear()
        self._path_touched = False  # 다음 계정도 관례대로 채워 준다
        self._reload_list()

    def _confirm_readability(self, path: str) -> bool:
        """읽기 권한을 표본 조사하고, 문제가 있으면 계속할지 묻는다.

        막힌 하위가 있어도 등록 자체를 막지는 않는다 - df 기반 사용률과 알림은
        정상 동작하므로 여전히 쓸모가 있고, 비관리자에게는 그게 유일한 선택지일
        수 있다. 다만 무엇이 부정확해지는지는 미리 알아야 한다.
        """

        try:
            result = readability.probe(Path(path).expanduser())
        except OSError:
            return True  # 조사 자체가 실패하면 기존 검증에 맡긴다

        if not result.has_findings:
            return True

        reply = QMessageBox.question(
            self,
            i18n.t("readability.title"),
            f"{readability.describe(result)}\n\n{i18n.t('readability.register_anyway')}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        return reply == QMessageBox.Yes

    def _remove_account(self, account_id: str) -> None:
        """목록에서만 뺀다 - 폴더와 파일은 그대로, 수집 이력도 남는다 (점검 4)."""

        account = config_module.find_account(self._config, account_id)
        label = account.name if account else account_id
        confirm = QMessageBox.question(
            self, i18n.t("accounts.remove_title"),
            i18n.t("accounts.remove_body", name=label, keeps=i18n.t("accounts.menu.remove_keeps")),
        )
        if confirm != QMessageBox.Yes:
            return
        config_module.remove_account(self._config, account_id)
        # 메뉴 동작 안에서 그 메뉴를 낸 행 위젯을 지우지 않게 한 번 넘긴다.
        QTimer.singleShot(0, self._reload_list)

    def _parse_json_argv(self, text: str, field_label: str) -> List[str]:
        """JSON 배열 문자열을 argv 리스트로. 비면 빈 리스트."""

        text = text.strip()
        if not text:
            return []
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            raise config_module.ConfigError(f"{field_label}: JSON 형식이 아닙니다 ({exc})") from exc
        if not isinstance(value, list) or not all(isinstance(part, str) for part in value):
            raise config_module.ConfigError(f"{field_label}: 문자열 배열이어야 합니다")
        return value

    def _save_and_close(self) -> None:
        settings = self._config.settings
        try:
            notification_command = self._parse_json_argv(
                self.command_edit.text(), i18n.t("accounts.notification_command")
            )
            quota_command = self._parse_json_argv(
                self.quota_edit.text(), i18n.t("accounts.quota_command")
            )
        except config_module.ConfigError as exc:
            QMessageBox.critical(self, i18n.t("accounts.save_failed"), str(exc))
            return

        mode = self.mode_combo.currentData()
        webhook_url = self.webhook_edit.text().strip()
        # 저장 전에 조합을 검사한다 - 여기서 막지 않으면 나중에 cron이 조용히
        # outbox로 떨어져 "왜 알림이 안 오지"가 된다.
        if mode == config_module.NOTIFY_MODE_COMMAND and not notification_command:
            QMessageBox.critical(
                self,
                i18n.t("accounts.save_failed"),
                "notification_mode가 command면 notification_command가 필요합니다",
            )
            return
        if mode == config_module.NOTIFY_MODE_WEBHOOK and not webhook_url:
            QMessageBox.critical(
                self,
                i18n.t("accounts.save_failed"),
                "notification_mode가 webhook이면 notification_webhook_url이 필요합니다",
            )
            return

        problems = self.userset_editor.problems()
        if problems:
            QMessageBox.critical(self, i18n.t("accounts.save_failed"), "\n".join(problems))
            return
        admins = self._admins_typed()
        user = admin_user.current_user()
        if not admin_user.is_admin(admins, user):
            # 관리자에서 빠지면 다음부터 이 계정의 창은 보기 전용이다 - 모르고 잠그지 않게 묻는다.
            answer = QMessageBox.question(
                self, i18n.t("accounts.admin_out_title"),
                i18n.t("accounts.admin_out_body", user=user or "?", admins=admin_user.label(admins)),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        if "accounts.usersets" in self.changed_settings():
            try:
                scope.write_usersets(self._data_dir, self.userset_editor.sets())
            except OSError as exc:
                QMessageBox.critical(self, i18n.t("accounts.save_failed"),
                                     i18n.t("accounts.usersets_save_failed", error=exc))
                return

        settings.admin_users = admin_user.label(admins)
        settings.language = self.language_combo.currentData()
        settings.collector_interval_seconds = self.interval_spin.value() * 60
        settings.notification_cooldown_minutes = self.cooldown_spin.value()
        settings.sample_retention_days = self.retention_spin.value()
        settings.nightly_parallel_accounts = self.parallel_weekday_spin.value()
        settings.weekend_parallel_accounts = self.parallel_weekend_spin.value()
        settings.checkpoint_workers = self.checkpoint_workers_spin.value()
        settings.night_load_guard = self.night_guard_check.isChecked()
        settings.scan_engine = self.engine_combo.currentData()
        settings.gui_auto_nightly_scan = self.auto_scan_check.isChecked()
        settings.detail_scan_weekend_through = self.weekend_through_check.isChecked()
        settings.detail_scan_holidays = self.holiday_picker.dates()
        settings.detail_scan_legal_holidays = self.legal_holidays_check.isChecked()
        settings.daytime_scan = self.daytime_check.isChecked()
        settings.daytime_max_others_cpu_pct = self.day_cpu_spin.value()
        settings.daytime_max_nfs_rtt_ms = self.day_rtt_spin.value()
        settings.notification_mode = mode
        settings.notification_command = notification_command
        settings.notification_webhook_url = webhook_url
        settings.quota_command = quota_command

        try:
            config_module.save_config(self._data_dir, self._config)
        except config_module.ConfigError as exc:
            QMessageBox.critical(self, i18n.t("accounts.save_failed"), str(exc))
            return
        self.accept()
