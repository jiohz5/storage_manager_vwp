"""상세 스캔 > 계정별 - 계정마다 이번 바퀴를 얼마나 왔나 · 잰 용량 · 최근 스캔 · 못 읽은 곳.

`account_selected(계정id)` 는 행을 골랐다, `account_opened(계정id)` 는 행을 두 번 눌렀다."""

from __future__ import annotations

from typing import Dict

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtWidgets import QTableWidgetItem

from .. import formatting, i18n, pass_time, scan_overview
from . import visuals, widgets
from .page_parts import TablePage, fit_table, format_duration, missing_chips, page_caption, page_table
from .table_fit import BAR, HIDE, ColumnFit

# 계정별 현황 표.
#
# 예전에는 이 탭이 "고른 계정 하나의 증가 경로"만 보여 줘서, 밤새 무슨 일이
# 있었는지 알려면 계정을 하나씩 눌러 봐야 했다. 아침에 이 화면을 여는 이유는
# 대개 "전체가 어디까지 갔나"이므로 그 답이 먼저 보여야 한다.
SCAN_ACCOUNT_COLUMN_KEYS = [
    "scan.acct.name",
    "scan.acct.kind",
    "scan.acct.progress",
    "scan.acct.pending",
    "scan.acct.measured",
    "scan.acct.eta",
    "scan.acct.last_scan",
    "scan.acct.note",
]
(
    SCAN_ACCT_NAME,
    SCAN_ACCT_KIND,
    SCAN_ACCT_PROGRESS,
    SCAN_ACCT_PENDING,
    SCAN_ACCT_MEASURED,
    SCAN_ACCT_ETA,
    SCAN_ACCT_LAST,
    SCAN_ACCT_NOTE,
) = range(8)


# 계정마다 다른 색 (요약 띠의 몫 막대와 표의 잰 용량 막대가 같은 색) - 구역 색 넷을 돌려 쓴다.
ACCOUNT_HUES = ("home", "scan", "report", "accounts")
# 계정 성격 -> 알약 종류.
KIND_CHIPS = {"project": "done", "backup": "change_up"}


