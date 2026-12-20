"""상세 스캔 › 검증별 - DRC · LVS 같은 검증의 로그와 결과 파일을 폴더마다 한 줄로.

값은 야간 스캔이 요약에 남긴 것이다 (`verify_files`, 요약의 `verify`) - 창이 다시 재지 않는다.
결과 파일 내용만 사람이 '결과 보기' 를 누를 때 그 하나의 끝부분을 작업 스레드에서 읽는다
(`verify_files.read_tail`) - 스캔 중에는 어떤 파일도 열지 않는다.

상세 스캔 탭에서는 화면 머리에서 고른 계정 하나의 검증만 (2026-12-17 사용자 "항상 모든 것은 선택한
계정 내에서 - 계정 상관없이 모두 합친 값은 원하던 바가 아냐"). 예전에는 모든 계정의 검증을 한 표에."""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from ..qt.QtCore import Qt
from ..qt.QtGui import QFont, QTextCursor
from ..qt.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import formatting, i18n, verify_files
from ..scheduler import ThreadWorker
from . import visuals, widgets

VERIFY_COLUMN_KEYS = ["verify.col.kind", "verify.col.account", "verify.col.folder", "verify.col.when",
                      "verify.col.logs", "verify.col.results"]
(V_KIND, V_ACCOUNT, V_FOLDER, V_WHEN, V_LOGS, V_RESULTS) = range(6)
RUN_ROLE = Qt.UserRole
ALL_KINDS = ""
# 하루 안에 돈 검증은 알약으로 센다 (밤 스캔이 본 시각 기준).
RECENT_SECONDS = 24 * 3600


def _when(stamp: float) -> str:
    return datetime.fromtimestamp(stamp).strftime("%m-%d %H:%M") if stamp else ""


def _files_text(files) -> str:
    """`(경로, KB, 시각)` 들 -> '이름 · 크기' (여럿이면 '외 N')."""

    if not files:
        return ""
    path, size_kb, _mtime = files[0]
    text = f"{path.rsplit('/', 1)[-1]} · {formatting.format_kb(size_kb)}"
    if len(files) > 1:
        text += " " + i18n.t("verify.more", count=len(files) - 1)
    return text


class _TailReader(ThreadWorker):
    """결과 파일 하나의 끝부분 - NFS 위라 창 스레드에서 읽지 않는다."""

    THREAD_NAME = "smvwp-verify-tail"
    COALESCE = True

    def _work(self, path: str):
        try:
            text, cut = verify_files.read_tail(path)
            return path, text, cut, ""
        except OSError as exc:
            return path, "", False, exc.strerror or str(exc)


