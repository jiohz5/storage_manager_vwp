"""상세 스캔 쪽들이 같이 쓰는 것 - 쪽 번호, 쪽의 틀, 칸 만들기, 못 읽은 곳 알약.

쪽 하나가 파일 하나다 (2027-01-02 에 `scan_pages.py` 2,874줄을 나눴다):

| 파일 | 쪽 |
|---|---|
| `overview_page` · `summary_page` · `recent_page` | 현황 · 요약 · 최근 늘어난 곳 |
| `accounts_page` · `guide_page` · `growth_page` | 계정별 · 정리 지침 · 용량 변화 |
| `files_page` · `runs_page` | 큰 파일 · 큰 폴더, run 폴더별 · run 안 보기 |
| `history_page` | 과제 이력 (`run_ledger`) |
| `owners_page` · `people_page` · `verify_page` · `unread_page` | 사람별(표 · 모아 보기) · 검증별 · 못 읽은 곳 |

**쪽은 그리기만 한다** - 무엇을 그릴지(스냅샷, 고른 계정)는 탭(`scan_tab`)이 넘겨 주고, 사람이 고른 것은 신호로
알린다. 쪽은 다른 쪽도, 탭의 계정 고르기도 모른다. 여기는 어느 쪽도 들여오지 않는다."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from ..qt.QtCore import Qt
from ..qt.QtWidgets import QLayout, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from .. import formatting, i18n, path_check, scan_digest
from .. import partial_read, unread
from . import path_actions, shell, widgets
from .empty_state import EmptyState

# 세부 탭. 순서가 곧 화면 순서다 (옆 메뉴의 하위 메뉴도) - 현황(`overview_page`)이 먼저 열린다.
# 계정별 다음은 고른 계정 하나를 보는 쪽들 - 화면 머리 오른쪽에 계정 고르기가 선다. 정리
# 지침(`guide_page`)이 그 맨 앞이다 (2026-12-08 '계정별 아래로' - 예전에는 현황 바로 다음에
# 계정 전부를 한 지침으로 냈다).
# 검증별(`verify_page`, 2026-12-13)은 모든 계정을 가로지르는 쪽이라 맨 끝.
# 최근 늘어난 곳(`recent_page`, 2026-12-16)도 모든 계정을 가로지르는 요약이라 요약 바로 다음.
# 못 읽은 곳 · 뺀 곳(`unread_page`, 2026-12-29)은 맨 끝에 더했다.
# 과제 이력(`history_page`, 2027-01-02)은 run 폴더별 바로 다음 - 지금 있는 run, 그다음 지난 것까지.
TAB_KEYS = ["scan.tab.overview", "scan.tab.summary", "scan.tab.recent", "scan.tab.accounts",
            "scan.tab.guide", "scan.tab.growth", "scan.tab.large", "scan.tab.dirs", "scan.tab.runs",
            "scan.tab.history", "scan.tab.owners", "scan.tab.verify", "scan.tab.unread"]
(TAB_OVERVIEW, TAB_SUMMARY, TAB_RECENT, TAB_ACCOUNTS, TAB_GUIDE, TAB_GROWTH, TAB_LARGE, TAB_DIRS,
 TAB_RUNS, TAB_HISTORY, TAB_OWNERS, TAB_VERIFY, TAB_UNREAD) = range(13)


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


def page_box(page: QWidget) -> QVBoxLayout:
    """쪽 하나의 틀. 위쪽 설명 한 줄 + 나머지 전부를 쓰는 내용."""

    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 12, 0, 0)
    layout.setSpacing(8)
    return layout


def page_caption() -> widgets.ElidedLabel:
    """표 위 한 줄 - 몇 줄인가, 무엇과 견줬나. 단추와 자리를 나눠 쓴다: 길면 줄이고 전체는 툴팁에.

    계정 이름은 적지 않고(화면 머리가 말한다) 경로의 기준(`root_note`)은 자리가 남을 때만 뒤에 붙는다 (`set_tail`) - 예전에는
    쪽마다 둘 다 되풀이해 좁은 창에서 여섯 줄로 접혔다 (2027-01). 화면 밖으로 나가는 글에는 `list_title` 이 붙인다."""

    label = widgets.ElidedLabel()
    label.setObjectName("muted")
    return label


def list_title(account: str, caption: str, root: str = "") -> str:
    """'목록 보기' 와 파일의 첫 줄 - 화면을 떠난 글이라 어느 계정의 무엇이고 경로가 어디 기준인지까지 적는다."""

    return " · ".join(part for part in (account, caption) if part) + root_note(root)


class TablePage(QWidget):
    """표 하나가 주인공인 쪽 - 위에서부터 요약 띠, 설명과 단추 한 줄, 표. 보여 줄 것이 없으면 그 대신 까닭 하나.

    쪽마다 손으로 쌓아, 줄이 없을 때도 머리글만 남은 표와 쓸 수 없는 단추들이 서 있고 까닭은 그 위 한 줄에 묻혔다 (2027-01)."""

    EMPTY_ICON = "list"

    def put(self, band: QWidget, bar: QWidget, table: QWidget, top: Optional[QLayout] = None) -> None:
        """`top` 은 늘 보이는 맨 윗줄 (기간 고르기 같은 것) - 보여 줄 것이 없어도 바꿔 볼 수 있어야 한다."""

        box = page_box(self)
        if top is not None:
            box.addLayout(top)
        box.addWidget(band)
        box.addWidget(bar)
        box.addWidget(table, 1)
        self.empty = EmptyState(self.EMPTY_ICON, shell.SCAN)
        self.empty.setVisible(False)
        box.addWidget(self.empty, 1)
        # 줄이 몇 개뿐이면 표가 줄 수만큼만 서고 남는 자리는 바탕이다 (`fit_table`).
        box.addStretch(0)
        band.setVisible(False)
        self._body = (band, bar, table)

    def say_empty(self, text: str) -> None:
        """`text` 는 '무엇이 없다 - 언제 생긴다' 한 줄."""

        self.empty.say_line(text)
        self._show(False)

    def show_body(self) -> None:
        self._show(True)

    def _show(self, body: bool) -> None:
        for part in self._body:
            part.setVisible(body)
        self.empty.setVisible(not body)


def page_table(columns: int) -> QTableWidget:
    # 폭 정책은 표마다 다르게 정하므로 여기서는 정하지 않는다.
    return widgets.read_only_table(columns, row_height=34, stretch_column=None)


def root_note(root) -> str:
    """설명 끝에 붙이는 "경로는 어디 기준" 한 마디."""

    return "  ·  " + i18n.t("scan.paths_under", root=root) if root else ""


def root_path_item(path, root) -> QTableWidgetItem:
    """계정 기준으로 줄인 경로 칸. 줄였으면 전체 경로를 툴팁에 둔다."""

    item = path_actions.path_item(formatting.relative_path(path, root), path)
    item.setData(widgets.CellDelegate.PATH_ROLE, True)
    if item.text() != path:
        item.setToolTip(path)
    return item


def share_size_item(size_kb, account_kb) -> QTableWidgetItem:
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
        time=formatting.minute_text(datetime.fromtimestamp(when)) if when else "-",
        size=formatting.format_kb(size_kb or 0)))
    return item


def removed_chip(sizes) -> tuple:
    """요약 띠 알약 - 새로고침에서 없어진 것 몇 개, 스캔이 잰 크기로 얼마."""

    sizes = list(sizes)
    return (i18n.t("paths.chip.removed", count=len(sizes), size=formatting.format_kb(sum(sizes))),
            "change_down", i18n.t("paths.chip.removed_tip"))


def entry_for(snapshot, account_id):
    if snapshot is None or not account_id:
        return None
    return next(
        (item for item in snapshot.accounts if item.account_id == account_id), None
    )


def scan_failure_text(entry) -> str:
    """스캔에서 재지 못한 경로를 사유와 함께 몇 개 보여 준다 (첫 줄이 제목 - `TablePage.say_empty`).

    개수만 알려 주면 "왜?"에 답하지 못해 사용자가 할 수 있는 일이 없다."""

    lines = [i18n.t("scan.failed_warning", count=entry.failed_count)]
    for path, message in (getattr(entry, "failed_paths", None) or [])[:3]:
        first_line = (message or "").strip().splitlines()[0] if message else ""
        lines.append(f"  · {path} — {first_line}" if first_line else f"  · {path}")
    if entry.failed_count > 3:
        lines.append(i18n.t("scan.failed_more", count=entry.failed_count - 3))
    return "\n".join(lines)
