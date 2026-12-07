"""상세 스캔 탭의 '현황' - 모든 계정 한 바퀴, 스캔 일정, 완료 일정, 계정별, 지난 밤들.

실기에서 나온 말: "날마다 스캔을 하는데 뭘 했는지 어디까지 했는지를 모르겠다,
어디까지 스캔되고 스토리지가 어떤 상황인지 판단이 힘들다." 그래서 이 탭을 열면
가장 먼저 이 쪽이 보인다. 위에서부터 묻는 순서대로 놓는다 - 전체가 어디까지 왔나,
언제 끝나나, 계정마다는 어떤가, 밤마다 무엇을 했나.

'스캔 일정' (2026-12-07) 은 앞으로 이레 동안 언제 세게 · 약하게 도는지와 crontab 줄 셋의 상태를
알약으로 - "크론탭 현황도 GUI 에서, 계획된 스캔 일정도 상세 스캔에서 잘 보이게".

카드로 나눈다 (시안 v2 4단계). 긴 설명 문장(도는 순서, 시각 어림, 측정 기간, 칸의 폭)은
화면에 회색 줄로 두지 않고 제목 옆 ⓘ(`shell.InfoTip`)에 - 점검 3 "설명 문장이 회색 한 줄로
길게 3곳". 범례는 상태마다 수를 단 알약이다.

숫자는 `smvwp.scan_overview` 가 내고 여기는 그리기만 한다.
"""

from __future__ import annotations

from typing import List, Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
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

from .. import formatting, i18n, scan_overview, scan_plan, scan_window, tiers
from . import theme, widgets
from .overview_widgets import Chip, MiniBar, SegmentBar, Swatch, TimelineBar, WeekPlan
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
    "overview.col.last", "overview.col.size", "overview.col.next",
)
(COL_ACCOUNT, COL_PROGRESS, COL_PERIOD, COL_LAST, COL_SIZE, COL_NEXT) = range(6)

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


class LegendChip(QFrame):
    """범례 알약 - 막대 색 견본과 `끝남 4` 같은 글. 면은 앱 QSS (`QFrame#legendChip`)."""

    def __init__(self, state: str, parent=None):
        super().__init__(parent)
        self.setObjectName("legendChip")
        self.state = state
        box = QHBoxLayout(self)
        box.setContentsMargins(9, 3, 11, 3)
        box.setSpacing(6)
        box.addWidget(Swatch(lambda: state_colors(state)[0]), 0, Qt.AlignVCenter)
        self.label = QLabel()
        self.label.setObjectName("caption")
        box.addWidget(self.label, 0, Qt.AlignVCenter)

    def set_text(self, text: str) -> None:
        self.label.setText(text)

    def text(self) -> str:
        return self.label.text()


def plan_color(kind: str) -> str:
    """이레 일정의 칸 색 - 밤은 진한 스캔 색, 낮은 옅은 스캔 색, cron 없는 밤은 주의 노랑.
    그릴 때마다 묻는다 (어두운 화면으로 바꿔도 따라가게)."""

    if kind == scan_plan.NIGHT:
        return theme.SCAN_DONE
    if kind == scan_plan.DAY:
        return theme.SCAN_DOING
    return theme.TIER_FILL[tiers.WARN]


class PlanChip(QFrame):
    """일정 범례 알약 - 칸 색 견본과 `밤 세게 · 볼륨 8 × 8스레드`. 면은 `LegendChip` 과 같다."""

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.setObjectName("legendChip")
        self.kind = kind
        box = QHBoxLayout(self)
        box.setContentsMargins(9, 3, 11, 3)
        box.setSpacing(6)
        box.addWidget(Swatch(lambda: plan_color(kind)), 0, Qt.AlignVCenter)
        self.label = QLabel()
        self.label.setObjectName("caption")
        box.addWidget(self.label, 0, Qt.AlignVCenter)

    def set_text(self, text: str) -> None:
        self.label.setText(text)

    def text(self) -> str:
        return self.label.text()