class TailDialog(QDialog):
    """결과 파일의 끝부분을 보이는 창 (읽기 전용)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("verify.tail.title"))
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        self.head = QLabel()
        self.head.setObjectName("muted")
        self.head.setWordWrap(True)
        self.head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.head)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        mono = QFont("Monospace")
        mono.setStyleHint(QFont.TypeWriter)
        self.text.setFont(mono)
        layout.addWidget(self.text, 1)
        self.reader = _TailReader(self)
        self.reader.finished.connect(self._shown)
        # 지금 보이려는 파일 - 앞서 고른 파일의 읽기가 늦게 끝나도 덮지 않게 (2026-12-13 검토)
        self._wanted: Optional[str] = None

    def open_path(self, path: str) -> None:
        self._wanted = path
        self.head.setText(i18n.t("verify.tail.reading", path=path))
        self.text.setPlainText("")
        self.show()
        self.raise_()
        self.reader.start(path)

    def _shown(self, result) -> None:
        path, text, cut, error = result
        if path != self._wanted:
            return      # 앞서 고른 파일 - 지금 고른 것의 결과가 곧 온다 (`COALESCE`)
        if error:
            self.head.setText(i18n.t("verify.tail.failed", path=path, reason=error))
            return
        self.head.setText(i18n.t("verify.tail.cut" if cut else "verify.tail.whole", path=path,
                                 size=formatting.format_kb(verify_files.TAIL_BYTES // 1024)))
        self.text.setPlainText(text)
        # Qt enum 은 클래스로 - PySide6 는 인스턴스로 못 꺼낸다 (`textCursor().End`, 실기 2026-12-17).
        self.text.moveCursor(QTextCursor.End)


class VerifyPage(QWidget):
    """검증별 - 고른 계정의 검증을 새것부터. 종류로 거른다."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subPage")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(8)
        self.band = visuals.SummaryBand()
        self.band.setVisible(False)
        layout.addWidget(self.band)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.kind_combo = QComboBox()
        self.kind_combo.currentIndexChanged.connect(lambda _index: self._draw())
        bar.addWidget(self.kind_combo)
        self.caption = QLabel()
        self.caption.setObjectName("muted")
        self.caption.setWordWrap(True)
        self.caption.setToolTip(i18n.t("verify.tip"))
        bar.addWidget(self.caption, 1)
        self.open_btn = QPushButton(i18n.t("verify.open"))
        self.open_btn.setProperty("role", "open")
        self.open_btn.setToolTip(i18n.t("verify.open_tip"))
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self.open_selected)
        bar.addWidget(self.open_btn)
        layout.addLayout(bar)
        table = widgets.read_only_table(len(VERIFY_COLUMN_KEYS), row_height=34, stretch_column=None)
        header = table.horizontalHeader()
        header.setSectionResizeMode(V_FOLDER, QHeaderView.Stretch)
        for column in (V_KIND, V_ACCOUNT, V_WHEN, V_LOGS, V_RESULTS):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        table.itemSelectionChanged.connect(self._selected)
        table.itemDoubleClicked.connect(lambda _item: self.open_selected())
        self.table = table
        layout.addWidget(table, 1)
        self.tail: Optional[TailDialog] = None
        self._runs: List[verify_files.Run] = []
        self._names = {}
        self._roots = {}
        self._account = None   # 고른 계정 (없으면 받은 계정 전부 - 시험)
        self.retranslate()

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in VERIFY_COLUMN_KEYS])
        self.open_btn.setText(i18n.t("verify.open"))

    def show_runs(self, snapshot, accounts, account=None) -> None:
        """스냅샷의 계정마다 요약 `verify` 줄 -> 폴더 · 종류마다 한 줄. `account` 면 그 계정 것만 - 계정
        칸은 숨는다."""

        self._names = {item.account_id: item.name for item in accounts}
        self._roots = {item.account_id: item.path for item in accounts}
        self._account = account
        self.table.setColumnHidden(V_ACCOUNT, account is not None)
        rows = []
        for entry in (snapshot.accounts if snapshot else ()):
            if account is not None and entry.account_id != account.account_id:
                continue
            for path, kind, role, size_kb, mtime in getattr(entry, "verify", None) or ():
                rows.append((entry.account_id, path, kind, role, size_kb, mtime))
        self._runs = verify_files.group(rows)
        kinds = sorted({run.kind for run in self._runs})
        current = self.kind_combo.currentData()
        self.kind_combo.blockSignals(True)
        self.kind_combo.clear()
        self.kind_combo.addItem(i18n.t("verify.kind.all"), ALL_KINDS)
        for kind in kinds:
            self.kind_combo.addItem(kind, kind)
        at = self.kind_combo.findData(current) if current else 0
        self.kind_combo.setCurrentIndex(max(0, at))
        self.kind_combo.blockSignals(False)
        self._draw()

    def _shown_runs(self) -> List[verify_files.Run]:
        kind = self.kind_combo.currentData() or ALL_KINDS
        return [run for run in self._runs if not kind or run.kind == kind]

    def _draw(self) -> None:
        runs = self._shown_runs()
        table = self.table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        self.open_btn.setEnabled(False)
        if not runs:
            self.band.setVisible(False)
            self.caption.setText(i18n.t("verify.none_account", account=self._account.name)
                                 if self._account is not None else i18n.t("verify.none"))
            return
        newest = max(run.latest for run in runs)
        recent = sum(1 for run in runs if newest - run.latest <= RECENT_SECONDS)
        self.band.setVisible(True)
        self.band.caption.setText(i18n.t("verify.band.title"))
        self.band.set_value(str(len(runs)))
        self.band.sub.setText(self._account.name if self._account is not None
                              else i18n.t("verify.band.sub", accounts=len({run.account_id for run in runs})))
        counts = {}
        for run in runs:
            counts[run.kind] = counts.get(run.kind, 0) + 1
        chips = [(f"{kind} {count}", "soft", i18n.t("verify.tip")) for kind, count in sorted(counts.items())]
        if recent:
            chips.append((i18n.t("verify.chip.recent", count=recent), "change_up", i18n.t("verify.tip")))
        self.band.set_chips(chips)
        self.caption.setText(i18n.t("verify.heading", count=len(runs)))
        table.setRowCount(len(runs))
        for row, run in enumerate(runs):
            root = self._roots.get(run.account_id, "")
            kind = QTableWidgetItem(run.kind)
            kind.setData(RUN_ROLE, row)
            table.setItem(row, V_KIND, kind)
            table.setItem(row, V_ACCOUNT, QTableWidgetItem(self._names.get(run.account_id, run.account_id)))
            folder = QTableWidgetItem(formatting.relative_path(run.folder, root))
            folder.setToolTip(run.folder)
            folder.setData(widgets.CellDelegate.PATH_ROLE, True)   # 폴더 조각 단위로 줄임
            table.setItem(row, V_FOLDER, folder)
            when = QTableWidgetItem(_when(run.latest))
            when.setData(Qt.UserRole + 1, run.latest)
            table.setItem(row, V_WHEN, when)
            table.setItem(row, V_LOGS, QTableWidgetItem(_files_text(run.logs)))
            results = QTableWidgetItem(_files_text(run.results) or i18n.t("verify.no_result"))
            results.setToolTip("\n".join(path for path, _kb, _m in run.results))
            table.setItem(row, V_RESULTS, results)

    def selected_run(self) -> Optional[verify_files.Run]:
        row = self.table.currentRow()
        item = self.table.item(row, V_KIND) if row >= 0 else None
        if item is None:
            return None
        index = item.data(RUN_ROLE)
        runs = self._shown_runs()
        return runs[index] if isinstance(index, int) and 0 <= index < len(runs) else None

    def _selected(self) -> None:
        self.open_btn.setEnabled(self.selected_run() is not None)

    def open_selected(self) -> None:
        """고른 줄의 결과 파일(없으면 로그) 끝부분 - 가장 새것 하나."""

        run = self.selected_run()
        if run is None:
            return
        files = run.results or run.logs
        if not files:
            return
        if self.tail is None:
            self.tail = TailDialog(self)
        self.tail.open_path(files[0][0])
