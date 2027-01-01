"""상세 스캔 진행 상황 (읽기 전용).

맨 위는 **지금 도는 스캔** - 무슨 스캔(밤·낮·창·터미널)이 몇으로(동시 볼륨 · 계정 안 동시)
어디를 재고 있고, 우리가 서버에 얼마나 얹었나 (`scan_now`, 5초마다). 2026-12-08 "진행을
누르면 몇으로 지금 어딜 하는지 보였으면".

그 아래는 계정 하나의 체크포인트 - 밤새 돈 결과가 이상할 때 **어디까지 했고 무엇이
실패했는지**를 경로 단위로. 아무것도 실행하지 않는다.
"""

from __future__ import annotations

from pathlib import Path

from ..qt.QtCore import Qt, QTimer
from ..qt.QtGui import QColor
from ..qt.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidgetItem,
    QVBoxLayout,
)

from .. import config as config_module
from .. import formatting
from .. import i18n, scan_store
from ..scheduler import ThreadWorker
from . import now_strip, theme, widgets
from .empty_state import TableNote

COLUMN_KEYS = [
    "progress.col.path",
    "progress.col.status",
    "progress.col.result",
    "progress.col.scanned_at",
]
COL_PATH, COL_STATUS, COL_RESULT, COL_TIME = range(4)

# 지금 재는 곳 표 - 계정 · 폴더 · 얼마째.
NOW_COLUMN_KEYS = ["now.col.account", "now.col.path", "now.col.since"]
NOW_ACCOUNT, NOW_PATH, NOW_SINCE = range(3)
# 지금 도는 스캔을 다시 읽는 간격 - 스캔이 몇 초마다 남긴다 (`scan_now.FLUSH_SECONDS`).
NOW_REFRESH_MS = 5000

# 상태별 표시. 색은 등급 색을 재사용하지 않는다 - 여기 상태는 '심각도'가 아니라
# '진행 단계'라서, 같은 색 체계를 쓰면 경고로 오해된다.
STATUS_KEYS = {
    scan_store.STATUS_PENDING: "progress.status.pending",
    scan_store.STATUS_DONE: "progress.status.done",
    scan_store.STATUS_SPLIT: "progress.status.split",
    scan_store.STATUS_ERROR: "progress.status.error",
}


