"""과제 이력 - run 마다 언제 돌았고, 얼마나 컸고, 검증을 언제 했나. 지운 run 도 남는다 (`run_ledger`, 2027-01-02).

한 줄의 그림은 그 run 이 있던 동안이다: 막대가 시작에서 마지막까지, 점이 검증한 날. 줄마다 같은 때를 같은 자리에 그려 과제가
겹친 때와 빈 때가 세로로 보인다."""

from __future__ import annotations

from datetime import date
from typing import Optional

from ..qt.QtCore import QPointF, QRectF, Qt
from ..qt.QtGui import QColor, QPainter
from ..qt.QtWidgets import QTableWidgetItem

from .. import formatting, i18n, run_ledger
from . import theme, visuals, widgets
from .page_parts import TablePage, fit_table, page_caption, page_table, root_path_item
from .table_fit import BAR, HIDE, ColumnFit

HISTORY_COLUMN_KEYS = ["runlog.col.run", "runlog.col.span", "runlog.col.start", "runlog.col.size",
                       "runlog.col.peak", "runlog.col.checks"]
(H_RUN, H_SPAN, H_START, H_SIZE, H_PEAK, H_CHECKS) = range(6)
# 달을 넘나들어도 한 번에 그리는 줄 - 대장은 5,000줄까지 자란다. 새로 시작한 것부터.
SHOWN = 1000


class SpanDelegate(widgets.UnitDelegate):
    """`SPAN_ROLE` = `(시작 0~1, 끝 0~1, [검증 0~1, ...], 없어졌나)` 인 칸에 막대와 점을 그린다."""

    SPAN_ROLE = Qt.UserRole + 31
    BAR, DOT = 6.0, 3.5

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        span = index.data(self.SPAN_ROLE)
        if not span:
            return
        start, end, checks, gone = span
        track = QRectF(option.rect).adjusted(self.PAD + self.DOT, 0, -self.PAD - self.DOT, 0)
        if track.width() < 20:
            return
        middle = track.center().y()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawRect(QRectF(track.left(), middle - 0.5, track.width(), 1))
        left = track.left() + track.width() * start
        # 하루짜리도 보이게
        width = max(self.BAR, track.width() * (end - start))
        painter.setBrush(QColor(theme.TEXT_FAINT if gone else widgets.bar_color("accent")))
        painter.drawRoundedRect(QRectF(min(left, track.right() - self.BAR), middle - self.BAR / 2, width, self.BAR), 3, 3)
        for at in checks:
            painter.setBrush(QColor(theme.SURFACE))          # 막대 위에서 떨어져 보이는 테
            painter.drawEllipse(QPointF(track.left() + track.width() * at, middle), self.DOT + 1.5, self.DOT + 1.5)
            painter.setBrush(QColor(theme.TEXT))
            painter.drawEllipse(QPointF(track.left() + track.width() * at, middle), self.DOT, self.DOT)
        painter.restore()


