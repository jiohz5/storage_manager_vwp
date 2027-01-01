"""상세 스캔 > 용량 변화 - 고른 계정에서 지난 스캔보다 늘고 준 경로.

줄 하나의 칸을 만드는 것(`growth_delta_item` · `growth_focus_item` · `trend_item`)은 계정 한눈에 창도 쓴다."""

from __future__ import annotations

from typing import Optional

from ..qt.QtCore import Qt
from ..qt.QtGui import QColor
from ..qt.QtWidgets import QHeaderView, QTableWidgetItem, QWidget

from .. import formatting, i18n, scan_digest, scan_store
from . import path_actions, theme, visuals, widgets
from .page_parts import (
    entry_for, fit_table, missing_chips, page_box, page_caption, page_table, root_note, root_path_item,
    scan_failure_text, share_size_item,
)

# 주인 칸은 맨 끝 - 앞 칸 번호를 바꾸지 않는다. 화면을 그릴 때 stat 해서 채운다
# (`path_actions`) - 공용 계정이라 누구에게 말할지 알아야 손을 쓴다.
GROWTH_COLUMN_KEYS = ["scan.col.path", "scan.col.current_size", "scan.col.delta",
                      "scan.col.trend", "scan.col.focus", "paths.col.owner"]
(GROWTH_PATH, GROWTH_SIZE, GROWTH_DELTA, GROWTH_TREND, GROWTH_FOCUS,
 GROWTH_OWNER) = range(6)


def growth_change(row) -> Optional[int]:
    """그 줄의 증감 (KB). 새 경로는 크기 전체, 지난번에 못 잰 곳은 None (모른다)."""

    return scan_digest.folder_change(row)


def growth_delta_item(row) -> QTableWidgetItem:
    """증감 칸 - 글자, 정렬 값, 막대 값, 색, 툴팁.

    늘어난 것은 청록, 줄어든 것은 회청 (`theme.CHANGE_*` - 위험 색이 아니다). 지난번에 못 잰
    곳은 '지난번 못 잼' - 크기 전체를 증가로 치면 없던 급증이 생긴다. 지난번에
    나눠 잰 곳은 조각의 합과 견준 것이라 그렇다고 툴팁에 적는다."""

    row = dict(row)
    note = row.get("previous_note")
    change = growth_change(row)
    if note == scan_store.PREVIOUS_UNMEASURED:
        # 정렬은 '변화 0' 으로 - 값 없음(None)으로 두면 내림차순에서 맨 위로 뜬다.
        item = widgets.NumericItem(i18n.t("growth.unmeasured"), 0)
        item.setToolTip(i18n.t("growth.unmeasured_tip"))
        item.setForeground(QColor(theme.TEXT_MUTED))
        item.setData(widgets.CellDelegate.CHIP_ROLE, (item.text(), "soft"))
    else:
        text = (
            i18n.t("scan.new_path") if row["previous_kb"] is None
            else formatting.format_kb_delta(change)
        )
        item = widgets.NumericItem(text, change)
        item.setData(widgets.ChangeBarDelegate.VALUE_ROLE, change)
        if note == scan_store.PREVIOUS_PIECED:
            item.setToolTip(i18n.t("tree.note.previous_pieced"))
        if change > 0:
            item.setForeground(QColor(theme.CHANGE_UP))
        elif change < 0:
            item.setForeground(QColor(theme.CHANGE_DOWN))
        else:
            item.setForeground(QColor(theme.TEXT_MUTED))
    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return item


