"""상세 스캔 > run 폴더별 - 과제 run 마다 그 아래 합계 · 백업 · 오래된 몫, 그리고 run 안을 펼쳐 보는 창."""

from __future__ import annotations

from typing import Optional

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtGui import QBrush, QColor
from ..qt.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import formatting, i18n, large_files, path_check, people, scan_store
from .. import workflow
from . import overview_widgets, path_actions, theme, visuals, widgets
from .page_parts import (
    entry_for, fit_table, page_box, page_caption, page_table, removed_chip, removed_item, root_note,
    stack_parts,
)

# 과제 run 폴더 - 그 아래 전부의 합. 계정 칸은 '모든 계정' 일 때만 보인다. 백업 칸은
# 백업 대조(`health`) - run/BACKUP 아래가 백업 쪽 계정에 있나.
RUN_COLUMN_KEYS = [
    "runs.col.account",
    "runs.col.run",
    "runs.col.size",
    "large.col.change",
    "runs.col.backup",
    "dirs.col.files",
    "runs.col.touched",
    "runs.col.cold",
    "paths.col.owner",
]
(RUN_ACCOUNT, RUN_NAME, RUN_SIZE, RUN_CHANGE, RUN_BACKUP, RUN_FILES, RUN_TOUCHED, RUN_COLD,
 RUN_OWNER) = range(9)




# run 안의 큰 폴더 - 'run 안 보기' 로 여는 팝업 (`RunInsideDialog`).
INSIDE_COLUMN_KEYS = ["runs.inside.col.folder", "runs.col.size", "runs.inside.col.share",
                      "dirs.col.files", "runs.col.cold", "runs.col.touched"]
(IN_FOLDER, IN_SIZE, IN_SHARE, IN_FILES, IN_COLD, IN_TOUCHED) = range(6)
# run 트리의 줄 열기 0~3 (`widgets.share_level`) - 시험이 읽는다.
SHARE_LEVEL_ROLE = Qt.UserRole + 60

# 백업 칸의 알약 - 상태마다 글과 종류 (`health`). 정렬은 위험한 것이 위로.
# 값에 맞추는 칸 - 이름 칸 말고 전부.
FIT_RUN_COLUMNS = (RUN_ACCOUNT, RUN_SIZE, RUN_CHANGE, RUN_BACKUP, RUN_FILES, RUN_TOUCHED, RUN_COLD,
                   RUN_OWNER)
# run 안 팝업의 처음 크기 - 1080 화면 안에 들게 높이는 화면의 3/4 까지.
INSIDE_DIALOG_SIZE = (980, 620)


def backup_detail(found) -> str:
    """백업 칸의 알약 옆 말 - `BACKUP 있음 1.2 TB · 백업 쪽 1.2 TB (98%)`.

    예전에는 `확인` 한 마디라, run 안에 BACKUP 이 있는지 · 얼마인지 · 백업 계정 쪽이 얼마나
    덮는지 몰랐다 (2026-12-07 "단순 확인 말고 자세한 정보"). 모르는 값은 빼고 쓴다."""

    from .. import health

    mine = found.backup_size_kb
    if found.status == health.UNSEEN:
        return i18n.t("runs.backup.unseen_detail")
    if found.status == health.NO_BACKUP_DIR or mine is None:
        return ""
    head = i18n.t("runs.backup.mine", size=formatting.format_kb(mine))
    if found.status == health.MISSING:
        return f"{head} · {i18n.t('runs.backup.not_found')}"
    mirror = found.mirror_size_kb
    if mirror is None:
        return head
    side = i18n.t("runs.backup.mirror", size=formatting.format_kb(mirror))
    if mine > 0:
        side += f" ({min(999, round(mirror * 100 / mine))}%)"
    return f"{head} · {side}"


BACKUP_CHIPS = {
    "backed_up": "tier_normal",
    "missing": "tier_emergency",
    "partial": "tier_alert",
    "no_backup_dir": "soft",
    "unseen": "unseen",
}


