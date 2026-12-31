"""상세 스캔 탭의 '현황' - 지금 도는 스캔, 모든 계정 한 바퀴, 지난밤 - 계정마다, 스캔 일정, 완료 일정, 계정별, 최근 7일.

'지난밤 - 계정마다' (2026-12-17) - 사용자 "현황에 잘 안 보여, 어떤 계정이 이 밤에 얼마나 돌았는지인데".
마지막 밤 · 주말 실행(도는 중이면 지금 것)에서 계정마다 한 줄: 몫 · 때 · 파일 · 분당 파일 · 세기 · 이 바퀴 ·
결과 (`night_story`). 합친 값이 아니라 계정별 - 화면 머리에서 고른 계정의 줄을 짚는다 (`mark_account`).
파일 수와 빠르기 (2026-12-31 사용자 "파일이 몇 개고 분당 몇 개의 파일을 어느 세기로, 기대되는 속도로 읽었는지도") 는
`read_speed` - 부하 시험에서 그 세기로 기대한 빠르기가 막대의 금이다.

실기에서 나온 말: "날마다 스캔을 하는데 뭘 했는지 어디까지 했는지를 모르겠다,
어디까지 스캔되고 스토리지가 어떤 상황인지 판단이 힘들다." 그래서 이 탭을 열면
가장 먼저 이 쪽이 보인다. 위에서부터 묻는 순서대로 놓는다 - 전체가 어디까지 왔나,
언제 끝나나, 계정마다는 어떤가, 밤마다 무엇을 했나.

'스캔 일정' (2026-12-07) 은 앞으로 이레 동안 언제 세게 · 약하게 도는지와 crontab 줄 셋의 상태를
알약으로 - "크론탭 현황도 GUI 에서, 계획된 스캔 일정도 상세 스캔에서 잘 보이게".

카드로 나눈다 (시안 v2 4단계). 긴 설명 문장(도는 순서, 시각 어림, 측정 기간, 칸의 폭)은
화면에 회색 줄로 두지 않고 제목 옆 ⓘ(`shell.InfoTip`)에 - 점검 3 "설명 문장이 회색 한 줄로
길게 3곳". 범례는 상태마다 수를 단 알약이다.

2026-12-24 사용자 "완료 일정에도 색상 구분" · "마지막 완료일이 전부 다 오래되었음" · "하루 한 바퀴 되나 부분은 지금 밤
휴일에 걸어 놓은 프로젝트 계정 전부가 어떻게 도느냐가 보여 줘야 함". 그래서
- 계정 색은 쪽 전체에서 하나 (`_colors` - 설정에 적힌 차례, 밤마다 바뀌지 않는다). 완료 일정도 그 색으로.
- 완료 일정의 밤마다 갈래 그림 (`LaneChart`) 과 계정마다 끝나나 알약.
- 하루 한 바퀴 카드에 다음 밤 · 평일 밤 · 휴일 구간의 결과, 갈래 그림, 프로젝트 계정마다 한 줄 (`daily_pass.Row`),
  그리고 지난 이레에 건 세기 그대로 돈 시간 (`night_story.Story.week`).
- '마지막 완료' 는 하루 · 사흘 · 엿새 · 이레로 색이 갈린다 (`scan_overview.age_level`).

같은 날 "최근 7일 밤에 한 일이 더 자세히 보여야 돼" · "지금 낮 스캔을 수동 실행해도 뭔지 모르겠음" - 맨 위 '지금 도는
스캔' 과 맨 아래 '최근 7일 - 밤마다 한 일' (`gui.run_history`).

숫자는 `smvwp.scan_overview` · `daily_pass` · `run_history` 가 내고 여기는 그리기만 한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QScrollArea,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import (
    daily_pass, formatting, i18n, night_story, pick_scan, read_speed, run_history, scan_overview, scan_plan,
    scan_window, tiers,
)
from . import theme, widgets
from .overview_widgets import (
    Chip, FitBar, HourGrid, HourRow, LaneChart, LaneSpan, MiniBar, PassBar, SegmentBar, Swatch, SwatchChip, WeekPlan,
    swatch_mark,
)
from .run_history import HistoryList, LiveCard
from .shell import IconTile, InfoTip

def state_colors(state: str):
    """상태의 `(채운 색, 바탕 색)`. 그릴 때마다 묻는다 - 모듈을 읽을 때 표로 담아 두면
    어두운 화면으로 바꿔도 그 표만 밝은 색으로 남는다."""

    return {
        scan_overview.DONE: (theme.SCAN_DONE, theme.SCAN_DONE),
        scan_overview.DOING: (theme.SCAN_DOING, theme.ACCENT_SOFT),
        scan_overview.WAITING: (theme.SCAN_WAITING, theme.SCAN_WAITING),
        scan_overview.UNSEEN: (theme.SCAN_UNSEEN, theme.SCAN_UNSEEN),
    }[state]

LEGEND_KEYS = (
    (scan_overview.DONE, "overview.legend.done"),
    (scan_overview.DOING, "overview.legend.doing"),
    (scan_overview.WAITING, "overview.legend.waiting"),
    (scan_overview.UNSEEN, "overview.legend.unseen"),
)

STATE_KEYS = {
    scan_overview.DONE: "overview.state.done",
    scan_overview.DOING: "overview.state.doing",
    scan_overview.WAITING: "overview.state.waiting",
    scan_overview.UNSEEN: "overview.state.unseen",
}

COLUMN_KEYS = (
    "overview.col.account", "overview.col.progress", "overview.col.period",
    "overview.col.last", "overview.col.size", "overview.col.unread", "overview.col.next",
)
(COL_ACCOUNT, COL_PROGRESS, COL_PERIOD, COL_LAST, COL_SIZE, COL_UNREAD, COL_NEXT) = range(7)

# '지난밤 - 계정마다' 표
NIGHT_COLUMN_KEYS = ("overview.night.col.account", "overview.night.col.share", "overview.night.col.span",
                     "overview.night.col.files", "overview.night.col.speed", "overview.night.col.level",
                     "overview.night.col.pass", "overview.night.col.nights", "overview.night.col.result")
(N_ACCOUNT, N_SHARE, N_SPAN, N_FILES, N_SPEED, N_LEVEL, N_PASS, N_NIGHTS, N_RESULT) = range(9)
# 한 바퀴에 밤 몇 번 -> 알약 (하룻밤이면 초록, 사나흘이면 노랑, 그보다 길면 주황)
def _nights_kind(nights: int) -> str:
    return "tier_normal" if nights <= 1 else ("tier_warn" if nights <= 3 else "tier_alert")


# 걸린 시간 가운데 파일을 읽은 몫이 이보다 적으면 알약으로 말한다 (나머지는 안전장치로 섬 · DB 넣기 · 잠김 쉼 · 이름
# 목록 - 툴팁에 나눠서). 몇 분 만에 끝난 계정은 앞뒤 준비가 절반이라 말하지 않는다.
READ_ENOUGH, READ_BARELY, READ_TOLD = 0.7, 0.4, 300.0

NIGHT_ROW = 48        # 두 줄 칸 (`_stack_cell`)


def _speed_color(verdict: str) -> str:
    """빠르기 막대의 색 - 판정 알약과 같은 뜻 (`read_speed.VERDICT_CHIPS`)."""

    if verdict in (read_speed.FAST, read_speed.GOOD):
        return theme.tier_color(tiers.NORMAL)
    return theme.tier_color({read_speed.SLOW: tiers.WARN, read_speed.CRAWL: tiers.ALERT}[verdict]) \
        if verdict != read_speed.USUAL else theme.CHANGE_DOWN_FILL

# '하루 한 바퀴 되나' 의 프로젝트 계정 표
DAILY_COLUMN_KEYS = ("daily.col.account", "daily.col.size", "daily.col.last", "daily.col.need", "daily.col.when",
                     "daily.col.result", "daily.col.weeknight", "daily.col.volume")
(D_ACCOUNT, D_SIZE, D_LAST, D_NEED, D_WHEN, D_RESULT, D_WEEKNIGHT, D_VOLUME) = range(8)
DAILY_ROW = 34

# 결과 -> 알약 종류 (요약의 `SummaryPage.NIGHT_OUTCOME_CHIPS` 와 같은 색)
NIGHT_RESULT_CHIPS = {
    night_story.OUT_DONE: "tier_normal", night_story.OUT_CARRY: "doing", night_story.OUT_RUNNING: "doing",
    night_story.OUT_NOT_REACHED: "soft", night_story.OUT_SKIPPED: "soft",
    night_story.OUT_UNAVAILABLE: "tier_alert", night_story.OUT_FAILED: "tier_emergency",
    night_story.OUT_CUT: "tier_emergency", night_story.RESULT_NO_ROOTS: "stale",
}

# 시간대별 칸의 툴팁에 분당 파일을 적기 시작하는 때 (분) - 그 시간에 이보다 짧게 돌았으면 숫자가 튄다.
HOUR_TOLD = 10

# 일정은 이만큼의 밤만 칸으로 보이고, 나머지는 "그 뒤 N밤 더" 로 줄인다.
NIGHTS_SHOWN = 3
ACCOUNT_ROLE = Qt.UserRole + 1


def _label(object_name: str = "", text: str = "", wrap: bool = False) -> QLabel:
    label = QLabel(text)
    if object_name:
        label.setObjectName(object_name)
    label.setWordWrap(wrap)
    return label


def _clear(layout) -> None:
    widgets.clear_layout(layout)


# 하루 한 바퀴 판정 알약의 색 (`daily_pass.VERDICT_*`).
DAILY_KINDS = {
    daily_pass.VERDICT_NONE: "soft",
    daily_pass.VERDICT_NIGHT: "tier_normal",
    daily_pass.VERDICT_DAY: "tier_warn",
    daily_pass.VERDICT_SHORT: "tier_alert",
}


def _fill_chips(row: QHBoxLayout, chips, lead: str = "") -> None:
    """줄을 비우고 `(글, 툴팁, 알약 종류)` 알약들을 왼쪽부터 - `lead` 면 앞에 흐린 글."""

    _clear(row)
    if lead:
        row.addWidget(_label("muted", lead), 0, Qt.AlignVCenter)
    for text, tip, kind in chips:
        chip = Chip(text, kind)
        chip.setToolTip(tip)
        row.addWidget(chip, 0, Qt.AlignVCenter)
    row.addStretch(1)


def _card(hue: str = ""):
    """`(카드, 안쪽 세로 줄)`. `hue` 면 그 구역 색이 오른쪽 위에서 번진다."""

    card = QFrame()
    card.setObjectName("card")
    if hue:
        card.setProperty("hue", hue)
    box = QVBoxLayout(card)
    box.setContentsMargins(18, 14, 18, 16)
    box.setSpacing(10)
    return card, box


def _head(icon: str, title: QLabel, tip: Optional[InfoTip] = None) -> QHBoxLayout:
    """카드 머리 - 아이콘 칸, 제목, (있으면) ⓘ."""

    head = QHBoxLayout()
    head.setSpacing(10)
    head.addWidget(IconTile(icon, "scan", 26), 0, Qt.AlignVCenter)
    head.addWidget(title, 0, Qt.AlignVCenter)
    if tip is not None:
        head.addWidget(tip, 0, Qt.AlignVCenter)
    head.addStretch(1)
    return head


class LegendChip(SwatchChip):
    """범례 알약 - 막대 색 견본과 `끝남 4` 같은 글."""

    def __init__(self, state: str, parent=None):
        super().__init__(lambda: state_colors(state)[0], parent=parent)
        self.state = state


def plan_color(kind: str) -> str:
    """이레 일정의 칸 색 - 밤은 진한 스캔 색, 낮은 옅은 스캔 색, cron 없는 밤은 주의 노랑.
    그릴 때마다 묻는다 (어두운 화면으로 바꿔도 따라가게)."""

    if kind == scan_plan.NIGHT:
        return theme.SCAN_DONE
    if kind == scan_plan.DAY:
        return theme.SCAN_DOING
    return theme.TIER_FILL[tiers.WARN]


class PlanChip(SwatchChip):
    """일정 범례 알약 - 칸 색 견본과 `밤 세게 · 볼륨 8 × 8스레드`."""

    def __init__(self, kind: str, parent=None):
        super().__init__(lambda: plan_color(kind), parent=parent)
        self.kind = kind


class _NightBox(QFrame):
    """한 밤의 칸 - 제목, 갈래 그림, 계정마다 언제 · 끝나나.

    색은 그 계정의 색 (`colors`) - 예전에는 밤마다 파랑 넷을 처음부터 돌려 써, 같은 색이 밤마다 다른 계정이었고
    함께 도는 갈래는 막대 하나에 겹쳐 칠해졌다 (2026-12-24 사용자 "완료 일정에도 색상 구분")."""

    def __init__(self, night, now, start_hour: int, end_hour: int, parent=None, weekend: bool = False,
                 colors=None):
        super().__init__(parent)
        self.setObjectName("sunken")
        self.setStyleSheet(
            f"QFrame#sunken {{ background: {theme.SURFACE_SUNKEN}; border: 1px solid {theme.BORDER}; "
            f"border-radius: 12px; }}"
        )
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(8)

        self.title = _label("sectionTitle", scan_overview.night_label(night, now))
        box.addWidget(self.title)
        summary = QHBoxLayout()
        self.summary: List[Chip] = []
        chips = [(text, tip, kind) for text, kind, tip in scan_overview.night_chips(night)]
        _fill_chips(summary, chips)
        self.summary = [summary.itemAt(index).widget() for index in range(len(chips))]
        box.addLayout(summary)

        colors = colors or {}
        axis_start, axis_end = scan_overview.night_axis(night, start_hour, end_hour, weekend)
        if night.holiday and night.slots:
            # 사나흘짜리 구간은 일이 있는 데까지만 - 첫날 밤에 다 끝나는 그림이 왼쪽 끝에 눌리지 않게
            axis_end = _axis_end(axis_start, max(slot.end for slot in night.slots), axis_end)
        self.bar = LaneChart(compact=True)
        spans = [LaneSpan(slot.lane, slot.start, slot.end, colors.get(slot.account_id, theme.ACCOUNT_OTHER),
                          slot.name, slot.account_id, f"{scan_overview.slot_name(slot)}\n{scan_overview.slot_text(slot)}",
                          carries=slot.carries_over, resumes=slot.resumes) for slot in night.slots]
        self.bar.set_plan(axis_start, axis_end, max((slot.lane for slot in night.slots), default=0) + 1, spans,
                          now=now if night.opens <= now else None)
        box.addWidget(self.bar)

        self.rows: List[QLabel] = []
        self.results: List[Chip] = []
        for slot in night.slots:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(Swatch(colors.get(slot.account_id, theme.ACCOUNT_OTHER)))
            name = widgets.ElidedLabel(scan_overview.slot_name(slot))
            name.setStyleSheet(f"font-weight: {theme.WEIGHT_BOLD};")
            row.addWidget(name, 1)
            row.addWidget(_label("muted", scan_overview.slot_text(slot)))
            text, kind = scan_overview.slot_chip(slot)
            chip = Chip(text, kind)
            row.addWidget(chip)
            box.addLayout(row)
            self.rows.append(name)
            self.results.append(chip)
        box.addStretch(1)


def _axis_end(start: datetime, last: datetime, closes: datetime) -> datetime:
    """연휴 구간의 갈래 그림이 끝날 때 - 마지막 일이 끝나고 정시까지 조금 더, 짧아도 하룻밤, 닫히는 때까지."""

    end = max(last + timedelta(minutes=30), start + timedelta(hours=8))
    if end.minute or end.second or end.microsecond:
        end = end.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return min(end, closes)


class OverviewPage(QWidget):
    """상세 스캔 현황 한 장. 세로로 길어서 스크롤 안에 둔다."""

    account_selected = pyqtSignal(str)
    account_opened = pyqtSignal(str)
    unread_opened = pyqtSignal(str)     # 계정 표의 '못 읽은 곳' 칸을 눌렀다 (계정 id)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subPage")
        self._overview: Optional[scan_overview.Overview] = None
        self._settings = None
        self._config = None   # 하루 한 바퀴 카드가 계정의 볼륨을 본다 (`daily_pass`)
        self._cron = None   # `cron_status.CronStatus` - 상세 스캔 탭이 30초마다 읽어 넘긴다
        self._story = None   # `night_story.Story` - 지난밤 - 계정마다 (`show_night`)
        self._history = None # `night_story.history` - 최근 이레의 실행들 (`show_history`)
        self._live = None    # 지금 도는 낮 · 손으로 연 실행 (`show_live`)
        self._marked = ""    # 화면 머리에서 고른 계정 (`mark_account`)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; }")
        outer.addWidget(self.scroll)

        body = QWidget()
        body.setObjectName("subPage")
        self.scroll.setWidget(body)
        box = QVBoxLayout(body)
        box.setContentsMargins(4, 12, 8, 12)

        box.setSpacing(16)
        self.cards = {}
        for name, build in (("live", self._build_live),
                            ("pass", self._build_pass), ("hours", self._build_hours), ("night", self._build_night),
                            ("daily", self._build_daily),
                            ("plan", self._build_plan),
                            ("schedule", self._build_schedule),
                            ("accounts", self._build_accounts), ("runs", self._build_runs)):
            card = build()
            self.cards[name] = card
            box.addWidget(card)
        box.addStretch(1)
        self.retranslate()

    # -- 짜기 ------------------------------------------------------------
    def _build_live(self):
        """지금 도는 스캔 - 낮 스캔과 손으로 연 스캔 (밤 실행은 '지난밤 - 계정마다' 가 보인다)."""

        self.live_title = _label("sectionTitle")
        self.live_card = LiveCard(_head("play", self.live_title), self.live_title)
        self.live_card.chosen.connect(self.account_selected)
        self.live_card.setVisible(False)
        return self.live_card

    def _build_pass(self):
        card, section = _card("scan")
        top = QHBoxLayout()
        top.setSpacing(28)
        left = QVBoxLayout()
        left.setSpacing(2)
        self.pass_title = _label("sectionTitle")
        left.addWidget(self.pass_title)
        number = QHBoxLayout()
        number.setSpacing(12)
        self.pass_percent = _label("display", "-")
        number.addWidget(self.pass_percent, 0, Qt.AlignBottom)
        self.pass_counts = _label("muted")
        number.addWidget(self.pass_counts, 0, Qt.AlignBottom)
        number.addStretch(1)
        left.addLayout(number)
        top.addLayout(left, 1)

        self.pass_stats = {}
        for key in ("started", "finish", "stalest"):
            column = QVBoxLayout()
            column.setSpacing(2)
            caption = _label("statLabel")
            value = _label("")
            value.setStyleSheet(f"font-weight: {theme.WEIGHT_BOLD}; font-size: {theme.FONT_SUBTITLE}px;")
            column.addWidget(caption)
            column.addWidget(value)
            top.addLayout(column)
            self.pass_stats[key] = (caption, value)
        section.addLayout(top)

        self.segments = SegmentBar(28)
        section.addWidget(self.segments)

        legend = QHBoxLayout()
        legend.setSpacing(8)
        self.legend_chips = {}
        for state, _key in LEGEND_KEYS:
            chip = LegendChip(state)
            legend.addWidget(chip, 0, Qt.AlignVCenter)
            self.legend_chips[state] = chip
        self.legend_tip = InfoTip()
        legend.addWidget(self.legend_tip, 0, Qt.AlignVCenter)
        legend.addStretch(1)
        section.addLayout(legend)
        return card

    def _build_hours(self):
        """시간대별 - 22시 → 07시 칸마다 어느 계정이 폴더 몇 개 · 얼마를 쟀나 (`HourGrid`)."""

        card, section = _card()
        self.hours_title = _label("sectionTitle")
        self.hours_tip = InfoTip()
        section.addLayout(_head("clock", self.hours_title, self.hours_tip))
        self.hours_grid = HourGrid()
        self.hours_grid.account_clicked.connect(self.account_selected.emit)
        self.hours_scroll = QScrollArea()
        self.hours_scroll.setFrameShape(QFrame.NoFrame)
        self.hours_scroll.setWidgetResizable(False)
        self.hours_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.hours_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.hours_scroll.setWidget(self.hours_grid)
        section.addWidget(self.hours_scroll)
        self.hours_empty = _label("caption", wrap=True)
        section.addWidget(self.hours_empty)
        return card

    def _build_night(self):
        """지난밤 - 계정마다 - 계정마다 한 줄 (몫 · 때 · 파일 · 분당 파일과 기대 대비 · 세기 · 이 바퀴 · 한 바퀴 · 결과)."""

        card, section = _card()
        self.night_title = _label("sectionTitle")
        self.night_tip = InfoTip()
        section.addLayout(_head("moon", self.night_title, self.night_tip))
        self.night_when = _label("caption")
        section.addWidget(self.night_when)
        table = widgets.read_only_table(len(NIGHT_COLUMN_KEYS), row_height=NIGHT_ROW, stretch_column=None)
        table.setObjectName(theme.TABLE_WITH_WIDGETS)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._night_result = widgets.LastColumn(table)
        table.itemSelectionChanged.connect(self._on_night_selection)
        table.cellDoubleClicked.connect(
            lambda row, _column: self.account_opened.emit(self._night_account_at(row)))
        self.night_table = table
        section.addWidget(table)
        self.night_empty = _label("caption", wrap=True)
        section.addWidget(self.night_empty)
        return card

    def _build_daily(self):
        """하루 한 바퀴 되나 - 판정 알약, 밤 · 휴일마다 몇 개가 끝나나, 다음 밤의 갈래 그림과 프로젝트 계정마다 한 줄,
        실제로 돈 세기, 몫마다 막대 둘(100% 금), 근거 알약, 모자란 몫에 올릴 것.

        2026-12-17 사용자 "백업 계정은 낮 동안 천천히, 밤엔 프로젝트가 한 바퀴 다 나오면 그때 백업".
        막대 하나(밤 + 낮)로는 프로젝트가 모자란지 백업이 모자란지 안 보였다 - 프로젝트 · 밤 한 줄,
        백업 · 남은 밤 + 낮 한 줄. 2026-12-24 "프로젝트 계정 전부가 어떻게 도느냐" - 막대 위에 계정마다."""

        card, section = _card()
        self.daily_title = _label("sectionTitle")
        self.daily_tip = InfoTip()
        head = _head("gauge", self.daily_title, self.daily_tip)
        self.daily_verdict = Chip("", "soft")
        head.insertWidget(head.count() - 1, self.daily_verdict, 0, Qt.AlignVCenter)
        section.addLayout(head)

        # 다음 밤 / 평일 밤이면 / 휴일 구간이면 - 몇 개가 끝나나
        windows = QGridLayout()
        windows.setHorizontalSpacing(12)
        windows.setVerticalSpacing(6)
        windows.setColumnStretch(2, 1)
        self.daily_windows = []
        for row in range(2):
            name, when, chips = _label("statLabel"), _label("muted"), QHBoxLayout()
            chips.setSpacing(6)
            windows.addWidget(name, row, 0, Qt.AlignVCenter)
            windows.addWidget(when, row, 1, Qt.AlignVCenter)
            windows.addLayout(chips, row, 2)
            self.daily_windows.append((name, when, chips))
        section.addLayout(windows)
        # 위 어림은 건 세기 그대로일 때다 - 실제로 그 세기로 돌았나가 바로 아래에
        self.daily_strength = QHBoxLayout()
        self.daily_strength.setSpacing(6)
        section.addLayout(self.daily_strength)
        self.daily_chart = LaneChart()
        self.daily_chart.chosen.connect(self.account_selected.emit)
        section.addWidget(self.daily_chart)
        table = widgets.read_only_table(len(DAILY_COLUMN_KEYS), row_height=DAILY_ROW, stretch_column=None)
        table.setObjectName(theme.TABLE_WITH_WIDGETS)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(D_VOLUME, QHeaderView.Stretch)
        table.itemSelectionChanged.connect(self._on_daily_selection)
        table.cellDoubleClicked.connect(
            lambda row, _column: self.account_opened.emit(self._daily_account_at(row)))
        self.daily_table = table
        section.addWidget(table)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self.project_label = _label("statLabel")
        self.project_bar = FitBar()
        self.project_text = _label("muted")
        self.backup_label = _label("statLabel")
        self.backup_bar = FitBar()
        self.backup_text = _label("muted")
        for row, widgets_row in enumerate(((self.project_label, self.project_bar, self.project_text),
                                           (self.backup_label, self.backup_bar, self.backup_text))):
            for column, widget in enumerate(widgets_row):
                grid.addWidget(widget, row, column, Qt.AlignVCenter)
        section.addLayout(grid)

        self.daily_facts = QHBoxLayout()
        self.daily_facts.setSpacing(6)
        section.addLayout(self.daily_facts)
        self.daily_levers = QHBoxLayout()
        self.daily_levers.setSpacing(6)
        section.addLayout(self.daily_levers)
        return card

    def _build_plan(self):
        """스캔 일정 - 머리 오른쪽에 crontab 알약 셋, 이레 막대, 아래에 범례와 '다음 밤 스캔'."""

        card, section = _card()
        self.plan_title = _label("sectionTitle")
        self.plan_tip = InfoTip()
        head = _head("clock", self.plan_title, self.plan_tip)
        self.cron_box = QHBoxLayout()
        self.cron_box.setSpacing(6)
        head.addLayout(self.cron_box)
        section.addLayout(head)
        self.cron_chips: dict = {}

        self.week = WeekPlan(plan_color)
        section.addWidget(self.week)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.plan_legend = {}
        for kind in scan_plan.KINDS:
            chip = PlanChip(kind)
            foot.addWidget(chip, 0, Qt.AlignVCenter)
            self.plan_legend[kind] = chip
        self.guard_chip = Chip("", "soft")
        foot.addWidget(self.guard_chip, 0, Qt.AlignVCenter)
        foot.addStretch(1)
        column = QVBoxLayout()
        column.setSpacing(2)
        self.next_caption = _label("statLabel")
        self.next_value = _label("")
        self.next_value.setStyleSheet(
            f"font-weight: {theme.WEIGHT_BOLD}; font-size: {theme.FONT_SUBTITLE}px;")
        column.addWidget(self.next_caption, 0, Qt.AlignRight)
        column.addWidget(self.next_value, 0, Qt.AlignRight)
        foot.addLayout(column)
        section.addLayout(foot)
        return card

    def _build_schedule(self):
        card, section = _card()
        self.schedule_title = _label("sectionTitle")
        self.schedule_tip = InfoTip()
        section.addLayout(_head("clock", self.schedule_title, self.schedule_tip))
        self.schedule_scope = _label("caption", wrap=True)
        section.addWidget(self.schedule_scope)
        self.nights_row = QHBoxLayout()
        self.nights_row.setSpacing(14)
        section.addLayout(self.nights_row)
        self.schedule_more = _label("caption")
        section.addWidget(self.schedule_more)
        self.night_boxes: List[_NightBox] = []
        return card

    def _build_accounts(self):
        card, section = _card()
        self.accounts_title = _label("sectionTitle")
        self.accounts_tip = InfoTip()
        section.addLayout(_head("users", self.accounts_title, self.accounts_tip))

        self.table = widgets.read_only_table(len(COLUMN_KEYS), row_height=40, stretch_column=None)
        self.table.setObjectName(theme.TABLE_WITH_WIDGETS)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_PROGRESS, QHeaderView.Fixed)
        self.table.setColumnWidth(COL_PROGRESS, 240)
        header.setSectionResizeMode(COL_LAST, QHeaderView.Fixed)   # 알약에 맞춘다 (`_fit_chips`)
        header.setSectionResizeMode(COL_NEXT, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        self.table.cellClicked.connect(self._on_click)
        section.addWidget(self.table)
        return card

    def _build_runs(self):
        """최근 7일 - 밤마다 한 일 (`run_history.HistoryList`)."""

        card, section = _card()
        self.runs_title = _label("sectionTitle")
        self.runs_tip = InfoTip()
        head = _head("list", self.runs_title, self.runs_tip)
        self.history = HistoryList()
        self.history.chosen.connect(self.account_selected)
        head.addWidget(self.history.filter, 0, Qt.AlignVCenter)
        section.addLayout(head)
        section.addWidget(self.history)
        return card

    def retranslate(self) -> None:
        self.pass_title.setText(i18n.t("overview.pass.title"))
        self.daily_title.setText(i18n.t("daily.title"))
        self.daily_tip.set_text(i18n.t("daily.tip"))
        self.plan_title.setText(i18n.t("plan.title"))
        self.guard_chip.setText(i18n.t("plan.guard"))
        self.guard_chip.setToolTip(i18n.t("accounts.night_guard_hint"))
        for key, caption_key in (("started", "overview.pass.started"),
                                 ("finish", "overview.pass.finish"),       # 다 돌았으면 `_show_pass` 가 다음 바퀴로 바꾼다
                                 ("stalest", "overview.pass.stalest")):
            self.pass_stats[key][0].setText(i18n.t(caption_key))
        self.legend_tip.set_text(i18n.t("overview.legend.width"))
        self.schedule_title.setText(i18n.t("overview.schedule.title"))
        self.schedule_tip.set_text(
            i18n.t("overview.schedule.hint") + "\n\n" + i18n.t("overview.schedule.note"))
        self.accounts_title.setText(i18n.t("overview.accounts.title"))
        self.accounts_tip.set_text(i18n.t("overview.accounts.hint"))
        if self._overview is None:
            self._show_legend(None)
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in COLUMN_KEYS])
        self.table.horizontalHeaderItem(COL_SIZE).setToolTip(i18n.t("overview.size.tip"))
        self.runs_title.setText(i18n.t("overview.runs.title"))
        self.runs_tip.set_text(i18n.t("history.tip"))
        self.live_title.setText(i18n.t("live.title"))
        self.night_tip.set_text(i18n.t("overview.night.tip"))
        self.hours_title.setText(i18n.t("overview.hours.title"))
        self.hours_tip.set_text(i18n.t("overview.hours.tip"))
        self.night_table.setHorizontalHeaderLabels([i18n.t(key) for key in NIGHT_COLUMN_KEYS])
        self.daily_table.setHorizontalHeaderLabels([i18n.t(key) for key in DAILY_COLUMN_KEYS])
        self.daily_table.horizontalHeaderItem(D_WEEKNIGHT).setToolTip(i18n.t("daily.col.weeknight_tip"))
        self.daily_table.horizontalHeaderItem(D_SIZE).setToolTip(i18n.t("daily.col.size_tip"))
        self.daily_table.horizontalHeaderItem(D_NEED).setToolTip(i18n.t("daily.col.need_tip"))
        volume = self.daily_table.horizontalHeaderItem(D_VOLUME)
        volume.setToolTip(i18n.t("daily.col.volume_tip"))
        volume.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for table, column in ((self.daily_table, D_LAST), (self.table, COL_LAST)):
            table.horizontalHeaderItem(column).setToolTip(i18n.t("overview.age.tip"))
        self._show_night()
        if self._overview is not None:
            self.show_overview(self._overview, self._settings)

    # -- 채우기 ----------------------------------------------------------
    def show_overview(self, overview: scan_overview.Overview, settings, config=None) -> None:
        self._overview, self._settings = overview, settings
        if config is not None:
            self._config = config
        self._show_pass(overview)
        self._show_daily()
        self._show_plan(overview.now, settings)
        self._show_schedule(overview, settings)
        self._show_accounts(overview)
        self._show_history()
        self._show_live()
        self._show_night()

    def show_night(self, story, account_id: str = "") -> None:
        """지난밤 - 계정마다 - 상세 스캔 탭이 스냅샷의 `night` 와 고른 계정을 넘긴다."""

        self._story = story
        self._marked = account_id or ""
        self._show_night()
        self._show_strength()

    def show_history(self, stories) -> None:
        """최근 이레의 실행들 (`night_story.history`) - 상세 스캔 탭이 스냅샷의 `history` 를 넘긴다."""

        self._history = stories
        self._show_history()

    def show_live(self, story, mine: bool = False) -> None:
        """지금 도는 낮 · 손으로 연 실행 (`night_story.live`), 없으면 None. `mine` 이면 이 창에서 연 것."""

        self._live = (story, mine) if story is not None else None
        self._show_live()

    def _show_history(self) -> None:
        if self._settings is not None:
            self.history.show_history(self._history, self._settings, self._colors(),
                                      self._overview.now if self._overview is not None else None)

    def _show_live(self) -> None:
        story, mine = self._live or (None, False)
        # 지난 바퀴는 거의 밤에 쟀다 - 낮 세기로 돌면 남은 시간도 그만큼 길게
        slower = (pick_scan.slower(self._settings, story.now or datetime.now())
                  if story is not None and self._settings is not None and story.mode == night_story.MODE_DAY else 1.0)
        self.live_card.show_live(story, self._overview, self._colors(), mine, slower)

    def mark_account(self, account_id: str) -> None:
        """화면 머리에서 고른 계정의 줄을 세 표(지난밤 - 계정마다 · 하루 한 바퀴 · 계정별)에서 짚는다 - 신호 없이."""

        self._marked = account_id or ""
        for table, column, role in ((self.night_table, N_ACCOUNT, ACCOUNT_ROLE),
                                    (self.daily_table, D_ACCOUNT, ACCOUNT_ROLE),
                                    (self.table, COL_ACCOUNT, ACCOUNT_ROLE)):
            table.blockSignals(True)
            table.clearSelection()
            for row in range(table.rowCount()):
                item = table.item(row, column)
                if item is not None and item.data(role) == self._marked:
                    table.selectRow(row)
                    break
            table.blockSignals(False)

    @staticmethod
    def _took(seconds) -> str:
        if seconds is None:
            return "-"
        hours, rest = divmod(int(seconds), 3600)
        if hours:
            return i18n.t("digest.duration_hm", hours=hours, minutes=rest // 60)
        return i18n.t("digest.duration_m", minutes=rest // 60)

    def _night_rows(self, story) -> list:
        """시작한 것 먼저 (몫 · 시작 순), 차례만 있던 것은 아래."""

        return sorted(story.blocks, key=lambda block: (
            block.started is None, block.phase, block.started or datetime.max, block.name))

    def _show_night(self) -> None:
        story = self._story
        table = self.night_table
        table.blockSignals(True)
        table.setRowCount(0)
        if story is None:
            self.night_title.setText(i18n.t("overview.night.title", when=i18n.t("night.title.night")))
            self.night_when.setVisible(False)
            self.night_empty.setText(i18n.t("overview.night.empty"))
            self.night_empty.setVisible(True)
            table.setVisible(False)
            table.blockSignals(False)
            self._show_hours()
            return
        self.night_title.setText(i18n.t("overview.night.title", when=self._run_name(story)))
        # 휴일 구간은 사나흘 이어진다 - 시각만으로는 어느 날인지 모른다
        dated = story.started if story.mode == night_story.MODE_WEEKEND else None
        if story.running:
            beside = story.now if dated is not None else None
            self.night_when.setText(i18n.t("night.when_running", start=run_history.clock(story.started, beside)))
        else:
            seconds = ((story.ended - story.started).total_seconds()
                       if story.started and story.ended else None)
            self.night_when.setText(i18n.t("night.when", start=run_history.clock(story.started),
                                           end=run_history.clock(story.ended, dated), duration=self._took(seconds)))
        self.night_when.setVisible(True)
        self.night_empty.setVisible(not story.journaled)
        table.setVisible(story.journaled)
        if not story.journaled:
            self.night_empty.setText(i18n.t("night.not_journaled"))
            table.blockSignals(False)
            self._show_hours()
            return
        coverage = {item.account_id: item for item in (self._overview.accounts if self._overview else ())}
        palette = self._palette(story)
        blocks = self._night_rows(story)
        table.setRowCount(len(blocks))
        for row, block in enumerate(blocks):
            name = QTableWidgetItem(block.name)
            name.setData(ACCOUNT_ROLE, block.account_id)
            name.setData(Qt.DecorationRole, swatch_mark(palette[block.account_id]))
            name.setToolTip(i18n.t("night.tip.why", reason=i18n.t(f"night.reason.{block.reason}")))
            table.setItem(row, N_ACCOUNT, name)
            table.setCellWidget(row, N_SHARE, _chip_cell(i18n.t(f"night.share.{block.share}"), block.share))
            self._show_span(row, block, story, dated)
            self._show_files(row, block)
            self._show_speed(row, block)
            self._show_level(row, block)
            item = coverage.get(block.account_id)
            pace = None
            if item is None or item.state == scan_overview.UNSEEN:
                table.setItem(row, N_PASS, QTableWidgetItem(
                    "-" if item is None else scan_overview.progress_text(item)))
            else:
                doing = item.state == scan_overview.DOING
                pace = night_story.pace(
                    block, item.total_dirs, item.done_dirs if doing else 0, self._night_hours(), story.now,
                    full_seconds=0.0 if item.borrowed else item.full_seconds, share=item.fraction if doing else 0.0,
                    left_seconds=item.work_seconds, last_completed_at=item.last_completed_at)
                self._show_pass_part(row, pace, story, palette[block.account_id])
            self._show_nights(row, pace)
            self._show_result(row, block)
        self._fit_widget_columns(table, range(N_SHARE, N_RESULT))
        self._night_result.fit(self._widget_width(table, N_RESULT),
                               table.horizontalHeader().height() + NIGHT_ROW * len(blocks) + 6)
        table.blockSignals(False)
        self.mark_account(self._marked)
        self._show_hours()

    @classmethod
    def _fit_widget_columns(cls, table, columns) -> None:
        header = table.horizontalHeader()
        for column in columns:
            width = cls._widget_width(table, column)
            header.setSectionResizeMode(column, QHeaderView.Fixed)
            table.setColumnWidth(column, width)

    @staticmethod
    def _widget_width(table, column: int) -> int:
        """알약 · 막대가 든 칸 - '내용에 맞춤' 은 칸 위젯을 보지 않아 알약이 잘렸다. 위젯이 바라는 너비로."""

        width = table.horizontalHeader().sectionSizeHint(column)
        for row in range(table.rowCount()):
            widget = table.cellWidget(row, column)
            item = table.item(row, column)
            if widget is not None:
                # 알약의 글꼴 · 안쪽 여백은 꾸밈(stylesheet)이 입혀져야 너비에 든다
                for child in widget.findChildren(QWidget):
                    child.ensurePolished()
                widget.ensurePolished()
                if widget.layout() is not None:
                    widget.layout().invalidate()
                # 칸 위젯은 칸 너비에서 안쪽 여백(양옆 `CELL_WIDGET_PAD`)을 뺀 만큼만 받는다
                width = max(width, widget.sizeHint().width() + 2 * theme.CELL_WIDGET_PAD + 2)
            elif item is not None:
                width = max(width, table.fontMetrics().horizontalAdvance(item.text()) + 24)
        return width

    def _colors(self) -> dict:
        """계정 -> 색. 쪽의 모든 카드가 이것을 쓴다 - 설정에 적힌 차례, 프로젝트부터 (`theme.account_colors`)."""

        return theme.account_colors(scan_overview.color_order(self._config) if self._config is not None else ())

    def _palette(self, story) -> dict:
        """이 밤 계정들의 색 - 설정을 모르면 (시험) 시작한 차례대로."""

        colors = self._colors()
        if not colors:
            return night_story.colors(story, theme.ACCOUNT_COLORS, theme.ACCOUNT_OTHER)
        return {block.account_id: colors.get(block.account_id, theme.ACCOUNT_OTHER) for block in story.blocks}

    def _night_hours(self) -> float:
        start, end = scan_plan.window_hours(self._settings)
        return float((end - start) % 24 or 24)

    @staticmethod
    def _percent(fraction: float) -> int:
        return int(round(fraction * 100))

    def _show_pass_part(self, row: int, pace, story, color: str) -> None:
        """이 바퀴 - 그때 재던 바퀴를 얼마나 왔고 (앞서 잰 몫은 옅게) 그 실행의 몫이 얼마인가 (짙게). `100% · 지난밤 +100%`.

        2026-12-31 까지는 `이 밤 +1%` 였다 - 아침에 읽으면 오늘 밤으로 읽힌다 (사용자 "오늘은 평일이고 오늘 밤도 돌 텐데?")."""

        if pace is None:           # 시작하지 못했다
            self._none(row, N_PASS)
            return
        done, tonight = scan_overview.percent_of(pace.share), pace.tonight_fraction
        if tonight > 0:
            when = i18n.t("overview.night.part.running") if story.running else self._run_name(story)
            text = i18n.t("overview.night.pass_text", done=done, when=when, tonight=scan_overview.percent_of(tonight))
        else:
            text = i18n.t("rate.percent", percent=done)
        bar = PassBar(pace.share - tonight, tonight, color, text, stacked=True)
        bar.setToolTip(i18n.t("overview.night.pass_tip", done=done, tonight=scan_overview.percent_of(tonight),
                              dirs=f"{pace.tonight:,}", total=f"{pace.total:,}"))
        self.night_table.setCellWidget(row, N_PASS, bar)

    def _run_name(self, story) -> str:
        return run_history.run_name(story, self._overview.now if self._overview is not None else None)

    def _show_nights(self, row: int, pace) -> None:
        """한 바퀴 - 이 밤 빠르기로 밤 몇 번 (알약) · 남은 밤."""

        table = self.night_table
        if pace is None or not pace.nights_per_pass:
            table.setItem(row, N_NIGHTS, QTableWidgetItem("-"))
            return
        if pace.nights_left:
            note = i18n.t("overview.night.nights_left", left=pace.nights_left)
        else:
            note = i18n.t("overview.night.nights_done")
        tip = i18n.t("overview.night.nights_tip", full=formatting.length_text(pace.full_seconds),
                     night=f"{pace.night_hours:.0f}", nights=pace.nights_per_pass,
                     remaining=formatting.length_text(pace.left_seconds) if pace.left_seconds else "0",
                     left=pace.nights_left or 0, hours=f"{pace.worked_hours:.1f}", tonight=f"{pace.tonight:,}")
        table.setCellWidget(row, N_NIGHTS, _stack_cell(
            [Chip(i18n.t("overview.night.nights", nights=pace.nights_per_pass), _nights_kind(pace.nights_per_pass))],
            [_label("caption", note)], tip))

    def _none(self, row: int, column: int, tip: str = "") -> None:
        item = QTableWidgetItem("-")
        item.setToolTip(tip)
        self.night_table.setItem(row, column, item)

    def _show_span(self, row: int, block, story, dated) -> None:
        """언제부터 언제까지, 아래에 걸린 시간 - 그 가운데 파일을 읽은 몫이 적으면 알약으로 (나머지는 툴팁에 나눠서)."""

        if block.started is None:
            self._none(row, N_SPAN)
            return
        seconds = block.seconds
        if seconds is None and block.outcome == night_story.OUT_RUNNING:
            seconds = ((story.now or datetime.now()) - block.started).total_seconds()
        below, split = [_label("caption", self._took(seconds))], block.time_split()
        total = sum(spent for _part, spent in split)
        tip = "\n".join(
            i18n.t(f"overview.night.split.{part}", took=self._took(spent), share=self._percent(spent / total))
            for part, spent in split if spent >= 1) if total else ""
        if total >= READ_TOLD:
            read = dict(split)[night_story.SPLIT_WALK] / total
            if read < READ_ENOUGH:
                below.append(Chip(i18n.t("overview.night.read_share", share=self._percent(read)),
                                  "tier_warn" if read >= READ_BARELY else "tier_alert"))
        self.night_table.setCellWidget(row, N_SPAN, _stack_cell(
            [_label("", run_history.span_text(block.started, block.ended, dated))], below, tip))

    def _show_files(self, row: int, block) -> None:
        """읽은 파일, 아래에 잰 폴더 (재는 단위 - 남은 것이 있으면 그것도). 바뀐 폴더만 읽은 백업은 아래에 전체 파일."""

        speed, below, tips = block.speed, [], []
        whole = read_speed.whole_text(speed)
        if speed is not None and speed.count is not None:
            tips.append(read_speed.files_tip(speed))
        if whole:
            below.append(_label("caption", whole if not block.left_dirs else i18n.t(
                "history.files_left", files=whole, left=f"{block.left_dirs:,}")))
        if block.done_dirs is not None:
            if not whole:
                below.append(_label("caption", i18n.t(
                    "overview.night.units_left" if block.left_dirs else "overview.night.units",
                    done=f"{block.done_dirs:,}", left=f"{block.left_dirs or 0:,}")))
            tips.append(i18n.t("night.tip.dirs", done=block.done_dirs or 0, failed=block.failed_dirs or 0,
                               partial=block.partial_dirs or 0, left=block.left_dirs or 0))
        if not tips:
            self._none(row, N_FILES)
            return
        self.night_table.setCellWidget(row, N_FILES, _stack_cell(
            [_label("", read_speed.files_text(speed))], below, "\n".join(tips)))

    def _show_speed(self, row: int, block) -> None:
        """분당 파일과 기대 대비, 아래에 막대 - 세로 금이 부하 시험에서 그 세기로 기대한 빠르기. 바뀐 폴더만 읽은 백업은 분당
        폴더 (`read_speed.rate_text`)."""

        speed = block.speed
        if speed is None or not speed.known:
            self._none(row, N_SPEED, read_speed.tip(speed) if block.started is not None else "")
            return
        top, below, tip = [_label("", read_speed.rate_text(speed))], [], read_speed.tip(speed)
        chip = read_speed.verdict_chip(speed)
        if chip is not None:
            top.append(Chip(*chip))
        if speed.ratio is not None:
            bar = FitBar(thin=True)
            bar.set_parts([(speed.ratio, _speed_color(speed.verdict))])
            below.append(bar)
        self.night_table.setCellWidget(row, N_SPEED, _stack_cell(top, below, tip))

    def _show_level(self, row: int, block) -> None:
        """그동안의 세기 알약 (안전장치가 낮춘 것이면 노랑), 아래에 몇 개가 함께 읽었나."""

        chip = read_speed.level_chip(block.speed)
        if chip is None:
            self._none(row, N_LEVEL)
            return
        note = read_speed.level_note(block.speed)
        self.night_table.setCellWidget(row, N_LEVEL, _stack_cell(
            [Chip(*chip)], [_label("caption", note)] if note else [], read_speed.level_tip(block.speed)))

    def _show_result(self, row: int, block) -> None:
        """결과 알약, 아래에 짧은 까닭 (툴팁에 다 쓴 까닭)."""

        key, values = block.why
        note = i18n.t(f"night.why_short.{key}", **values) if key else ""
        tip = i18n.t(f"night.why.{key}", **values) if key else ""
        self.night_table.setCellWidget(row, N_RESULT, _stack_cell(
            [Chip(i18n.t(f"night.result.{block.result}"), NIGHT_RESULT_CHIPS.get(block.result, "soft"))],
            [_label("caption", note)] if note else [], tip))

    def _show_hours(self) -> None:
        """시간대별 - 계정마다 한 줄, 시간마다 한 칸. 이 밤에 잰 계정만, 시작한 차례로. 칸은 파일 수 (걸리는 시간을 정하는
        것이 파일 수다) - 모르는 계정이 하나라도 있으면 모두 폴더 수로 (한 표에 섞지 않는다). 백업 계정은 바뀐 폴더에서
        읽은 것만 (`Block.hour_reads`) - 전체 파일은 툴팁에."""

        story = self._story
        blocks = [block for block in (story.blocks if story is not None else ()) if block.hours or block.hour_files]
        self.hours_scroll.setVisible(bool(blocks))
        self.hours_empty.setVisible(not blocks)
        if not blocks:
            self.hours_empty.setText(i18n.t("overview.hours.empty") if story is not None and story.journaled
                                     else i18n.t("overview.night.empty"))
            return
        palette = self._palette(story)
        _start, end_hour = scan_plan.window_hours(self._settings)
        hours = story.hour_axis(end_hour)
        index = {hour: i for i, hour in enumerate(hours)}
        coverage = {item.account_id: item for item in (self._overview.accounts if self._overview else ())}
        rows = []
        by_files = all(block.hour_files for block in blocks)
        unit = "overview.hours.files" if by_files else "overview.hours.dirs"

        def amount(count: int) -> str:
            return formatting.format_count(count) if by_files else f"{count:,}"

        blocks.sort(key=lambda block: (block.started or datetime.max, block.position))
        wholes = {}
        for block in blocks:
            told = block.hour_reads() if by_files else [(hour, count, count, kb) for hour, count, kb in block.hours]
            cells = {index[hour]: (count, kb) for hour, count, _whole, kb in told if hour in index}
            wholes[block.account_id] = {hour: whole for hour, _count, whole, _kb in told}
            item = coverage.get(block.account_id)
            share = ""
            if item is not None and item.total_dirs:
                share = i18n.t("overview.hours.of_pass",
                               share=max(1, self._percent(min(1.0, block.tonight_dirs / item.total_dirs))))
            counts, whole = [count for count, _kb in cells.values()], sum(wholes[block.account_id].values())
            size = formatting.format_kb(sum(kb for _count, kb in cells.values()))
            zero = i18n.t("overview.hours.same") if by_files and block.backup else ""
            total = (i18n.t("overview.hours.files_unknown") if None in counts
                     else zero if zero and not sum(counts) else i18n.t(unit, count=amount(sum(counts))))
            told = total if not zero or (None not in counts and sum(counts) == whole) \
                else f"{total} ({i18n.t('rate.whole', count=amount(whole))})"
            tip = i18n.t("overview.hours.row_tip", name=block.name, result=i18n.t(f"night.result.{block.result}"),
                         amount=told, size=size)
            rows.append(HourRow(block.account_id, block.name, palette[block.account_id], cells, total,
                                f"{size} · {share}" if share else size, tip, zero=zero))
        total_count, total_kb = (sum(cell[part] or 0 for row in rows for cell in row.cells.values()) for part in (0, 1))
        now_index = None
        if story.running and story.now is not None:
            now_index = index.get(story.now.replace(minute=0, second=0, microsecond=0))

        by_id = {block.account_id: block for block in blocks}

        def cell_tip(row, hour, cell):
            span = f"{hour:%m/%d %H}:00 – {(hour + timedelta(hours=1)):%H}:00"
            if cell is None:
                return i18n.t("overview.hours.cell_none", name=row.name, span=span)
            count, kb = cell
            block, whole = by_id[row.account_id], wholes[row.account_id].get(hour)
            key = "cell_dirs" if not by_files else "cell_unknown" if count is None else "cell_files" if count == whole \
                else "cell_read" if count else "cell_same"
            lines = [f"{row.name} · {span}",
                     i18n.t(f"overview.hours.{key}", count=amount(count or 0), whole=amount(whole or 0),
                            size=formatting.format_kb(kb))]
            if by_files:
                minutes = self._minutes_in(block, hour, story)
                if minutes >= HOUR_TOLD and count == whole:      # 바뀐 폴더만 읽은 시간의 분당 파일은 빠르기가 아니다
                    lines.append(i18n.t("overview.hours.cell_rate", minutes=int(round(minutes)),
                                        rate=formatting.format_count(count / minutes)))
                dirs = next((dirs for at, dirs, _kb in block.hours if at == hour), 0)
                if dirs:
                    lines.append(i18n.t("overview.hours.cell_units", dirs=f"{dirs:,}"))
            return "\n".join(lines)

        self.hours_grid.amount_text = amount
        self.hours_grid.set_grid(hours, rows, i18n.t("overview.hours.sum"),
                                 (i18n.t(unit, count=amount(total_count)), formatting.format_kb(total_kb)),
                                 cell_tip, now_index)
        self.hours_scroll.setFixedHeight(self.hours_grid.height() + 18)

    @staticmethod
    def _minutes_in(block, hour: datetime, story) -> float:
        """그 계정이 `hour` 시에 돈 시간 (분)."""

        if block.started is None:
            return 0.0
        end = min(block.ended or story.now or story.ended or block.started, hour + timedelta(hours=1))
        return max(0.0, (end - max(block.started, hour)).total_seconds() / 60)

    def _night_account_at(self, row: int) -> str:
        item = self.night_table.item(row, N_ACCOUNT)
        return item.data(ACCOUNT_ROLE) if item is not None else ""

    def _on_night_selection(self) -> None:
        row = self.night_table.currentRow()
        if row >= 0:
            self.account_selected.emit(self._night_account_at(row))

    def _show_pass(self, overview) -> None:
        self.pass_percent.setText(f"{overview.percent}%")
        self.pass_percent.setToolTip(i18n.t("overview.pass.percent_tip"))
        self.pass_counts.setText(scan_overview.pass_counts_text(overview))
        self.pass_stats["started"][1].setText(scan_overview.started_text(overview))
        caption, finish = self.pass_stats["finish"][:2]
        caption.setText(scan_overview.finish_label(overview))
        finish.setText(scan_overview.finish_text(overview))
        finish.setStyleSheet(
            f"font-weight: {theme.WEIGHT_HEAVY}; font-size: {theme.FONT_SUBTITLE}px; color: {theme.ACCENT};"
        )
        stalest_text, kind = scan_overview.stalest_text(overview)
        stalest = self.pass_stats["stalest"][1]
        stalest.setText(stalest_text)
        color = theme.CHIPS["stale"][1] if kind == "stale" else theme.TEXT
        stalest.setStyleSheet(
            f"font-weight: {theme.WEIGHT_BOLD}; font-size: {theme.FONT_SUBTITLE}px; color: {color};"
        )
        segments = []
        for item in overview.accounts:
            color, track = state_colors(item.state)
            tip = i18n.t(
                "overview.segment.tip", name=item.name,
                state=i18n.t(STATE_KEYS[item.state]),
                progress=scan_overview.progress_text(item),
            )
            segments.append((max(1, item.total_dirs), item.fraction if item.state != scan_overview.UNSEEN else 1.0,
                             color, track, tip))
        self.segments.set_segments(segments)
        self._show_legend(overview)

    def set_cron_status(self, status) -> None:
        """crontab 을 다시 읽었다 (`ScanTab._render_cron_status`) - 일정 카드만 다시."""

        self._cron = status
        if self._overview is not None and self._settings is not None:
            self._show_plan(self._overview.now, self._settings)
            self._show_daily()   # 낮 줄이 crontab 에 있나에 따라 낮 몫이 달라진다

    def _show_daily(self) -> None:
        card = self.cards["daily"]
        if self._overview is None or self._config is None:
            card.setVisible(False)
            return
        daily = daily_pass.build(self._overview, self._config, self._cron)
        self.daily = daily
        card.setVisible(daily.verdict != daily_pass.VERDICT_NONE)
        if daily.verdict == daily_pass.VERDICT_NONE:
            return
        self.daily_verdict.setText(daily_pass.verdict_text(daily))
        self.daily_verdict.set_kind(DAILY_KINDS[daily.verdict])
        self._show_daily_windows(daily)
        self._show_daily_rows(daily)
        self._show_strength()
        hours = f"{daily.night_hours:g}"
        self.project_label.setText(i18n.t("daily.project.label"))
        self.backup_label.setText(i18n.t("daily.backup.label"))
        if daily.projects:
            self.project_bar.set_parts(
                [(daily.project_share, theme.SCAN_DONE)],
                i18n.t("daily.project.tip", count=daily.projects, need=scan_plan.left_text(daily.project_seconds),
                       hours=hours))
            self.project_text.setText(i18n.t("daily.project.text", hours=hours,
                                             need=scan_plan.left_text(daily.project_seconds)))
        else:
            self.project_bar.set_parts([], "")
            self.project_text.setText(i18n.t("daily.project.none"))
        self.project_text.setToolTip(self.project_bar.toolTip())
        if daily.backups:
            night, day = daily.backup_night_share, daily.day_share
            tip = i18n.t("daily.backup.tip", count=daily.backups, left=scan_plan.left_text(daily.left_night_seconds),
                         night_need=scan_plan.left_text(daily.backup_seconds), night=daily_pass.percent(night),
                         day_hours=f"{daily.day_hours:g}", day_need=scan_plan.left_text(daily.day_seconds),
                         day=daily_pass.percent(day))
            self.backup_bar.set_parts([(night, theme.SCAN_DONE), (day, theme.SCAN_DOING)], tip)
            self.backup_text.setText(daily_pass.backup_text(daily.backup_share))
        else:
            self.backup_bar.set_parts([], "")
            self.backup_text.setText(i18n.t("daily.backup.none"))
        self.backup_text.setToolTip(self.backup_bar.toolTip())

        start_hour, end_hour = scan_plan.window_hours(self._settings)
        facts = [
            (i18n.t("daily.chip.night", hours=hours, lanes=daily.night_lanes),
             i18n.t("daily.chip.night_tip", start=start_hour, end=end_hour, lanes=daily.night_lanes,
                    volumes=daily.volumes, per_volume=daily.per_volume), "done"),
        ]
        if daily.day_hours:
            facts.append((
                i18n.t("daily.chip.day", hours=f"{daily.day_hours:g}", lanes=daily.day_lanes),
                i18n.t("daily.chip.day_tip", need=scan_plan.left_text(daily.day_seconds),
                       day_threads=getattr(self._settings, "daytime_walk_workers", 2),
                       threads=getattr(self._settings, "checkpoint_workers", 8),
                       slower=f"{daily.day_slower:g}"), "soft"))
        else:
            facts.append((i18n.t("daily.chip.day_off"), i18n.t("daily.lever.day_tip"), "soft"))
        lane = daily.longest
        if lane is not None:
            facts.append((
                i18n.t("daily.chip.longest", need=scan_plan.left_text(lane.seconds)),
                i18n.t("daily.chip.longest_tip", names=" → ".join(lane.names), biggest=lane.biggest,
                       biggest_need=scan_plan.left_text(lane.biggest_seconds)), "soft"))
        if daily.guessed:
            facts.append((i18n.t("daily.chip.guessed", count=daily.guessed),
                          i18n.t("daily.chip.guessed_tip"), "stale"))
        _fill_chips(self.daily_facts, facts)

        levers = [(text, tip, "tier_alert" if key in ("resource", "one_account", "backup_days") else "tier_warn")
                  for key, text, tip in daily.levers]
        lead = i18n.t(f"daily.levers.{daily.short_of}") if levers and daily.short_of else ""
        _fill_chips(self.daily_levers, levers, lead)

    def _show_daily_windows(self, daily) -> None:
        """다음 밤과, 다른 쪽(다음이 휴일이면 평일 밤, 평일이면 휴일 구간)에서 프로젝트 몇 개가 끝나나."""

        now = self._overview.now
        other = daily.weeknight if daily.next is not None and daily.next.holiday else daily.holiday
        threads = max(1, int(getattr(self._settings, "checkpoint_workers", 1)))
        for (name, when, chips), window in zip(self.daily_windows, (daily.next, other)):
            shown = window is not None and bool(daily.rows)
            for widget in (name, when):
                widget.setVisible(shown)
            if not shown:
                _clear(chips)
                continue
            name.setText(daily_pass.window_name(window, now, first=window is daily.next))
            when.setText(daily_pass.window_when(window, first=window is daily.next))
            strength = (i18n.t("daily.window.lanes", lanes=window.lanes, threads=threads),
                        i18n.t("daily.window.lanes_tip", lanes=window.lanes, threads=threads,
                               per_volume=window.per_volume), "done")
            _fill_chips(chips, [strength] + daily_pass.window_chips(daily, window, now))

    def _show_daily_rows(self, daily) -> None:
        """다음 밤의 갈래 그림과, 프로젝트 계정마다 한 줄."""

        window, colors, now = daily.next, self._colors(), self._overview.now
        plan = window.plan if window is not None else None
        self.daily_chart.setVisible(plan is not None and bool(plan.turns))
        if plan is not None and plan.turns:
            tips = {row.account_id: daily_pass.row_tip(row, daily) for row in daily.rows}
            spans = [LaneSpan(turn.lane, turn.start, turn.end,
                              theme.ACCOUNT_OTHER if turn.backup else colors.get(turn.account_id, theme.ACCOUNT_OTHER),
                              turn.name, turn.account_id,
                              tips.get(turn.account_id) or daily_pass.turn_tip(turn, window),
                              carries=not turn.finished, resumes=turn.resumes) for turn in plan.turns]
            self.daily_chart.set_plan(
                window.opens, _axis_end(window.opens, plan.ends_at, window.closes),
                max(turn.lane for turn in plan.turns) + 1, spans,
                lane_name=lambda lane: i18n.t("daily.lane", number=lane + 1),
                now=now if window.running else None)

        table = self.daily_table
        table.blockSignals(True)
        table.setRowCount(0)
        table.setVisible(bool(daily.rows))
        table.setRowCount(len(daily.rows))
        for index, row in enumerate(daily.rows):
            tip = daily_pass.row_tip(row, daily)
            name = QTableWidgetItem(row.name)
            name.setData(ACCOUNT_ROLE, row.account_id)
            name.setData(Qt.DecorationRole, swatch_mark(colors.get(row.account_id, theme.ACCOUNT_OTHER)))
            name.setToolTip(tip)
            table.setItem(index, D_ACCOUNT, name)
            size = QTableWidgetItem(daily_pass.size_text(row))
            size.setToolTip(tip)
            table.setItem(index, D_SIZE, size)
            need = QTableWidgetItem(daily_pass.need_text(row))
            need.setToolTip(tip)
            table.setItem(index, D_NEED, need)
            table.setItem(index, D_WHEN, QTableWidgetItem(daily_pass.when_text(row, window)))
            text, kind = daily_pass.result_chip(row, window)
            table.setCellWidget(index, D_RESULT, _chip_cell(text, kind, tip=tip))
            text, kind = daily_pass.weeknight_chip(row)
            if row.unseen:
                table.setItem(index, D_WEEKNIGHT, QTableWidgetItem(text))
            else:
                table.setCellWidget(index, D_WEEKNIGHT, _chip_cell(text, kind))
            age, kind = scan_overview.age_level(row.last_completed_at, now)
            table.setCellWidget(index, D_LAST, _chip_cell(age, kind))
            table.setItem(index, D_VOLUME, QTableWidgetItem(row.volume or "-"))
        self._fit_widget_columns(table, (D_LAST, D_RESULT, D_WEEKNIGHT))
        table.setFixedHeight(table.horizontalHeader().height() + DAILY_ROW * len(daily.rows) + 6)
        table.blockSignals(False)

    def _show_strength(self) -> None:
        """지난 이레의 밤 · 주말 - 건 세기 그대로 돈 시간 · 낮춘 세기로 돈 시간 · 멈춘 시간 (`loadguard.usage`)."""

        week = getattr(self._story, "week", None) if self._story is not None else None
        chips, lead = daily_pass.strength_chips(week)
        _fill_chips(self.daily_strength, chips, lead)

    def _daily_account_at(self, row: int) -> str:
        item = self.daily_table.item(row, D_ACCOUNT)
        return item.data(ACCOUNT_ROLE) if item is not None else ""

    def _on_daily_selection(self) -> None:
        row = self.daily_table.currentRow()
        if row >= 0:
            self.account_selected.emit(self._daily_account_at(row))

    def _show_plan(self, now, settings) -> None:
        plan = scan_plan.plan_week(now, settings, self._cron)
        rows = []
        for day in plan:
            rows.append((formatting.day_text(day.day), day.spans, day.today, day.off))
        now_hours = now.hour + now.minute / 60
        self.week.set_plan(rows, now_hours, scan_plan.span_text)

        start_hour, end_hour = scan_plan.window_hours(settings)
        tip = i18n.t("plan.hint", start=f"{start_hour:02d}", end=f"{end_hour:02d}")
        crontab = scan_plan.crontab_text(self._cron)
        self.plan_tip.set_text(tip + ("\n\n" + crontab if crontab else ""))

        _clear(self.cron_box)
        self.cron_chips = {}
        for key, text, kind, chip_tip in scan_plan.cron_chips(self._cron, settings):
            chip = Chip(text, kind)
            chip.setToolTip(chip_tip)
            self.cron_box.addWidget(chip, 0, Qt.AlignVCenter)
            self.cron_chips[key] = chip

        seen = {kind for day in plan for kind in day.kinds()}
        texts = {
            scan_plan.NIGHT: i18n.t("plan.night", parallel=scan_plan.parallel_text(settings, True)),
            scan_plan.DAY: i18n.t("plan.day", parallel=scan_plan.parallel_text(settings, False)),
            scan_plan.NIGHT_MISSING: i18n.t("plan.night_missing"),
        }
        for kind, chip in self.plan_legend.items():
            chip.set_text(texts[kind])
            chip.setVisible(kind in seen or kind == scan_plan.NIGHT)
        # 한 번 만든 알약이라 그릴 때마다 색을 다시 입힌다 - 어두운 화면으로 바꿔도 밝은
        # 색이 남지 않게 (`_set_dark` 가 이 카드를 다시 그린다).
        self.guard_chip.set_kind(self.guard_chip.kind)
        self.guard_chip.setVisible(bool(getattr(settings, "night_load_guard", False))
                                   and scan_plan.NIGHT in seen)
        caption, value = scan_plan.change_text(now, settings)
        self.next_caption.setText(caption)
        self.next_value.setText(value)

    def _show_legend(self, overview) -> None:
        """상태마다 `끝남 4` - 경로를 못 본 계정이 없으면 그 알약은 숨긴다."""

        for state, key in LEGEND_KEYS:
            count = overview.count(state) if overview is not None else 0
            chip = self.legend_chips[state]
            chip.set_text(i18n.t("overview.legend.count", label=i18n.t(key), count=count))
            chip.setVisible(overview is None or state != scan_overview.UNSEEN or count > 0)

    def _show_schedule(self, overview, settings) -> None:
        _clear(self.nights_row)
        self.night_boxes = []
        start_hour = settings.detail_scan_window_start_hour
        end_hour = settings.detail_scan_window_end_hour
        if not overview.nights:
            empty = _label("muted", i18n.t("overview.schedule.empty"))
            self.nights_row.addWidget(empty)
        colors = self._colors() or theme.account_colors(
            slot.account_id for night in overview.nights for slot in night.slots)
        for night in overview.nights[:NIGHTS_SHOWN]:
            box = _NightBox(night, overview.now, start_hour, end_hour,
                            weekend=scan_window.weekend_through(settings), colors=colors)
            box.bar.chosen.connect(self.account_selected.emit)
            self.nights_row.addWidget(box, 1)
            self.night_boxes.append(box)
        self.schedule_scope.setText(scan_overview.scope_text(overview))
        self.schedule_scope.setVisible(bool(self.schedule_scope.text()))
        extra = len(overview.nights) - NIGHTS_SHOWN
        if overview.beyond:
            self.schedule_more.setText(scan_overview.finish_text(overview))
        elif extra > 0:
            self.schedule_more.setText(i18n.t("overview.schedule.more", count=extra))
        else:
            self.schedule_more.setText("")
        self.schedule_more.setVisible(bool(self.schedule_more.text()))

    def _show_accounts(self, overview) -> None:
        rank = {scan_overview.DOING: 0, scan_overview.WAITING: 1, scan_overview.UNSEEN: 2, scan_overview.DONE: 3}
        items = sorted(overview.accounts, key=lambda item: (rank[item.state], item.order or 0))
        colors = self._colors()
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            name = QTableWidgetItem(item.name)
            name.setData(ACCOUNT_ROLE, item.account_id)
            if item.account_id in colors:
                name.setData(Qt.DecorationRole, swatch_mark(colors[item.account_id]))
            self.table.setItem(row, COL_ACCOUNT, name)
            color, _track = state_colors(item.state)
            self.table.setCellWidget(row, COL_PROGRESS, MiniBar(
                item.fraction if item.state != scan_overview.UNSEEN else 1.0, color,
                scan_overview.progress_text(item),
            ))
            self.table.setItem(row, COL_PERIOD, QTableWidgetItem(scan_overview.period_text(item)))
            age, kind = scan_overview.age_level(item.last_completed_at, overview.now)
            self.table.setCellWidget(row, COL_LAST, _chip_cell(age, kind))
            size = QTableWidgetItem(scan_overview.size_text(item))
            size.setToolTip("\n".join(scan_overview.size_gap(item) + [i18n.t("overview.size.tip")]
                                      + scan_overview.pass_facts(item)))
            self.table.setItem(row, COL_SIZE, size)
            self._show_missing(row, item.missing)
            self.table.setItem(row, COL_NEXT, QTableWidgetItem(scan_overview.next_text(item, overview)))
        self._fit_chips()
        self._fit_widget_columns(self.table, (COL_UNREAD,))
        # 표가 스크롤 안에 있으므로 제 높이를 다 쓴다 (표 안에 스크롤을 또 두지 않는다).
        height = self.table.horizontalHeader().height() + 40 * len(items) + 6
        self.table.setFixedHeight(max(height, 80))

    def _show_missing(self, row: int, tally) -> None:
        """'못 읽은 곳' 칸 - 몇 곳인지 (없으면 '모두 읽음'), 옆에 일부러 뺀 곳 수. 누르면 그 계정의 목록."""

        if tally is None:
            self.table.removeCellWidget(row, COL_UNREAD)
            self.table.setItem(row, COL_UNREAD, QTableWidgetItem(i18n.t("common.none")))
            return
        tip = [i18n.t("overview.unread.tip")]
        if tally.minor:
            tip.append(i18n.t("unread.minor_count", count=f"{tally.minor:,}"))
        if not tally.whole:
            tip.append(i18n.t("unread.note.old"))
        text, kind = (i18n.t("overview.unread.count", count=f"{tally.unread:,}"), "tier_warn") if tally.unread \
            else (i18n.t("unread.group.minor", count=f"{tally.minor:,}"), "soft") if tally.minor \
            else (i18n.t("unread.band.none"), "tier_normal")
        cell = _chip_cell(
            text, kind,
            note=i18n.t("overview.unread.skipped", count=f"{tally.skipped:,}") if tally.skipped else "", tip="\n".join(tip))
        cell.setCursor(Qt.PointingHandCursor)
        self.table.setItem(row, COL_UNREAD, QTableWidgetItem(""))
        self.table.setCellWidget(row, COL_UNREAD, cell)

    def _fit_chips(self) -> None:
        """'마지막 완료' 칸 폭 = 가장 넓은 알약 + 칸 안쪽 좌우 여백.

        내용 맞춤 폭은 칸 위젯이 표 칸 여백(`theme.CELL_WIDGET_PAD`)만큼 좁아지는 것을 몰라
        '아직 없음' 이 '가직 없음' 처럼 잘렸다. 알약의 글꼴은 스타일을 입혀야 정해진다."""

        need = 0
        for row in range(self.table.rowCount()):
            cell = self.table.cellWidget(row, COL_LAST)
            if cell is not None:
                cell.ensurePolished()
                need = max(need, cell.sizeHint().width())
        header = self.table.horizontalHeader()
        self.table.setColumnWidth(
            COL_LAST, max(need + 2 * theme.CELL_WIDGET_PAD, header.sectionSizeHint(COL_LAST)))

    # -- 고르기 ----------------------------------------------------------
    def _account_at(self, row: int) -> str:
        item = self.table.item(row, COL_ACCOUNT)
        return item.data(ACCOUNT_ROLE) if item is not None else ""

    def _on_selection(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self.account_selected.emit(self._account_at(row))

    def _on_click(self, row: int, column: int) -> None:
        if column == COL_UNREAD and self.table.cellWidget(row, column) is not None:
            self.unread_opened.emit(self._account_at(row))

    def _on_double_click(self, row: int, _column: int) -> None:
        self.account_opened.emit(self._account_at(row))


def _stack_cell(top, below=(), tip: str = "") -> QWidget:
    """표 칸 두 줄 - 위에 글 · 알약, 아래에 흐린 글 · 알약이나 막대 (`top` · `below` 는 위젯들). 툴팁은 칸 전체에."""

    container = QWidget()
    container.setStyleSheet("background: transparent;")
    box = QVBoxLayout(container)
    box.setContentsMargins(4, 2, 4, 2)
    box.setSpacing(3)
    box.addStretch(1)
    for line in (top, below):
        if not line:
            continue
        row, wide = QHBoxLayout(), any(isinstance(widget, FitBar) for widget in line)
        row.setSpacing(6)
        for widget in line:
            row.addWidget(widget, 1 if wide else 0, Qt.AlignVCenter)
            if tip:
                widget.setToolTip(tip)
        if not wide:
            row.addStretch(1)
        box.addLayout(row)
    box.addStretch(1)
    if tip:
        container.setToolTip(tip)
    return container


def _chip_cell(text: str, kind: str, note: str = "", tip: str = "", note_first: bool = False) -> QWidget:
    """표 칸 - 알약 하나, `note` 면 옆에 흐린 글 (`note_first` 면 글 먼저). 툴팁은 칸 전체에."""

    container = QWidget()
    container.setStyleSheet("background: transparent;")
    box = QHBoxLayout(container)
    box.setContentsMargins(4, 6, 4, 6)
    box.setSpacing(6)
    widgets_in = [Chip(text, kind)]
    if note:
        label = _label("caption", note)
        label.setObjectName("" if note_first else "caption")
        widgets_in.insert(0 if note_first else 1, label)
    for widget in widgets_in:
        box.addWidget(widget, 0, Qt.AlignVCenter)
        if tip:
            widget.setToolTip(tip)
    if tip:
        container.setToolTip(tip)
    box.addStretch(1)
    return container
