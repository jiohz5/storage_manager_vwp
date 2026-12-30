"""상세 스캔 탭의 하위 탭 네 장 - 요약 / 계정별 / 증가 경로 / 큰 파일.

## 왜 따로 떼었나

`scan_tab.py` 가 1,400줄에 클래스 하나였다. 머리(지금 상태·cron·동작 버튼)와
작업 스레드·자동 시작, 그리고 쪽 네 장의 그리기가 한 클래스에 섞여 있어서,
표 하나를 고치려 해도 스캔 시작 코드 사이를 지나가야 했다.

쪽마다 클래스 하나다. **쪽은 그리기만 한다** - 무엇을 그릴지(스냅샷, 고른
계정)는 탭이 넘겨 주고, 사람이 쪽에서 무엇을 고르면 신호로 탭에 알린다.
쪽은 다른 쪽도, 탭의 계정 선택 콤보도 모른다. 창↔탭 경계와 같은 방식이다.

- `SummaryPage.finding_chosen(계정id, 탭)` - 살펴볼 것 한 줄을 눌렀다
- `AccountsPage.account_selected(계정id)` - 행을 골랐다
- `AccountsPage.account_opened(계정id)` - 행을 두 번 눌렀다
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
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
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import formatting, i18n, large_files, night_story, path_check, people, scan_digest, scan_store, tiers
from .. import partial_read, pass_time, path_fit, read_speed, run_history, unread, workflow
from . import overview_widgets, path_actions, theme, visuals, widgets
from .shell import Segmented

# 세부 탭. 순서가 곧 화면 순서다 (옆 메뉴의 하위 메뉴도) - 현황(`overview_page`)이 먼저 열린다.
# 계정별 다음은 고른 계정 하나를 보는 쪽들 - 화면 머리 오른쪽에 계정 고르기가 선다. 정리
# 지침(`guide_page`)이 그 맨 앞이다 (2026-12-08 '계정별 아래로' - 예전에는 현황 바로 다음에
# 계정 전부를 한 지침으로 냈다).
# 검증별(`verify_page`, 2026-12-13)은 모든 계정을 가로지르는 쪽이라 맨 끝.
# 최근 늘어난 곳(`recent_page`, 2026-12-16)도 모든 계정을 가로지르는 요약이라 요약 바로 다음.
# 못 읽은 곳 · 뺀 곳(`unread_page`, 2026-12-29)은 맨 끝에 더했다.
TAB_KEYS = ["scan.tab.overview", "scan.tab.summary", "scan.tab.recent", "scan.tab.accounts",
            "scan.tab.guide", "scan.tab.growth", "scan.tab.large", "scan.tab.dirs", "scan.tab.runs",
            "scan.tab.owners", "scan.tab.verify", "scan.tab.unread"]
(TAB_OVERVIEW, TAB_SUMMARY, TAB_RECENT, TAB_ACCOUNTS, TAB_GUIDE, TAB_GROWTH, TAB_LARGE, TAB_DIRS,
 TAB_RUNS, TAB_OWNERS, TAB_VERIFY, TAB_UNREAD) = range(12)

OWNER_COLUMN_KEYS = ["owners.col.name", "owners.col.size", "owners.col.delta", "owners.col.files"]
(OWNER_NAME, OWNER_SIZE, OWNER_DELTA, OWNER_FILES) = range(4)

# 살펴볼 것 한 줄을 누르면 어느 탭으로 가나.
FINDING_TABS = {
    scan_digest.FINDING_LARGE_FILE: TAB_LARGE,
    scan_digest.FINDING_GROWTH: TAB_GROWTH,
    # 오래된 폴더는 용량 변화 탭에서 그 계정을 고른 채 '폴더 펼쳐 보기' 로 이어 본다.
    scan_digest.FINDING_COLD: TAB_GROWTH,
    scan_digest.FINDING_FAILED: TAB_UNREAD,
    scan_digest.FINDING_PARTIAL: TAB_UNREAD,
    # 계정을 통째로 건너뛴 것은 계정 탭에서 그 계정의 지난 결과와 함께 본다.
    scan_digest.FINDING_UNAVAILABLE: TAB_ACCOUNTS,
}
FINDING_ACCOUNT_ROLE = Qt.UserRole
FINDING_TAB_ROLE = Qt.UserRole + 1
# 살펴볼 것 한 줄의 알약 `(글 열쇠, 알약 종류)` - 순서가 곧 '살펴볼 것' 카드의 알약 순서다
# (급한 것부터).
FINDING_CHIPS = {
    scan_digest.FINDING_FAILED: ("digest.chip.failed", "tier_emergency"),
    scan_digest.FINDING_UNAVAILABLE: ("digest.chip.unavailable", "tier_alert"),
    scan_digest.FINDING_PARTIAL: ("digest.chip.partial", "tier_warn"),
    scan_digest.FINDING_GROWTH: ("digest.chip.growth", "change_up"),
    scan_digest.FINDING_LARGE_FILE: ("digest.chip.large_file", "done"),
    scan_digest.FINDING_COLD: ("digest.chip.cold", "stale"),
}
# 지난 스캔이 어떻게 끝났나 -> (카드 색, 알약 종류). 아침에 멈춘 것은 긴 바퀴의 보통
# 모습이라(다음 밤에 이어 돈다) 경고 색이 아니다.
RUN_LOOKS = {
    "completed": ("tier_normal", "tier_normal"),
    "running": ("scan", "doing"),
    "paused": ("scan", "soft"),
    "stopped": ("tier_warn", "tier_warn"),
    "error": ("tier_alert", "tier_alert"),
}

# 주인 칸은 맨 끝 - 앞 칸 번호를 바꾸지 않는다. 화면을 그릴 때 stat 해서 채운다
# (`path_actions`) - 공용 계정이라 누구에게 말할지 알아야 손을 쓴다.
GROWTH_COLUMN_KEYS = ["scan.col.path", "scan.col.current_size", "scan.col.delta",
                      "scan.col.trend", "scan.col.focus", "paths.col.owner"]
(GROWTH_PATH, GROWTH_SIZE, GROWTH_DELTA, GROWTH_TREND, GROWTH_FOCUS,
 GROWTH_OWNER) = range(6)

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


# -- 쪽들이 같이 쓰는 것 ---------------------------------------------------------
def status_text(status) -> str:
    """실행 상태를 사람 말로. 모르는 값은 그대로 보여 준다.

    탭 머리("대기 중 · 지난 실행: …")와 요약 카드가 같이 쓴다."""

    if not status:
        return i18n.t("common.none")
    key = f"digest.status.{status}"
    text = i18n.t(key)
    return status if text == key else text


def format_duration(seconds: float) -> str:
    """남은 시간을 사람이 읽는 단위로. 항상 **두 자리 이내**로 줄인다.

    `1시간 23분 45초`처럼 정밀하게 적지 않는 이유: 이 값은 관측한 속도에
    남은 개수를 곱한 어림이라 초 단위는 있지도 않은 정확도를 흉내 내는 것이다.
    실제로 쓸모 있는 판단은 "지금 기다릴까, 자고 올까" 수준이므로 그 정도만
    구분되면 된다."""

    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return i18n.t("duration.under_minute")
    minutes = int(seconds // 60)
    if minutes < 60:
        return i18n.t("duration.minutes", minutes=minutes)
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        if minutes:
            return i18n.t("duration.hours_minutes", hours=hours, minutes=minutes)
        return i18n.t("duration.hours", hours=hours)
    days, hours = divmod(hours, 24)
    return i18n.t("duration.days_hours", days=days, hours=hours)


def _page_box(page: QWidget) -> QVBoxLayout:
    """쪽 하나의 틀. 위쪽 설명 한 줄 + 나머지 전부를 쓰는 내용."""

    page.setObjectName("subPage")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 12, 0, 0)
    layout.setSpacing(8)
    return layout


def _caption() -> QLabel:
    label = QLabel()
    label.setObjectName("muted")
    label.setWordWrap(True)
    return label


def _table(columns: int) -> QTableWidget:
    # 폭 정책은 표마다 다르게 정하므로 여기서는 정하지 않는다.
    return widgets.read_only_table(columns, row_height=34, stretch_column=None)


def _root_note(root) -> str:
    """설명 끝에 붙이는 "경로는 어디 기준" 한 마디."""

    return "  ·  " + i18n.t("scan.paths_under", root=root) if root else ""


def _path_item(path, root) -> QTableWidgetItem:
    """계정 기준으로 줄인 경로 칸. 줄였으면 전체 경로를 툴팁에 둔다."""

    item = path_actions.path_item(formatting.relative_path(path, root), path)
    if item.text() != path:
        item.setToolTip(path)
    return item


# -- 용량 변화 한 줄 (상세 스캔 탭과 계정 상세 창이 같이 쓴다) -------------------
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


def _size_item(size_kb, account_kb) -> QTableWidgetItem:
    """크기 칸 - 계정에서의 몫만큼 가는 막대를 글자 왼쪽에 (`CellDelegate.BAR_ROLE`)."""

    item = widgets.NumericItem(formatting.format_kb(size_kb), size_kb)
    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    if account_kb and size_kb is not None:
        share = size_kb / account_kb
        item.setData(widgets.CellDelegate.BAR_ROLE, (share, "accent"))
        item.setToolTip(i18n.t("scan.size_share", pct=f"{share * 100:.1f}"))
    return item


# 요약 띠의 쌓은 막대에 따로 그리는 조각 수. 300개를 다 그리면 바코드가 된다.
STACK_PARTS = 20


def stack_parts(parts):
    """큰 것 `STACK_PARTS` 개는 따로, 나머지는 회색 한 덩어리 (툴팁에 몇 개·얼마)."""

    parts = list(parts)
    if len(parts) <= STACK_PARTS:
        return parts
    rest = parts[STACK_PARTS:]
    size = sum(part[0] for part in rest)
    return parts[:STACK_PARTS] + [(size, "neutral", i18n.t(
        "large.stack_rest", count=len(rest), size=formatting.format_kb(size)))]


def fit_table(table, most: int = 0) -> None:
    """줄이 몇 개뿐인 표가 칸을 다 차지해 빈 흰 면이 되지 않게 높이를 줄 수에 맞춘다.

    줄이 많으면 부모 틀이 허락하는 만큼 서고 나머지는 스크롤이다. `most` 를 주면 그
    줄 수까지만 세운다. 줄이 없으면 머리줄과 한 줄 자리만 남긴다."""

    rows = table.rowCount() if not most else min(table.rowCount(), most)
    height = table.horizontalHeader().sizeHint().height() + 2 * table.frameWidth() + 4
    if rows:
        height += sum(table.rowHeight(row) for row in range(rows))
    else:
        height += table.verticalHeader().defaultSectionSize()
    height += table.horizontalScrollBar().sizeHint().height()
    table.setMaximumHeight(height)


def partial_parts(entry) -> list:
    """덜 센 경로마다 몇 개를 왜 못 읽었나 (`partial_read.Partial`). 사유 글이 없는 예전
    요약이면 경로만."""

    details = getattr(entry, "partial_details", None) or [
        (path, None) for path in entry.partial_paths or []]
    return partial_read.describe_all(details)


def missing_text(tally) -> str:
    """'못 읽은 곳 1,234' - 작은 자리뿐이면 '참고 · 못 연 곳 3'."""

    if tally.unread:
        return i18n.t("unread.button", count=f"{tally.unread:,}")
    return i18n.t("unread.button_minor", count=f"{tally.minor:,}")


def missing_chips(entry, account) -> list:
    """이 계정 크기에 빠져 있는 못 읽은 곳을 알약 하나로 `[(글, 종류, 툴팁)]` - 없으면 `[]`.

    글은 '못 읽은 곳 25 · 권한 없음' (수와 가장 많은 까닭), 작은 자리뿐이면 조용한 '참고'. 수는 옆 메뉴 · 요약 · 현황 ·
    '못 읽은 곳 · 뺀 곳' 쪽과 같은 셈이다 (`unread.tally`) - 예전에는 '일부만 읽음 3곳' 처럼 폴더 수라 서로 달랐다. 폴더마다의
    보기는 툴팁에."""

    tally = unread.tally(entry, account.path)
    if not (tally.unread or tally.minor):
        return []
    text = missing_text(tally)
    reason = unread.main_reason(entry, account.path)
    tips = []
    if entry.failed_count:
        tips.append(scan_failure_text(entry))
    if entry.partial_paths:
        tips.append(partial_read.tooltip(partial_parts(entry), account.path))
    tips.append(i18n.t("unread.where_all"))
    return [(f"{text} · {unread.reason_name(reason)}" if reason else text,
             "tier_warn" if tally.unread else "soft", "\n\n".join(tips))]


def removed_item(path: str, size_kb) -> "widgets.NumericItem":
    """새로고침에서 없다고 본 줄의 크기 칸 - '없어짐' 알약. 표는 크기 큰 것부터라 정렬 값을
    0 보다 작게 둔다 (값 없음(None)은 내림차순에서 도리어 맨 위로 간다)."""

    item = widgets.NumericItem(i18n.t("paths.removed"), -1)
    item.setData(widgets.CellDelegate.CHIP_ROLE, (item.text(), "change_down"))
    when = path_check.gone_at(path)
    item.setToolTip(i18n.t(
        "paths.removed_tip",
        time=datetime.fromtimestamp(when).strftime("%m-%d %H:%M") if when else "-",
        size=formatting.format_kb(size_kb or 0)))
    return item


def removed_chip(sizes) -> tuple:
    """요약 띠 알약 - 새로고침에서 없어진 것 몇 개, 스캔이 잰 크기로 얼마."""

    sizes = list(sizes)
    return (i18n.t("paths.chip.removed", count=len(sizes), size=formatting.format_kb(sum(sizes))),
            "change_down", i18n.t("paths.chip.removed_tip"))


def _entry_for(snapshot, account_id):
    if snapshot is None or not account_id:
        return None
    return next(
        (item for item in snapshot.accounts if item.account_id == account_id), None
    )


def scan_failure_text(entry) -> str:
    """스캔에서 재지 못한 경로를 사유와 함께 몇 개 보여 준다.

    개수만 알려 주면 "왜?"에 답하지 못해 사용자가 할 수 있는 일이 없다."""

    lines = [i18n.t("scan.failed_warning", count=entry.failed_count)]
    for path, message in (getattr(entry, "failed_paths", None) or [])[:3]:
        first_line = (message or "").strip().splitlines()[0] if message else ""
        lines.append(f"  · {path} — {first_line}" if first_line else f"  · {path}")
    if entry.failed_count > 3:
        lines.append(i18n.t("scan.failed_more", count=entry.failed_count - 3))
    return "\n".join(lines)


# -- 1. 요약 -------------------------------------------------------------------
class SummaryPage(QWidget):
    """카드 넷과 살펴볼 것, 계정별 증감.

    표를 읽고 스스로 요약을 만들라고 하면 대부분 안 읽는다. 아침에 사람이
    실제로 묻는 넷을 카드 하나씩으로 세운다: 잘 돌았나, 얼마나 늘었나, 어느
    계정이, 손댈 것이 있나. 근거는 다른 탭에 그대로 있다.

    2026-12-05: 카드가 글자뿐이었고 살펴볼 것은 같은 회색 문장이 줄줄이였다 ("밋밋함").
    카드마다 아이콘 칸과 상태를 따르는 색 · 알약, 살펴볼 것은 줄마다 종류 알약 · 계정 ·
    오른쪽 값 · 아래 설명 (`visuals.ActionDelegate`, 홈의 '무엇부터 할까' 와 같은 모양), 옆에
    계정마다 지난 스캔 대비 막대 (`visuals.ChangeList`).

    2026-12-17 사용자 "항상 모든 것은 선택한 계정 내에서 보여 줘야지, 계정 상관없이 모두 합친 값은 원하던
    바가 아냐" - 화면 머리에서 고른 계정 하나 (`scan_digest.build(account_id=)`): 이 계정 지난 바퀴 · 이
    계정 증감 · 가장 많이 바뀐 폴더 · 이 계정 살펴볼 것, 옆 막대는 이 계정의 폴더, 지난밤은 이 계정의 칸만.
    계정을 안 고른 요약(계정이 없을 때)만 예전처럼 모든 계정."""

    # 살펴볼 것 한 줄을 눌렀다 (계정 id, 갈 탭).
    finding_chosen = pyqtSignal(str, int)
    # '못 읽은 곳 N' · '뺀 곳 N' 을 눌렀다 (`unread.GROUPS` 의 어느 묶음).
    unread_chosen = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # 고른 계정 (`show_digest`) - 빈 글이면 모든 계정의 요약
        self._account_id = ""
        layout = _page_box(self)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        self.card_run = widgets.StatCard(icon="moon", hue="scan")
        self.card_delta = widgets.StatCard(icon="trend", hue="report")
        self.card_biggest = widgets.StatCard(icon="users", hue="accounts")
        self.card_findings = widgets.StatCard(icon="warn", hue="")
        for card in (
            self.card_run, self.card_delta, self.card_biggest, self.card_findings
        ):
            cards.addWidget(card, 1)
        layout.addLayout(cards)

        # 지난밤 - 어느 계정을 어느 몫으로 언제부터 언제까지 (`night_story`, 2026-12-16)
        layout.addSpacing(6)
        self.night_box = QWidget()
        night = QVBoxLayout(self.night_box)
        night.setContentsMargins(0, 0, 0, 0)
        night.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.night_title = QLabel()
        self.night_title.setObjectName("sectionTitle")
        head.addWidget(self.night_title)
        self.night_when = QLabel()
        self.night_when.setObjectName("caption")
        head.addWidget(self.night_when)
        self.night_chips = QHBoxLayout()
        self.night_chips.setSpacing(4)
        head.addLayout(self.night_chips)
        head.addStretch(1)
        night.addLayout(head)
        self.night_note = QLabel()
        self.night_note.setObjectName("caption")
        self.night_note.setWordWrap(True)
        night.addWidget(self.night_note)
        self.night_line = overview_widgets.RunTimeline()
        self.night_line.chosen.connect(lambda account_id: self.finding_chosen.emit(account_id, TAB_OVERVIEW))
        # 함께 돈 계정이 많으면 줄이 늘어 창을 밀지 않게 굴린다 (화면 1080 px 이하).
        self.night_scroll = QScrollArea()
        self.night_scroll.setWidgetResizable(True)
        self.night_scroll.setFrameShape(QFrame.NoFrame)
        self.night_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.night_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.night_scroll.setWidget(self.night_line)
        night.addWidget(self.night_scroll)
        self.night_box.setVisible(False)
        layout.addWidget(self.night_box)

        layout.addSpacing(6)
        body = QHBoxLayout()
        body.setSpacing(18)
        left = QVBoxLayout()
        left.setSpacing(4)
        self.findings_caption = QLabel()
        self.findings_caption.setObjectName("sectionTitle")
        caption_row = QHBoxLayout()
        caption_row.setSpacing(8)
        caption_row.addWidget(self.findings_caption)
        # 이 계정 크기에 빠져 있는 곳 - 못 읽은 곳과 일부러 뺀 곳. 누르면 그 쪽 (`unread_page`).
        self._unread_group = unread.UNREAD
        self.unread_button = self._chip_button(lambda: self.unread_chosen.emit(self._unread_group))
        self.skipped_button = self._chip_button(lambda: self.unread_chosen.emit(unread.SKIPPED))
        for button in (self.unread_button, self.skipped_button):
            caption_row.addWidget(button)
        caption_row.addStretch(1)
        left.addLayout(caption_row)
        self.findings_hint = QLabel()
        self.findings_hint.setObjectName("caption")
        self.findings_hint.setWordWrap(True)
        left.addWidget(self.findings_hint)

        # 실패·권한 부족·튀는 파일·크게 는 계정을 한 목록으로 모은다. 한 줄을
        # 누르면 그 계정의 해당 탭으로 간다 - 요약이 근거로 가는 입구다.
        self.findings_list = QListWidget()
        self.findings_list.setObjectName("findings")
        self.findings_list.setFrameShape(QListWidget.NoFrame)
        self.findings_list.setSelectionMode(QListWidget.NoSelection)
        self.findings_list.setFocusPolicy(Qt.NoFocus)
        # 문장이 폭을 넘으면 옆으로 밀지 않고 접는다.
        self.findings_list.setWordWrap(True)
        self.findings_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.findings_list.setResizeMode(QListWidget.Adjust)
        self.findings_list.viewport().setCursor(Qt.PointingHandCursor)
        self.findings_list.itemClicked.connect(self._on_finding_clicked)
        # 한 줄을 알약(종류) + 계정 + 값 + 설명으로 그린다. 칸의 글자는 예전 문장 그대로.
        self.findings_list.setMouseTracking(True)
        self.findings_list.setItemDelegate(visuals.ActionDelegate(self.findings_list))
        left.addWidget(self.findings_list, 1)
        body.addLayout(left, 3)

        # 오른쪽 - 계정마다 지난 스캔 대비. 누르면 그 계정의 용량 변화.
        right = QVBoxLayout()
        right.setSpacing(4)
        self.growth_caption = QLabel()
        self.growth_caption.setObjectName("sectionTitle")
        right.addWidget(self.growth_caption)
        self.growth_hint = QLabel()
        self.growth_hint.setObjectName("caption")
        right.addWidget(self.growth_hint)
        self.growth_list = visuals.ChangeList()
        # 계정 하나면 줄이 폴더라 (id = 경로) 그 계정의 용량 변화로 간다.
        self.growth_list.chosen.connect(
            lambda row_id: self.finding_chosen.emit(self._account_id or row_id, TAB_GROWTH))
        holder = QWidget()
        holder.setObjectName("subPage")
        holder_box = QVBoxLayout(holder)
        holder_box.setContentsMargins(0, 4, 6, 0)
        holder_box.addWidget(self.growth_list)
        holder_box.addStretch(1)
        # 계정이 많으면 막대가 창 최소 높이를 끌어올리지 않게 굴린다.
        self.growth_scroll = QScrollArea()
        self.growth_scroll.setWidgetResizable(True)
        self.growth_scroll.setFrameShape(QFrame.NoFrame)
        self.growth_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.growth_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.growth_scroll.setWidget(holder)
        right.addWidget(self.growth_scroll, 1)
        self.growth_empty = QLabel()
        self.growth_empty.setObjectName("muted")
        self.growth_empty.setWordWrap(True)
        self.growth_empty.setVisible(False)
        right.addWidget(self.growth_empty)
        right.addStretch(0)
        body.addLayout(right, 2)
        layout.addLayout(body, 1)

    @staticmethod
    def _chip_button(call) -> QPushButton:
        button = QPushButton()
        button.setObjectName("chipButton")
        button.setProperty("flat", True)      # 고르는 메뉴가 아니다 - 오른쪽에 화살표 자리가 없다
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda _checked=False: call())
        button.setVisible(False)
        return button

    def retranslate(self) -> None:
        self.findings_caption.setText(i18n.t("digest.findings_heading"))
        self.findings_hint.setText(i18n.t("digest.findings_hint"))
        one = bool(self._account_id)
        self.growth_caption.setText(i18n.t("digest.folders_heading" if one else "digest.growth_heading"))
        self.growth_hint.setText(i18n.t("digest.folders_hint" if one else "digest.growth_hint"))

    def show_digest(self, digest, root: str = "") -> None:
        """아침에 사람이 실제로 묻는 것은 넷뿐이다 - 잘 돌았나, 얼마나 늘었나,
        어느 계정이, 손댈 것이 있나. 표 셋을 읽고 스스로 요약을 만들게 하는
        대신 답을 먼저 세운다. 계정 하나로 좁힌 요약이면 (`digest.account_id`) 그 계정의 넷 -
        `root` 는 그 계정 경로 (폴더를 계정 안 경로로)."""

        self._account_id = digest.account_id
        if digest.account_id:
            self._show_account(digest, root)
            return

        # 1. 잘 돌았나
        self.card_run.set_label(i18n.t("digest.run"))
        if digest.is_running:
            self.card_run.show_value(
                i18n.t("digest.running"), i18n.t("digest.running_detail")
            )
            self.card_run.set_hue("scan")
            self.card_run.set_chips([])
        elif digest.scanned_at:
            look = RUN_LOOKS.get(digest.run_status, ("", "soft"))
            self.card_run.show_value(
                formatting.scan_label(digest.scanned_at),
                i18n.t("digest.run_took", duration=self._duration_text(digest.run_seconds)),
            )
            self.card_run.set_hue(look[0])
            self.card_run.set_chips(
                [(status_text(digest.run_status), look[1])] if digest.run_status else [])
        else:
            # 아직 한 번도 안 끝났다. '-' 를 세우고 무엇을 하면 되는지 적는다 -
            # 빈 카드는 고장으로 읽힌다.
            self.card_run.show_value("-", i18n.t("digest.never_run"))
            self.card_run.set_hue("")
            self.card_run.set_chips([])

        # 2. 얼마나 늘었나 - 늘어난 계정·줄어든 계정 수를 알약으로.
        self.card_delta.set_label(i18n.t("digest.delta"))
        compared = [item for item in digest.growth if item.delta_kb is not None]
        if digest.total_delta_kb is None:
            self.card_delta.show_value("-", i18n.t("digest.no_compare"))
            self.card_delta.set_chips([])
        else:
            self.card_delta.show_value(
                formatting.format_kb_delta(digest.total_delta_kb),
                i18n.t("digest.delta_detail", count=digest.accounts_compared),
                # 늘어난 것만 물들인다. 줄어든 것은 좋은 소식이라 경고가 아니다.
                color=(
                    theme.CHANGE_UP if digest.total_delta_kb > 0 else None
                ),
            )
            grown = sum(1 for item in compared if item.delta_kb > 0)
            shrunk = sum(1 for item in compared if item.delta_kb < 0)
            chips = []
            if grown:
                chips.append((i18n.t("digest.chip.grown", count=grown), "change_up"))
            if shrunk:
                chips.append((i18n.t("digest.chip.shrunk", count=shrunk), "change_down"))
            self.card_delta.set_chips(chips)

        # 3. 어느 계정이 - 그 계정이 지난번보다 몇 % 늘었나를 알약으로.
        self.card_biggest.set_label(i18n.t("digest.biggest"))
        biggest = digest.biggest
        if biggest is None:
            self.card_biggest.show_value("-", i18n.t("digest.no_compare"))
            self.card_biggest.set_chips([])
        else:
            self.card_biggest.show_value(
                biggest.name,
                i18n.t(
                    "digest.biggest_detail",
                    delta=formatting.format_kb_delta(biggest.delta_kb),
                    total=formatting.format_kb(biggest.total_kb),
                ),
            )
            self.card_biggest.set_chips(self._growth_chip(biggest))

        self._show_finding_card(digest)
        self._show_findings(digest)
        self._show_growth(compared)

    def _show_finding_card(self, digest) -> None:
        # 4. 손댈 것 - 종류마다 몇 건인지 알약 둘.
        self.card_findings.set_label(i18n.t("digest.findings"))
        if not digest.findings:
            self.card_findings.show_value("0", i18n.t("digest.findings_none"))
            self.card_findings.set_hue("tier_normal")
            self.card_findings.set_icon("check")
            self.card_findings.set_chips([])
        else:
            self.card_findings.show_value(
                str(len(digest.findings)),
                i18n.t("digest.findings_detail", urgent=digest.urgent_count),
                color=theme.tier_text(tiers.ALERT) if digest.urgent_count else None,
            )
            self.card_findings.set_hue("tier_alert" if digest.urgent_count else "tier_warn")
            self.card_findings.set_icon("warn")
            counts = {}
            for finding in digest.findings:
                counts[finding.kind] = counts.get(finding.kind, 0) + 1
            chips = []
            for kind, (key, chip_kind) in FINDING_CHIPS.items():
                if counts.get(kind):
                    chips.append((f"{i18n.t(key)} {counts[kind]}", chip_kind))
            self.card_findings.set_chips(chips[:3])

    def _show_account(self, digest, root: str) -> None:
        """계정 하나 - 이 계정 지난 바퀴 · 이 계정 증감 · 가장 많이 바뀐 폴더 · 이 계정 살펴볼 것."""

        name = digest.account_name or digest.account_id
        # 1. 이 계정 지난 바퀴 - 언제 끝냈나, 재는 데 얼마 (나눠 쟀으면 며칠에 걸쳐), 지금 도는 바퀴는 어디까지.
        self.card_run.set_label(i18n.t("digest.account_run"))
        if digest.scanned_at:
            took, span = name, self._duration_text(digest.pass_seconds) if digest.pass_seconds is not None else ""
            if digest.need_seconds:
                need = formatting.length_text(digest.need_seconds)
                took = i18n.t("digest.account_run_need", need=need)
                if digest.stretches > 1 and span:
                    took = i18n.t("digest.account_run_split", need=need, count=digest.stretches, duration=span)
            elif span:
                took = i18n.t("digest.account_run_took", duration=span)
            self.card_run.show_value(formatting.scan_label(digest.scanned_at), took)
            self.card_run.set_hue("scan")
        else:
            self.card_run.show_value("-", i18n.t("digest.account_never", account=name))
            self.card_run.set_hue("")
        chips = []
        if digest.working_total and digest.working_done < digest.working_total:
            share = digest.working_share
            percent = int(100 * (digest.working_done / digest.working_total if share is None else share))
            chips.append((i18n.t("digest.account_working", percent=percent), "doing",
                          i18n.t("digest.account_working_tip", done=digest.working_done,
                                 total=digest.working_total)))
        self.card_run.set_chips(chips)

        # 2. 이 계정 증감 - 지난 바퀴 대비, 몇 %.
        growth = digest.growth[0] if digest.growth else None
        self.card_delta.set_label(i18n.t("digest.account_delta"))
        if growth is None or growth.delta_kb is None:
            self.card_delta.show_value("-", i18n.t("digest.no_compare"))
            self.card_delta.set_chips([])
        else:
            self.card_delta.show_value(
                formatting.format_kb_delta(growth.delta_kb),
                i18n.t("digest.account_delta_detail", total=formatting.format_kb(growth.total_kb)),
                color=theme.CHANGE_UP if growth.delta_kb > 0 else None)
            self.card_delta.set_chips(self._growth_chip(growth))

        # 3. 가장 많이 바뀐 폴더 - 이름만 크게, 계정 안 경로는 툴팁.
        self.card_biggest.set_label(i18n.t("digest.account_folder"))
        top = digest.folders[0] if digest.folders else None
        if top is None:
            self.card_biggest.show_value("-", i18n.t("digest.no_compare"))
            self.card_biggest.setToolTip("")
        else:
            inside = formatting.relative_path(top.path, root) if root else top.path
            self.card_biggest.show_value(
                inside.rstrip("/").rsplit("/", 1)[-1] or inside,
                i18n.t("digest.biggest_detail", delta=formatting.format_kb_delta(top.delta_kb),
                       total=formatting.format_kb(top.current_kb)),
                color=theme.CHANGE_UP if top.delta_kb > 0 else theme.CHANGE_DOWN)
            self.card_biggest.setToolTip(top.path)
        self.card_biggest.set_chips([])

        # 4. 이 계정 살펴볼 것 - 모든 계정 때와 같은 꼴.
        self._show_finding_card(digest)
        self._show_findings(digest)
        rows = [(item.path, formatting.relative_path(item.path, root) if root else item.path, item.delta_kb,
                 i18n.t("digest.folder_tip", path=item.path, delta=formatting.format_kb_delta(item.delta_kb),
                        total=formatting.format_kb(item.current_kb)))
                for item in digest.folders]
        self.growth_list.set_rows(rows)
        self.growth_scroll.setVisible(bool(rows))
        self.growth_empty.setVisible(not rows)
        self.growth_empty.setText(i18n.t("digest.no_compare"))

    def show_unread(self, tally) -> None:
        """'못 읽은 곳 N' · '뺀 곳 N' 알약 (`unread.Tally`) - 없는 것은 숨긴다.

        작은 자리(1GB 미만 폴더 안이거나 . 으로 시작하는 숨김)는 수에 넣지 않고 툴팁에 따로 - 그것뿐이면 흐린
        '참고 · 못 연 곳 N' (2026-12-21 사용자 "1GB 미만이면 그냥 참고 차원으로")."""

        self._unread_group = unread.UNREAD if tally.unread else unread.MINOR
        lines = [i18n.t("unread.button_tip")]
        if tally.minor:
            lines.append(i18n.t("unread.minor_count", count=f"{tally.minor:,}"))
        self.unread_button.setVisible(bool(tally.unread or tally.minor))
        self.unread_button.setText(missing_text(tally))
        self.unread_button.setToolTip("\n".join(lines))
        self.unread_button.setProperty("tone", "warn" if tally.unread else "quiet")
        self.skipped_button.setVisible(bool(tally.skipped))
        self.skipped_button.setText(i18n.t("unread.button_skipped", count=f"{tally.skipped:,}"))
        self.skipped_button.setToolTip(i18n.t("unread.button_skipped_tip"))
        self.skipped_button.setProperty("tone", "plain")
        for button in (self.unread_button, self.skipped_button):
            button.style().unpolish(button)
            button.style().polish(button)

    # 지난밤 칸이 한꺼번에 보이는 줄 수 - 넘으면 굴린다
    NIGHT_ROWS_SHOWN = 4
    # 칸 결과 -> 오른쪽 끝 띠 (`RunTimeline.MARKS`)
    NIGHT_MARKS = {
        night_story.OUT_DONE: "done", night_story.OUT_CARRY: "carry", night_story.OUT_RUNNING: "running",
        night_story.OUT_UNAVAILABLE: "warn", night_story.OUT_FAILED: "bad", night_story.OUT_CUT: "bad",
    }
    # 결과 알약 `(결과, 알약 종류)` - 이 차례로
    NIGHT_OUTCOME_CHIPS = (
        (night_story.OUT_DONE, "tier_normal"), (night_story.OUT_CARRY, "doing"),
        (night_story.OUT_RUNNING, "doing"), (night_story.OUT_NOT_REACHED, "soft"),
        (night_story.OUT_UNAVAILABLE, "tier_alert"), (night_story.OUT_FAILED, "tier_emergency"),
        (night_story.OUT_CUT, "tier_emergency"), (night_story.RESULT_NOT_OPENED, "soft"),
    )

    def show_night(self, story, account_id: str = "", name: str = "") -> None:
        """지난밤 - 머리 한 줄(때 · 알약)과 시간 막대. 이야기가 없으면 숨긴다. `account_id` 면 그
        계정의 칸만 (`night_story.Story.only`) - 그 밤 차례에 없었으면 그렇다고 한 줄."""

        self.night_box.setVisible(story is not None)
        widgets.clear_layout(self.night_chips)
        if story is None:
            return
        whole = story
        if account_id:
            story = story.only(account_id)
        self.night_title.setText(i18n.t(f"night.title.{story.mode}"))
        self.night_when.setText(self._night_when(story))
        missing = whole.journaled and not story.journaled
        self.night_note.setVisible(not story.journaled)
        self.night_scroll.setVisible(story.journaled)
        if not story.journaled:
            self.night_note.setText(i18n.t("night.not_in_run", account=name or account_id) if missing
                                    else i18n.t("night.not_journaled"))
            return
        for text, kind, tip in self._night_chips(story, account_id):
            chip = overview_widgets.Chip(text, kind)
            chip.setToolTip(tip)
            self.night_chips.addWidget(chip)
        items = []
        for row, block in story.placed():
            end = block.ended or story.ended or story.now or block.started
            items.append((row, block.started, end, block.backup, self._night_mark(block), block.name,
                          self._night_tip(block), block.account_id))
        axis_end = story.ended or story.now or story.started
        self.night_line.set_story(story.started or axis_end, axis_end, story.lanes, items, story.holds)
        shown = min(story.lanes, self.NIGHT_ROWS_SHOWN)
        self.night_scroll.setFixedHeight(shown * self.night_line.LANE + self.night_line.AXIS + 4)

    def _night_mark(self, block) -> str:
        mark = self.NIGHT_MARKS.get(block.outcome, "")
        if mark in ("done", "carry") and block.unread:
            return "warn"
        return mark

    @staticmethod
    def _clock(moment) -> str:
        return moment.strftime("%m/%d %H:%M") if moment else "?"

    def _night_when(self, story) -> str:
        start = self._clock(story.started)
        if story.running:
            return i18n.t("night.when_running", start=start)
        seconds = (story.ended - story.started).total_seconds() if story.started and story.ended else None
        return i18n.t("night.when", start=start, end=self._clock(story.ended),
                      duration=self._duration_text(seconds))

    def _night_chips(self, story, account_id: str = "") -> list:
        """`[(글, 알약 종류, 툴팁)]` - 몫 둘, 결과, 앞당긴 백업, 함께 돈 수, 안전장치. 계정을 골랐으면 함께 돈 수
        자리에 그 계정이 읽은 파일 · 분당 파일 · 세기 · 기대 대비."""

        chips = []
        names = {}
        for block in story.blocks:
            names.setdefault(block.share, []).append(block.name)
            names.setdefault(block.result, []).append(block.name)
        shares = story.shares()
        for share in ("project", "backup"):
            if shares.get(share):
                chips.append((i18n.t(f"night.chip.{share}", count=shares[share]), share,
                              i18n.t(f"night.chip.{share}_tip") + "\n" + ", ".join(names.get(share, []))))
        counts = story.counts()
        for outcome, kind in self.NIGHT_OUTCOME_CHIPS:
            if counts.get(outcome):
                chips.append((i18n.t(f"night.out.{outcome}", count=counts[outcome]), kind,
                              i18n.t(f"night.out.{outcome}_tip") + "\n" + ", ".join(names.get(outcome, []))))
        pulled = story.pulled_backups
        if pulled:
            chips.append((i18n.t("night.chip.pulled", count=len(pulled)), "tier_warn",
                          i18n.t("night.chip.pulled_tip") + "\n" + ", ".join(block.name for block in pulled)))
        if account_id:
            chips += [chip for block in story.blocks for chip in self._speed_chips(block.speed)]
        else:
            chips.append((i18n.t("night.chip.lanes", count=story.lanes), "soft",
                          i18n.t("night.chip.lanes_tip", parallel=story.parallel)))
        if story.holds or story.downs:
            chips.append((i18n.t("night.chip.guard", holds=len(story.holds), downs=story.downs), "tier_alert",
                          i18n.t("night.chip.guard_tip", lowest=story.lowest or "-")))
        return chips

    @staticmethod
    def _speed_chips(speed) -> list:
        """고른 계정 하나가 얼마나 빨리 읽었나 (`read_speed`) - 모르면 없다."""

        if speed is None or speed.count is None:
            return []
        tip = read_speed.tip(speed)
        chips = [(i18n.t("rate.files", count=read_speed.files_text(speed)), "soft", tip)]
        if speed.per_minute is not None:
            chips.append((read_speed.rate_text(speed), "soft", tip))
        level, verdict = read_speed.level_chip(speed), read_speed.verdict_chip(speed)
        if level is not None:
            note = read_speed.level_note(speed)
            chips.append((f"{level[0]} · {note}" if note else level[0], level[1], read_speed.level_tip(speed)))
        return chips + ([(*verdict, tip)] if verdict is not None else [])

    def _night_tip(self, block) -> str:
        lines = [f"{block.name} · {i18n.t('night.share.' + block.share)}"]
        lines.append(i18n.t("night.tip.span", start=self._clock(block.started), end=self._clock(block.ended),
                            duration=self._duration_text(block.seconds)))
        lines.append(i18n.t("night.tip.why", reason=i18n.t(f"night.reason.{block.reason}")))
        lines.append(i18n.t("night.tip.result", result=i18n.t(f"night.result.{block.result}")))
        if block.done_dirs is not None:
            lines.append(i18n.t("night.tip.dirs", done=block.done_dirs or 0, failed=block.failed_dirs or 0,
                                partial=block.partial_dirs or 0, left=block.left_dirs or 0))
        if block.volume:
            lines.append(i18n.t("night.tip.volume", volume=block.volume))
        speed = read_speed.line(block.speed)
        if speed:
            lines.append(speed)
        lines.append(i18n.t("night.tip.click"))
        return "\n".join(lines)

    @staticmethod
    def _growth_chip(growth) -> list:
        """지난번 크기 대비 몇 % 늘었나. 지난번이 0 이면 (새로 생긴 계정) 알약 없음."""

        before = (growth.total_kb or 0) - (growth.delta_kb or 0)
        if before <= 0 or not growth.delta_kb:
            return []
        pct = growth.delta_kb * 100 / before
        text = f"{pct:+.0f}%" if abs(pct) >= 10 else f"{pct:+.1f}%"
        return [(text, "change_up" if pct > 0 else "change_down")]

    def _show_growth(self, compared) -> None:
        """오른쪽 막대 - 견준 계정만, 많이 는 순 (`scan_digest.build` 가 정렬해 둔다)."""

        rows = [
            (item.account_id, item.name, item.delta_kb,
             i18n.t("digest.growth_tip", name=item.name,
                    delta=formatting.format_kb_delta(item.delta_kb),
                    total=formatting.format_kb(item.total_kb)))
            for item in compared
        ]
        self.growth_list.set_rows(rows)
        self.growth_scroll.setVisible(bool(rows))
        self.growth_empty.setVisible(not rows)
        self.growth_empty.setText(i18n.t("digest.no_compare"))

    def _show_findings(self, digest) -> None:
        self.retranslate()
        self.findings_list.clear()
        if not digest.findings:
            item = QListWidgetItem(i18n.t("digest.findings_empty"))
            item.setForeground(QColor(theme.TEXT_MUTED))
            self.findings_list.addItem(item)
            return
        for finding in digest.findings:
            text = self._finding_text(finding)
            item = QListWidgetItem(text)
            if finding.urgent:
                item.setForeground(QColor(theme.tier_text(tiers.ALERT)))
            item.setToolTip(text + (chr(10) + finding.path if finding.path else ""))
            item.setData(FINDING_ACCOUNT_ROLE, finding.account_id)
            item.setData(FINDING_TAB_ROLE, FINDING_TABS.get(finding.kind, TAB_GROWTH))
            item.setData(visuals.ActionDelegate.CARD_ROLE, self._finding_card(finding, text))
            self.findings_list.addItem(item)

    @staticmethod
    def _finding_card(finding, text: str) -> dict:
        """살펴볼 것 한 줄의 카드 재료 - 종류 알약, 계정, 오른쪽 값, 아래 설명.

        설명은 문장에서 앞의 `계정: ` 을 뗀 것이다 - 계정은 제목에 이미 있다."""

        key, chip_kind = FINDING_CHIPS.get(finding.kind, ("digest.chip.growth", "soft"))
        metric, metric_tier, metric_change = "", None, False
        if finding.kind == scan_digest.FINDING_PARTIAL and getattr(finding, "minor", False):
            # 작은 자리뿐 - 참고로만 (흐린 알약, 노랑 수 없이)
            key, chip_kind = "digest.chip.partial_minor", "soft"
            metric = i18n.t("digest.metric.places", count=finding.count)
        elif finding.kind in (scan_digest.FINDING_FAILED, scan_digest.FINDING_PARTIAL):
            metric = i18n.t("digest.metric.places", count=finding.count)
            metric_tier = tiers.EMERGENCY if finding.kind == scan_digest.FINDING_FAILED else tiers.WARN
        elif finding.kind == scan_digest.FINDING_GROWTH:
            metric = formatting.format_kb_delta(finding.delta_kb)
            metric_change = True
        elif finding.size_kb:
            metric = formatting.format_kb(finding.size_kb)
        prefix = f"{finding.account}: "
        detail = text[len(prefix):] if text.startswith(prefix) else text
        return {
            "level": 1 if finding.urgent else 2,
            "chip": (i18n.t(key), chip_kind),
            "title": finding.account,
            "metric": metric,
            "metric_tier": metric_tier,
            "metric_change": metric_change,
            "detail": detail,
        }

    def _on_finding_clicked(self, item) -> None:
        """살펴볼 것 한 줄에서 그 계정의 해당 탭으로 간다.

        요약만 있고 근거로 가는 길이 없으면, 사람이 계정 이름을 외워 콤보에서
        다시 찾아야 한다. 그러면 요약은 읽고 끝나는 글이 된다."""

        account_id = item.data(FINDING_ACCOUNT_ROLE)
        if not account_id:
            return
        self.finding_chosen.emit(account_id, item.data(FINDING_TAB_ROLE) or TAB_GROWTH)

    @staticmethod
    def _finding_text(finding) -> str:
        """살펴볼 것 한 줄을 사람 문장으로.

        표의 한 행이 아니라 문장으로 쓰는 것은 의도다 - 이 목록은 훑어보라고
        있는 것이고, 훑을 때는 열을 따라 읽는 것보다 문장이 빠르다."""

        if finding.kind == scan_digest.FINDING_UNAVAILABLE:
            return formatting.unavailable_text(
                finding.reason, finding.detail, finding.when, finding.account
            )
        if finding.kind == scan_digest.FINDING_FAILED:
            return i18n.t(
                "digest.item.failed", account=finding.account, count=finding.count
            )
        if finding.kind == scan_digest.FINDING_PARTIAL:
            return i18n.t(
                "digest.item.partial_minor" if getattr(finding, "minor", False) else "digest.item.partial",
                account=finding.account, count=finding.count
            )
        if finding.kind == scan_digest.FINDING_LARGE_FILE:
            if finding.delta_kb is not None:
                change = formatting.format_kb_delta(finding.delta_kb)
            elif finding.compared:
                change = i18n.t("large.new")
            else:
                # 첫 스캔 - 견줄 목록이 없다. 눈에 띈 까닭은 비중뿐이다.
                change = i18n.t("large.reason.share", pct=f"{finding.pct or 0:.0f}")
            return i18n.t(
                "digest.item.large_file",
                account=finding.account,
                # 이름만이면 run 이 다른 같은 이름(`d3plot01`)이 구별되지 않는다 - run 을 곁들인다
                name=path_fit.place_name(finding.path),
                size=formatting.format_kb(finding.size_kb),
                change=change,
            )
        if finding.kind == scan_digest.FINDING_COLD:
            return i18n.t(
                "digest.item.cold",
                account=finding.account,
                name=path_fit.place_name(finding.path),
                size=formatting.format_kb(finding.size_kb),
                days=finding.count,
                newest=formatting.epoch_date_text(finding.when),
            )
        return i18n.t(
            "digest.item.growth",
            account=finding.account,
            delta=formatting.format_kb_delta(finding.delta_kb),
            total=formatting.format_kb(finding.size_kb),
        )

    @staticmethod
    def _duration_text(seconds) -> str:
        if seconds is None:
            return i18n.t("common.none")
        hours, rest = divmod(int(seconds), 3600)
        minutes = rest // 60
        if hours:
            return i18n.t("digest.duration_hm", hours=hours, minutes=minutes)
        return i18n.t("digest.duration_m", minutes=minutes)


# -- 2. 계정별 -------------------------------------------------------------------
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
        layout = _page_box(self)
        # 이번 바퀴 - 찾은 용량 합계, 진행률, 계정마다 몫 (`visuals.SummaryBand`).
        self.share = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.share, icon="users", hue="scan")
        self.band.setVisible(False)
        layout.addWidget(self.band)
        self.caption = _caption()
        layout.addWidget(self.caption)

        table = _table(len(SCAN_ACCOUNT_COLUMN_KEYS))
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


# -- 3. 증가 경로 ---------------------------------------------------------------
class GrowthPage(QWidget):
    """고른 계정의 경로별 증감. 비교할 이전 스캔이 없으면 큰 경로."""

    def __init__(self, parent=None, compact: bool = False):
        super().__init__(parent)
        # 좁은 자리(계정 상세 창) - 칸을 좁히고, 위에 이미 있는 계정 경로는 되풀이하지 않는다.
        self._compact = compact
        layout = _page_box(self)
        # 계정 전체가 얼마나 변했나 - 큰 값과 전후 막대 (`visuals.SummaryBand`).
        self.delta_bar = visuals.DeltaBar()
        self.band = visuals.SummaryBand(self.delta_bar, icon="trend", hue="report")
        layout.addWidget(self.band)
        self.caption = _caption()
        layout.addWidget(self.caption)
        self._warning_chips = []

        table = _table(len(GROWTH_COLUMN_KEYS))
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
        entry = _entry_for(snapshot, account.account_id)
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
        notice = "" if self._compact else _root_note(account.path)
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
            self.table.setItem(index, GROWTH_PATH, _path_item(row["path"], account.path))
            self.table.setItem(index, GROWTH_SIZE, _size_item(current_kb, account_kb))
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
            self.table.setItem(index, GROWTH_PATH, _path_item(row["path"], account.path))
            self.table.setItem(index, GROWTH_SIZE, _size_item(row["size_kb"], account_kb))
            self.table.setItem(index, GROWTH_DELTA, widgets.NumericItem(dash, None))
            self.table.setItem(index, GROWTH_TREND, trend_item(
                (getattr(entry, "folder_trends", None) or {}).get(row["path"])))
            self.table.setItem(index, GROWTH_FOCUS, QTableWidgetItem(""))
        return GROWTH_SIZE


# -- 4. 큰 파일 -------------------------------------------------------------------
class LargeFilesPage(QWidget):
    """가장 큰 파일 표.

    디렉터리 합계만 보면 300GB 짜리가 고른 파일 3천 개인지 한 파일이
    280GB 인지 구분되지 않는다. 후자는 사람이 바로 손댈 수 있는 것이라
    따로 보여 줄 값어치가 있다."""

    def __init__(self, parent=None, compact: bool = False):
        super().__init__(parent)
        self._compact = compact
        layout = _page_box(self)
        # 큰 파일들이 계정에서 얼마를 차지하나 - 큰 값과 쌓은 막대, 까닭별 알약.
        self.stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.stack)
        layout.addWidget(self.band)
        self.caption = _caption()
        self.caption.setToolTip(i18n.t("large.tip"))
        layout.addWidget(self.caption)

        table = _table(len(LARGE_COLUMN_KEYS))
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
        entry = _entry_for(snapshot, account.account_id if account else None)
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
        self.caption.setText(heading + ("" if self._compact else _root_note(root)))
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
            + ("" if self._compact else _root_note(root)))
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


# -- 큰 폴더 -------------------------------------------------------------------
class LargeDirsPage(QWidget):
    """바로 든 파일이 많은 폴더 - 깊이와 상관없이, 큰 것부터.

    큰 파일 표는 파일 하나하나가 커야 잡힌다. 100MB 짜리 수백 개나 작은 파일 수만 개가
    한 폴더에 모이면 수백 GB 인데 어느 목록에도 안 든다. 순회가 폴더마다 '바로 든 파일'
    의 합을 세므로 그 큰 것을 모았다 (`walker.LARGEST_DIRS_KEPT`). 하위 폴더까지 합친
    크기와 구조는 '폴더 펼쳐 보기' (트리)가 보여 준다."""

    def __init__(self, parent=None, compact: bool = False):
        super().__init__(parent)
        self._compact = compact
        layout = _page_box(self)
        self.stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.stack)
        self.band.setVisible(False)
        layout.addWidget(self.band)
        self.caption = _caption()
        self.caption.setToolTip(i18n.t("dirs.tip"))
        layout.addWidget(self.caption)

        table = _table(len(DIR_COLUMN_KEYS))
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
        entry = _entry_for(snapshot, account.account_id if account else None)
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
                             + ("" if self._compact else _root_note(root)))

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


# 이보다 파일이 많이 든 폴더는 알약으로 센다 ("파일 1만 개 넘는 폴더 N").
MANY_FILES = 10000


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


# -- run 폴더 ------------------------------------------------------------------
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
        layout = _page_box(self)
        self.stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.stack)
        self.band.setVisible(False)
        layout.addWidget(self.band)
        self.caption = _caption()
        self.caption.setToolTip(i18n.t("runs.tip"))
        layout.addWidget(self.caption)

        table = _table(len(RUN_COLUMN_KEYS))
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
        entry = _entry_for(snapshot, account.account_id if account else None)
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
                                        else _root_note(blocks[0][1] if blocks else "")))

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


# -- 6. 사람별 ----------------------------------------------------------------
class OwnersPage(QWidget):
    """계정을 사람(파일 주인)별로 - "누가 채웠나".

    한 계정을 여럿이 쓰면 "이 계정이 32TB" 다음 질문은 늘 "누가?" 였고, 확인 명령을
    돌려 주인을 하나씩 봐야 했다. 순회가 같은 stat 에서 센 것이다 (`walker` owners)."""

    def __init__(self, parent=None, compact: bool = False):
        super().__init__(parent)
        self._compact = compact
        layout = _page_box(self)
        self.stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.stack)
        self.band.setVisible(False)
        layout.addWidget(self.band)
        self.caption = _caption()
        layout.addWidget(self.caption)
        table = _table(len(OWNER_COLUMN_KEYS))
        header = table.horizontalHeader()
        header.setSectionResizeMode(OWNER_NAME, QHeaderView.Stretch)
        for column, width in ((OWNER_SIZE, 140 if compact else 200), (OWNER_DELTA, 150 if compact else 190)):
            header.setSectionResizeMode(column, QHeaderView.Interactive)
            table.setColumnWidth(column, width)
        header.setSectionResizeMode(OWNER_FILES, QHeaderView.ResizeToContents)
        self.cells = widgets.ChangeBarDelegate(table)
        table.setItemDelegate(self.cells)
        table.setSortingEnabled(True)
        self.table = table
        layout.addWidget(table, 1)
        layout.addStretch(0)

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in OWNER_COLUMN_KEYS])

    def show_account(self, snapshot, account) -> None:
        entry = _entry_for(snapshot, account.account_id if account else None)
        if entry is None:
            self.show_owners([], account.name if account else "", None)
            return
        self.show_owners(list(getattr(entry, "owners", None) or []), entry.account_name,
                         getattr(entry, "current_measured_kb", None))

    def show_owners(self, rows, account_name: str, total_kb) -> None:
        table = self.table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        if not rows:
            self.band.setVisible(False)
            self.caption.setText(i18n.t("owners.none", account=account_name))
            fit_table(table)
            return
        rows = sorted(rows, key=lambda row: -row["size_kb"])
        total = total_kb or sum(row["size_kb"] for row in rows) or 1
        top = rows[0]
        band = self.band
        band.setVisible(True)
        band.caption.setText(i18n.t("owners.band.title"))
        band.set_value(top["name"])
        band.sub.setText(i18n.t(
            "owners.band.sub", size=formatting.format_kb(top["size_kb"]),
            pct=f"{top['size_kb'] / total * 100:.0f}",
        ))
        self.stack.set_parts([
            # 주황은 위험(등급)에만 - 가장 많이 쓰는 사람은 파랑, 나머지는 회색.
            (row["size_kb"], "accent" if index == 0 else "neutral",
             f"{row['name']} · {formatting.format_kb(row['size_kb'])}")
            for index, row in enumerate(rows)
        ], total)
        band.set_chips([(i18n.t("owners.chip.count", count=len(rows)), "soft", "")])
        self.caption.setText(i18n.t("owners.caption", account=account_name))
        changes = [abs(row["size_kb"] - row["previous_kb"]) for row in rows
                   if row.get("previous_kb") is not None]
        self.cells.scale = max(changes, default=0)
        table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            name = QTableWidgetItem(row["name"])
            name.setToolTip(f"uid {row['uid']}")
            table.setItem(index, OWNER_NAME, name)
            size = widgets.NumericItem(formatting.format_kb(row["size_kb"]), row["size_kb"])
            size.setData(widgets.CellDelegate.BAR_ROLE, (row["size_kb"] / total, "accent"))
            size.setToolTip(i18n.t("scan.size_share", pct=f"{row['size_kb'] / total * 100:.1f}"))
            table.setItem(index, OWNER_SIZE, size)
            previous = row.get("previous_kb")
            if previous is None:
                delta = widgets.NumericItem(i18n.t("common.none"), None)
            else:
                change = row["size_kb"] - previous
                delta = widgets.NumericItem(formatting.format_kb_delta(change), change)
                delta.setData(widgets.CellDelegate.VALUE_ROLE, change)
                delta.setForeground(QColor(
                    theme.CHANGE_UP if change > 0 else theme.CHANGE_DOWN if change < 0
                    else theme.TEXT_MUTED))
            table.setItem(index, OWNER_DELTA, delta)
            files = widgets.NumericItem(f"{row['file_count']:,}", row["file_count"])
            table.setItem(index, OWNER_FILES, files)
            for column in (OWNER_SIZE, OWNER_DELTA, OWNER_FILES):
                table.item(index, column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        widgets.sort_rows(table, OWNER_SIZE)
        fit_table(table)
