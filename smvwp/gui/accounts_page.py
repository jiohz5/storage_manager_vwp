"""상세 스캔 > 계정별 - 고른 계정의 이번 바퀴 진행 · 마지막 완료 · 못 읽은 곳.

`account_selected(계정id)` 는 행을 골랐다, `account_opened(계정id)` 는 행을 두 번 눌렀다."""

from __future__ import annotations

from typing import Optional

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtWidgets import QHeaderView, QTableWidgetItem, QWidget

from .. import formatting, i18n
from .. import pass_time, run_history
from . import visuals, widgets
from .page_parts import fit_table, format_duration, missing_chips, page_box, page_caption, page_table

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


# 계정마다 다른 색 (요약 띠의 몫 막대와 표의 찾은 용량 막대가 같은 색) - 구역 색 넷을 돌려 쓴다.
ACCOUNT_HUES = ("home", "scan", "report", "accounts")
# 계정 성격 -> 알약 종류.
KIND_CHIPS = {"project": "done", "backup": "change_up"}


class AccountsPage(QWidget):
    """계정별 진행·측정량·예상 남은 시간.

    2026-12-05: 흰 바탕 표 하나였다 ("밋밋함"). 위에 요약 띠 - 이번 바퀴 찾은 용량 합계, 진행률,
    계정마다 몫(색 막대), 실패·남은 작업 알약. 표의 진행·찾은 용량 칸에 막대, 성격·비고는 알약
    (`widgets.CellDelegate`)."""

    # 행을 골랐다 / 두 번 눌렀다 (계정 id). 고르면 탭 줄의 계정 선택이 따라오고,
    # 두 번 누르면 그 계정의 증가 경로로 간다 - "이 계정이 이상한데" 에서
    # 곧장 파고들 수 있게.
    account_selected = pyqtSignal(str)
    account_opened = pyqtSignal(str)
    unread_opened = pyqtSignal(str)     # 비고의 '못 읽은 곳' 을 눌렀다

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = page_box(self)
        # 이번 바퀴 - 찾은 용량 합계, 진행률, 계정마다 몫 (`visuals.SummaryBand`).
        self.share = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.share, icon="users", hue="scan")
        self.band.setVisible(False)
        layout.addWidget(self.band)
        self.caption = page_caption()
        layout.addWidget(self.caption)

        table = page_table(len(SCAN_ACCOUNT_COLUMN_KEYS))
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(SCAN_ACCT_NOTE, QHeaderView.Stretch)
        # 격자선을 끈 표라, 열이 내용 폭에 딱 붙으면 옆 칸 값과 한 덩어리로
        # 읽힌다 ("약 21분 아직 없음"). 최소 폭으로 숨 쉴 자리를 만든다.
        header.setMinimumSectionSize(80)
        self.cells = widgets.CellDelegate(table)
        for column in (SCAN_ACCT_KIND, SCAN_ACCT_PROGRESS, SCAN_ACCT_MEASURED, SCAN_ACCT_NOTE):
            table.setItemDelegateForColumn(column, self.cells)
        table.itemSelectionChanged.connect(self._on_row_selected)
        table.cellClicked.connect(self._on_clicked)
        table.cellDoubleClicked.connect(self._on_row_opened)
        self.table = table
        layout.addWidget(table, 1)
        # 계정이 몇 개뿐이면 표가 줄 수만큼만 서고 남는 자리는 바탕이다 (`fit_table`).
        layout.addStretch(0)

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

    def show_accounts(self, snapshot, accounts, running: bool) -> None:
        entries = {item.account_id: item for item in snapshot.accounts}
        dash = i18n.t("common.none")
        self.retranslate()

        table = self.table
        # 칸 위젯은 안 쓰지만, 행 수가 줄어든 경우 이전 내용이 남지 않도록
        # 매번 비우고 다시 채운다.
        table.setRowCount(0)
        table.setRowCount(len(accounts))
        missing = {account.account_id: missing_chips(entries[account.account_id], account)
                   for account in accounts if account.account_id in entries}
        hues = self._show_band(entries, accounts, missing)
        largest = max((entries[account.account_id].measured_kb or 0
                       for account in accounts if account.account_id in entries), default=0)

        for row, account in enumerate(accounts):
            entry = entries.get(account.account_id)
            name_item = QTableWidgetItem(account.name)
            name_item.setData(Qt.UserRole, account.account_id)
            name_item.setToolTip(account.path)
            table.setItem(row, SCAN_ACCT_NAME, name_item)
            kind_text = i18n.t(f"account.kind.{account.kind}")
            kind_item = QTableWidgetItem(kind_text)
            kind_item.setData(widgets.CellDelegate.CHIP_ROLE, (kind_text, KIND_CHIPS.get(account.kind, "soft")))
            table.setItem(row, SCAN_ACCT_KIND, kind_item)

            if entry is None:
                for column in (
                    SCAN_ACCT_PROGRESS,
                    SCAN_ACCT_PENDING,
                    SCAN_ACCT_MEASURED,
                    SCAN_ACCT_ETA,
                    SCAN_ACCT_LAST,
                    SCAN_ACCT_NOTE,
                ):
                    table.setItem(row, column, QTableWidgetItem(dash))
                continue

            # 칸에는 막대와 % 만, 완료/전체 디렉터리 수는 툴팁 - 둘 다 칸에 두면 막대까지 얹은
            # 칸이 넓어 가장 작은 창에서 표가 옆으로 밀렸다.
            counts = ""
            fraction = None
            if entry.baseline_total:
                # 시간으로 (모르면 폴더 수로) - 큰 폴더가 뒤에 남아, 폴더 수로는 95% 인데 시간은 절반이 남는다
                fraction = run_history.time_share([entry])
                if fraction is None:
                    fraction = min(1.0, entry.baseline_done / entry.baseline_total)
                progress = f"{int(fraction * 100)}%"
                counts = i18n.t("scan.acct.progress_counts", done=f"{entry.baseline_done:,}",
                                total=f"{entry.baseline_total:,}") + "\n\n"
            else:
                progress = dash
            progress_item = QTableWidgetItem(progress)
            # 분모가 도중에 늘어날 수 있다는 사실은 숨기지 않는다 - 모르면
            # 진행률이 뒤로 가는 것을 고장으로 읽는다.
            progress_item.setToolTip(counts + i18n.t("scan.acct.progress_tip"))
            progress_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if fraction is not None:
                progress_item.setData(widgets.CellDelegate.BAR_ROLE,
                                      (fraction, "good" if fraction >= 1 else "accent"))
            table.setItem(row, SCAN_ACCT_PROGRESS, progress_item)

            pending = entry.pending_baseline_count
            pending_item = QTableWidgetItem(f"{pending:,}" if pending else dash)
            pending_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row, SCAN_ACCT_PENDING, pending_item)

            measured_item = QTableWidgetItem(
                formatting.format_kb(entry.measured_kb) if entry.measured_kb else dash
            )
            measured_item.setToolTip(i18n.t("scan.acct.measured_tip"))
            measured_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if entry.measured_kb and largest:
                # 가장 큰 계정이 칸을 다 채운다. 색은 위 띠의 그 계정 몫과 같다.
                measured_item.setData(widgets.CellDelegate.BAR_ROLE,
                                      (entry.measured_kb / largest, hues.get(account.account_id, "accent")))
            table.setItem(row, SCAN_ACCT_MEASURED, measured_item)

            # 남은 시간은 **도는 중일 때만** 뜻이 있다. 멈춰 있는데 "약 2시간"이
            # 떠 있으면 지금도 돌고 있다는 오해를 만든다.
            eta_text = dash
            left = pass_time.clock_of(entry)[2]
            if running and left:
                eta_text = i18n.t("scan.acct.eta_value", duration=format_duration(left))
            elif running and pending:
                # 표본이 모자라 아직 못 재는 상태. 빈칸으로 두면 "안 나온다"와
                # "0이다"가 구분되지 않는다.
                eta_text = i18n.t("scan.acct.eta_unknown")
            eta_item = QTableWidgetItem(eta_text)
            eta_item.setToolTip(i18n.t("scan.acct.eta_tip"))
            eta_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row, SCAN_ACCT_ETA, eta_item)

            last_item = QTableWidgetItem(
                formatting.scan_label(entry.current_scan_at, entry.last_completed_generation)
                if entry.last_completed_generation
                else i18n.t("scan.acct.never")
            )
            # 가운데 정렬로 왼쪽 숫자 열과 떼어 놓는다. 왼쪽 붙임으로 두면
            # 오른쪽 정렬된 '예상 남은 시간'과 붙어 한 덩어리로 읽힌다.
            last_item.setTextAlignment(Qt.AlignCenter)
            table.setItem(row, SCAN_ACCT_LAST, last_item)

            note_item = QTableWidgetItem("")
            for text, kind, tip in missing[account.account_id]:
                note_item.setText(text)
                note_item.setToolTip(tip)
                note_item.setData(widgets.CellDelegate.CHIP_ROLE, (text, kind))
            table.setItem(row, SCAN_ACCT_NOTE, note_item)
        fit_table(table)

    def _show_band(self, entries, accounts, missing: Optional[dict] = None) -> dict:
        """표 위 요약 띠. 계정 id -> 막대 색 이름을 돌려준다 (표의 찾은 용량 막대가 같은 색). `missing` 은 계정마다
        `missing_chips`."""

        seen = [(account, entries[account.account_id]) for account in accounts
                if account.account_id in entries]
        self.band.setVisible(bool(seen))
        if not seen:
            return {}
        # 이번 바퀴가 어디까지 왔나 (걸리는 시간으로) - 우리 일의 진행이다. 계정들의 크기를 더하거나 서로의
        # 몫(%)으로 견주지 않는다 (2026-12-21 사용자 "등록한 계정이 여러 파트 것일 수 있어 이들을
        # 통계 내는 과정이 필요 없다" - 예전에는 '찾은 용량' 합과 계정마다 그 합의 몇 % 였다).
        done = sum(entry.baseline_done or 0 for _account, entry in seen)
        planned = sum(entry.baseline_total or 0 for _account, entry in seen)
        self.band.caption.setText(i18n.t("scan.acct.band.caption"))
        # 계정마다 (든 시간, 다 재면 드는 시간) - 얼마나 걸릴지 모르는 계정이 끼어 있으면 디렉터리 수로.
        clock = run_history.time_parts([entry for _account, entry in seen])
        whole = sum(size for _spent, size in clock) if clock else 0
        if whole <= 0:
            clock = [(entry.baseline_done or 0, entry.baseline_total or 0) for _account, entry in seen]
            whole = planned
        if planned:
            self.band.set_value(f"{int(100 * sum(spent for spent, _size in clock) / whole)}%")
            self.band.sub.setText(i18n.t(
                "scan.acct.band.sub", done=f"{done:,}", total=f"{planned:,}", count=len(seen)))
        else:
            self.band.set_value(i18n.t("common.none"))
            self.band.sub.setText(i18n.t("scan.acct.band.sub_accounts", count=len(seen)))
        # 색은 표 순서(계정 순서)로 정해 화면을 다시 그려도 같은 계정은 같은 색. 막대 조각은 계정마다 이번 바퀴에
        # 든 시간 (전체는 남은 시간까지) - 크기가 아니다.
        hues = {account.account_id: ACCOUNT_HUES[index % len(ACCOUNT_HUES)]
                for index, (account, _entry) in enumerate(seen)}
        parts = []
        for (account, entry), (spent, _size) in zip(seen, clock):
            parts.append((int(spent), hues[account.account_id], i18n.t(
                "scan.acct.band.share_tip", name=account.name, done=f"{entry.baseline_done or 0:,}",
                total=f"{entry.baseline_total or 0:,}")))
        self.share.set_parts(parts, int(whole) or None)
        chips = []
        # 못 읽은 곳이 있는 계정 (작은 자리뿐인 계정은 말고) - 어느 계정을 열어 볼지는 툴팁에. 수는 더하지 않는다.
        lacking = [f"{account.name}: {text}" for account, _entry in seen
                   for text, kind, _tip in (missing or {}).get(account.account_id, ()) if kind == "tier_warn"]
        pending = sum(entry.pending_baseline_count or 0 for _account, entry in seen)
        if lacking:
            chips.append((i18n.t("scan.acct.band.missing", count=len(lacking)), "tier_warn",
                          "\n".join([i18n.t("scan.acct.band.missing_tip")] + lacking)))
        if pending:
            chips.append((i18n.t("scan.acct.band.pending", count=f"{pending:,}"), "soft",
                          i18n.t("scan.acct.band.pending_tip")))
        self.band.set_chips(chips)
        return hues