def growth_focus_item(row) -> QTableWidgetItem:
    """'가장 많이 변한 곳' 칸 - 그 줄의 변화가 안쪽 어디에 몰렸나.

    야간 스캔이 요약을 남길 때 따라 내려가 둔 것이다 (`scan_store.change_focus`).
    요약 없이 창이 스스로 읽었으면 비어 있다. 변화가 한 곳으로 모이지 않았으면
    '여러 곳에 고르게' - 아무 데나 지목하면 틀린 안내가 된다. 하위 폴더가 아니라
    폴더에 직접 있는 파일이 변했으면 그렇다고 쓴다."""

    row = dict(row)
    item = QTableWidgetItem("")
    focus = row.get("focus")
    if not focus:
        return item
    change = growth_change(row)
    note = focus.get("note")
    if note == scan_store.FOCUS_SPREAD:
        item.setText(i18n.t("growth.focus.spread"))
        item.setForeground(QColor(theme.TEXT_MUTED))
        item.setData(widgets.CellDelegate.CHIP_ROLE, (item.text(), "soft"))
        return item
    where = formatting.relative_path(focus["path"], row["path"])
    if focus["path"].rstrip("/") == row["path"].rstrip("/"):
        where = ""
    delta = formatting.format_kb_delta(focus["delta_kb"])
    key = {
        scan_store.FOCUS_NEW: "growth.focus.new",
        scan_store.FOCUS_GONE: "growth.focus.gone",
        scan_store.FOCUS_FILES: "growth.focus.files_in" if where else "growth.focus.files",
    }.get(note, "growth.focus")
    sentence = i18n.t(key, where=where, delta=delta)
    # 새 폴더·없어짐·직접 있는 파일은 알약으로 세우고 칸의 글은 '어디 · 얼마' 만 둔다 -
    # 괄호 속 말로 두면 줄마다 읽어야 무슨 일인지 안다. 문장 전체는 툴팁에 있다.
    chip = {
        scan_store.FOCUS_NEW: ("growth.chip.new", "change_up"),
        scan_store.FOCUS_GONE: ("growth.chip.gone", "change_down"),
        scan_store.FOCUS_FILES: ("growth.chip.files", "soft"),
    }.get(note)
    if chip is not None:
        item.setData(widgets.CellDelegate.CHIP_ROLE, (i18n.t(chip[0]), chip[1]))
        item.setText(i18n.t("growth.focus.short", where=where, delta=delta).strip() if where else delta)
    else:
        item.setText(sentence)
    tip = [sentence, focus["path"]]
    if change:
        tip.append(i18n.t(
            "growth.focus.tip", total=formatting.format_kb_delta(change), delta=delta,
            pct=f"{focus['delta_kb'] / change * 100:.0f}",
        ))
    item.setToolTip("\n".join(tip))
    return item


def trend_item(points) -> QTableWidgetItem:
    """'추세' 칸 - 그 폴더의 바퀴마다 크기 `[(끝낸 때, KB), ...]` 를 작은 선으로.

    둘 넘게 있어야 선이다. 툴팁은 처음과 지금 (`2025-11-02 3.1 TB → 2026-11-08 7.9 TB`).
    정렬은 처음 대비 늘어난 양으로."""

    points = list(points or [])
    if len(points) < 2:
        return widgets.NumericItem("", None)
    (first_at, first_kb), (last_at, last_kb) = points[0], points[-1]
    item = widgets.NumericItem("", last_kb - first_kb)
    item.setData(widgets.CellDelegate.SPARK_ROLE, [kb for _at, kb in points])
    item.setToolTip(i18n.t(
        "scan.trend_tip", first=formatting.local_date_text(first_at),
        first_size=formatting.format_kb(first_kb), last=formatting.local_date_text(last_at),
        last_size=formatting.format_kb(last_kb), count=len(points),
    ))
    return item


def growth_totals(entry):
    """견준 두 합계 `(지난번, 이번)` - 한쪽에서 못 잰 곳을 뺀 것. 모르면 None."""

    compared = getattr(entry, "compared_kb", None)
    if compared:
        return tuple(compared)
    current = getattr(entry, "current_measured_kb", None)
    previous = getattr(entry, "previous_measured_kb", None)
    if current is None or previous is None or scan_digest.account_change(entry) is None:
        return None
    return previous, current