class _NightBox(QFrame):
    """한 밤의 칸 - 제목, 시간 막대, 계정마다 언제."""

    def __init__(self, night, now, start_hour: int, end_hour: int, parent=None, weekend: bool = False):
        super().__init__(parent)
        self.setObjectName("sunken")
        self.setStyleSheet(
            f"QFrame#sunken {{ background: {theme.SURFACE_SUNKEN}; border: 1px solid {theme.BORDER}; "
            f"border-radius: 12px; }}"
        )
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(8)

        head = QHBoxLayout()
        self.title = _label("sectionTitle", scan_overview.night_label(night, now))
        head.addWidget(self.title)
        head.addStretch(1)
        self.summary = _label("caption", scan_overview.night_summary(night))
        head.addWidget(self.summary)
        box.addLayout(head)

        axis_start, axis_end = _night_axis(night, start_hour, end_hour, weekend)
        self.bar = TimelineBar()
        colors = {}
        spans = []
        for slot in night.slots:
            color = colors.setdefault(slot.account_id, theme.NIGHT_SLOTS[len(colors) % len(theme.NIGHT_SLOTS)])
            spans.append((slot.start, slot.end, color))
        self.bar.set_timeline(axis_start, axis_end, spans)
        box.addWidget(self.bar)

        self.rows: List[QLabel] = []
        for slot in night.slots:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(Swatch(colors[slot.account_id]))
            name = _label("", scan_overview.slot_name(slot))
            name.setStyleSheet(f"font-weight: {theme.WEIGHT_BOLD};")
            row.addWidget(name, 1)
            when = _label("muted", scan_overview.slot_text(slot))
            row.addWidget(when)
            box.addLayout(row)
            self.rows.append(name)
        box.addStretch(1)


def _night_axis(night, start_hour: int, end_hour: int, weekend: bool = False):
    """그 밤의 시간창 전체 - 막대의 축 (`scan_overview.night_axis`)."""

    return scan_overview.night_axis(night, start_hour, end_hour, weekend)