class _ProgressReader(ThreadWorker):
    """한 계정의 체크포인트 진행을 읽는다 - NFS 위 스캔 DB 라 화면 스레드에서 읽지 않는다.

    예전에는 창을 열 때·계정을 바꿀 때·새로 고칠 때마다 화면 스레드에서 읽었다 (밤 스캔이
    DB 를 쥐고 있으면 최대 30초 기다린다)."""

    THREAD_NAME = "smvwp-progress"
    COALESCE = True

    def __init__(self, data_dir: Path, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir

    def _work(self, account_id: str):
        kind = scan_store.BASELINE
        with scan_store.session(self._data_dir) as conn:
            state = scan_store.get_account_state(conn, account_id)
            generation = state.working_generation
            counts = scan_store.checkpoint_progress(conn, account_id, kind, generation)
            rows = [dict(row) for row in scan_store.recent_checkpoints(conn, account_id, kind, generation)]
            scan_at = scan_store.generation_completed_at(conn, account_id, generation)
        return account_id, generation, counts, rows, scan_at


class ScanProgressDialog(QDialog):
    def __init__(self, data_dir: Path, config: config_module.AppConfig, account_id=None, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._config = config
        self.setWindowTitle(i18n.t("progress.title"))
        self.resize(960, 700)
        # 지금 도는 스캔 - 열려 있는 동안 5초마다 (`view/now/` 의 작은 파일 몇 개).
        self.now = None
        self._now_reader = now_strip.NowReader(data_dir, self)
        self._now_reader.finished.connect(self.show_now)
        self._now_timer = QTimer(self)
        self._now_timer.setInterval(NOW_REFRESH_MS)
        self._now_timer.timeout.connect(self.refresh_now)
        self._reader = _ProgressReader(data_dir, self)
        self._reader.finished.connect(self._show)
        self._reader.failed.connect(self._on_failed)
        self._build_ui()
        if account_id:
            index = self.account_combo.findData(account_id)
            if index >= 0:
                self.account_combo.setCurrentIndex(index)
        self._reload()
        self.refresh_now()
        self._now_timer.start()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        # -- 지금 도는 스캔 - 무슨 스캔 · 몇으로 · 우리 몫, 그리고 지금 재는 곳 --
        now_card = QFrame()
        now_card.setObjectName("card")
        now_card.setProperty("hue", "scan")
        now_box = QVBoxLayout(now_card)
        now_box.setContentsMargins(14, 12, 14, 12)
        now_box.setSpacing(7)
        self.now_title = QLabel(i18n.t("now.heading"))
        self.now_title.setObjectName("sectionTitle")
        now_box.addWidget(self.now_title)
        self.now_strip = now_strip.NowStrip(share_bar=True)
        now_box.addWidget(self.now_strip)
        self.working_caption = QLabel()
        self.working_caption.setObjectName("muted")
        now_box.addWidget(self.working_caption)
        self.working_table = widgets.read_only_table(
            headers=[i18n.t(key) for key in NOW_COLUMN_KEYS], row_height=30, stretch_column=NOW_PATH)
        self.working_table.setMaximumHeight(200)
        now_box.addWidget(self.working_table)
        root.addWidget(now_card)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.account_combo = QComboBox()
        for account in self._config.accounts:
            self.account_combo.addItem(account.name, account.account_id)
        self.account_combo.currentIndexChanged.connect(self._reload)
        refresh_btn = QPushButton(i18n.t("progress.btn.refresh"))
        refresh_btn.setProperty("role", "run")
        refresh_btn.clicked.connect(self._reload)
        top.addWidget(QLabel(i18n.t("scan.account_label")))
        top.addWidget(self.account_combo)
        top.addWidget(refresh_btn)
        top.addStretch(1)
        root.addLayout(top)

        self.summary_label = QLabel()
        self.summary_label.setObjectName("muted")
        self.summary_label.setWordWrap(True)
        root.addWidget(self.summary_label)

        # 경로 표다 - 뒤를 자르면 정작 다른 부분이 사라진다 (`read_only_table`).
        self.table = widgets.read_only_table(
            headers=[i18n.t(key) for key in COLUMN_KEYS],
            row_height=32, stretch_column=COL_PATH,
        )
        self.table_note = TableNote(self.table)
        root.addWidget(self.table, 1)

        bottom = QHBoxLayout()
        close_btn = QPushButton(i18n.t("common.close"))
        close_btn.setProperty("role", "quiet")
        close_btn.clicked.connect(self.accept)
        bottom.addStretch(1)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)

    # -- 지금 도는 스캔 --
    def refresh_now(self) -> None:
        self._now_reader.start()

    def show_now(self, now) -> None:
        """`scan_now.read` 결과 - None 이면 '지금 도는 스캔 없음' 하나."""

        self.now = now
        self.now_strip.show_now(now)
        working = list(now.working) if now is not None else []
        self.working_caption.setVisible(now is not None)
        self.working_table.setVisible(bool(working))
        if now is not None:
            self.working_caption.setText(
                i18n.t("now.working_heading", count=len(working)) if working else i18n.t("now.working_none"))
        table = self.working_table
        table.setRowCount(len(working))
        for row, item in enumerate(working):
            table.setItem(row, NOW_ACCOUNT, QTableWidgetItem(item.account))
            path = QTableWidgetItem(item.path)
            path.setToolTip(" · ".join(part for part in (item.path, item.group) if part))
            table.setItem(row, NOW_PATH, path)
            since = widgets.NumericItem(now_strip.elapsed_text(item.seconds()), item.seconds() or 0)
            since.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row, NOW_SINCE, since)

    def done(self, result) -> None:  # noqa: D401 - Qt 이름
        self._now_timer.stop()
        super().done(result)

    def _reload(self) -> None:
        account_id = self.account_combo.currentData()
        if not account_id:
            self.summary_label.setText(i18n.t("search.no_account"))
            self.table.setRowCount(0)
            return
        self.summary_label.setText(i18n.t("progress.reading"))
        self._reader.start(account_id)

    def _on_failed(self, message: str) -> None:
        self.summary_label.setText(i18n.t("scan.status_error", message=message))

    @widgets.holding(lambda self: self.table)   # 같은 줄 수로 다시 채운다 (`TableHold`)
    def _show(self, result) -> None:
        account_id, generation, counts, rows, scan_at = result
        if account_id != self.account_combo.currentData():
            return   # 그사이 다른 계정을 골랐다 - 그쪽 결과가 곧 온다
        # 진행 중인 스캔은 아직 완료 시각이 없다 - 그때는 회차 번호로 물러난다.
        label = formatting.scan_label(scan_at, generation)
        self.table_note.say(i18n.t("progress.empty"))       # 줄이 있으면 스스로 숨는다
        self.summary_label.setText(
            i18n.t("progress.waiting", generation=label) if not counts["total"] else i18n.t(
                "progress.summary",
                generation=label,
                done=counts["done"],
                pending=counts["pending"],
                split=counts["split"],
                error=counts["error"],
                total=counts["total"],
            )
        )

        dash = i18n.t("common.none")
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            path_item = QTableWidgetItem(row["path"])
            path_item.setToolTip(row["path"])
            path_item.setData(widgets.CellDelegate.PATH_ROLE, True)   # 폴더 조각 단위로 줄임
            self.table.setItem(index, COL_PATH, path_item)

            status = row["status"]
            status_item = QTableWidgetItem(i18n.t(STATUS_KEYS.get(status, "common.none")))
            if status == scan_store.STATUS_ERROR:
                status_item.setForeground(QColor(theme.DANGER))
                if row["error_message"]:
                    status_item.setToolTip(row["error_message"])
            elif status == scan_store.STATUS_PENDING:
                status_item.setForeground(QColor(theme.TEXT_FAINT))
            self.table.setItem(index, COL_STATUS, status_item)

            result = (
                formatting.format_kb(row["size_kb"])
                if row["size_kb"] is not None
                else dash
            )
            result_item = QTableWidgetItem(result)
            result_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if result == dash:
                result_item.setForeground(QColor(theme.TEXT_FAINT))
            self.table.setItem(index, COL_RESULT, result_item)

            scanned = row["scanned_at"]
            time_item = QTableWidgetItem(
                formatting.local_datetime_text(scanned, fallback=dash)
            )
            if not scanned:
                time_item.setForeground(QColor(theme.TEXT_FAINT))
            self.table.setItem(index, COL_TIME, time_item)