class GrowthPage(QWidget):
    """고른 계정의 경로별 증감. 비교할 이전 스캔이 없으면 큰 경로."""

    def __init__(self, parent=None, compact: bool = False):
        super().__init__(parent)
        # 좁은 자리(계정 상세 창) - 칸을 좁히고, 위에 이미 있는 계정 경로는 되풀이하지 않는다.
        self._compact = compact
        layout = page_box(self)
        # 계정 전체가 얼마나 변했나 - 큰 값과 전후 막대 (`visuals.SummaryBand`).
        self.delta_bar = visuals.DeltaBar()
        self.band = visuals.SummaryBand(self.delta_bar, icon="trend", hue="report")
        layout.addWidget(self.band)
        self.caption = page_caption()
        layout.addWidget(self.caption)
        self._warning_chips = []

        table = page_table(len(GROWTH_COLUMN_KEYS))
        header = table.horizontalHeader()
        header.setSectionResizeMode(GROWTH_PATH, QHeaderView.Stretch)
        # 크기 칸에는 계정에서의 몫만큼 가는 막대, 증감 칸에는 증감만큼의 옅은 막대가
        # 들어간다 - 내용 폭에 맞추면 막대가 글자 밑에 숨는다.
        header.setSectionResizeMode(GROWTH_SIZE, QHeaderView.Interactive)
        table.setColumnWidth(GROWTH_SIZE, 130 if compact else 170)
        header.setSectionResizeMode(GROWTH_DELTA, QHeaderView.Interactive)
        table.setColumnWidth(GROWTH_DELTA, 150 if compact else 190)
        header.setSectionResizeMode(GROWTH_FOCUS, QHeaderView.Stretch)
        # 계정 바로 아래 폴더의 장기 이력 (`folder_history`) - "언제부터 이렇게 늘었나".
        header.setSectionResizeMode(GROWTH_TREND, QHeaderView.Fixed)
        table.setColumnWidth(GROWTH_TREND, 80 if compact else 110)
        header.setSectionResizeMode(GROWTH_OWNER, QHeaderView.ResizeToContents)
        self.bars = widgets.ChangeBarDelegate(table)
        table.setItemDelegateForColumn(GROWTH_DELTA, self.bars)
        self.cells = widgets.CellDelegate(table)
        for column in (GROWTH_PATH, GROWTH_SIZE, GROWTH_TREND, GROWTH_FOCUS):
            table.setItemDelegateForColumn(column, self.cells)
        # 이 표에는 칸 위젯이 없어 Qt 내장 정렬을 그대로 쓸 수 있다.
        # (계정 표는 막대·배지가 칸 위젯이라 Qt 정렬을 켜면 위젯이 행을 따라
        #  움직이지 않아 어긋난다 - 그쪽은 직접 정렬해 다시 그린다.)
        table.setSortingEnabled(True)
        header.setSortIndicatorShown(True)
        # 사용자가 한 번이라도 헤더를 누르면 그 정렬을 존중한다 - 갱신할
        # 때마다 기본값으로 되돌리면 정렬을 바꾼 의미가 없다.
        self._sort_touched = False
        header.sectionClicked.connect(self._on_header_clicked)
        self.table = table
        self._account_name = ""
        # 두 번 누르면 그 폴더에서 터미널, 주인 칸, 목록 복사·저장 (`path_actions`).
        self.paths = path_actions.PathTable(
            table, GROWTH_PATH, GROWTH_OWNER, title=self.caption.text,
            file_stem=lambda: f"smvwp_{self._account_name}_growth")
        at = layout.indexOf(self.caption)
        layout.removeWidget(self.caption)
        layout.insertLayout(at, self.paths.bar(self.caption))
        layout.addWidget(table, 1)
        # 줄이 몇 개뿐이면 표가 줄 수만큼만 서고 남는 자리는 바탕이다 - 빈 흰 면이
        # 화면 반을 차지하지 않게 (`fit_table`).
        layout.addStretch(0)

    def _on_header_clicked(self, _index: int) -> None:
        self._sort_touched = True

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels(
            [i18n.t(key) for key in GROWTH_COLUMN_KEYS]
        )

    def show_account(self, snapshot, account) -> None:
        table = self.table
        if snapshot is None or account is None:
            table.setRowCount(0)
            self.caption.setText(i18n.t("scan.select_account"))
            return

        self._account_name = account.name
        entry = entry_for(snapshot, account.account_id)
        if entry is None or entry.last_completed_generation is None:
            table.setRowCount(0)
            fit_table(table)
            self.band.setVisible(False)
            # 기준선이 없는 이유가 "아직 안 돌았다"가 아니라 "돌았는데 전부
            # 실패했다"일 수 있다. 그 경우 실패 사유를 보여 주지 않으면 스캔이
            # 즉시 끝나 버린 것처럼만 보인다.
            if entry is not None and entry.failed_count:
                self.caption.setText(scan_failure_text(entry))
            else:
                self.caption.setText(i18n.t("scan.no_baseline", account=account.name))
            return

        # 표의 경로는 계정 기준으로 줄여 보여 준다. 무엇을 기준으로 줄였는지는
        # 여기 한 번만 적는다. 권한 부족으로 축소 측정된 경로가 있으면 반드시
        # 알린다 - 모르고 보면 "안 늘었네"로 잘못 읽는다. 예전에는 설명 줄 밑에
        # 문장으로 붙였다 - 이제 요약 띠의 알약으로 세우고 경로와 사유는 툴팁에 둔다.
        notice = "" if self._compact else root_note(account.path)
        self.band.setVisible(True)
        self._warning_chips = missing_chips(entry, account)

        # 채우는 동안은 정렬을 끈다 (행마다 다시 정렬하면 칸이 엉뚱한 행에 꽂힌다).
        table.setSortingEnabled(False)
        if entry.growth:
            default_column = self._show_growth(entry, account, notice)
        else:
            default_column = self._show_biggest(entry, account, notice)

        # 다 채운 뒤 정렬을 되살린다. **두 경우 모두.** 예전에는 증감이 있는
        # 쪽(= 스캔이 두 번 이상 돈 평소의 경우)이 정렬을 되살리기 전에 먼저
        # 돌아가 버려서, 헤더를 눌러도 정렬이 안 됐다.
        #
        # 기본은 증감이 있으면 **많이 는 순**, 없으면 **큰 순**이다 - 이 화면을
        # 보는 이유가 그것이다. 사람이 헤더를 눌러 바꾼 정렬은 Qt 가 지켜 준다.
        if not self._sort_touched:
            table.sortItems(default_column, Qt.DescendingOrder)
        table.setSortingEnabled(True)
        self.paths.start_owners()
        path_actions.fit_text_column(table, GROWTH_SIZE, widgets.CellDelegate.BAR_MIN + 10)
        path_actions.fit_text_column(table, GROWTH_DELTA)
        fit_table(table)

    def _show_growth(self, entry, account, notice: str) -> int:
        previous = formatting.scan_label(
            entry.previous_scan_at, (entry.last_completed_generation or 1) - 1
        )
        current = formatting.scan_label(entry.current_scan_at, entry.last_completed_generation)
        self.caption.setText(
            i18n.t(
                "scan.growth_caption",
                account=account.name, current=current, previous=previous, notice=notice,
            )
        )
        self._show_band(entry, account, previous, current)
        # 열 제목에 비교 대상 날짜를 박는다 - "이전 스캔 대비"보다
        # "260819 대비"가 무엇과 비교한 값인지 스스로 설명한다.
        self.table.setHorizontalHeaderItem(
            GROWTH_DELTA,
            QTableWidgetItem(
                i18n.t("scan.col.delta_dated", previous=previous)
                if entry.previous_scan_at
                else i18n.t("scan.col.delta")
            ),
        )
        self.table.setRowCount(len(entry.growth))
        changes = [abs(growth_change(row) or 0) for row in entry.growth]
        self.bars.scale = max(changes, default=0)
        account_kb = getattr(entry, "current_measured_kb", None)
        for index, row in enumerate(entry.growth):
            current_kb = row["current_kb"]
            self.table.setItem(index, GROWTH_PATH, root_path_item(row["path"], account.path))
            self.table.setItem(index, GROWTH_SIZE, share_size_item(current_kb, account_kb))
            # 새 경로는 통째로 늘어난 것으로 본다 (저장소가 고른 순서와 같다).
            self.table.setItem(index, GROWTH_DELTA, growth_delta_item(row))
            self.table.setItem(index, GROWTH_TREND, trend_item(
                (getattr(entry, "folder_trends", None) or {}).get(row["path"])))
            self.table.setItem(index, GROWTH_FOCUS, growth_focus_item(row))
        return GROWTH_DELTA

    def _show_band(self, entry, account, previous: str, current: str) -> None:
        """요약 띠 - 계정 전체 증감(두 바퀴 모두 잰 곳끼리), 전후 막대, 경고 알약."""

        band = self.band
        band.caption.setText(i18n.t("scan.band.total"))
        change = scan_digest.account_change(entry)
        totals = growth_totals(entry)
        if change is None or totals is None:
            band.set_value(formatting.format_kb(getattr(entry, "current_measured_kb", None)))
            band.sub.setText(current)
            self.delta_bar.set_values(None, None)
        else:
            band.set_value(
                formatting.format_kb_delta(change),
                theme.CHANGE_UP if change > 0
                else theme.CHANGE_DOWN if change < 0 else theme.TEXT_MUTED,
            )
            # 어느 두 스캔인지는 바로 밑 설명 줄에 있다 - 띠에는 두 합계만.
            band.sub.setText(i18n.t(
                "scan.band.totals", previous=formatting.format_kb(totals[0]),
                current=formatting.format_kb(totals[1]),
            ))
            self.delta_bar.set_values(*totals)
        chips = list(self._warning_chips)
        excluded = list(getattr(entry, "delta_excluded", None) or [])
        if excluded and change is not None:
            chips.insert(0, (
                i18n.t("scan.band.excluded", count=len(excluded)), "stale",
                i18n.t("scan.band.excluded_tip", paths="\n".join(
                    formatting.relative_path(path, account.path) for path in excluded[:10]
                )),
            ))
        if previous:
            # 늘어난 경로 · 줄어든 경로 수 - 경고 다음에 (표 줄마다의 막대를 세지 않아도 보인다).
            changes = [growth_change(row) for row in (entry.growth or [])]
            grown = sum(1 for value in changes if value is not None and value > 0)
            shrunk = sum(1 for value in changes if value is not None and value < 0)
            if grown:
                chips.append((i18n.t("scan.band.grown", count=grown), "change_up",
                              i18n.t("scan.band.counts_tip")))
            if shrunk:
                chips.append((i18n.t("scan.band.shrunk", count=shrunk), "change_down",
                              i18n.t("scan.band.counts_tip")))
        band.set_chips(chips)

    def _show_biggest(self, entry, account, notice: str) -> int:
        current = formatting.scan_label(entry.current_scan_at, entry.last_completed_generation)
        self.caption.setText(
            i18n.t(
                "scan.baseline_only_caption",
                account=account.name, current=current, notice=notice,
            )
        )
        self._show_band(entry, account, "", current)
        self.table.setRowCount(len(entry.top_paths))
        self.bars.scale = 0
        dash = i18n.t("common.none")
        account_kb = getattr(entry, "current_measured_kb", None)
        for index, row in enumerate(entry.top_paths):
            self.table.setItem(index, GROWTH_PATH, root_path_item(row["path"], account.path))
            self.table.setItem(index, GROWTH_SIZE, share_size_item(row["size_kb"], account_kb))
            self.table.setItem(index, GROWTH_DELTA, widgets.NumericItem(dash, None))
            self.table.setItem(index, GROWTH_TREND, trend_item(
                (getattr(entry, "folder_trends", None) or {}).get(row["path"])))
            self.table.setItem(index, GROWTH_FOCUS, QTableWidgetItem(""))
        return GROWTH_SIZE