class HistoryPage(TablePage):
    EMPTY_ICON = "clock"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.band = visuals.SummaryBand()
        self.caption = page_caption()
        table = page_table(len(HISTORY_COLUMN_KEYS))
        table.setItemDelegate(SpanDelegate(table))
        ColumnFit(table, H_RUN, folds=[(H_SIZE, BAR), (H_PEAK, HIDE), (H_START, HIDE), (H_CHECKS, HIDE), (H_SPAN, 140)],
                  grow={H_SPAN: 460})
        table.setSortingEnabled(True)
        self.table = table
        self.view: Optional[run_ledger.View] = None
        self.put(self.band, self.caption, table)
        self.retranslate()

    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in HISTORY_COLUMN_KEYS])

    @widgets.holding(lambda self: self.table)
    def show_account(self, ledgers, account) -> None:
        """`ledgers` 는 `{계정 id: run_ledger.View}` (상태 작업자가 읽어 온다)."""

        table = self.table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        view = self.view = (ledgers or {}).get(account.account_id) if account else None
        if view is None:
            self.say_empty(i18n.t("runlog.none"))
            return
        self.show_body()
        there, gone = view.there, view.gone
        self.band.caption.setText(i18n.t("runlog.band.title"))
        self.band.set_value(i18n.agree(i18n.t("runlog.band.value", count=len(view.lines))))
        self.band.sub.setText(i18n.t("runlog.band.since", day=view.since.isoformat()))
        chips = [(i18n.t("runlog.chip.there", count=len(there)), "doing", "")]
        if gone:
            chips.append((i18n.t("runlog.chip.gone", count=len(gone),
                                 size=formatting.format_kb(sum(line.kb for line in gone))), "soft",
                          i18n.t("runlog.chip.gone_tip")))
        self.band.set_chips(chips)
        first, last = view.span
        lines = view.lines[:SHOWN]
        text = i18n.t("runlog.caption", first=first.isoformat(), last=last.isoformat())
        if len(lines) < len(view.lines):
            text += "  ·  " + i18n.t("runlog.cut", shown=len(lines), count=len(view.lines))
        self.caption.setText(text)
        days = max(1, (last - first).days)

        def at(day: date) -> float:
            return min(1.0, max(0.0, (day - first).days / days))

        largest = max((line.kb for line in there), default=0) or 1
        table.setRowCount(len(lines))
        for row, line in enumerate(lines):
            run = root_path_item(line.path, account.path)
            if line.gone is not None:
                run.setForeground(QColor(theme.TEXT_MUTED))
            table.setItem(row, H_RUN, run)
            checks = sorted({day for some in line.checks.values() for day in some})
            span = widgets.NumericItem("", line.start.toordinal())
            span.setData(SpanDelegate.SPAN_ROLE, (at(line.start), at(line.last), [at(day) for day in checks],
                                                  line.gone is not None))
            span.setToolTip(self._span_text(line))
            table.setItem(row, H_SPAN, span)
            start = widgets.NumericItem(
                line.start.isoformat() if line.known_start else i18n.t("runlog.before", day=line.start.isoformat()),
                line.start.toordinal())
            if not line.known_start:
                start.setToolTip(i18n.t("runlog.before_tip"))
            table.setItem(row, H_START, start)
            if line.gone is None:
                size = widgets.NumericItem(formatting.format_kb(line.kb), line.kb)
                size.setData(widgets.CellDelegate.BAR_ROLE, (line.kb / largest, "accent"))
            else:
                word = i18n.t("runlog.gone")
                size = widgets.NumericItem(word, -1)
                size.setData(widgets.CellDelegate.CHIP_ROLE, (word, "soft"))
                size.setToolTip(i18n.t("runlog.gone_tip", day=line.gone.isoformat(), size=formatting.format_kb(line.kb)))
            table.setItem(row, H_SIZE, size)
            peak = widgets.NumericItem(formatting.format_kb(line.peak), line.peak)
            peak.setToolTip(line.peak_at.isoformat())
            table.setItem(row, H_PEAK, peak)
            words = " · ".join(f"{kind} {len(some)}" for kind, some in sorted(line.checks.items()))
            cell = QTableWidgetItem(words or i18n.t("common.none"))
            cell.setToolTip(i18n.t("runlog.checks_tip", day=line.last_check.isoformat()) if line.last_check
                            else i18n.t("runlog.no_checks_tip"))
            table.setItem(row, H_CHECKS, cell)
            for column in (H_START, H_SIZE, H_PEAK):
                table.item(row, column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        widgets.sort_rows(table, H_SPAN)
        fit_table(table)

    def _span_text(self, line) -> str:
        parts = [f"{line.start.isoformat()} ~ {line.last.isoformat()}"]
        parts += [f"{kind}: {', '.join(day.isoformat() for day in days[-5:])}" for kind, days in sorted(line.checks.items())]
        if line.stages:
            parts.append(" · ".join(line.stages))
        return "\n".join(parts)