class AccountsPage(TablePage):
    """계정별 진행 · 잰 용량 · 남은 시간.

    2026-12-05: 흰 바탕 표 하나였다 ("밋밋함"). 위에 요약 띠 - 이번 바퀴 진행률, 계정마다 든 시간의 몫(색 막대),
    못 읽은 곳 · 남은 작업 알약. 표의 진행 · 용량 칸에 막대, 성격 · 비고는 알약 (`widgets.CellDelegate`).

    진행은 여기서 세지 않는다 - 홈 · 현황과 같은 셈(`scan_overview.Overview`)을 받는다. 따로 세던 때는 바퀴를 다 돌면
    홈은 100% 인데 이 쪽은 모든 칸이 '-' 였다 (2027-01)."""

    EMPTY_ICON = "users"
    # 행을 골랐다 / 두 번 눌렀다 (계정 id). 고르면 탭 줄의 계정 선택이 따라오고,
    # 두 번 누르면 그 계정의 증가 경로로 간다 - "이 계정이 이상한데" 에서
    # 곧장 파고들 수 있게.
    account_selected = pyqtSignal(str)
    account_opened = pyqtSignal(str)
    unread_opened = pyqtSignal(str)     # 비고의 '못 읽은 곳' 을 눌렀다

    def __init__(self, parent=None):
        super().__init__(parent)
        self.share = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.share, icon="users", hue="scan")
        self.caption = page_caption()

        table = page_table(len(SCAN_ACCOUNT_COLUMN_KEYS))
        table.setItemDelegate(widgets.CellDelegate(table))
        # 이름은 짧다 - 남는 폭은 막대가 받고, 그래도 남으면 이름 칸.
        ColumnFit(table, SCAN_ACCT_NAME, folds=[
            (SCAN_ACCT_KIND, HIDE), (SCAN_ACCT_PENDING, HIDE), (SCAN_ACCT_MEASURED, BAR), (SCAN_ACCT_PROGRESS, BAR),
            (SCAN_ACCT_ETA, HIDE), (SCAN_ACCT_LAST, HIDE)],
            grow={SCAN_ACCT_PROGRESS: 320, SCAN_ACCT_MEASURED: 2000})
        table.itemSelectionChanged.connect(self._on_row_selected)
        table.cellClicked.connect(self._on_clicked)
        table.cellDoubleClicked.connect(self._on_row_opened)
        self.table = table
        self.put(self.band, self.caption, table)

    def retranslate(self) -> None:
        self.caption.setText(i18n.t("scan.acct.heading"))
        self.table.setHorizontalHeaderLabels(
            [i18n.t(key) for key in SCAN_ACCOUNT_COLUMN_KEYS]
        )

    def _account_at(self, row: int) -> str:
        item = self.table.item(row, SCAN_ACCT_NAME) if row >= 0 else None
        return item.data(Qt.UserRole) if item is not None else ""

    def _on_row_selected(self) -> None:
        account_id = self._account_at(self.table.currentRow())
        if account_id:
            self.account_selected.emit(account_id)

    def _on_clicked(self, row: int, column: int) -> None:
        note = self.table.item(row, SCAN_ACCT_NOTE) if column == SCAN_ACCT_NOTE else None
        if note is not None and note.data(widgets.CellDelegate.CHIP_ROLE):
            self.unread_opened.emit(self._account_at(row))

    def _on_row_opened(self, row: int, _column: int) -> None:
        account_id = self._account_at(row)
        if account_id:
            self.account_opened.emit(account_id)

    def mark_account(self, account_id) -> None:
        """다른 곳(콤보)에서 고른 계정의 행을 짚는다. 신호는 다시 내지 않는다.

        예전에는 표 -> 콤보 방향만 맞췄다. 그러면 콤보로 계정을 바꿔도 표는
        엉뚱한 행이 선택된 채 남아, **두 조작이 서로 다른 것을 가리키는 것처럼**
        보였다."""

        for row in range(self.table.rowCount()):
            if self._account_at(row) == account_id:
                if self.table.currentRow() != row:
                    # 표 선택이 다시 콤보를 건드리지 않게 막는다 (무한 왕복).
                    self.table.blockSignals(True)
                    self.table.selectRow(row)
                    self.table.blockSignals(False)
                return

    def show_accounts(self, snapshot, accounts, running: bool, overview=None) -> None:
        """`overview` 는 그 계정들의 진행 (`scan_overview.Overview`) - 없으면 진행 칸을 비운다."""

        self.retranslate()
        entries = {item.account_id: item for item in snapshot.accounts}
        covered = {item.account_id: item for item in (overview.accounts if overview is not None else ())}
        if not accounts:
            self.table.setRowCount(0)
            self.say_empty(i18n.t("scan.select_account"))
            return
        self.show_body()
        missing = {account.account_id: missing_chips(entries[account.account_id], account)
                   for account in accounts if account.account_id in entries}
        # 색은 표 순서(계정 순서)로 정해 화면을 다시 그려도 같은 계정은 같은 색.
        hues = {account.account_id: ACCOUNT_HUES[index % len(ACCOUNT_HUES)] for index, account in enumerate(
            account for account in accounts if account.account_id in entries)}
        self._show_band(overview, {account.account_id: account.name for account in accounts}, hues, missing)
        self._fill(accounts, entries, covered, hues, missing, running)
        fit_table(self.table)

    @widgets.holding(lambda self: self.table)
    def _fill(self, accounts, entries, covered, hues, missing, running: bool) -> None:
        table, dash = self.table, i18n.t("common.none")
        table.setRowCount(0)
        table.setRowCount(len(accounts))
        # 재는 중이면 지금까지 잰 양, 아니면 마지막으로 끝낸 스캔의 합계.
        sizes = {account_id: entry.measured_kb if entry.baseline_total else getattr(entry, "current_measured_kb", None)
                 for account_id, entry in entries.items()}
        largest = max((sizes[account.account_id] or 0 for account in accounts if account.account_id in sizes), default=0)
        for row, account in enumerate(accounts):
            entry = entries.get(account.account_id)
            name_item = QTableWidgetItem(account.name)
            name_item.setData(Qt.UserRole, account.account_id)
            name_item.setToolTip(account.path)
            table.setItem(row, SCAN_ACCT_NAME, name_item)
            kind_text = i18n.t(f"account.kind.{account.kind}")
            table.setItem(row, SCAN_ACCT_KIND, _chip_item(kind_text, KIND_CHIPS.get(account.kind, "soft")))
            if entry is None:
                for column in range(SCAN_ACCT_PROGRESS, len(SCAN_ACCOUNT_COLUMN_KEYS)):
                    table.setItem(row, column, _value_item(dash))
                continue

            table.setItem(row, SCAN_ACCT_PROGRESS, _progress_item(covered.get(account.account_id), entry))
            pending = entry.pending_baseline_count
            table.setItem(row, SCAN_ACCT_PENDING, _value_item(f"{pending:,}" if pending else dash))
            size = sizes[account.account_id]
            measured_item = _value_item(formatting.format_kb(size) if size else dash, i18n.t(
                "scan.acct.measured_tip" if entry.baseline_total else "scan.acct.measured_done_tip"))
            if size and largest:
                # 가장 큰 계정이 칸을 다 채운다. 색은 위 띠의 그 계정 몫과 같다.
                measured_item.setData(widgets.CellDelegate.BAR_ROLE, (size / largest, hues[account.account_id]))
            table.setItem(row, SCAN_ACCT_MEASURED, measured_item)
            table.setItem(row, SCAN_ACCT_ETA, _value_item(_eta_text(entry, running), i18n.t("scan.acct.eta_tip")))
            table.setItem(row, SCAN_ACCT_LAST, _value_item(
                formatting.scan_label(entry.current_scan_at, entry.last_completed_generation)
                if entry.last_completed_generation else i18n.t("scan.acct.never")))
            note_item = QTableWidgetItem("")
            for text, kind, tip in missing[account.account_id]:
                note_item = _chip_item(text, kind, tip)
            table.setItem(row, SCAN_ACCT_NOTE, note_item)
        # 재는 계정이 없으면 두 칸은 줄마다 '-' 뿐이다 - 빼고 그 자리를 막대에 준다.
        for column in (SCAN_ACCT_PENDING, SCAN_ACCT_ETA):
            table.column_fit.leave_out(column, all(table.item(row, column).text() == dash for row in range(len(accounts))))

    def _show_band(self, overview, names: Dict[str, str], hues: Dict[str, str], missing: dict) -> None:
        """표 위 요약 띠 - 이번 바퀴가 어디까지 왔나 (걸리는 시간으로). 우리 일의 진행이다: 계정들의 크기를 더하거나
        서로의 몫(%)으로 견주지 않는다 (2026-12-21 사용자 "등록한 계정이 여러 파트 것일 수 있어 이들을 통계 내는 과정이
        필요 없다"). 막대 조각은 계정마다 이번 바퀴에 든 시간, 전체는 모두 다 재는 데 드는 시간이다."""

        self.band.caption.setText(i18n.t("scan.acct.band.caption"))
        self.band.set_value(scan_overview.percent_text(overview))
        count = len(hues)
        parts, whole = scan_overview.time_by_account(overview)
        total = overview.total_dirs if overview is not None else 0
        self.band.sub.setText(i18n.t(
            "scan.acct.band.sub", done=f"{overview.done_dirs:,}", total=f"{total:,}", count=count)
            if total else i18n.t("scan.acct.band.sub_accounts", count=count))
        self.share.set_parts([(int(spent), hues.get(item.account_id, "scan"), i18n.t(
            "scan.acct.band.share_tip", name=item.name, done=f"{item.done_dirs:,}", total=f"{item.total_dirs:,}"))
            for item, spent in parts], int(whole) or None)
        chips = []
        # 못 읽은 곳이 있는 계정 (작은 자리뿐인 계정은 말고) - 어느 계정을 열어 볼지는 툴팁에. 수는 더하지 않는다.
        lacking = [f"{names[account_id]}: {text}" for account_id, found in missing.items()
                   for text, kind, _tip in found if kind == "tier_warn"]
        if lacking:
            chips.append((i18n.t("scan.acct.band.missing", count=len(lacking)), "tier_warn",
                          "\n".join([i18n.t("scan.acct.band.missing_tip")] + lacking)))
        if overview is not None and overview.next_start is not None:
            chips.append((i18n.t("shell.status.next_pass", when=scan_overview.next_start_text(overview)), "soft", ""))
        self.band.set_chips(chips)