class OverviewPage(QWidget):
    """상세 스캔 현황 한 장. 세로로 길어서 스크롤 안에 둔다."""

    account_selected = pyqtSignal(str)
    account_opened = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subPage")
        self._overview: Optional[scan_overview.Overview] = None
        self._settings = None
        self._cron = None   # `cron_status.CronStatus` - 상세 스캔 탭이 30초마다 읽어 넘긴다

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
        for name, build in (("pass", self._build_pass), ("plan", self._build_plan),
                            ("schedule", self._build_schedule),
                            ("accounts", self._build_accounts), ("runs", self._build_runs)):
            card = build()
            self.cards[name] = card
            box.addWidget(card)
        box.addStretch(1)
        self.retranslate()

    # -- 짜기 ------------------------------------------------------------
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
        section.addWidget(self.table)
        return card

    def _build_runs(self):
        card, section = _card()
        self.runs_title = _label("sectionTitle")
        section.addLayout(_head("list", self.runs_title))
        self.runs_grid = QGridLayout()
        self.runs_grid.setHorizontalSpacing(14)
        self.runs_grid.setVerticalSpacing(8)
        self.runs_grid.setColumnStretch(1, 1)
        section.addLayout(self.runs_grid)
        self.runs_empty = _label("caption")
        section.addWidget(self.runs_empty)
        self.run_rows = []
        return card

    def retranslate(self) -> None:
        self.pass_title.setText(i18n.t("overview.pass.title"))
        self.plan_title.setText(i18n.t("plan.title"))
        self.guard_chip.setText(i18n.t("plan.guard"))
        self.guard_chip.setToolTip(i18n.t("accounts.night_guard_hint"))
        for key, caption_key in (("started", "overview.pass.started"),
                                 ("finish", "overview.pass.finish"),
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
        self.runs_empty.setText(i18n.t("overview.runs.empty"))
        if self._overview is not None:
            self.show_overview(self._overview, self._settings)

    # -- 채우기 ----------------------------------------------------------
    def show_overview(self, overview: scan_overview.Overview, settings) -> None:
        self._overview, self._settings = overview, settings
        self._show_pass(overview)
        self._show_plan(overview.now, settings)
        self._show_schedule(overview, settings)
        self._show_accounts(overview)
        self._show_runs(overview, settings)

    def _show_pass(self, overview) -> None:
        self.pass_percent.setText(f"{overview.percent}%")
        self.pass_counts.setText(scan_overview.pass_counts_text(overview))
        self.pass_stats["started"][1].setText(scan_overview.started_text(overview))
        finish = self.pass_stats["finish"][1]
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
        for night in overview.nights[:NIGHTS_SHOWN]:
            box = _NightBox(night, overview.now, start_hour, end_hour,
                            weekend=scan_window.weekend_through(settings))
            self.nights_row.addWidget(box, 1)
            self.night_boxes.append(box)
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
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            name = QTableWidgetItem(item.name)
            name.setData(ACCOUNT_ROLE, item.account_id)
            self.table.setItem(row, COL_ACCOUNT, name)
            color, _track = state_colors(item.state)
            self.table.setCellWidget(row, COL_PROGRESS, MiniBar(
                item.fraction if item.state != scan_overview.UNSEEN else 1.0, color,
                scan_overview.progress_text(item),
            ))
            self.table.setItem(row, COL_PERIOD, QTableWidgetItem(scan_overview.period_text(item)))
            age, kind = scan_overview.age_text(item, overview.now)
            self.table.setCellWidget(row, COL_LAST, _chip_cell(age, kind))
            size = QTableWidgetItem(scan_overview.size_text(item))
            size.setToolTip(i18n.t("overview.size.tip"))
            self.table.setItem(row, COL_SIZE, size)
            self.table.setItem(row, COL_NEXT, QTableWidgetItem(scan_overview.next_text(item, overview)))
        self._fit_chips()
        # 표가 스크롤 안에 있으므로 제 높이를 다 쓴다 (표 안에 스크롤을 또 두지 않는다).
        height = self.table.horizontalHeader().height() + 40 * len(items) + 6
        self.table.setFixedHeight(max(height, 80))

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

    def _show_runs(self, overview, settings) -> None:
        _clear(self.runs_grid)
        self.run_rows = []
        start_hour = settings.detail_scan_window_start_hour
        end_hour = settings.detail_scan_window_end_hour
        for row, run in enumerate(overview.runs):
            day = scan_overview.day_text(run.started_at) if run.started_at else "-"
            date = _label("", day)
            date.setStyleSheet(f"font-weight: {theme.WEIGHT_BOLD};")
            bar = TimelineBar(bar_height=14, show_axis=False)
            if run.started_at is not None:
                axis_start, axis_end = scan_overview.run_night_axis(
                    run, start_hour, end_hour, scan_window.weekend_through(settings))
                why, kind = scan_overview.run_why(run)
                color = {"done": theme.SCAN_DONE, "stale": theme.SCAN_UNSEEN, "doing": theme.ACCENT}.get(
                    kind, theme.SCAN_DOING)
                end = run.ended_at or overview.now
                bar.set_timeline(axis_start, axis_end, [(run.started_at, end, color)])
            else:
                why, kind = scan_overview.run_why(run)
            span = "-" if run.started_at is None else (
                f"{scan_overview.clock(run.started_at)} ~ "
                f"{scan_overview.clock(run.ended_at) if run.ended_at else '…'}"
            )
            time_label = _label("muted", span)
            why_label = Chip(why, kind)
            done = _label("muted", scan_overview.run_done_text(run))
            for column, widget in enumerate((date, bar, time_label, why_label, done)):
                self.runs_grid.addWidget(widget, row, column, Qt.AlignVCenter)
            self.run_rows.append((date, bar, time_label, why_label, done))
        self.runs_empty.setVisible(not overview.runs)

    # -- 고르기 ----------------------------------------------------------
    def _account_at(self, row: int) -> str:
        item = self.table.item(row, COL_ACCOUNT)
        return item.data(ACCOUNT_ROLE) if item is not None else ""

    def _on_selection(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self.account_selected.emit(self._account_at(row))

    def _on_double_click(self, row: int, _column: int) -> None:
        self.account_opened.emit(self._account_at(row))


def _chip_cell(text: str, kind: str) -> QWidget:
    container = QWidget()
    container.setStyleSheet("background: transparent;")
    box = QHBoxLayout(container)
    box.setContentsMargins(4, 6, 4, 6)
    box.addWidget(Chip(text, kind))
    box.addStretch(1)
    return container
