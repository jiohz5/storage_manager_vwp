"""계정 등록/설정 다이얼로그.

DESIGN.md 2부 6절 결정: 계정 등록/설정처럼 자주 쓰지 않는 동작은
대시보드가 아니라 별도 다이얼로그로 분리한다.

알림 command와 quota command는 JSON 배열로 입력받는다. shell 문자열이 아니라
argv 배열이어야 특수문자가 재해석되지 않기 때문이고, 잘못된 JSON은 저장 시점에
막아 나중에 cron에서 조용히 실패하는 일을 방지한다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import config as config_module
from .. import formatting, i18n, readability, scan_store
from ..scheduler import ThreadWorker
from . import theme

# 계정 경로의 관례 접두사. 이름을 입력하면 `<접두사><이름>`으로 경로를 채워
# 준다. 사내 관례가 다른 곳에 반입한다면 이 한 줄만 고치면 된다 (설정 항목으로
# 빼지 않은 이유: 한 장비에서 두 관례를 섞어 쓸 일이 없고, 설정이 하나 늘면
# 최초 설치 때 사용자가 판단할 것도 하나 는다).
ACCOUNT_PATH_PREFIX = "/user/"

# 계정 표의 열. "누가 언제 넣었고 마지막 스캔이 언제인가"까지 한눈에 보이도록
# 이름/경로만 있던 목록을 표로 바꿨다.
ACCOUNT_COLUMN_KEYS = [
    "accounts.col.name",
    "accounts.col.kind",
    "accounts.col.backup_link",
    "accounts.col.path",
    "accounts.col.owner",
    "accounts.col.added",
    "accounts.col.scanned",
]
(
    ACCOUNT_COL_NAME,
    ACCOUNT_COL_KIND,
    ACCOUNT_COL_BACKUP,
    ACCOUNT_COL_PATH,
    ACCOUNT_COL_OWNER,
    ACCOUNT_COL_ADDED,
    ACCOUNT_COL_SCANNED,
) = range(7)

# 성격/연결은 표 안에서 바로 고칠 수 있게 콤보 위젯을 칸에 넣는다. 별도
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


def kind_label(kind: str) -> str:
    return i18n.t(f"account.kind.{kind}")

# 행에 account_id를 숨겨 두는 Qt 데이터 롤. 이름은 겹칠 수 있어 식별자가 될 수
# 없으므로 표시값이 아니라 id로 계정을 찾는다.
# 콤보가 든 열들. 여기에 열을 더하면서 `_fit_combo_cells` 를 잊으면 그 열은
# 다시 잘린다 - 그래서 목록을 한 곳에만 둔다.
COMBO_COLUMNS = (ACCOUNT_COL_KIND, ACCOUNT_COL_BACKUP)

# 콤보 한 개가 글자 말고 더 먹는 폭. 테마에서 온 값이다 -
# 왼쪽 padding 12px + 오른쪽 34px(화살표 칸) + 테두리 1px씩 = 48px. 4px 는 여유.
COMBO_CHROME_PX = 52

# 머리글 글자 좌우 여백. 정렬 표시가 들어갈 자리까지 본다.
HEADER_PADDING_PX = 28

# 콤보 위아래로 남길 여유. 칸 높이가 콤보보다 **1px 이라도 작으면** Qt 는
# 위젯을 칸에 욱여넣고, 안쪽 여백(위아래 8px)에 밀려 글자가 세로로 잘린다.
# 가로 잘림보다 알아채기 어렵다 - 글자가 아예 안 보이는 것이 아니라 위아래가
# 깎여 획 일부만 남기 때문이다.
ROW_PADDING_PX = 4

# 콤보가 없는 표에서도 쓰는 바닥값. 아래 계산이 이보다 작게 나올 일은 없지만,
# 계정이 하나도 없을 때(잴 콤보가 없을 때) 쓸 값이 필요하다.
ROW_HEIGHT_MIN = 34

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


class AccountDialog(QDialog):
    """계정 목록 관리 + 수집 주기/알림/quota 등 전역 설정."""

    def __init__(self, data_dir: Path, config: config_module.AppConfig, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._config = config
        self.setWindowTitle(i18n.t("accounts.title"))
        # 계정 표가 7열(이름/성격/연결 백업/경로/추가한 사람/추가일/최근
        # 스캔일)이라 예전 폭으로는 경로가 'C:...'로 뭉개진다.
        self.resize(1040, 620)
        # 콤보를 코드로 채우는 동안에는 변경 신호를 무시한다. 안 그러면
        # 목록을 다시 그리는 것만으로 설정이 바뀐 것처럼 처리된다.
        self._loading = False
        # 마지막 스캔 시각. 처음엔 비어 있고 작업 스레드가 읽어 오면 그 칸만 채운다.
        self._last_scans: dict = {}
        self._scan_times = _ScanTimesReader(data_dir, self)
        self._scan_times.finished.connect(self._on_scan_times)
        self._build_ui()
        self._reload_list()
        self._scan_times.start()

    # -- UI 구성 -----------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        registered_label = QLabel(i18n.t("accounts.registered"))
        registered_label.setObjectName("sectionTitle")
        root.addWidget(registered_label)

        # 한 줄짜리 목록에서 표로 바꿨다. 파트별 담당자가 계정을 나눠 관리하는
        # 형태라 "누가 언제 넣었고 마지막으로 언제 스캔됐나"가 이 화면에서 바로
        # 보여야 한다 - 안 그러면 남이 등록한 계정을 볼 때마다 물어봐야 한다.
        self.account_table = QTableWidget(0, len(ACCOUNT_COLUMN_KEYS))
        # 이 표는 칸에 콤보를 넣는다. `::item` 의 세로 패딩이 위젯 기하까지
        # 밀어 넣어 글자를 잘라먹으므로, 그 규칙에서 빠지는 이름을 단다.
        self.account_table.setObjectName(theme.TABLE_WITH_WIDGETS)
        self.account_table.setHorizontalHeaderLabels(
            [i18n.t(key) for key in ACCOUNT_COLUMN_KEYS]
        )
        header = self.account_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(ACCOUNT_COL_PATH, QHeaderView.Stretch)
        # 콤보가 든 두 열은 **`ResizeToContents` 에서 빼야 한다.**
        #
        # 그 모드는 칸 위젯(`setCellWidget`)을 보지 않는다. 열 폭을 정할 때
        # 항목 대리자에게 각 행의 크기를 묻는데, 콤보를 넣은 칸의 항목은 비어
        # 있어 "아주 좁아도 된다"는 답이 돌아온다. 콤보는 그 좁은 칸에 맞춰
        # 잘릴 뿐이다.
        #
        # 위젯을 넓히는 것으로는 해결되지 않는다 - 위젯이 칸보다 커도 칸이
        # 잘라 낸다. 행을 다 채운 뒤 `_fit_combo_cells` 가 실제 콤보를 재서
        # **열** 폭을 직접 지정한다. 사람이 손으로도 조절할 수 있게
        # `Interactive` 로 둔다.
        for column in COMBO_COLUMNS:
            header.setSectionResizeMode(column, QHeaderView.Interactive)
        header.setMinimumSectionSize(60)
        header.setHighlightSections(False)
        self.account_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.account_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.account_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.account_table.verticalHeader().setVisible(False)
        self.account_table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT_MIN)
        self.account_table.setShowGrid(False)
        # 목록이 이 화면의 본체다. 아래 설정에 밀려 두어 줄만 보이면 등록된
        # 계정을 확인하려고 매번 스크롤해야 한다.
        self.account_table.setMinimumHeight(200)
        root.addWidget(self.account_table, 1)

        add_row = QHBoxLayout()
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
        # 표 안의 콤보와 같은 이유로 폭을 직접 잡는다 - 기본 폭은 '지금 선택된
        # 항목'에 맞춰지므로 '미지정'이 선택된 상태에서는 좁게 잡히고, 그러면
        # '데이터 백업'을 골랐을 때 잘린다.
        self.kind_combo.setMinimumWidth(self._combo_width(self.kind_combo))
        add_btn = QPushButton(i18n.t("accounts.btn.add"))
        add_btn.setObjectName("primary")
        add_btn.clicked.connect(self._add_account)
        add_row.addWidget(self.name_edit)
        add_row.addWidget(self.path_edit)
        add_row.addWidget(browse_btn)
        add_row.addWidget(QLabel(i18n.t("accounts.kind")))
        add_row.addWidget(self.kind_combo)
        add_row.addWidget(add_btn)
        root.addLayout(add_row)

        remove_btn = QPushButton(i18n.t("accounts.btn.remove"))
        remove_btn.setObjectName("danger")
        remove_btn.clicked.connect(self._remove_selected)
        root.addWidget(remove_btn)

        # 상세 설정은 기본으로 접어 둔다.
        #
        # 이 화면을 매일 쓰는 일은 계정 등록/확인이고, 알림 채널이나 quota 명령은
        # 최초 한 번 정하면 몇 달을 안 건드린다. 늘 펼쳐 두면 자주 쓰는 것(목록)이
        # 아래로 밀리고, 처음 여는 사람은 "이걸 다 정해야 하나" 싶어진다.
        self.settings_toggle = QToolButton()
        self.settings_toggle.setCheckable(True)
        self.settings_toggle.setChecked(False)
        self.settings_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.settings_toggle.setArrowType(Qt.RightArrow)
        self.settings_toggle.setObjectName("disclosure")
        self.settings_toggle.setText(i18n.t("accounts.advanced_settings"))
        self.settings_toggle.toggled.connect(self._toggle_settings)
        root.addWidget(self.settings_toggle)

        self.settings_panel = QWidget()
        self.settings_panel.setVisible(False)
        panel_box = QVBoxLayout(self.settings_panel)
        panel_box.setContentsMargins(0, 4, 0, 0)
        root.addWidget(self.settings_panel)

        form = QFormLayout()
        settings = self._config.settings

        self.language_combo = QComboBox()
        for code in i18n.available_languages():
            self.language_combo.addItem(i18n.language_name(code), code)
        self.language_combo.setCurrentIndex(
            max(0, self.language_combo.findData(settings.language))
        )
        form.addRow(i18n.t("accounts.language"), self.language_combo)

        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(1, 24 * 60)
        self.interval_spin.setSuffix(i18n.t("accounts.suffix.minutes"))
        self.interval_spin.setValue(settings.collector_interval_seconds // 60)
        form.addRow(i18n.t("accounts.interval"), self.interval_spin)

        self.cooldown_spin = QSpinBox()
        self.cooldown_spin.setRange(0, 24 * 60)
        self.cooldown_spin.setSuffix(i18n.t("accounts.suffix.minutes"))
        self.cooldown_spin.setValue(settings.notification_cooldown_minutes)
        form.addRow(i18n.t("accounts.cooldown"), self.cooldown_spin)

        self.retention_spin = QSpinBox()
        self.retention_spin.setRange(1, 3650)
        self.retention_spin.setSuffix(i18n.t("accounts.suffix.days"))
        self.retention_spin.setValue(settings.sample_retention_days)
        form.addRow(i18n.t("accounts.retention"), self.retention_spin)

        # 평일/주말을 나란히 둔다. 두 값의 관계(주말이 더 크다)가 한눈에
        # 보여야 "주말에는 세게 돈다"는 규칙이 설명 없이 읽힌다.
        self.parallel_weekday_spin = QSpinBox()
        self.parallel_weekday_spin.setRange(1, 16)
        self.parallel_weekday_spin.setSuffix(i18n.t("accounts.suffix.accounts"))
        self.parallel_weekday_spin.setValue(settings.nightly_parallel_accounts)
        self.parallel_weekday_spin.setToolTip(i18n.t("accounts.parallel_hint"))
        form.addRow(i18n.t("accounts.parallel_weekday"), self.parallel_weekday_spin)

        self.parallel_weekend_spin = QSpinBox()
        self.parallel_weekend_spin.setRange(1, 16)
        self.parallel_weekend_spin.setSuffix(i18n.t("accounts.suffix.accounts"))
        self.parallel_weekend_spin.setValue(settings.weekend_parallel_accounts)
        self.parallel_weekend_spin.setToolTip(i18n.t("accounts.parallel_hint"))
        form.addRow(i18n.t("accounts.parallel_weekend"), self.parallel_weekend_spin)

        # 계정 하나 안에서 동시에 도는 폴더 수 - 큰 계정 하나가 밤을 다 먹을 때 듣는 쪽.
        self.checkpoint_workers_spin = QSpinBox()
        self.checkpoint_workers_spin.setRange(1, 32)
        self.checkpoint_workers_spin.setSuffix(i18n.t("accounts.suffix.accounts"))
        self.checkpoint_workers_spin.setValue(settings.checkpoint_workers)
        self.checkpoint_workers_spin.setToolTip(i18n.t("accounts.checkpoint_workers_hint"))
        form.addRow(i18n.t("accounts.checkpoint_workers"), self.checkpoint_workers_spin)

        # 창을 닫으면 함께 멈추는 쪽을 쓸지. 이 값 하나가 "cron 없이 GUI 로만"
        # 과 "사람 없어도 도는" 운영을 가른다.
        self.auto_scan_check = QCheckBox()
        self.auto_scan_check.setChecked(settings.gui_auto_nightly_scan)
        self.auto_scan_check.setToolTip(i18n.t("accounts.auto_scan_hint"))
        form.addRow(i18n.t("accounts.auto_scan"), self.auto_scan_check)

        # 주말에는 금요일 밤부터 월요일 아침까지 쭉 (`scan_window.weekend_block`).
        self.weekend_through_check = QCheckBox()
        self.weekend_through_check.setChecked(settings.detail_scan_weekend_through)
        self.weekend_through_check.setToolTip(i18n.t("accounts.weekend_through_hint"))
        form.addRow(i18n.t("accounts.weekend_through"), self.weekend_through_check)

        # 낮에도 - 밤이 못 끝낸 계정을 약하게 잇고, 부하가 문턱을 넘으면 쉰다 (`loadwatch`).
        self.daytime_check = QCheckBox()
        self.daytime_check.setChecked(settings.daytime_scan)
        self.daytime_check.setToolTip(i18n.t("accounts.daytime_hint"))
        form.addRow(i18n.t("accounts.daytime"), self.daytime_check)

        self.day_cpu_spin = QSpinBox()
        self.day_cpu_spin.setRange(1, 100)
        self.day_cpu_spin.setSuffix(" %")
        self.day_cpu_spin.setValue(settings.daytime_max_others_cpu_pct)
        self.day_cpu_spin.setToolTip(i18n.t("accounts.day_limits_hint"))
        self.day_rtt_spin = QSpinBox()
        self.day_rtt_spin.setRange(1, 100000)
        self.day_rtt_spin.setSuffix(" ms")
        self.day_rtt_spin.setValue(settings.daytime_max_nfs_rtt_ms)
        self.day_rtt_spin.setToolTip(i18n.t("accounts.day_limits_hint"))
        limits = QHBoxLayout()
        limits.setContentsMargins(0, 0, 0, 0)
        for caption, spin in ((i18n.t("accounts.day_cpu"), self.day_cpu_spin),
                              (i18n.t("accounts.day_rtt"), self.day_rtt_spin)):
            limits.addWidget(QLabel(caption))
            limits.addWidget(spin)
        limits.addStretch(1)
        form.addRow(i18n.t("accounts.day_limits"), limits)

        self.engine_combo = QComboBox()
        for engine, key in (
            (config_module.SCAN_ENGINE_PYTHON, "accounts.engine.python"),
            (config_module.SCAN_ENGINE_DU, "accounts.engine.du"),
        ):
            self.engine_combo.addItem(i18n.t(key), engine)
        current = self.engine_combo.findData(settings.scan_engine)
        self.engine_combo.setCurrentIndex(current if current >= 0 else 0)
        self.engine_combo.setToolTip(i18n.t("accounts.engine_hint"))
        # 선택지 전체 기준으로 폭을 깔아 준다 - Qt 는 현재 항목만 보고 폭을
        # 정해서, 짧은 쪽이 골라져 있으면 긴 쪽이 잘린 채로 보인다.
        self.engine_combo.setMinimumWidth(self._combo_width(self.engine_combo))
        form.addRow(i18n.t("accounts.engine"), self.engine_combo)

        self.mode_combo = QComboBox()
        for mode, key in (
            (config_module.NOTIFY_MODE_OUTBOX, "notify.mode.outbox"),
            (config_module.NOTIFY_MODE_COMMAND, "notify.mode.command"),
            (config_module.NOTIFY_MODE_WEBHOOK, "notify.mode.webhook"),
            (config_module.NOTIFY_MODE_DISABLED, "notify.mode.disabled"),
        ):
            self.mode_combo.addItem(i18n.t(key), mode)
        self.mode_combo.setCurrentIndex(
            max(0, self.mode_combo.findData(settings.notification_mode))
        )
        form.addRow(i18n.t("accounts.notification_mode"), self.mode_combo)

        self.command_edit = QLineEdit(json.dumps(settings.notification_command, ensure_ascii=False))
        self.command_edit.setPlaceholderText('["/opt/company/bin/send", "storage-alert"]')
        form.addRow(i18n.t("accounts.notification_command"), self.command_edit)

        self.webhook_edit = QLineEdit(settings.notification_webhook_url)
        self.webhook_edit.setPlaceholderText("https://internal.example/message/storage")
        form.addRow(i18n.t("accounts.notification_webhook"), self.webhook_edit)

        self.quota_edit = QLineEdit(json.dumps(settings.quota_command, ensure_ascii=False))
        self.quota_edit.setPlaceholderText('["/opt/company/bin/quota-json", "{account}", "{path}"]')
        form.addRow(i18n.t("accounts.quota_command"), self.quota_edit)

        panel_box.addLayout(form)

        button_row = QHBoxLayout()
        save_btn = QPushButton(i18n.t("common.save"))
        save_btn.setObjectName("primary")
        save_btn.clicked.connect(self._save_and_close)
        cancel_btn = QPushButton(i18n.t("common.cancel"))
        cancel_btn.setProperty("role", "quiet")
        cancel_btn.clicked.connect(self.reject)
        button_row.addStretch(1)
        button_row.addWidget(cancel_btn)
        button_row.addWidget(save_btn)
        root.addLayout(button_row)

    # -- 동작 ---------------------------------------------------------
    def _reload_list(self) -> None:
        last_scans = self._last_scans
        dash = i18n.t("common.none")
        backups = config_module.backup_accounts(self._config, enabled_only=False)
        # 행 수를 0으로 줄였다 늘려 칸 위젯을 확실히 정리한다.
        # `clearContents()`는 항목만 지우고 칸 위젯은 남겨 두어, 다시 그릴 때
        # 이전 계정의 콤보가 살아 있는 상태가 된다.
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
                self.account_table.setCellWidget(
                    row, ACCOUNT_COL_KIND, self._make_kind_combo(account)
                )
                self.account_table.setCellWidget(
                    row, ACCOUNT_COL_BACKUP, self._make_backup_combo(account, backups)
                )
        finally:
            self._loading = False
        # 열 폭은 콤보를 다 만든 **뒤에** 맞춘다.
        self._fit_combo_cells()

    def _fit_combo_cells(self) -> None:
        """콤보가 든 칸의 **폭과 높이**를 실제 콤보에 맞춘다.

        행을 다 채운 **뒤에** 불러야 한다 - 그전에는 잴 콤보가 없다.

        ## 둘 다 재야 하는 이유

        폭은 `ResizeToContents` 가 칸 위젯을 안 보기 때문에 직접 정해야 하고,
        높이는 행이 콤보보다 낮으면 **글자가 세로로 잘리기** 때문이다. 후자가
        훨씬 알아채기 어렵다 - 가로로 잘리면 뒷글자가 사라져 바로 보이지만,
        세로로 잘리면 획 일부만 남아 "글자가 조금만 보인다"가 된다.

        숫자를 손으로 정하지 않고 위젯에게 묻는다. 글꼴이나 테마 여백이 바뀌면
        같이 따라가야 하는데, 상수로 박아 두면 그때 또 잘린다.
        """

        table = self.account_table
        metrics = table.horizontalHeader().fontMetrics()
        tallest = 0
        for column in COMBO_COLUMNS:
            item = table.horizontalHeaderItem(column)
            header_text = item.text() if item is not None else ""
            widest = metrics.horizontalAdvance(header_text) + HEADER_PADDING_PX
            for row in range(table.rowCount()):
                widget = table.cellWidget(row, column)
                if isinstance(widget, QComboBox):
                    widest = max(widest, self._combo_width(widget))
                    tallest = max(tallest, widget.sizeHint().height())
            table.setColumnWidth(column, widest)

        if not tallest:
            return
        height = max(ROW_HEIGHT_MIN, tallest + ROW_PADDING_PX)
        # 기본값과 행마다 **둘 다** 지정한다. 기본값만 바꾸면 이미 만들어진
        # 행에는 안 먹는 경우가 있다.
        table.verticalHeader().setDefaultSectionSize(height)
        for row in range(table.rowCount()):
            table.setRowHeight(row, height)

    def _combo_width(self, combo: QComboBox) -> int:
        """선택지 **전부**가 잘리지 않는 폭.

        `AdjustToContents`만 쓰면 항목이 많을 때 콤보가 과하게 넓어지고,
        기본값(`AdjustToContentsOnFirstShow`)은 현재 선택값만 본다. 둘 다
        원하는 동작이 아니라 직접 잰다."""

        # 테마가 굵은 글자·화살표 칸을 입힌 뒤에 잰다 (입히기 전 글자 폭은 좁다).
        combo.ensurePolished()
        metrics = combo.fontMetrics()
        widest = max(
            (metrics.horizontalAdvance(combo.itemText(index)) for index in range(combo.count())),
            default=0,
        )
        return max(widest + COMBO_CHROME_PX, combo.sizeHint().width())

    def _make_kind_combo(self, account: config_module.Account) -> QComboBox:
        combo = QComboBox()
        for kind in ACCOUNT_KIND_ORDER:
            combo.addItem(kind_label(kind), kind)
        combo.setCurrentIndex(max(0, combo.findData(account.kind)))
        combo.setToolTip(i18n.t("accounts.kind_hint"))
        combo.setMinimumWidth(self._combo_width(combo))
        account_id = account.account_id
        combo.currentIndexChanged.connect(
            lambda _index, combo=combo, account_id=account_id: self._on_kind_changed(
                account_id, combo.currentData()
            )
        )
        return combo

    def _make_backup_combo(
        self, account: config_module.Account, backups: List[config_module.Account]
    ) -> QComboBox:
        """프로젝트 계정에만 의미가 있는 연결이라, 그 외에는 꺼 둔다.

        칸을 비워 두지 않고 비활성 콤보를 두는 이유: 빈 칸은 "연결 안 됨"으로
        읽히지만 실제로는 "이 성격에는 해당 없음"이다. 둘은 다른 상태다."""

        combo = QComboBox()
        combo.addItem(i18n.t("accounts.backup_link_none"), "")
        for backup in backups:
            combo.addItem(backup.name, backup.account_id)
        combo.setCurrentIndex(max(0, combo.findData(account.backup_account_id or "")))
        combo.setMinimumWidth(self._combo_width(combo))
        if not account.kind_is_project:
            combo.setEnabled(False)
            return combo
        if not backups:
            combo.setEnabled(False)
            combo.setToolTip(i18n.t("accounts.backup_link_needs_backup_account"))
            return combo
        account_id = account.account_id
        combo.currentIndexChanged.connect(
            lambda _index, combo=combo, account_id=account_id: self._on_backup_changed(
                account_id, combo.currentData()
            )
        )
        return combo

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

    def _toggle_settings(self, expanded: bool) -> None:
        self.settings_panel.setVisible(expanded)
        self.settings_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        # 높이만 내용에 맞춘다. `adjustSize()`는 폭까지 sizeHint로 되돌려서
        # 계정 표(5열)가 다시 뭉개진다 - 접었다 폈다 했더니 창이 좁아지는
        # 동작은 사용자 입장에서 고장으로 보인다.
        self.resize(self.width(), self.sizeHint().height())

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

    def _remove_selected(self) -> None:
        row = self.account_table.currentRow()
        if row < 0:
            return
        item = self.account_table.item(row, ACCOUNT_COL_NAME)
        if item is None:
            return
        account_id = item.data(ACCOUNT_ID_ROLE)
        account = config_module.find_account(self._config, account_id)
        label = account.name if account else account_id
        confirm = QMessageBox.question(
            self, i18n.t("accounts.remove_title"), i18n.t("accounts.remove_body", name=label)
        )
        if confirm != QMessageBox.Yes:
            return
        config_module.remove_account(self._config, account_id)
        self._reload_list()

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

        settings.language = self.language_combo.currentData()
        settings.collector_interval_seconds = self.interval_spin.value() * 60
        settings.notification_cooldown_minutes = self.cooldown_spin.value()
        settings.sample_retention_days = self.retention_spin.value()
        settings.nightly_parallel_accounts = self.parallel_weekday_spin.value()
        settings.weekend_parallel_accounts = self.parallel_weekend_spin.value()
        settings.checkpoint_workers = self.checkpoint_workers_spin.value()
        settings.scan_engine = self.engine_combo.currentData()
        settings.gui_auto_nightly_scan = self.auto_scan_check.isChecked()
        settings.detail_scan_weekend_through = self.weekend_through_check.isChecked()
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
