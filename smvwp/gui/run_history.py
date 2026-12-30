"""상세 스캔 현황의 '최근 7일 - 밤마다 한 일' 과 '지금 도는 스캔' (글과 숫자는 `smvwp.run_history`).

2026-12-24 사용자 "최근 7일 밤에 한 일이 더 자세히 보여야 돼" · "지금 낮 스캔을 수동 실행해도 뭔지 모르겠음".

- 밤 하나가 한 칸 (`HistoryBox`) - 결과 알약, 갈래 그림(빈 곳은 왜 비었는지 글로), 실행마다 왜 끝났는지 한두 문장,
  펼치면 계정마다 한 줄(결과 · 때 · 파일 · 분당 파일 · 까닭). 맨 앞 칸은 펼친 채.
- 도는 스캔이 있으면 현황 맨 위에 카드 하나 (`LiveCard`) - 무슨 스캔이 어느 계정을 어디까지."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List, Optional

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .. import i18n, read_speed, run_history
from ..night_story import OUT_CARRY, OUT_CUT, OUT_DONE, OUT_FAILED, OUT_RUNNING, OUT_SKIPPED
from . import theme, widgets
from .overview_widgets import Chip, LaneChart, LaneSpan, PassBar, Swatch
from .shell import Segmented

NIGHTS, DAYS = "nights", "days"


def _label(object_name: str = "", text: str = "", wrap: bool = False) -> QLabel:
    label = QLabel(text)
    if object_name:
        label.setObjectName(object_name)
    label.setWordWrap(wrap)
    return label


def _chip(text: str, kind: str, tip: str = "") -> Chip:
    chip = Chip(text, kind)
    if tip:
        chip.setToolTip(tip)
    return chip


class SpeedCell(QWidget):
    """얼마나 빨리 읽었나 - 글과, 기대한 것의 몇 % 인지 알약 (`chip`, 없으면 % 만). 툴팁에 세기 · 견준 부하 시험
    (`read_speed`)."""

    def __init__(self, text: str, speed, parent=None, chip=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        box.addWidget(_label("muted", text), 0, Qt.AlignTop)
        chip = chip or read_speed.percent_chip(speed)
        if chip is not None:
            box.addWidget(_chip(*chip), 0, Qt.AlignTop)
        box.addStretch(1)
        if speed is not None and speed.per_minute is not None:
            tip = "\n".join(part for part in (read_speed.tip(speed), read_speed.level_tip(speed).split("\n")[0]) if part)
            for widget in (self, *self.findChildren(QLabel)):
                widget.setToolTip(tip)


class _Name(QWidget):
    """계정 이름들 - 색 표 + 이름, 누르면 그 계정을 고른다."""

    WIDTH = 280      # 이름이 여럿이면 접는다 - 까닭 칸을 밀어내지 않게

    def __init__(self, rows, colors: Dict[str, str], chosen, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self.setMaximumWidth(self.WIDTH)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self._account_id = rows[0].account_id if len(rows) == 1 else ""
        self._chosen = chosen
        if len(rows) == 1:
            box.addWidget(Swatch(colors.get(rows[0].account_id, theme.ACCOUNT_OTHER)), 0, Qt.AlignTop)
            self.setCursor(Qt.PointingHandCursor)
        self.label = _label("", ", ".join(row.name for row in rows), wrap=len(rows) > 1)
        self.label.setStyleSheet(f"font-weight: {theme.WEIGHT_BOLD};")
        box.addWidget(self.label, 1, Qt.AlignTop)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        if event.button() == Qt.LeftButton and self._account_id:
            self._chosen(self._account_id)
        super().mouseReleaseEvent(event)


class HistoryBox(QFrame):
    """한 밤(휴일 구간 · 하루 낮)의 칸."""

    chosen = pyqtSignal(str)          # 계정 id
    toggled = pyqtSignal(str, bool)   # 펼침 - 다시 그려도 이어지게 (`HistoryList`)

    def __init__(self, stretch: "run_history.Stretch", colors: Dict[str, str], now: datetime, expanded: bool = False,
                 parent=None):
        super().__init__(parent)
        self.stretch = stretch
        self._colors = colors
        self._now = now
        self.setObjectName("sunken")
        self.setStyleSheet(f"QFrame#sunken {{ background: {theme.SURFACE_SUNKEN}; border: 1px solid {theme.BORDER}; "
                           f"border-radius: 12px; }}")
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(8)
        self.rows = stretch.rows()

        head = QHBoxLayout()
        head.setSpacing(6)
        self.title = _label("sectionTitle", run_history.title(stretch, now))
        head.addWidget(self.title)
        head.addSpacing(6)
        self.result_chips: List[Chip] = []
        if self.rows:
            for text, tip, kind in run_history.result_chips(self.rows):
                self.result_chips.append(_chip(text, kind, tip))
        strength = run_history.strength_chip(stretch)
        self.strength = _chip(strength[0], strength[2], strength[1]) if strength is not None else None
        for chip in self.result_chips + ([self.strength] if self.strength is not None else []):
            head.addWidget(chip, 0, Qt.AlignVCenter)
        head.addStretch(1)
        self.toggle = QPushButton()
        self.toggle.setProperty("role", "quiet")
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.toggle.clicked.connect(self._on_toggle)
        self.toggle.setVisible(bool(self.rows))
        head.addWidget(self.toggle)
        box.addLayout(head)

        # 실행마다 왜 끝났나 - 알약 하나로는 누가 · 왜를 말할 수 없었다
        self.endings: List[tuple] = []
        lines = QGridLayout()
        lines.setHorizontalSpacing(10)
        lines.setVerticalSpacing(4)
        lines.setColumnStretch(2, 1)
        told = run_history.endings(stretch) or [(None, run_history.empty_text(stretch))]
        for row, (story, end) in enumerate(told):
            when = _label("muted", run_history.run_when(story, stretch.dated) if story is not None else "-")
            kind = _label("caption", run_history.run_kind(story) if story is not None else "")
            left = QVBoxLayout()
            left.setSpacing(1)
            left.addWidget(when)
            left.addWidget(kind)
            chip, text = _chip(end.chip, end.tone), _label("", end.text, wrap=True)
            text.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lines.addLayout(left, row, 0, Qt.AlignTop)
            lines.addWidget(chip, row, 1, Qt.AlignTop)
            lines.addWidget(text, row, 2, Qt.AlignTop)
            self.endings.append((when, kind, chip, text))
        box.addLayout(lines)

        self.chart_box = QVBoxLayout()
        box.addLayout(self.chart_box)
        self.chart: Optional[LaneChart] = None
        self.detail = QWidget()
        self.detail.setStyleSheet("background: transparent;")
        self.grid = QGridLayout(self.detail)
        self.grid.setContentsMargins(0, 4, 0, 0)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(7)
        self.grid.setColumnStretch(6, 1)
        self.line_widgets: List[tuple] = []
        box.addWidget(self.detail)
        self._filled = False
        self.set_expanded(expanded)

    # -- 펼치기 --
    def _on_toggle(self) -> None:
        self.set_expanded(not self.expanded)
        self.toggled.emit(self.stretch.key, self.expanded)

    def set_expanded(self, expanded: bool) -> None:
        self.expanded = bool(expanded) and bool(self.rows)
        self.toggle.setText(i18n.t("history.less" if self.expanded else "history.more"))
        self._draw_chart()
        if self.expanded and not self._filled:
            self._fill()
        self.detail.setVisible(self.expanded)

    def _draw_chart(self) -> None:
        """접었을 때는 낮은 줄, 펼치면 이름이 든 줄."""

        if self.chart is not None:
            self.chart_box.removeWidget(self.chart)
            self.chart.hide()
            self.chart.deleteLater()
        stretch, placed = self.stretch, run_history.placed(self.stretch, self._now)
        self.chart = LaneChart(compact=not self.expanded)
        self.chart.label_width = 0
        self.chart.sunken = True
        self.chart.chosen.connect(self.chosen)
        spans = []
        for lane, block, end in placed:
            row = i18n.t(f"history.row.{block.outcome}")
            spans.append(LaneSpan(
                lane, block.started, end, self._colors.get(block.account_id, theme.ACCOUNT_OTHER), block.name,
                block.account_id,
                f"{block.name} · {row}\n{run_history.span_text(block.started, block.ended, stretch.dated)}",
                carries=block.outcome == OUT_CARRY, bad=block.outcome in (OUT_FAILED, OUT_CUT)))
        running = stretch.running and stretch.opens <= self._now <= stretch.closes
        self.chart.set_plan(stretch.opens, stretch.closes, max((lane for lane, _block, _end in placed), default=0) + 1, spans,
                            now=self._now if running else None, rests=run_history.rests(stretch, self._now))
        self.chart_box.addWidget(self.chart)

    def _fill(self) -> None:
        self._filled = True
        for column, key in enumerate(("account", "result", "when", "took", "files", "speed", "why")):
            self.grid.addWidget(_label("caption", i18n.t(f"history.col.{key}")), 0, column)
        for index, line in enumerate(run_history.lines(self.rows), start=1):
            row = line.rows[0]
            text, kind = run_history.row_chip(row)
            if len(line.rows) > 1:
                text = f"{text} {len(line.rows)}"
            name = _Name(line.rows, self._colors, self.chosen.emit)
            chip = _chip(text, kind)
            when = _label("muted", run_history.row_when(row, self.stretch.dated))
            took = _label("muted", run_history.row_took(row))
            files_text, files_tip = run_history.row_files(row)
            files, speed = _label("muted", files_text), SpeedCell(read_speed.rate_text(row.speed), row.speed)
            files.setToolTip(files_tip)
            why = _label("", line.why, wrap=True)
            why.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if line.tip:
                why.setToolTip(line.tip)
            self.grid.addWidget(name, index, 0, Qt.AlignTop)
            self.grid.addWidget(chip, index, 1, Qt.AlignTop | Qt.AlignLeft)
            if row.spans:
                for column, widget in enumerate((when, took, files, speed, why), start=2):
                    self.grid.addWidget(widget, index, column, Qt.AlignTop)
            else:             # 시작하지 못했다 - 때와 파일이 없으니 까닭이 그 자리까지
                self.grid.addWidget(why, index, 2, 1, 5, Qt.AlignTop)
            self.line_widgets.append((name, chip, when, took, files, speed, why))


class HistoryList(QWidget):
    """밤 · 낮을 골라 보는 칸들. 바뀐 것이 없으면 다시 만들지 않는다 (현황은 5 ~ 30초마다 다시 그린다)."""

    chosen = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self.filter = Segmented([(NIGHTS, ""), (DAYS, "")])
        self.filter.chosen.connect(lambda _key: self._rebuild())
        self._box = QVBoxLayout(self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(10)
        self.empty = _label("caption", wrap=True)
        self._box.addWidget(self.empty)
        self.boxes: List[HistoryBox] = []
        self._open: Dict[str, bool] = {}
        self._drawn = None
        self._stretches: Dict[str, list] = {NIGHTS: [], DAYS: []}
        self._colors: Dict[str, str] = {}
        self._now = datetime.now()

    def show_history(self, stories, settings, colors: Dict[str, str], now: Optional[datetime] = None) -> None:
        """`stories` 는 `night_story.history` (None 이면 아직 안 읽음)."""

        self._now = now or datetime.now()
        self._colors = colors
        # 밤만 갈래 그림의 끝이 시각에 매인다 - 도는 중이면 분마다 다시
        self._stretches = {NIGHTS: run_history.stretches(stories or (), settings, self._now),
                           DAYS: run_history.days_of(stories or (), settings, self._now)}
        for key, items in self._stretches.items():
            self.filter.set_text(key, i18n.t(f"history.filter.{key}", count=len(items)))
        self._rebuild()

    def _signature(self, items) -> tuple:
        live = any(item.running for item in items)
        return (self.filter.current(), i18n.get_language(), theme.is_dark(), tuple(sorted(self._colors.items())),
                tuple((item.key, item.missing, item.opens <= self._now < item.closes,
                       tuple((story.run_id, story.status, str(story.ended), len(story.blocks),
                              tuple((block.account_id, block.outcome, str(block.started), self._told(block))
                                    for block in story.blocks))
                             for story in item.runs)) for item in items),
                self._now.replace(second=0, microsecond=0) if live else None)

    @staticmethod
    def _told(block) -> tuple:
        """끝난 계정의 빠르기 - 새 부하 시험이 나오면 판정이 바뀐다. 재는 중이면 늘 바뀌므로 분마다 다시 그릴 때 함께."""

        speed = block.speed
        return () if speed is None or block.ended is None else (speed.files, speed.ratio, speed.verdict)

    def _rebuild(self) -> None:
        items = self._stretches[self.filter.current() or NIGHTS]
        self.filter.setVisible(bool(self._stretches[DAYS]))
        signature = self._signature(items)
        if signature == self._drawn:
            return
        self._drawn = signature
        for box in self.boxes:
            self._box.removeWidget(box)
            box.hide()              # 지워지기까지 새 칸 밑에 비치지 않게
            box.deleteLater()
        self.boxes = []
        seen = any(item.runs for item in items)
        self.empty.setText(i18n.t("overview.runs.empty"))
        self.empty.setVisible(not seen)
        first = next((item.key for item in items if item.runs), "")
        for item in items if seen else ():
            box = HistoryBox(item, self._colors, self._now, self._open.get(item.key, item.key == first))
            box.chosen.connect(self.chosen)
            box.toggled.connect(self._open.__setitem__)
            self._box.addWidget(box)
            self.boxes.append(box)


class LiveCard(QFrame):
    """지금 도는 스캔 - 무슨 스캔이 어느 계정을 어디까지 (2026-12-24 "낮 스캔을 수동 실행해도 뭔지 모르겠음")."""

    chosen = pyqtSignal(str)
    WAITING_SHOWN = 8

    def __init__(self, head, title: QLabel, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setProperty("hue", "scan")
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 14, 18, 16)
        box.setSpacing(8)
        self.title = title
        box.addLayout(head)
        self.chips_row = QHBoxLayout()
        self.chips_row.setSpacing(6)
        box.addLayout(self.chips_row)
        self.summary = _label("", wrap=True)
        self.summary.setStyleSheet(f"font-weight: {theme.WEIGHT_BOLD};")
        box.addWidget(self.summary)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(7)
        self.grid.setColumnStretch(2, 1)
        box.addLayout(self.grid)
        self.waiting = _label("muted", wrap=True)
        box.addWidget(self.waiting)
        self.note = _label("caption", wrap=True)
        box.addWidget(self.note)
        self.lines: List[tuple] = []

    def show_live(self, story, overview, colors: Dict[str, str], mine: bool = False, slower: float = 1.0) -> None:
        """`mine` 이면 이 창에서 연 스캔 - 창을 닫으면 멈춘다고 말한다. `slower` 는 `run_history.live_rows`."""

        self.setVisible(story is not None)
        if story is None:
            return
        now = story.now or datetime.now()
        rows = run_history.live_rows(story, overview, slower)
        widgets.clear_layout(self.chips_row)
        self.chips: List[Chip] = [
            _chip(run_history.run_kind(story), "doing"), _chip(run_history.run_when(story), "soft"),
            _chip(i18n.t(f"live.mode.{story.mode}", lanes=story.parallel), "soft", i18n.t("live.mode_tip"))]
        for chip in self.chips:
            self.chips_row.addWidget(chip, 0, Qt.AlignVCenter)
        self.chips_row.addStretch(1)
        self.summary.setText(run_history.live_summary(story, rows))
        widgets.clear_layout(self.grid)
        self.lines = []
        shown = [row for row in rows if row.result in run_history.RESULT_KINDS
                 and row.result not in (OUT_SKIPPED, run_history.BY_RULE, run_history.QUEUED)]
        for index, row in enumerate(shown):
            name = _Name([row], colors, self.chosen.emit)
            kind = run_history.RESULT_KINDS[row.result]
            chip = _chip(i18n.t(f"history.row.{row.result}"), kind)
            color = colors.get(row.account_id, theme.ACCOUNT_OTHER)
            if row.result == OUT_RUNNING:
                text = i18n.t("live.progress", percent=int(round(100 * row.fraction)), done=f"{row.done_dirs:,}",
                              total=f"{row.total_dirs:,}") if row.total_dirs else "-"
            else:
                text = i18n.t("live.measured", done=f"{row.run_dirs:,}") if row.run_dirs else "-"
            bar = (PassBar(row.fraction - row.run_fraction, row.run_fraction, color, text)
                   if row.result == OUT_RUNNING else _label("muted", text))
            if row.result == OUT_RUNNING:
                left = (i18n.t("live.left_first" if row.first else "live.left",
                               left=run_history.length_text(row.left_seconds),
                               at=run_history.clock(now + timedelta(seconds=row.left_seconds), now))
                        if row.left_seconds is not None else i18n.t("live.left_unknown"))
            else:
                left = f"{run_history.clock(row.started)} → {run_history.clock(row.ended)}" if row.started else "-"
            left_label = _label("muted", left)
            speed = SpeedCell(self._speed_text(row.speed), row.speed, chip=read_speed.verdict_chip(row.speed))
            for column, widget in enumerate((name, chip, bar, speed, left_label)):
                self.grid.addWidget(widget, index, column, Qt.AlignVCenter)
            speed.setVisible(row.speed is not None and row.speed.count is not None)
            self.lines.append((name, chip, bar, left_label, speed))
        waiting = [row.name for row in rows if row.result == run_history.QUEUED]
        self.waiting.setVisible(bool(waiting))
        self.waiting.setText(i18n.t("live.waiting_names", names=run_history.names_text(waiting, self.WAITING_SHOWN)))
        notes = []
        if story.mode == "day":
            notes.append(i18n.t("live.note.day"))
        if mine:
            notes.append(i18n.t("live.note.window"))
        self.note.setVisible(bool(notes))
        self.note.setText(" ".join(notes))

    @staticmethod
    def _speed_text(speed) -> str:
        """`파일 2,400만개 · 분당 105만개` - 여기까지 읽은 것."""

        if speed is None or speed.count is None:
            return ""
        parts = [i18n.t("rate.files", count=read_speed.files_text(speed))]
        return " · ".join(parts + ([read_speed.rate_text(speed)] if speed.per_minute is not None else []))

    @property
    def done(self) -> int:
        return sum(1 for line in self.lines if line[1].text() == i18n.t(f"history.row.{OUT_DONE}"))

