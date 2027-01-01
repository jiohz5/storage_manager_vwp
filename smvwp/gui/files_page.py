"""상세 스캔 > 큰 파일 · 큰 폴더 - 고른 계정에서 파일 하나가 큰 것, 바로 든 파일의 합이 큰 폴더."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Optional

from ..qt.QtCore import Qt
from ..qt.QtGui import QColor
from ..qt.QtWidgets import QHeaderView, QWidget

from .. import formatting, i18n, large_files, path_check, tiers
from . import path_actions, theme, visuals, widgets
from .shell import Segmented
from .page_parts import (
    entry_for, fit_table, page_box, page_caption, page_table, removed_chip, removed_item, root_note,
    stack_parts,
)

# 가장 큰 파일 표. 디렉터리 합계만 보면 "파일 하나가 유난히 크다"를 놓친다 -
# 300GB 짜리 디렉터리가 고른 파일 3천 개인지 한 파일이 280GB 인지 구분되지
# 않기 때문이다.
LARGE_COLUMN_KEYS = [
    "large.col.path",
    "large.col.size",
    "large.col.share",
    "large.col.change",
    "paths.col.owner",
    "paths.col.age",
]
(LARGE_PATH, LARGE_SIZE, LARGE_SHARE, LARGE_CHANGE, LARGE_OWNER, LARGE_AGE) = range(6)
# run 으로 묶어 볼 때 (`LargeFilesPage.mode`) 바뀌는 칸 머리 - 경로 칸은 run · 폴더, 증감 칸은 파일 수.
LARGE_GROUP_KEYS = {LARGE_PATH: "large.col.group", LARGE_CHANGE: "large.col.files"}
LARGE_MODES = ("files", "runs")

# 화면에 띄우는 줄 수. 반쪽 폭을 나눠 쓸 때는 12 줄로 묶었는데, 탭을 통째로
# 쓰게 된 뒤로는 묶을 까닭이 없다. 저장소가 계정마다 20 개쯤 남기므로 사실상
# 전부 보인다.
LARGE_ROWS_SHOWN = 300

# 큰 폴더 - 바로 든 파일(하위 폴더 제외)의 합이 큰 폴더.
DIR_COLUMN_KEYS = [
    "dirs.col.path",
    "dirs.col.size",
    "dirs.col.files",
    "dirs.col.avg",
    "large.col.share",
    "large.col.change",
    "paths.col.owner",
    "paths.col.age",
]
(DIR_PATH, DIR_SIZE, DIR_FILES, DIR_AVG, DIR_SHARE, DIR_CHANGE, DIR_OWNER, DIR_AGE) = range(8)
# 이보다 파일이 많이 든 폴더는 알약으로 센다 ("파일 1만 개 넘는 폴더 N").
MANY_FILES = 10000


def mark_large_file_row(table, row: int, item, path_column: int,
                        share_column: int, change_column: int) -> None:
    """눈에 띄는 큰 파일은 **까닭이 된 칸**을 칠한다 (경로 칸은 눈이 가게 함께).

    예전에는 줄 전체를 칠하고 설명에 "주황색은 계정 안에서 혼자 두드러지는 파일" 이라고
    썼는데, 실제로는 지난 스캔보다 크게 늘었거나 목록에 없던 파일도 같은 색이었다.
    칸을 칠하면 무엇 때문인지가 색만으로 보인다."""

    if not item.is_notable:
        return
    color = QColor(theme.tier_text(tiers.WARN))
    cells = [path_column]
    if item.dominates_account:
        cells.append(share_column)
    if item.grew_sharply or item.is_new_to_the_list:
        cells.append(change_column)
    for column in cells:
        cell = table.item(row, column)
        if cell is not None:
            cell.setForeground(color)


def large_file_reasons(item) -> list:
    """왜 눈에 띄는지 - 사람 말로 (툴팁)."""

    return [
        i18n.t(
            key,
            pct=f"{item.share_pct:.0f}" if item.share_pct else "-",
            ratio=f"{item.size_kb / item.previous_kb:.1f}" if item.previous_kb else "-",
        )
        for key in item.reasons()
    ]


def large_files_legend() -> str:
    return i18n.t(
        "large.legend",
        share=f"{large_files.SHARE_ALERT_PCT:g}", ratio=f"{large_files.GROWTH_ALERT_RATIO:g}",
    )


class LargeFilesPage(QWidget):
    """가장 큰 파일 표.

    디렉터리 합계만 보면 300GB 짜리가 고른 파일 3천 개인지 한 파일이
    280GB 인지 구분되지 않는다. 후자는 사람이 바로 손댈 수 있는 것이라
    따로 보여 줄 값어치가 있다."""

    def __init__(self, parent=None, compact: bool = False):
        super().__init__(parent)
        self._compact = compact
        layout = page_box(self)
        # 큰 파일들이 계정에서 얼마를 차지하나 - 큰 값과 쌓은 막대, 까닭별 알약.
        self.stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.stack)
        layout.addWidget(self.band)
        self.caption = page_caption()
        self.caption.setToolTip(i18n.t("large.tip"))
        layout.addWidget(self.caption)

        table = page_table(len(LARGE_COLUMN_KEYS))
        header = table.horizontalHeader()
        header.setSectionResizeMode(LARGE_PATH, QHeaderView.Stretch)
        # 크기·비중 칸에는 막대가, 증감 칸에는 증감 막대나 알약이 들어간다 - 내용 폭에
        # 맞추면 막대가 글자 밑에 숨는다.
        widths = ((LARGE_SIZE, 140), (LARGE_SHARE, 120), (LARGE_CHANGE, 140)) if compact else             ((LARGE_SIZE, 170), (LARGE_SHARE, 150), (LARGE_CHANGE, 170))
        for column, width in widths:
            header.setSectionResizeMode(column, QHeaderView.Interactive)
            table.setColumnWidth(column, width)
        header.setSectionResizeMode(LARGE_OWNER, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(LARGE_AGE, QHeaderView.ResizeToContents)
        self.cells = widgets.ChangeBarDelegate(table)
        table.setItemDelegate(self.cells)
        # 칸마다 오름 · 내림차순 (2026-12-16 사용자 "큰 파일 · 큰 폴더 · run 폴더별에서 칸마다 정리") -
        # 처음은 큰 순, 사람이 머리를 눌러 바꾼 정렬은 다시 채워도 그대로 (`show_files`).
        header.setSortIndicator(LARGE_SIZE, Qt.DescendingOrder)
        header.setSortIndicatorShown(True)
        table.setSortingEnabled(True)
        self.table = table
        self._account_name = ""
        # 두 번 누르면 그 파일이 든 폴더에서 터미널, 주인 칸, 목록 복사·저장.
        self.paths = path_actions.PathTable(
            table, LARGE_PATH, LARGE_OWNER, title=self.caption.text,
            file_stem=lambda: f"smvwp_{self._account_name}_large", size_column=LARGE_SIZE,
            age_column=LARGE_AGE)
        at = layout.indexOf(self.caption)
        layout.removeWidget(self.caption)
        bar = self.paths.bar(self.caption)
        # 파일 하나씩 / run 으로 묶기 (2026-12-21) - 상위 열다섯 가운데 열둘이 같은 모델의 run 셋에서
        # 나오곤 한다. 정리 부탁은 run 단위라 run 한 줄(합계 · 파일 수)이 실제 일에 맞다.
        self.mode = Segmented([(key, i18n.t(f"large.mode.{key}")) for key in LARGE_MODES])
        self.mode.setToolTip(i18n.t("large.mode.tip"))
        self.mode.chosen.connect(self._on_mode)
        bar.insertWidget(1, self.mode)
        layout.insertLayout(at, bar)
        layout.addWidget(table, 1)
        layout.addStretch(0)
        # run 줄에서 - 그 run 의 파일만 (파일 보기로 돌아가 찾기 칸에 그 run).
        self.paths.menu_actions.append((lambda: i18n.t("large.menu.run_files"), self.show_run_files,
                                        lambda _row: self.mode.current() == "runs", "list"))
        # 마지막으로 그린 것 - 묶기를 바꾸면 그대로 다시 그린다 (`show_files` 의 인자).
        self._shown: Optional[tuple] = None

    def retranslate(self) -> None:
        runs = self.mode.current() == "runs"
        self.table.setHorizontalHeaderLabels(
            [i18n.t(LARGE_GROUP_KEYS.get(column, key) if runs else key)
             for column, key in enumerate(LARGE_COLUMN_KEYS)]
        )
        for key in LARGE_MODES:
            self.mode.set_text(key, i18n.t(f"large.mode.{key}"))

    def _on_mode(self, _key: str) -> None:
        self.retranslate()
        if self._shown is not None:
            self.show_files(*self._shown)

    def show_run_files(self, row: int) -> None:
        """run 줄 하나 -> 파일 보기로 돌아가 그 run 의 파일만 (찾기 칸에 그 run 경로)."""

        path = self.paths.path_at(row)
        if not path or self._shown is None:
            return
        root = self._shown[2]
        words = (formatting.relative_path(path, root) or path).rstrip("/") + "/"
        self.mode.set_current("files")
        self._on_mode("files")
        if self.paths.filter_edit is not None:
            self.paths.filter_edit.setText(words)
        self.paths.set_filter(words)

    def show_account(self, snapshot, account: Optional[object]) -> None:
        table = self.table
        table.setRowCount(0)
        fit_table(table)
        self.band.setVisible(False)
        entry = entry_for(snapshot, account.account_id if account else None)
        if entry is None:
            self.caption.setText(i18n.t("large.no_scan"))
            return

        # 비중은 그 파일들을 잰 바퀴(끝난 것)의 합계로 나눈다. `measured_kb` 는
        # 하는 중인 바퀴의 '지금까지 잰 양'이라 그것으로 나누면 비중이 부푼다.
        files = large_files.build(entry.large_files, entry.current_measured_kb)
        self.show_files(files, entry.account_name, account.path if account else "",
                        entry.current_measured_kb,
                        measured_at=getattr(entry, "current_scan_at", None))

    def show_files(self, files, account_name: str, root: str, total_kb, limit: int = 0,
                   measured_at=None) -> None:
        """이미 만든 큰 파일 줄(`large_files.build`)을 그린다. 계정 상세 창도 이것을 쓴다 -
        같은 표가 두 벌이면 한쪽만 고쳐지고(실제로 그랬다), 그림도 한쪽에만 붙는다.

        새로고침에서 없다고 본 파일(`path_check`)은 '없어짐' 으로 맨 아래에 두고 합계에서 뺀다.
        `measured_at` 은 이 줄들을 잰 스캔 시각 - 확인보다 나중에 쟀으면 스캔이 맞다."""

        table = self.table
        self._shown = (files, account_name, root, total_kb, limit, measured_at)
        # 채우는 동안은 정렬을 끈다 - 줄마다 다시 정렬하면 칸이 엉뚱한 줄에 꽂힌다.
        table.setSortingEnabled(False)
        table.setRowCount(0)
        fit_table(table)
        self.band.setVisible(False)
        if not files:
            self.caption.setText(i18n.t("large.none", account=account_name))
            table.setSortingEnabled(True)
            return

        self._account_name = account_name
        listed = files[:limit or LARGE_ROWS_SHOWN]
        removed = [item for item in listed if path_check.is_gone(item.path, measured_at)]
        live = [item for item in listed if item not in removed]
        shown = live + removed
        entry = SimpleNamespace(current_measured_kb=total_kb)
        if self.mode.current() == "runs":
            self._show_groups(live, removed, account_name, root, total_kb)
            return
        notable = sum(1 for item in live if item.is_notable)
        heading = i18n.t("large.heading", account=account_name, count=len(shown))
        if notable:
            heading += i18n.t("large.heading_notable", notable=notable)
        # 범례 문장("주황 칸이 눈에 띈 까닭입니다 - ...")은 요약 띠의 알약 툴팁으로 갔다.
        self.caption.setText(heading + ("" if self._compact else root_note(root)))
        self._show_band(entry, live, root, removed)
        table.setRowCount(len(shown))
        dash = i18n.t("common.none")
        biggest = max((item.size_kb for item in live), default=0) or 1
        share_scale = max(
            [large_files.SHARE_ALERT_PCT * 2] + [item.share_pct or 0 for item in live]
        )
        self.cells.scale = max((abs(item.delta_kb or 0) for item in live if item.compared), default=0)
        for row, item in enumerate(shown):
            if item in removed:
                self._removed_row(row, item, root)
                continue
            path_item = path_actions.path_item(
                formatting.relative_path(item.path, root), item.path, is_file=True)
            reasons = large_file_reasons(item)
            # 줄여 보여 준 경로는 전체를 툴팁에 둔다 - 사람이 그 경로로 가야 한다.
            tip = reasons + ([item.path] if path_item.text() != item.path else [])
            if tip:
                path_item.setToolTip("\n".join(tip))
            # 폴더는 흐리게, 파일 이름은 굵게 - 경로 전체가 같은 회색 글이면 어느
            # 파일인지 끝까지 읽어야 안다.
            path_item.setData(widgets.CellDelegate.PATH_ROLE, True)
            table.setItem(row, LARGE_PATH, path_item)

            size_item = widgets.NumericItem(formatting.format_kb(item.size_kb), item.size_kb)
            size_item.setData(widgets.CellDelegate.BAR_ROLE, (item.size_kb / biggest, "accent"))
            table.setItem(row, LARGE_SIZE, size_item)

            share = item.share_pct
            share_item = widgets.NumericItem(
                f"{share:.1f}%" if share is not None else dash, share or 0
            )
            if share is not None:
                # 기준(5%)의 두 배가 칸 끝이다 - 기준을 넘은 파일은 막대가 반을 넘는다.
                share_item.setData(widgets.CellDelegate.BAR_ROLE, (
                    share / share_scale, "attention" if item.dominates_account else "neutral",
                ))
            table.setItem(row, LARGE_SHARE, share_item)

            if item.previous_kb is None:
                # 새로 오른 파일은 크기 전부가 늘어난 몫으로 줄 선다 (못 견준 것은 맨 아래).
                change_item = widgets.NumericItem(formatting.format_large_file_change(item),
                                                  item.size_kb if item.is_new_to_the_list else None)
                if item.is_new_to_the_list:
                    change_item.setData(
                        widgets.CellDelegate.CHIP_ROLE, (change_item.text(), "change_up")
                    )
            else:
                change_item = widgets.NumericItem(
                    formatting.format_large_file_change(item), item.delta_kb
                )
                change_item.setData(widgets.CellDelegate.VALUE_ROLE, item.delta_kb)
            table.setItem(row, LARGE_CHANGE, change_item)
            for column in (LARGE_SIZE, LARGE_SHARE, LARGE_CHANGE):
                table.item(row, column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

            # 눈에 띄는 것만, 그 까닭이 된 칸에 색을 준다. 전부 칠하면 아무것도
            # 강조되지 않는다.
            mark_large_file_row(table, row, item, LARGE_PATH, LARGE_SHARE, LARGE_CHANGE)
        table.setSortingEnabled(True)   # 지금 고른 칸 · 차례로 다시 줄 세운다
        self.paths.start_owners()
        path_actions.fit_text_column(table, LARGE_SIZE, widgets.CellDelegate.BAR_MIN + 10)
        path_actions.fit_text_column(table, LARGE_SHARE, widgets.CellDelegate.BAR_MIN + 10)
        path_actions.fit_text_column(table, LARGE_CHANGE)
        fit_table(table)

    def _show_groups(self, live, removed, account_name: str, root: str, total_kb) -> None:
        """run 으로 묶기 - run (없으면 든 폴더) 하나가 한 줄: 합계 · 계정 비중 · 파일 수 · 주인.

        없어진 파일은 묶음에서 뺀다 (요약 띠의 '없어짐' 알약에 남는다). 두 번 누르면 run 폴더에서
        터미널, 줄 끝 · 오른쪽 단추의 '이 run 의 파일만' 으로 파일 보기로 돌아간다."""

        table = self.table
        groups = large_files.by_run(live, root, total_kb)
        self.caption.setText(
            i18n.t("large.group.heading", account=account_name, files=len(live), count=len(groups))
            + ("" if self._compact else root_note(root)))
        self._show_band(SimpleNamespace(current_measured_kb=total_kb), live, root, removed)
        self.cells.scale = 0
        table.setRowCount(len(groups))
        dash = i18n.t("common.none")
        biggest = max((group.size_kb for group in groups), default=0) or 1
        share_scale = max([large_files.SHARE_ALERT_PCT * 2] + [group.share_pct or 0 for group in groups])
        for row, group in enumerate(groups):
            path_item = path_actions.path_item(formatting.relative_path(group.path, root) or group.path, group.path)
            path_item.setData(widgets.CellDelegate.PATH_ROLE, True)
            path_item.setData(widgets.CellDelegate.CHIP_ROLE, (
                i18n.t("large.group.run" if group.is_run else "large.group.dir"), "done" if group.is_run else "soft"))
            path_item.setToolTip(i18n.t(
                "large.group.tip", count=group.files,
                name=formatting.relative_path(group.biggest, group.path)) + "\n" + group.path)
            table.setItem(row, LARGE_PATH, path_item)
            size_item = widgets.NumericItem(formatting.format_kb(group.size_kb), group.size_kb)
            size_item.setData(widgets.CellDelegate.BAR_ROLE, (group.size_kb / biggest, "accent"))
            table.setItem(row, LARGE_SIZE, size_item)
            share = group.share_pct
            share_item = widgets.NumericItem(f"{share:.1f}%" if share is not None else dash, share or 0)
            if share is not None:
                share_item.setData(widgets.CellDelegate.BAR_ROLE, (
                    share / share_scale, "attention" if share >= large_files.SHARE_ALERT_PCT else "neutral"))
            table.setItem(row, LARGE_SHARE, share_item)
            count_item = widgets.NumericItem(i18n.t("large.group.files", count=group.files), group.files)
            if group.new_files:
                count_item.setData(widgets.CellDelegate.CHIP_ROLE, (
                    i18n.t("large.group.new", count=group.new_files), "change_up"))
            table.setItem(row, LARGE_CHANGE, count_item)
            for column in (LARGE_SIZE, LARGE_SHARE, LARGE_CHANGE):
                table.item(row, column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        table.setSortingEnabled(True)
        self.paths.start_owners()
        path_actions.fit_text_column(table, LARGE_SIZE, widgets.CellDelegate.BAR_MIN + 10)
        path_actions.fit_text_column(table, LARGE_SHARE, widgets.CellDelegate.BAR_MIN + 10)
        path_actions.fit_text_column(table, LARGE_CHANGE)
        fit_table(table)

    def _removed_row(self, row: int, item, root: str) -> None:
        """새로고침에서 없다고 본 파일 - 경로는 그대로, 크기 칸은 '없어짐', 나머지는 비운다."""

        table = self.table
        dash = i18n.t("common.none")
        path_item = path_actions.path_item(
            formatting.relative_path(item.path, root), item.path, is_file=True)
        path_item.setData(widgets.CellDelegate.PATH_ROLE, True)
        path_item.setToolTip(item.path)
        table.setItem(row, LARGE_PATH, path_item)
        table.setItem(row, LARGE_SIZE, removed_item(item.path, item.size_kb))
        table.setItem(row, LARGE_SHARE, widgets.NumericItem(dash, None))
        table.setItem(row, LARGE_CHANGE, widgets.NumericItem(dash, None))
        for column in (LARGE_SIZE, LARGE_SHARE, LARGE_CHANGE):
            table.item(row, column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def _show_band(self, entry, shown, root: str, removed=()) -> None:
        """요약 띠 - 큰 파일들이 계정에서 차지하는 몫과 까닭별 알약. `shown` 은 아직 있는 것,
        `removed` 는 새로고침에서 없어진 것 (합계에서 빠지고 알약 하나로 남는다)."""

        band = self.band
        total = entry.current_measured_kb
        summed = sum(item.size_kb for item in shown)
        band.setVisible(True)
        band.caption.setText(i18n.t("large.band.title", count=len(shown)))
        if total:
            band.set_value(f"{summed / total * 100:.1f}%")
            band.sub.setText(i18n.t(
                "large.band.of", sum=formatting.format_kb(summed), total=formatting.format_kb(total),
            ))
        else:
            band.set_value(formatting.format_kb(summed))
            band.sub.setText("")
        self.stack.set_parts(stack_parts([
            (
                item.size_kb, "attention" if item.is_notable else "accent",
                i18n.t(
                    "large.share_tip", path=formatting.relative_path(item.path, root),
                    size=formatting.format_kb(item.size_kb),
                    pct=f"{item.share_pct:.1f}" if item.share_pct is not None else "-",
                ),
            )
            for item in shown
        ]), total)
        legend = large_files_legend()
        counts = (
            ("large.chip.dominant", "tier_alert", sum(1 for item in shown if item.dominates_account)),
            ("large.chip.grew", "change_up", sum(1 for item in shown if item.grew_sharply)),
            ("large.chip.new", "change_up", sum(1 for item in shown if item.is_new_to_the_list)),
        )
        chips = [(i18n.t(key, count=count), kind, legend) for key, kind, count in counts if count]
        if removed:
            chips.append(removed_chip(item.size_kb for item in removed))
        band.set_chips(chips)


class LargeDirsPage(QWidget):
    """바로 든 파일이 많은 폴더 - 깊이와 상관없이, 큰 것부터.

    큰 파일 표는 파일 하나하나가 커야 잡힌다. 100MB 짜리 수백 개나 작은 파일 수만 개가
    한 폴더에 모이면 수백 GB 인데 어느 목록에도 안 든다. 순회가 폴더마다 '바로 든 파일'
    의 합을 세므로 그 큰 것을 모았다 (`walker.LARGEST_DIRS_KEPT`). 하위 폴더까지 합친
    크기와 구조는 '폴더 펼쳐 보기' (트리)가 보여 준다."""

    def __init__(self, parent=None, compact: bool = False):
        super().__init__(parent)
        self._compact = compact
        layout = page_box(self)
        self.stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.stack)
        self.band.setVisible(False)
        layout.addWidget(self.band)
        self.caption = page_caption()
        self.caption.setToolTip(i18n.t("dirs.tip"))
        layout.addWidget(self.caption)

        table = page_table(len(DIR_COLUMN_KEYS))
        header = table.horizontalHeader()
        header.setSectionResizeMode(DIR_PATH, QHeaderView.Stretch)
        for column, width in ((DIR_SIZE, 160), (DIR_SHARE, 130), (DIR_CHANGE, 150)):
            header.setSectionResizeMode(column, QHeaderView.Interactive)
            table.setColumnWidth(column, width)
        for column in (DIR_FILES, DIR_AVG, DIR_OWNER, DIR_AGE):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.cells = widgets.ChangeBarDelegate(table)
        table.setItemDelegate(self.cells)
        table.setSortingEnabled(True)
        self.table = table
        self._account_name = ""
        self.paths = path_actions.PathTable(
            table, DIR_PATH, DIR_OWNER, title=self.caption.text,
            file_stem=lambda: f"smvwp_{self._account_name}_dirs", size_column=DIR_SIZE,
            age_column=DIR_AGE)
        at = layout.indexOf(self.caption)
        layout.removeWidget(self.caption)
        layout.insertLayout(at, self.paths.bar(self.caption))
        layout.addWidget(table, 1)
        layout.addStretch(0)

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in DIR_COLUMN_KEYS])

    def show_account(self, snapshot, account) -> None:
        entry = entry_for(snapshot, account.account_id if account else None)
        if entry is None:
            self.show_dirs([], account.name if account else "", "", None)
            return
        self.show_dirs(list(getattr(entry, "large_dirs", None) or []), entry.account_name,
                       account.path if account else "", entry.current_measured_kb,
                       measured_at=getattr(entry, "current_scan_at", None))

    def show_dirs(self, rows, account_name: str, root: str, total_kb, measured_at=None) -> None:
        """`rows` 는 `[경로, KB, 파일 수, 이전 KB, 견줬나]` (`scan_store.large_dir_changes`).

        새로고침에서 없다고 본 폴더는 '없어짐' 으로 맨 아래, 합계에서는 뺀다 (`path_check`)."""

        table = self.table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        self._account_name = account_name
        if not rows:
            self.band.setVisible(False)
            self.caption.setText(i18n.t("dirs.none", account=account_name))
            fit_table(table)
            return
        rows = sorted(rows, key=lambda row: -row[1])
        removed = {row[0] for row in rows if path_check.is_gone(row[0], measured_at)}
        live = [row for row in rows if row[0] not in removed]
        summed = sum(row[1] for row in live)
        total = total_kb or 0
        band = self.band
        band.setVisible(True)
        band.caption.setText(i18n.t("dirs.band.title", count=len(rows)))
        if total:
            band.set_value(f"{summed / total * 100:.1f}%")
            band.sub.setText(i18n.t("large.band.of", sum=formatting.format_kb(summed),
                                    total=formatting.format_kb(total)))
        else:
            band.set_value(formatting.format_kb(summed))
            band.sub.setText("")
        self.stack.set_parts(stack_parts([
            (row[1], "accent",
             f"{formatting.relative_path(row[0], root)} · {formatting.format_kb(row[1])}")
            for row in live
        ]), total or summed)
        many = sum(1 for row in live if row[2] >= MANY_FILES)
        grew = sum(1 for row in live if row[3] is not None and row[1] - row[3] > 0
                   and row[1] >= row[3] * large_files.GROWTH_ALERT_RATIO)
        chips = [
            (i18n.t(key, count=count), kind, i18n.t("dirs.tip"))
            for key, kind, count in (("dirs.chip.many", "soft", many), ("dirs.chip.grew", "change_up", grew))
            if count
        ]
        if removed:
            chips.append(removed_chip(row[1] for row in rows if row[0] in removed))
        band.set_chips(chips)
        self.caption.setText(i18n.t("dirs.heading", account=account_name, count=len(rows))
                             + ("" if self._compact else root_note(root)))

        biggest = max((row[1] for row in live), default=0) or 1
        changes = [abs(row[1] - row[3]) for row in live if row[3] is not None]
        self.cells.scale = max(changes, default=0)
        dash = i18n.t("common.none")
        table.setRowCount(len(rows))
        for index, (path, size_kb, count, previous, compared) in enumerate(rows):
            item = path_actions.path_item(formatting.relative_path(path, root), path)
            item.setData(widgets.CellDelegate.PATH_ROLE, True)
            if item.text() != path:
                item.setToolTip(path)
            table.setItem(index, DIR_PATH, item)
            if path in removed:
                table.setItem(index, DIR_SIZE, removed_item(path, size_kb))
                for column in (DIR_FILES, DIR_AVG, DIR_SHARE, DIR_CHANGE):
                    table.setItem(index, column, widgets.NumericItem(dash, None))
                for column in (DIR_SIZE, DIR_FILES, DIR_AVG, DIR_SHARE, DIR_CHANGE):
                    table.item(index, column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                continue
            size = widgets.NumericItem(formatting.format_kb(size_kb), size_kb)
            size.setData(widgets.CellDelegate.BAR_ROLE, (size_kb / biggest, "accent"))
            table.setItem(index, DIR_SIZE, size)
            table.setItem(index, DIR_FILES, widgets.NumericItem(f"{count:,}", count))
            average = size_kb // count if count else 0
            table.setItem(index, DIR_AVG, widgets.NumericItem(
                formatting.format_kb(average) if count else dash, average))
            share = size_kb / total * 100 if total else None
            share_item = widgets.NumericItem(f"{share:.1f}%" if share is not None else dash, share or 0)
            if share is not None:
                share_item.setData(widgets.CellDelegate.BAR_ROLE, (min(1.0, share / 10), "neutral"))
            table.setItem(index, DIR_SHARE, share_item)
            if previous is None:
                # 새 폴더는 크기 전부가 늘어난 몫으로 줄 선다 (못 견준 것은 맨 아래).
                change = widgets.NumericItem(i18n.t("dirs.new") if compared else dash,
                                             size_kb if compared else None)
                if compared:
                    change.setData(widgets.CellDelegate.CHIP_ROLE, (change.text(), "change_up"))
            else:
                delta = size_kb - previous
                change = widgets.NumericItem(formatting.format_kb_delta(delta), delta)
                change.setData(widgets.CellDelegate.VALUE_ROLE, delta)
            table.setItem(index, DIR_CHANGE, change)
            for column in (DIR_SIZE, DIR_FILES, DIR_AVG, DIR_SHARE, DIR_CHANGE):
                table.item(index, column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.paths.start_owners()
        path_actions.fit_text_column(table, DIR_SIZE, widgets.CellDelegate.BAR_MIN + 10)
        path_actions.fit_text_column(table, DIR_SHARE, widgets.CellDelegate.BAR_MIN + 10)
        path_actions.fit_text_column(table, DIR_CHANGE)
        widgets.sort_rows(table, DIR_SIZE)
        fit_table(table)