def _value_item(text: str, tip: str = "") -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    item.setToolTip(tip)
    return item


def _chip_item(text: str, kind: str, tip: str = "") -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setData(widgets.CellDelegate.CHIP_ROLE, (text, kind))
    item.setToolTip(tip)
    return item


def _progress_item(item, entry) -> QTableWidgetItem:
    """이번 바퀴를 얼마나 왔나 - 다 쟀으면 꽉 찬 초록 막대, 재는 중이면 막대와 %, 아직이면 '대기'.

    완료/전체 디렉터리 수는 툴팁에 - 둘 다 칸에 두면 막대까지 얹은 칸이 넓어 가장 작은 창에서 표가 옆으로 밀렸다."""

    if item is None:
        return _value_item(i18n.t("common.none"))
    if item.state == scan_overview.UNSEEN:
        state, why = scan_overview.unseen_texts(item)
        return _chip_item(state, "tier_alert", why)
    if item.state == scan_overview.WAITING:
        return _chip_item(i18n.t("overview.state.waiting"), "soft", i18n.t("scan.acct.waiting_tip"))
    done = item.state == scan_overview.DONE
    counts = i18n.t("scan.acct.progress_counts", done=f"{item.done_dirs:,}", total=f"{item.total_dirs:,}")
    cell = _value_item(f"{scan_overview.percent_of(item.fraction)}%", "\n\n".join((
        counts, i18n.t("scan.acct.done_tip", when=formatting.local_day_minute_text(entry.last_completed_at))
        # 분모가 도중에 늘어날 수 있다는 사실은 숨기지 않는다 - 모르면 진행률이 뒤로 가는 것을 고장으로 읽는다.
        if done else i18n.t("scan.acct.progress_tip"))))
    cell.setData(widgets.CellDelegate.BAR_ROLE, (item.fraction, "good" if done else "accent"))
    return cell


def _eta_text(entry, running: bool) -> str:
    """남은 시간은 **도는 중일 때만** 뜻이 있다 - 멈춰 있는데 "약 2시간"이 떠 있으면 지금도 돌고 있다는 오해를 만든다."""

    left = pass_time.clock_of(entry)[2]
    if running and left:
        return i18n.t("scan.acct.eta_value", duration=format_duration(left))
    if running and entry.pending_baseline_count:
        # 표본이 모자라 아직 못 재는 상태. 빈칸으로 두면 "안 나온다"와 "0이다"가 구분되지 않는다.
        return i18n.t("scan.acct.eta_unknown")
    return i18n.t("common.none")
