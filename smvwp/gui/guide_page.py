"""상세 스캔 › 정리 지침 - 무엇부터 어떻게 비우나 (`cleanup_guide`).

왼쪽은 단계 카드(순서가 곧 권하는 순서 - 확실한 것부터), 오른쪽은 고른 단계의 줄과
그 줄을 사람이 확인할 **읽기만 하는 명령**. 맨 위 띠는 '정리 후보' 큰 값과 단계마다의
몫 막대.

글은 짧게 - 단계의 뜻·하는 법은 카드와 안내 한 줄의 툴팁에 둔다.

다른 계정 쪽처럼 화면 머리 오른쪽에서 고른 계정 하나를 본다 (그 계정으로 만든 지침을
부르는 쪽이 넘긴다). 카드 위 '모든 계정' 을 켜면 계정 전부 - 그때만 계정 칸이 선다.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from PyQt5.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QLinearGradient, QPainter, QPen
from PyQt5.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import cleanup_guide, formatting, i18n, people
from . import path_actions, theme, visuals, widgets
from .overview_widgets import Chip

# 단계마다 색 - 막대(`widgets.bar_color`)와 알약(`theme.CHIPS`). 확인된 정리 후보는 초록,
# 백업 먼저는 빨강, 물어볼 것은 노랑·돌빛·파랑.
STEP_BAR = {
    cleanup_guide.STEP_BACKED_UP: "good",
    cleanup_guide.STEP_BACKUP_FIRST: "emergency",
    cleanup_guide.STEP_IDLE_RUNS: "warn",
    cleanup_guide.STEP_COLD: "neutral",
    cleanup_guide.STEP_LARGE: "accent",
}
STEP_CHIP = {
    cleanup_guide.STEP_BACKED_UP: "tier_normal",
    cleanup_guide.STEP_BACKUP_FIRST: "tier_emergency",
    cleanup_guide.STEP_IDLE_RUNS: "tier_warn",
    cleanup_guide.STEP_COLD: "stale",
    cleanup_guide.STEP_LARGE: "done",
}

# 주인 칸은 그릴 때 stat 해서 채운다 (`path_actions.PathTable`) - 누구에게 말할지.
COLUMN_KEYS = ["guide.col.account", "guide.col.target", "guide.col.size", "guide.col.why",
               "paths.col.owner"]
(COL_ACCOUNT, COL_TARGET, COL_SIZE, COL_WHY, COL_OWNER) = range(5)
# 줄이 `_items` 의 몇째인가 - 정렬해도 줄과 항목이 어긋나지 않게.
ITEM_ROLE = Qt.UserRole + 40


def _font(painter: QPainter, size: int, bold: bool = False) -> None:
    font = painter.font()
    font.setPixelSize(size)
    font.setBold(bold)
    painter.setFont(font)


class StepCard(QAbstractButton):
    """단계 하나 - 순번, 이름, 몇 건·얼마, 몫 막대. 눌러 고르면 오른쪽에 그 단계의 줄."""

    HEIGHT = 76

    def __init__(self, key: str, rank: int, parent=None):
        super().__init__(parent)
        self.key = key
        self.rank = rank
        self.count = 0
        self.size_kb = 0
        self.share = 0.0
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_Hover)
        self.retranslate()

    def retranslate(self) -> None:
        self.setText(i18n.t(f"guide.step.{self.key}"))
        self.setToolTip(i18n.t(f"guide.step.{self.key}.tip"))

    def set_numbers(self, count: int, size_kb: int, share: float) -> None:
        self.count, self.size_kb, self.share = count, size_kb, max(0.0, min(1.0, share))
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(260, self.HEIGHT)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 규약
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(1.5, 1.5, self.width() - 3, self.height() - 4)
        soft, ink = theme.CHIPS.get(STEP_CHIP[self.key], theme.CHIPS["soft"])
        bar = QColor(widgets.bar_color(STEP_BAR[self.key]))
        quiet = self.count == 0

        # 아래로 1px 그림자 - 단추처럼 떠 보이게 (홈의 새로고침 단추와 같은 결).
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.EDGE_DARK))
        painter.drawRoundedRect(rect.translated(0, 1.5), 12, 12)
        face = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        if self.isChecked():
            face.setColorAt(0, QColor(soft))
            face.setColorAt(1, QColor(theme.SURFACE))
        else:
            face.setColorAt(0, QColor(theme.RAISED_TOP))
            face.setColorAt(1, QColor(theme.RAISED_BOTTOM))
        painter.setBrush(face)
        painter.setPen(QPen(QColor(ink if self.isChecked() else theme.BORDER_STRONG), 1.2))
        painter.drawRoundedRect(rect, 12, 12)
        if self.underMouse() and not self.isChecked():
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 10))
            painter.drawRoundedRect(rect, 12, 12)
        # 위 테두리 빛 - 눌리지 않은 면.
        painter.setPen(QPen(QColor(theme.EDGE_LIGHT), 1))
        painter.drawLine(int(rect.left() + 12), int(rect.top() + 1), int(rect.right() - 12), int(rect.top() + 1))

        # 순번 동그라미.
        circle = QRectF(rect.left() + 12, rect.top() + 12, 28, 28)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.BORDER) if quiet else bar)
        painter.drawEllipse(circle)
        _font(painter, theme.FONT_BODY, True)
        painter.setPen(QColor(theme.TEXT_FAINT if quiet else theme.ON_ACCENT))
        painter.drawText(circle, Qt.AlignCenter, str(self.rank))

        left = circle.right() + 10
        right = rect.right() - 12
        _font(painter, theme.FONT_BODY, True)
        painter.setPen(QColor(theme.TEXT_FAINT if quiet else theme.TEXT))
        title = painter.fontMetrics().elidedText(self.text(), Qt.ElideRight, int(right - left))
        painter.drawText(QRectF(left, rect.top() + 9, right - left, 20), Qt.AlignVCenter, title)

        _font(painter, theme.FONT_CAPTION + 1, False)
        painter.setPen(QColor(theme.TEXT_MUTED if not quiet else theme.TEXT_FAINT))
        numbers = (i18n.t("guide.card.numbers", count=self.count, size=formatting.format_kb(self.size_kb))
                   if self.count else i18n.t("guide.card.none"))
        painter.drawText(QRectF(left, rect.top() + 30, right - left, 18), Qt.AlignVCenter, numbers)

        # 몫 막대 - 지침 전체(다섯 단계 합)에서 이 단계가 차지하는 양.
        track = QRectF(left, rect.bottom() - 16, right - left, 6)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawRoundedRect(track, 3, 3)
        if self.share > 0:
            fill = QRectF(track.left(), track.top(), max(4.0, track.width() * self.share), track.height())
            painter.setBrush(bar)
            painter.drawRoundedRect(fill, 3, 3)
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(theme.ACCENT), 1.5))
            painter.drawRoundedRect(rect, 12, 12)
        painter.end()


class GuidePage(QWidget):
    """정리 지침 쪽. `show_guide(guide)` 로 그린다 - 읽기는 부르는 쪽(작업 스레드)이 한다."""

    step_chosen = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subPage")
        self._guide: Optional[cleanup_guide.Guide] = None
        self._step = cleanup_guide.STEP_BACKED_UP
        self._items: List[cleanup_guide.GuideItem] = []
        self.scanned_at = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(10)

        self.stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.stack)
        layout.addWidget(self.band)

        self.empty = QLabel()
        self.empty.setObjectName("muted")
        self.empty.setWordWrap(True)
        self.empty.setVisible(False)
        layout.addWidget(self.empty)

        body = QHBoxLayout()
        body.setSpacing(14)
        layout.addLayout(body, 1)

        # 왼쪽 - 단계 카드. 맨 위에 '모든 계정' - 끄면(처음) 위 콤보로 고른 계정 하나.
        cards = QVBoxLayout()
        cards.setSpacing(8)
        self.all_check = QCheckBox()
        cards.addWidget(self.all_check)
        self.cards: Dict[str, StepCard] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for rank, key in enumerate(cleanup_guide.STEPS, start=1):
            card = StepCard(key, rank)
            card.clicked.connect(lambda _checked=False, k=key: self.choose(k))
            self._group.addButton(card)
            self.cards[key] = card
            cards.addWidget(card)
        cards.addStretch(1)
        holder = QWidget()
        holder.setObjectName("subPage")
        holder.setLayout(cards)
        # 카드 다섯 장이 창 최소 높이를 끌어올리지 않게 - 낮은 화면에서는 굴린다.
        self.card_scroll = QScrollArea()
        self.card_scroll.setWidgetResizable(True)
        self.card_scroll.setFrameShape(QFrame.NoFrame)
        self.card_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.card_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.card_scroll.setWidget(holder)
        self.card_scroll.setFixedWidth(300)
        body.addWidget(self.card_scroll)

        # 오른쪽 - 고른 단계.
        detail = QFrame()
        detail.setObjectName("card")
        right = QVBoxLayout(detail)
        right.setContentsMargins(16, 14, 16, 14)
        right.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.step_title = QLabel()
        self.step_title.setStyleSheet(f"font-size: {theme.FONT_BODY + 3}px; font-weight: {theme.WEIGHT_HEAVY};")
        head.addWidget(self.step_title)
        self.step_chips = QHBoxLayout()
        self.step_chips.setSpacing(6)
        head.addLayout(self.step_chips)
        head.addStretch(1)
        self.brief_btn = QPushButton()
        self.brief_btn.setObjectName("primary")
        self.brief_btn.clicked.connect(self.copy_briefing)
        head.addWidget(self.brief_btn)
        right.addLayout(head)

        self.how = QLabel()
        self.how.setObjectName("muted")
        self.how.setWordWrap(True)
        right.addWidget(self.how)

        self.table = widgets.read_only_table(len(COLUMN_KEYS), row_height=34, stretch_column=None)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_TARGET, QHeaderView.Stretch)
        for column in (COL_ACCOUNT, COL_WHY, COL_OWNER):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_SIZE, QHeaderView.Interactive)
        self.table.setColumnWidth(COL_SIZE, 160)
        self.cells = widgets.ChangeBarDelegate(self.table)
        self.table.setItemDelegate(self.cells)
        self.table.setSortingEnabled(True)
        self.table.itemSelectionChanged.connect(self._show_commands)
        self.list_caption = QLabel()
        self.list_caption.setObjectName("muted")
        self.paths = path_actions.PathTable(
            self.table, COL_TARGET, COL_OWNER, title=self._list_title,
            file_stem=lambda: f"smvwp_guide_{self._step}", size_column=COL_SIZE)
        right.addLayout(self.paths.bar(self.list_caption))
        right.addWidget(self.table, 1)

        # 확인 명령 - 고른 줄을 사람이 직접 볼 명령. 읽기만 한다. 이름·복사 단추는
        # 상자 왼쪽에 세워 한 줄 높이를 아낀다 (1080 화면에서 표가 몇 줄 더 보이게).
        command_row = QHBoxLayout()
        command_row.setSpacing(10)
        command_side = QVBoxLayout()
        command_side.setSpacing(4)
        self.command_label = QLabel()
        self.command_label.setObjectName("statLabel")
        command_side.addWidget(self.command_label)
        self.copy_btn = QPushButton()
        self.copy_btn.clicked.connect(self.copy_commands)
        command_side.addWidget(self.copy_btn)
        command_side.addStretch(1)
        command_row.addLayout(command_side)
        self.commands = QPlainTextEdit()
        self.commands.setReadOnly(True)
        self.commands.setObjectName("commandBox")
        self.commands.setFixedHeight(66)
        self.commands.setStyleSheet(f"font-family: monospace; font-size: {theme.FONT_CAPTION + 1}px;")
        command_row.addWidget(self.commands, 1)
        right.addLayout(command_row)
        body.addWidget(detail, 1)

        self.retranslate()
        self.cards[self._step].setChecked(True)

    # -- 글 --
    def retranslate(self) -> None:
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in COLUMN_KEYS])
        self.all_check.setText(i18n.t("guide.all_accounts"))
        self.all_check.setToolTip(i18n.t("guide.all_accounts_tip"))
        for card in self.cards.values():
            card.retranslate()
        self.brief_btn.setText(i18n.t("guide.brief.button"))
        self.brief_btn.setToolTip(i18n.t("guide.brief.button_tip"))
        self.command_label.setText(i18n.t("guide.commands"))
        self.command_label.setToolTip(i18n.t("guide.commands_tip"))
        self.copy_btn.setText(i18n.t("guide.commands_copy"))
        self._show_title()
        if self._guide is not None:
            self.show_guide(self._guide, self.scanned_at)

    def all_accounts(self) -> bool:
        return self.all_check.isChecked()

    def _show_title(self) -> None:
        """띠 제목 - 계정 하나면 그 이름을 붙인다 (`정리 후보 (백업 확인) · proj`)."""

        name = self._guide.account_name if self._guide is not None else ""
        self.band.caption.setText(i18n.t("guide.band.title_account", account=name) if name
                                  else i18n.t("guide.band.title"))

    def _list_title(self) -> str:
        title = i18n.t("guide.list_title", step=i18n.t(f"guide.step.{self._step}"))
        name = self._guide.account_name if self._guide is not None else ""
        return f"{title} · {name}" if name else title

    # -- 입력 --
    def show_guide(self, guide: Optional[cleanup_guide.Guide], scanned_at: str = "") -> None:
        self._guide = guide
        # 계정마다 끝난 때가 다르다 - 비어 오면 비운다 (다른 계정의 때가 브리핑에 남지 않게).
        self.scanned_at = scanned_at
        self._show_title()
        # 계정 칸은 계정 전부를 볼 때만 - 하나면 모든 줄이 같은 이름이다.
        self.table.setColumnHidden(COL_ACCOUNT, guide is not None and guide.account_id is not None)
        if guide is None:
            self.band.set_value("-")
            self.band.sub.setText(i18n.t("guide.health_loading"))
            self.band.set_chips([])
            self.stack.set_parts([], 0)
            for card in self.cards.values():
                card.set_numbers(0, 0, 0.0)
            self._fill([])
            return

        listed = sum(step.total_kb for step in guide.steps) or 1
        for step in guide.steps:
            self.cards[step.key].set_numbers(step.count, step.total_kb, step.total_kb / listed)
        self.band.set_value(formatting.format_kb(guide.reclaimable_kb) if guide.reclaimable_kb else "0",
                            theme.GOOD_TEXT if guide.reclaimable_kb else "")
        first = guide.step(cleanup_guide.STEP_BACKUP_FIRST)
        parts = [i18n.t("guide.band.reclaim")]
        if first.count:
            parts.append(i18n.t("guide.band.first", count=first.count,
                                size=formatting.format_kb(first.total_kb)))
        if guide.review_kb:
            parts.append(i18n.t("guide.band.review", size=formatting.format_kb(guide.review_kb)))
        self.band.sub.setText("  ·  ".join(parts))
        self.stack.set_parts([
            (step.total_kb, STEP_BAR[step.key],
             f"{i18n.t('guide.step.' + step.key)} · {formatting.format_kb(step.total_kb)}")
            for step in guide.steps if step.total_kb
        ], listed)
        chips = []
        if not guide.health_known:
            chips.append((i18n.t("guide.chip.no_health"), "stale", i18n.t("guide.chip.no_health_tip")))
        backed = guide.step(cleanup_guide.STEP_BACKED_UP)
        auto = sum(1 for item in backed.items if item.auto_link)
        if auto:
            chips.append((i18n.t("guide.chip.auto", count=auto), "soft", i18n.t("guide.chip.auto_tip")))
        coarse = sum(1 for item in backed.items if item.coarse)
        if coarse:
            chips.append((i18n.t("guide.chip.coarse", count=coarse), "stale", i18n.t("guide.chip.coarse_tip")))
        self.band.set_chips(chips)
        self.empty.setVisible(guide.empty)
        self.empty.setText(i18n.t("guide.empty") if guide.empty else "")
        # 고른 단계가 비었으면 처음으로 내용이 있는 단계로.
        if not guide.step(self._step).count:
            filled = [step.key for step in guide.steps if step.count]
            if filled:
                self._step = filled[0]
        self.choose(self._step)

    def choose(self, key: str) -> None:
        self._step = key
        self.cards[key].setChecked(True)
        self.step_title.setText(i18n.t(f"guide.step.{key}"))
        self.how.setText(i18n.t(f"guide.how.{key}", days=self._cold_days()))
        self.how.setToolTip(i18n.t(f"guide.how.{key}.tip", days=self._cold_days()))
        self.brief_btn.setVisible(key == cleanup_guide.STEP_BACKED_UP)
        items: List[cleanup_guide.GuideItem] = []
        step = None
        if self._guide is not None:
            step = self._guide.step(key)
            items = step.items
        self.brief_btn.setEnabled(bool(items))
        visuals.clear_layout(self.step_chips)
        if step is not None and step.count:
            chip = Chip(i18n.t("guide.card.numbers", count=step.count,
                               size=formatting.format_kb(step.total_kb)), STEP_CHIP[key])
            self.step_chips.addWidget(chip)
        self._fill(items)
        self.step_chosen.emit(key)

    def _cold_days(self) -> int:
        return self._guide.cold_days if self._guide is not None else 180

    # -- 표 --
    def _fill(self, items: List[cleanup_guide.GuideItem]) -> None:
        self._items = list(items)
        table = self.table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        step = self._guide.step(self._step) if self._guide is not None else None
        if step is not None and step.count > len(items):
            self.list_caption.setText(i18n.t("guide.list_cut", shown=len(items), count=step.count))
        else:
            self.list_caption.setText(i18n.t("guide.list_count", count=len(items)) if items else "")
        biggest = max((item.size_kb for item in items), default=0) or 1
        table.setRowCount(len(items))
        bar = STEP_BAR[self._step]
        for row, item in enumerate(items):
            table.setItem(row, COL_ACCOUNT, QTableWidgetItem(item.account_name))
            target = path_actions.path_item(item.label, item.path,
                                            is_file=item.step == cleanup_guide.STEP_LARGE)
            target.setData(widgets.CellDelegate.PATH_ROLE, True)
            target.setToolTip(item.path)
            target.setData(ITEM_ROLE, row)
            table.setItem(row, COL_TARGET, target)
            size = widgets.NumericItem(formatting.format_kb(item.size_kb), item.size_kb)
            size.setData(widgets.CellDelegate.BAR_ROLE, (item.size_kb / biggest, bar))
            size.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row, COL_SIZE, size)
            table.setItem(row, COL_WHY, self._why_item(item))
        self.paths.start_owners()
        path_actions.fit_text_column(table, COL_SIZE, widgets.CellDelegate.BAR_MIN + 10)
        table.setSortingEnabled(True)
        table.sortItems(COL_SIZE, Qt.DescendingOrder)
        if items:
            table.selectRow(0)
        else:
            self.commands.setPlainText(i18n.t("guide.commands_none") if self._guide is not None else "")

    def _why_item(self, item: cleanup_guide.GuideItem) -> QTableWidgetItem:
        """근거 칸 - 단계마다 한 조각 (자세한 것은 툴팁)."""

        cell = QTableWidgetItem()
        if item.step == cleanup_guide.STEP_BACKED_UP:
            where = item.mirror_account or "-"
            cell.setText(i18n.t("guide.why.mirror", account=where))
            tip = [i18n.t("guide.why.mirror_tip", path=item.mirror_path or "-")]
            if item.auto_link:
                tip.append(i18n.t("guide.chip.auto_tip"))
            if item.coarse:
                cell.setData(widgets.CellDelegate.CHIP_ROLE, (i18n.t("guide.why.coarse"), "stale"))
                tip.append(i18n.t("guide.chip.coarse_tip"))
            cell.setToolTip("\n".join(tip))
        elif item.step == cleanup_guide.STEP_BACKUP_FIRST:
            if item.missing:
                shown = ", ".join(item.missing[:3])
                more = len(item.missing) - 3
                cell.setText(i18n.t("guide.why.missing", names=shown)
                             + (i18n.t("guide.why.more", count=more) if more > 0 else ""))
                cell.setToolTip("\n".join(item.missing))
            elif item.coverage is not None:
                cell.setText(i18n.t("guide.why.short", pct=f"{item.coverage * 100:.0f}"))
            else:
                cell.setText(i18n.t("guide.why.unseen"))
            cell.setData(widgets.CellDelegate.CHIP_ROLE, (i18n.t("guide.why.first"), "tier_emergency"))
        elif item.step in (cleanup_guide.STEP_IDLE_RUNS, cleanup_guide.STEP_COLD):
            # 마지막 변경 - 그 아래 가장 새 파일의 때 (스캔이 남긴 값, 폴더 mtime 이 아니다).
            parts = []
            if item.newest:
                spot = people.Spot(people.KIND_DIR, item.path, "", 0, item.newest)
                parts.append(i18n.t("guide.why.age", age=people.age_text(spot)))
                cell.setData(widgets.CellDelegate.CHIP_ROLE, (people.age_text(spot), "stale"))
            if item.cold_kb and item.total_kb:
                parts.append(i18n.t("guide.why.cold",
                                    pct=f"{min(100.0, item.cold_kb / item.total_kb * 100):.0f}"))
            cell.setText("  ·  ".join(parts[1:]) if item.newest else "  ·  ".join(parts))
            cell.setToolTip("\n".join(parts))
        elif item.previous_kb is not None and item.previous_kb != item.size_kb:
            # 큰 파일 - 지난 스캔 대비.
            cell.setText(i18n.t("guide.why.grew",
                                delta=formatting.format_kb_delta(item.size_kb - item.previous_kb)))
        return cell

    # -- 명령·브리핑 --
    def selected_item(self) -> Optional[cleanup_guide.GuideItem]:
        rows = {index.row() for index in self.table.selectedIndexes()}
        if not rows:
            return None
        target = self.table.item(min(rows), COL_TARGET)
        index = target.data(ITEM_ROLE) if target is not None else None
        if index is None or not 0 <= index < len(self._items):
            return None
        return self._items[index]

    def _show_commands(self) -> None:
        item = self.selected_item()
        if item is None:
            self.commands.setPlainText("")
            return
        self.commands.setPlainText("\n".join(cleanup_guide.commands(item, self._cold_days())))

    def copy_commands(self) -> None:
        QApplication.clipboard().setText(self.commands.toPlainText())

    def briefing(self) -> str:
        if self._guide is None:
            return ""
        return cleanup_guide.briefing_text(self._guide, self.scanned_at)

    def copy_briefing(self) -> None:
        text = self.briefing()
        if text:
            QApplication.clipboard().setText(text)
            self.paths._show(text, i18n.t("guide.brief.title"), "smvwp_guide_brief")