class RunInsidePanel(QFrame):
    """run 하나 안의 큰 폴더 - 스캔이 남긴 기록(`scan_store.subtree`)을 나무로.

    run 폴더 표는 run 의 합만 말한다. 정리를 부탁하려면 '그 안에서 무엇이 큰가' 가
    필요했고, 그것은 폴더 펼쳐 보기 창에서 계정 맨 위부터 내려가야 보였다. run 을 고르고
    'run 안 보기' 를 누르면 그 안의 큰 폴더(설정 `detail_scan_run_min_kb`, 1GB)를 팝업
    (`RunInsideDialog`)에 펼친다. 두 번 누르면 그 폴더에서 터미널 (다른 경로 표와 같다)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 14, 10)
        box.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.title = QLabel()
        self.title.setStyleSheet(f"font-weight: {theme.WEIGHT_HEAVY};")
        head.addWidget(self.title)
        self.note = QLabel()
        self.note.setObjectName("muted")
        head.addWidget(self.note)
        head.addStretch(1)
        # 색 범례 - run 안 몫이 클수록 진한 줄 (`widgets.share_level`)
        self.legend = QLabel()
        self.legend.setObjectName("muted")
        head.addWidget(self.legend)
        self.legend_chips = []
        for level in (1, 2, 3):
            chip = overview_widgets.Chip(f"{theme.SHARE_HEAT[3 - level][0] * 100:.0f}%↑", f"share_{level}")
            head.addWidget(chip)
            self.legend_chips.append(chip)
        box.addLayout(head)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(INSIDE_COLUMN_KEYS))
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QTreeWidget.SingleSelection)
        self.tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.cells = widgets.ChangeBarDelegate(self.tree)
        self.tree.setItemDelegate(self.cells)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(IN_FOLDER, QHeaderView.Stretch)
        for column in (IN_SHARE, IN_FILES, IN_TOUCHED):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        for column, width in ((IN_SIZE, 150), (IN_COLD, 110)):
            header.setSectionResizeMode(column, QHeaderView.Interactive)
            self.tree.setColumnWidth(column, width)
        self.tree.itemDoubleClicked.connect(self._open_terminal)
        box.addWidget(self.tree, 1)
        self.retranslate()
        self.show_hint()

    def retranslate(self) -> None:
        self.tree.setHeaderLabels([i18n.t(key) for key in INSIDE_COLUMN_KEYS])
        self.legend.setText(i18n.t("runs.inside.legend"))
        for widget in [self.legend] + self.legend_chips:
            widget.setToolTip(i18n.t("runs.inside.legend_tip"))

    def show_hint(self) -> None:
        self.tree.clear()
        self.title.setText(i18n.t("runs.inside.hint"))
        self.note.setText("")

    def show_loading(self, label: str) -> None:
        self.tree.clear()
        self.title.setText(i18n.t("runs.inside.loading", run=label))
        self.note.setText("")

    def show_rows(self, run_path: str, label: str, run_kb: int, rows, min_kb: int) -> None:
        """`rows` 는 `scan_store.subtree` 줄 (경로순). 가장 가까운 조상 밑에 단다."""

        tree = self.tree
        tree.clear()
        size = formatting.format_kb(min_kb)
        rows = list(rows)
        base = run_path.rstrip("/")
        # 바로 아래 한 층만 있으면 이 run 은 아직 깊이 기록되지 않았다 (업데이트 전 스캔).
        shallow = all("/" not in row["path"][len(base) + 1:] for row in rows)
        if not rows:
            self.title.setText(i18n.t("runs.inside.none", run=label, size=size))
            self.note.setText(i18n.t("runs.inside.shallow"))
            return
        self.title.setText(i18n.t("runs.inside.title", run=label, size=size, count=len(rows)))
        self.note.setText(i18n.t("runs.inside.shallow") if shallow else "")
        total = max(int(run_kb or 0), 1)
        biggest = max((row["size_kb"] or 0) for row in rows) or 1
        placed = {}
        children = {}
        for row in rows:
            path = row["path"]
            parent = path.rsplit("/", 1)[0]
            while parent not in placed and len(parent) > len(base):
                parent = parent.rsplit("/", 1)[0]
            children.setdefault(parent if parent in placed else base, []).append(row)
            placed[path] = row
        dash = i18n.t("common.none")

        def add(parent_item, parent_path):
            for row in sorted(children.get(parent_path, ()), key=lambda r: -(r["size_kb"] or 0)):
                path, kb = row["path"], row["size_kb"] or 0
                item = QTreeWidgetItem([path[len(parent_path) + 1:]])
                item.setData(IN_FOLDER, path_actions.FULL_PATH_ROLE, path)
                item.setData(IN_FOLDER, widgets.CellDelegate.PATH_ROLE, True)
                item.setToolTip(IN_FOLDER, path)
                item.setText(IN_SIZE, formatting.format_kb(kb))
                item.setData(IN_SIZE, widgets.CellDelegate.BAR_ROLE, (kb / biggest, "accent"))
                # run 안 몫이 클수록 진한 줄 · 몫 막대 (2026-12-18 사용자 "용량별 색상 하이라이트로, 비중으로")
                share = min(1.0, kb / total)
                level = widgets.share_level(share)
                item.setText(IN_SHARE, f"{share * 100:.0f}%")
                item.setData(IN_SHARE, widgets.CellDelegate.BAR_ROLE,
                             (share, f"share{level}" if level else "neutral"))
                item.setData(IN_FOLDER, SHARE_LEVEL_ROLE, level)
                if level:
                    tint = QBrush(QColor(widgets.share_tint(level)))
                    for column in range(len(INSIDE_COLUMN_KEYS)):
                        item.setBackground(column, tint)
                files = row["file_count"]
                item.setText(IN_FILES, f"{files:,}" if files is not None else dash)
                cold = row["cold_kb"]
                if cold is not None and kb:
                    share = min(100.0, cold / kb * 100)
                    item.setText(IN_COLD, f"{share:.0f}%")
                    item.setData(IN_COLD, widgets.CellDelegate.BAR_ROLE, (share / 100, "neutral"))
                else:
                    item.setText(IN_COLD, dash)
                newest = row["newest_mtime"]
                item.setText(IN_TOUCHED, people.age_text(people.Spot(
                    people.KIND_DIR, path, "", 0, newest)) if newest else dash)
                for column in (IN_SIZE, IN_SHARE, IN_FILES, IN_COLD, IN_TOUCHED):
                    item.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
                if parent_item is None:
                    tree.addTopLevelItem(item)
                else:
                    parent_item.addChild(item)
                add(item, path)

        add(None, base)
        for index in range(tree.topLevelItemCount()):
            tree.topLevelItem(index).setExpanded(True)

    def paths(self) -> list:
        """나무에 든 경로 전부 (위에서부터) - 시험과 목록 넘기기용."""

        out = []

        def walk(item):
            out.append(item.data(IN_FOLDER, path_actions.FULL_PATH_ROLE))
            for index in range(item.childCount()):
                walk(item.child(index))

        for index in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(index))
        return out

    def _open_terminal(self, item, _column) -> None:
        path = item.data(IN_FOLDER, path_actions.FULL_PATH_ROLE)
        if path:
            path_actions.open_terminal(path, False, self)


class RunInsideDialog(QDialog):
    """run 안 큰 폴더를 띄우는 창 - 모달이 아니다 (열어 둔 채 표에서 다른 run 을 고르면 따라 바뀐다).

    예전에는 표 아래를 나눠 붙였다 - 1080 화면에서 표가 몇 줄 안 보였고, 작은 나무는 깊은 run
    안을 보기에 좁았다 (2026-12-07 "리스트는 크게, 세부 트리는 팝업으로"). 한 번 만들어 다시 쓴다."""

    def __init__(self, panel: RunInsidePanel, parent=None):
        super().__init__(parent)
        self.setModal(False)
        self.panel = panel
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 12, 12, 12)
        box.setSpacing(8)
        box.addWidget(panel, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.close_btn = QPushButton(i18n.t("common.close"))
        self.close_btn.setProperty("role", "quiet")
        self.close_btn.clicked.connect(self.close)
        row.addWidget(self.close_btn)
        box.addLayout(row)
        screen = QApplication.primaryScreen()
        height = int(screen.availableGeometry().height() * 0.75) if screen else INSIDE_DIALOG_SIZE[1]
        self.resize(INSIDE_DIALOG_SIZE[0], min(INSIDE_DIALOG_SIZE[1], height))
        self.retranslate()

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("runs.inside.window"))
        self.close_btn.setText(i18n.t("common.close"))


class RunsPage(QWidget):
    """과제 run 폴더(`*_run_*`)마다 그 아래 합계와 지난 스캔 대비 - "어느 run 이 크고 어디서 늘었나".

    작업 계정에게 정리를 부탁하는 단위는 run 이다. 큰 파일·큰 폴더 표로는 그 합을 몰랐고,
    지난 스캔 대비 어느 run 에서 늘었는지는 볼 길이 없었다. 값은 야간 스캔이 요약에 남긴
    것이다 (`scan_store.run_folders`) - 창이 다시 재지 않는다.

    늘 고른 계정 하나 - 화면 머리 오른쪽의 계정 고르기를 따른다. 예전에는 '모든 계정' 으로 계정을
    가로질러 한 표에 그렸고(2026-12-08 까지는 그것이 기본이라 느렸다), 처음 열면 '어느 계정의 run 을
    볼까요?' 를 물었다 - 2026-12-17 사용자 "항상 모든 것은 선택한 계정 내에서, 계정 선택 기반한 내용을"
    로 둘 다 없앴다.
    목록 보기·저장·주인별 정리 부탁은 다른 경로 표와 같다 (`path_actions.PathTable`).

    백업 칸은 백업 대조 결과(`set_health`). 상세 스캔 탭에서는 run 을 고르고 'run 안 보기'
    를 누르면 그 안의 큰 폴더가 팝업에 선다 (`enable_inside`, `run_selected` 를 받은 쪽이 읽어
    `inside` 에). 팝업을 열어 둔 채 다른 run 을 고르면 따라 바뀐다. 표는 쪽을 다 쓴다."""

    # 고른 run `(경로, 이름표, 합계 KB)` - 상세 스캔 탭이 그 안을 읽는다.
    run_selected = pyqtSignal(str, str, int)

    def __init__(self, parent=None, compact: bool = False):
        super().__init__(parent)
        self._compact = compact
        self._inputs = None   # (스냅샷, 계정, 계정 목록 - 백업 칸 툴팁의 백업 계정 이름)
        self._health: dict = {}   # run 경로 -> health.RunHealth
        self._shown = None        # 마지막 `show_runs` 의 입력 - 백업 칸이 바뀌면 다시 그린다
        self._inside_on = False
        self.inside_dialog: Optional[RunInsideDialog] = None   # 처음 열 때 만든다
        self._stem = ""
        # '오래된 몫' 의 날 수 (설정 detail_scan_cold_days) - 부르는 쪽이 설정에서 넣는다.
        self.cold_days = people.OLD_DAYS
        layout = page_box(self)
        self.stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.stack)
        self.band.setVisible(False)
        layout.addWidget(self.band)
        self.caption = page_caption()
        self.caption.setToolTip(i18n.t("runs.tip"))
        layout.addWidget(self.caption)

        table = page_table(len(RUN_COLUMN_KEYS))
        header = table.horizontalHeader()
        header.setSectionResizeMode(RUN_NAME, QHeaderView.Stretch)
        # 나머지 칸은 값에 맞춘다 (2026-12-07 "값에 따라 컬럼폭 저스트하게") - 예전에는 크기 160 ·
        # 대비 150 · 오래된 몫 120 으로 박아 두어 짧은 값 옆이 비고 이름 칸이 좁았다. 막대·알약
        # 몫은 칸 그리개(`CellDelegate.sizeHint`)가 더한다.
        for column in FIT_RUN_COLUMNS:
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        table.setColumnHidden(RUN_ACCOUNT, True)
        self.cells = widgets.ChangeBarDelegate(table)
        table.setItemDelegate(self.cells)
        table.setSortingEnabled(True)
        self.table = table
        self.paths = path_actions.PathTable(
            table, RUN_NAME, RUN_OWNER, title=self.caption.text,
            file_stem=lambda: f"smvwp_{self._stem}_runs", size_column=RUN_SIZE)
        at = layout.indexOf(self.caption)
        layout.removeWidget(self.caption)
        bar = self.paths.bar(self.caption)
        # run 안 큰 폴더 - 상세 스캔 탭만 켠다. 고른 run 을 팝업으로 (표는 쪽을 다 쓴다).
        self.inside_btn = QPushButton(i18n.t("runs.inside.open"))
        self.inside_btn.setProperty("role", "open")
        self.inside_btn.setToolTip(i18n.t("runs.inside.open_tip"))
        self.inside_btn.setEnabled(False)
        self.inside_btn.setVisible(False)
        self.inside_btn.clicked.connect(self.open_inside)
        bar.addWidget(self.inside_btn)
        layout.insertLayout(at, bar)
        self.inside = RunInsidePanel()   # 팝업 안에 든다 (`RunInsideDialog`)
        self.paths.menu_actions.append(
            (lambda: i18n.t("runs.inside.open"), self._open_inside_at, lambda _row: self._inside_on, "layers"))
        layout.addWidget(table, 1)
        layout.addStretch(0)
        table.itemSelectionChanged.connect(self._on_selection)

    def enable_inside(self, on: bool = True) -> None:
        """'run 안 보기' 단추 - 고른 run 안의 큰 폴더를 팝업으로 (상세 스캔 탭)."""

        self._inside_on = on
        self.inside_btn.setVisible(on)
        if not on and self.inside_dialog is not None:
            self.inside_dialog.close()

    def inside_open(self) -> bool:
        return self.inside_dialog is not None and self.inside_dialog.isVisible()

    def open_inside(self) -> None:
        """고른 run 하나의 안을 팝업에 - 처음이면 창을 만들고, 열려 있으면 앞으로."""

        row = self._chosen_row()
        if row is not None:
            self._open_inside_at(row)

    def _open_inside_at(self, row: int) -> None:
        if not self._inside_on:
            return
        if self.inside_dialog is None:
            self.inside_dialog = RunInsideDialog(self.inside, self.window())
        dialog = self.inside_dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        if self._chosen_row() != row:
            self.table.selectRow(row)   # 고른 줄과 팝업이 같은 run 이게 - 따라 바뀜(`_on_selection`)이 묻는다
        else:
            self._ask_inside(row)

    def set_health(self, items) -> None:
        """백업 대조 결과 `[health.RunHealth]` - 백업 칸을 채운다 (바뀌었으면 다시 그린다)."""

        health_map = {item.run_path: item for item in (items or ())}
        if health_map == self._health:
            return
        self._health = health_map
        if self._shown is not None:
            self.show_runs(*self._shown)

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in RUN_COLUMN_KEYS])
        self.inside_btn.setText(i18n.t("runs.inside.open"))
        self.inside_btn.setToolTip(i18n.t("runs.inside.open_tip"))
        self.inside.retranslate()
        if self.inside_dialog is not None:
            self.inside_dialog.retranslate()

    # -- 입력 --
    def show_account(self, snapshot, account, accounts=()) -> None:
        """상세 스캔 탭이 부른다 - 고른 계정 하나. `accounts` 는 백업 칸 툴팁이 백업 계정 이름을 찾는 데."""

        self._inputs = (snapshot, account, list(accounts or ()))
        self._redraw()

    def _redraw(self, *_args) -> None:
        if self._inputs is None:
            return
        snapshot, account, _accounts = self._inputs
        entry = entry_for(snapshot, account.account_id if account else None)
        name = account.name if account else ""
        root = account.path if account else ""
        if entry is None:
            self.show_runs([], name)
            return
        self.show_runs([(entry.account_name, root, getattr(entry, "runs", None) or {},
                         getattr(entry, "current_measured_kb", None),
                         getattr(entry, "current_scan_at", None))], entry.account_name)

    def show_runs(self, blocks, name: str) -> None:
        """`blocks` 는 `[(계정 이름, 계정 경로, run_folders 결과, 계정 잰 합계 KB[, 잰 스캔 시각])]`.

        새로고침에서 없다고 본 run(`path_check`)은 '없어짐' 으로 맨 아래, 합계에서는 뺀다.
        잰 스캔 시각이 확인보다 나중이면 스캔이 맞다."""

        self._shown = (blocks, name)

        removed = set()
        for block in blocks:
            account, runs = block[0], block[2]
            measured_at = block[4] if len(block) > 4 else None
            for row in (runs.get("rows") or []):
                if row["note"] != scan_store.RUN_NOTE_GONE and path_check.is_gone(row["path"], measured_at):
                    removed.add((account, row["path"]))
        blocks = [tuple(block[:4]) for block in blocks]

        table = self.table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        self._stem = name
        rows = [(account, root, row) for account, root, runs, _total in blocks
                for row in (runs.get("rows") or [])]
        if not rows:
            self.band.setVisible(False)
            self.caption.setText(i18n.t("runs.none", account=name))
            fit_table(table)
            return

        count = sum(runs.get("count") or 0 for _a, _r, runs, _t in blocks)
        size = sum(runs.get("kb") or 0 for _a, _r, runs, _t in blocks)
        measured = sum(total or 0 for _a, _r, _runs, total in blocks)
        compared = any(runs.get("compared") for _a, _r, runs, _t in blocks)
        new = sum(runs.get("new") or 0 for _a, _r, runs, _t in blocks)
        gone = sum(runs.get("gone") or 0 for _a, _r, runs, _t in blocks)
        change_kb = sum(runs.get("change_kb") or 0 for _a, _r, runs, _t in blocks)
        listed = [item for item in rows if item[2]["note"] != scan_store.RUN_NOTE_GONE]
        live = [item for item in listed if (item[0], item[2]["path"]) not in removed]
        removed_kb = [item[2]["kb"] for item in listed if (item[0], item[2]["path"]) in removed]
        size -= sum(removed_kb)
        grew = sum(1 for _a, _r, row in live
                   if row["prev"] and row["kb"] - row["prev"] > 0
                   and row["kb"] >= row["prev"] * large_files.GROWTH_ALERT_RATIO)
        idle = sum(1 for _a, _r, row in live if self._is_idle(row))

        band = self.band
        band.setVisible(True)
        band.caption.setText(i18n.t("runs.band.title", count=count))
        band.set_value(formatting.format_kb(size))
        parts = []
        if measured:
            parts.append(i18n.t("runs.band.share", pct=f"{size / measured * 100:.0f}"))
        if compared:
            parts.append(i18n.t("runs.band.change", delta=formatting.format_kb_delta(change_kb)))
        band.sub.setText("  ·  ".join(parts))
        self.stack.set_parts(stack_parts([
            (row["kb"], "accent", f"{self._label(root, row)} · "
                                  f"{formatting.format_kb(row['kb'])}")
            for account, root, row in sorted(live, key=lambda item: -item[2]["kb"])
        ]), measured or size)
        # 계정 합계에 안 들어 뺀 run 줄 (`task_runs` - 나눠 잰 폴더의 옛 줄). 몇 개 · 얼마를 뺐는지.
        left_out = {key: sum(runs.get(key) or 0 for _a, _r, runs, _t in blocks)
                    for key in ("outside", "outside_kb", "stale", "stale_kb")}
        band.set_chips([
            (i18n.t(key, count=number), kind, i18n.t(tip) + extra)
            for key, kind, number, tip, extra in (
                ("runs.chip.new", "change_up", new, "runs.chip.new_tip", ""),
                ("runs.chip.grew", "change_up", grew, "runs.chip.grew_tip", ""),
                ("runs.chip.gone", "change_down", gone, "runs.chip.gone_tip", ""),
                ("runs.chip.idle", "stale", idle, "runs.chip.idle_tip", ""),
                ("runs.chip.outside", "stale", left_out["outside"], "runs.chip.outside_tip",
                 f" ({formatting.format_kb(left_out['outside_kb'])})"),
                ("runs.chip.stale", "stale", left_out["stale"], "runs.chip.stale_tip",
                 f" ({formatting.format_kb(left_out['stale_kb'])})"),
            )
            if number
        ] + ([removed_chip(removed_kb)] if removed_kb else []))
        shown = len(listed)
        heading = i18n.t("runs.heading", account=name, count=count)
        if shown < count:
            heading += "  ·  " + i18n.t("runs.heading_cut", shown=shown)
        self.caption.setText(heading + ("" if self._compact
                                        else root_note(blocks[0][1] if blocks else "")))

        biggest = max((row["kb"] for _a, _r, row in live), default=0) or 1
        changes = [abs(scan_store.run_change(row)) for _a, _r, row in live
                   if scan_store.run_change(row) is not None]
        self.cells.scale = max(changes, default=0)
        # 이미 그려진 표를 다시 채우면 칸 폭을 여러 번 다시 잰다 - 채우고 줄 세우는 동안 멈춘다 (`TableHold`).
        with widgets.TableHold(table):
            table.setRowCount(len(rows))
            for index, (account, root, row) in enumerate(rows):
                table.setItem(index, RUN_ACCOUNT, QTableWidgetItem(account))
                self._fill_row(index, root, row, (account, row["path"]) in removed, biggest, compared)
            self.paths.start_owners()
            widgets.sort_rows(table, RUN_SIZE)
        fit_table(table)

    def _fill_row(self, index: int, root: str, row: dict, removed_row: bool, biggest: int, compared: bool) -> None:
        """run 하나 - `removed_row` 는 새로고침이 없다고 본 것."""

        table = self.table
        dash = i18n.t("common.none")
        # 스캔이 없다고 한 것이든 새로고침이 없다고 본 것이든 크기 말고는 비운다.
        gone_row = row["note"] == scan_store.RUN_NOTE_GONE or removed_row
        item = path_actions.path_item(self._label(root, row), row["path"])
        item.setData(widgets.CellDelegate.PATH_ROLE, True)
        item.setToolTip(row["path"])
        table.setItem(index, RUN_NAME, item)

        if removed_row:
            size_item = removed_item(row["path"], row["kb"])
        elif gone_row:
            size_item = widgets.NumericItem(i18n.t("runs.gone"), 0)
            size_item.setData(widgets.CellDelegate.CHIP_ROLE, (size_item.text(), "change_down"))
            size_item.setToolTip(i18n.t("runs.gone_tip",
                                        size=formatting.format_kb(row["prev"] or 0)))
        else:
            size_item = widgets.NumericItem(formatting.format_kb(row["kb"]), row["kb"])
            size_item.setData(widgets.CellDelegate.BAR_ROLE, (row["kb"] / biggest, "accent"))
        table.setItem(index, RUN_SIZE, size_item)

        change = None if removed_row else scan_store.run_change(row)
        if row["note"] == scan_store.RUN_NOTE_NEW and not removed_row:
            change_item = widgets.NumericItem(i18n.t("runs.new"), change)
            change_item.setData(widgets.CellDelegate.CHIP_ROLE, (change_item.text(), "change_up"))
            change_item.setToolTip(i18n.t("runs.new_tip"))
        elif change is None:
            change_item = widgets.NumericItem(dash, None)
            if row["note"] == scan_store.RUN_NOTE_UNKNOWN and compared:
                change_item.setToolTip(i18n.t("runs.unknown_tip"))
        else:
            change_item = widgets.NumericItem(formatting.format_kb_delta(change), change)
            change_item.setData(widgets.CellDelegate.VALUE_ROLE, change)
            if row["prev"] is not None and not gone_row:
                change_item.setToolTip(i18n.t("runs.was", size=formatting.format_kb(row["prev"])))
        table.setItem(index, RUN_CHANGE, change_item)

        files = row.get("files")
        table.setItem(index, RUN_FILES, widgets.NumericItem(
            f"{files:,}" if files is not None and not gone_row else dash,
            files if not gone_row else None))
        table.setItem(index, RUN_TOUCHED, path_actions.age_item(
            row["path"], None if gone_row else row.get("newest"), True))
        table.setItem(index, RUN_BACKUP, self._backup_item(row["path"], gone_row))
        cold, kb = row.get("cold"), row["kb"]
        if cold is not None and kb and not gone_row:
            share = min(100.0, cold / kb * 100)
            cold_item = widgets.NumericItem(f"{share:.0f}%", share)
            cold_item.setData(widgets.CellDelegate.BAR_ROLE, (share / 100, "neutral"))
            cold_item.setToolTip(i18n.t("runs.cold_tip", size=formatting.format_kb(cold),
                                           days=self.cold_days))
        else:
            cold_item = widgets.NumericItem(dash, None)
        table.setItem(index, RUN_COLD, cold_item)
        for column in (RUN_SIZE, RUN_CHANGE, RUN_FILES, RUN_COLD):
            table.item(index, column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def _backup_item(self, path: str, gone: bool) -> QTableWidgetItem:
        """백업 칸 - 대조 상태 알약과 찾은 곳 툴팁. 정렬은 위험한 것이 위로."""

        from .. import health

        found = None if gone else self._health.get(workflow.normalize(path))
        if found is None:
            return widgets.NumericItem(i18n.t("common.none"), None)
        if found.status == health.NO_LINK:
            item = widgets.NumericItem(i18n.t("runs.backup.no_link"), 99)
            item.setToolTip(i18n.t("health.tip.no_link"))
            return item
        rank = health.STATUS_ORDER.index(found.status) if found.status in health.STATUS_ORDER else 99
        chip = i18n.t(f"runs.backup.{found.status}")
        item = widgets.NumericItem(backup_detail(found) or chip, rank)
        item.setData(widgets.CellDelegate.CHIP_ROLE, (chip, BACKUP_CHIPS.get(found.status, "soft")))
        tips = [i18n.t(f"health.tip.{found.status}")]
        if found.mirror_path:
            tips.append(i18n.t("runs.backup.tip", account=found.mirror_account_id and self._account_name(
                found.mirror_account_id) or "-", path=found.mirror_path))
        if found.missing_items:
            tips.append(i18n.t("runs.backup.missing_tip", names=", ".join(found.missing_items[:8])))
        item.setToolTip("\n".join(tips))
        return item

    def _account_name(self, account_id: str) -> str:
        accounts = self._inputs[2] if self._inputs else []
        return next((item.name for item in accounts if item.account_id == account_id), account_id)

    def _chosen_row(self) -> Optional[int]:
        """고른 run 이 하나면 그 줄 (여럿이거나 없으면 None)."""

        rows = {index.row() for index in self.table.selectedIndexes()}
        if len(rows) != 1:
            return None
        row = rows.pop()
        return row if self.paths.path_at(row) else None

    def _on_selection(self) -> None:
        """run 을 골랐다 - 단추를 켜고, 팝업이 열려 있으면 그 run 으로 바꾼다."""

        if not self._inside_on:
            return
        row = self._chosen_row()
        self.inside_btn.setEnabled(row is not None)
        if row is not None and self.inside_open():
            self._ask_inside(row)

    def _ask_inside(self, row: int) -> None:
        """상세 스캔 탭이 그 run 안을 읽게 알린다."""

        name = self.table.item(row, RUN_NAME)
        size = self.table.item(row, RUN_SIZE)
        path = self.paths.path_at(row)
        if not path or name is None:
            return
        self.run_selected.emit(path, name.text(), int(getattr(size, "_value", None) or 0))

    @staticmethod
    def _label(root: str, row: dict) -> str:
        """`과제 … 단계 / 00_run_x` (`workflow.display_label`)."""

        return workflow.display_label(row["path"], root) if root else workflow.basename(row["path"])

    @staticmethod
    def _is_idle(row: dict) -> bool:
        """그 아래 가장 새 파일도 `people.OLD_DAYS` 보다 오래됐나 - 끝난 run 일 가능성이 크다."""

        newest = row.get("newest")
        if not newest:
            return False
        return people.Spot(people.KIND_DIR, row["path"], "", 0, newest).is_old()
