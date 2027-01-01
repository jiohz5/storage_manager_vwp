"""보고서 보기/생성 창.

대시보드는 단일 화면을 유지하고(DESIGN.md 2부 6절), 가끔 쓰는 보고서는
다이얼로그로 뺐다. 보고서는 텍스트 파일이므로 여기서는 읽어서 보여 주고
저장 위치를 알려 주기만 한다 - 이 화면이 파일을 지우는 일은 없다.

2026-12-05: 회색 고정폭 상자 하나에 파일을 그대로 부었다 ("밋밋함"). 이제 보고서 글을 절로
나눠(`report_view.parse`) 절마다 카드 - 계정 사용률은 등급 알약과 사용률 막대가 있는 표, 나머지
절은 제목과 본문(계정 줄 굵게, 늘어난 양 청록, 칸 맞춤은 고정폭 그대로). 위 띠에 언제 만든
보고서인지와 등급별 계정 수(색 막대 · 알약). 원문은 '원문' 탭에 그대로 (복사·대조용).

2026-12-05 (시안 v2 6단계): 가장 최근 보고서 하나만 보였다 -> 왼쪽에 날짜 목록, 날마다 그날 가장
무거운 등급의 점 (점검 9). 점을 칠하려면 파일을 다 읽어야 해서 작업 스레드에서 읽는다 (데이터 폴더는
NFS - 한 달 치를 화면 스레드에서 열면 창이 굳는다). 띠의 시각은 `12/03(목) 06:00`, 이 장비 시각
(점검 8 - ISO·UTC 그대로였다).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..qt.QtCore import QRectF, Qt
from ..qt.QtGui import QColor, QFontDatabase, QIcon, QPainter, QPen, QPixmap
from ..qt.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import config as config_module
from .. import formatting, i18n, report_view, reports, tiers
from ..scheduler import ThreadWorker
from . import icons, theme, visuals, widgets

# 보고서 종류 - (종류, 이름 열쇠, 아이콘).
KINDS = (
    (reports.DAILY, "reports.daily", "doc"),
    (reports.WEEKLY, "reports.weekly", "trend"),
    (reports.CLEANUP, "reports.cleanup", "folder"),
)
ACC_COLUMN_KEYS = ["reports.view.col.name", "reports.view.col.tier", "reports.view.col.cap",
                   "reports.view.col.inode", "reports.view.col.quota", "reports.view.col.fs"]
(ACC_NAME, ACC_TIER, ACC_CAP, ACC_INODE, ACC_QUOTA, ACC_FS) = range(6)

# 날짜 목록 - 항목에 그 파일 경로와 (읽은 뒤) 그날 가장 무거운 등급.
DAY_PATH_ROLE = Qt.UserRole
DAY_TIER_ROLE = Qt.UserRole + 1
# 점을 칠하려 읽는 파일 수 - 보관은 1년(`report_retention_days`)이라 다 읽지 않는다.
# 넘는 날은 목록에 있고 누르면 보이되 점만 빈 고리다.
DAY_DOTS = 62
DAY_LIST_WIDTH = 150
DOT_SIZE = 10


def day_tier(path: Path) -> Tuple[Optional[str], List[Tuple[str, int]]]:
    """보고서 파일 하나의 `(가장 무거운 등급, [(등급, 계정 수), ...])` - 계정 표가 없으면 `(None, [])`.

    작업 스레드에서 부른다 (`_DayTierReader`)."""

    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, []
    counts = report_view.parse(text).tier_counts()
    return (counts[0][0] if counts else None), counts


class _DayTierReader(ThreadWorker):
    """날짜 목록의 파일들을 읽어 날마다 등급을 센다. 결과 `{경로: day_tier(경로)}`."""

    THREAD_NAME = "smvwp-report-days"
    # 종류를 바꾸는 사이 들어온 요청은 버리지 않고 끝난 뒤 한 번 더 (마지막 것만).
    COALESCE = True

    def _work(self, paths):
        return {str(path): day_tier(path) for path in paths}


def dot_icon(color: str, hollow: bool = False) -> QIcon:
    """날짜 옆 등급 점. 아직 안 읽었거나 계정 표가 없는 보고서는 빈 고리."""

    ratio = 2
    image = QPixmap(DOT_SIZE * ratio, DOT_SIZE * ratio)
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    box = QRectF(1.5, 1.5, DOT_SIZE - 3, DOT_SIZE - 3)
    if hollow:
        painter.setPen(QPen(QColor(color), 1.4))
        painter.setBrush(Qt.NoBrush)
    else:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
    painter.drawEllipse(box)
    painter.end()
    return QIcon(image)


class SectionCard(QFrame):
    """보고서 절 하나 - 아이콘 칸과 제목, 그 아래 내용."""

    def __init__(self, title: str, icon: str = "doc", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(16, 12, 16, 14)
        self.box.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(10)
        from .shell import IconTile

        head.addWidget(IconTile(icon, "report", 24), 0, Qt.AlignVCenter)
        self.title = QLabel(title)
        self.title.setObjectName("sectionTitle")
        head.addWidget(self.title, 1)
        self.box.addLayout(head)


class ReportsDialog(QDialog):
    def __init__(self, data_dir: Path, config: config_module.AppConfig, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._config = config
        self.section_cards: List[SectionCard] = []
        self.account_table = None
        # 점을 칠하려 읽어 달라고 했는데 아직 안 온 파일들.
        self._waiting_days = set()
        self._day_reader = _DayTierReader(self)
        self._day_reader.finished.connect(self._on_day_tiers)
        self._day_reader.failed.connect(self._on_day_tiers_failed)
        self.setWindowTitle(i18n.t("reports.title"))
        self.resize(1100, 720)
        self._build_ui()
        from .shell import Toast

        self.toast = Toast(self, bottom=72)   # 아래 '닫기' 줄 위에
        self._load_selected()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        # 종류 - 세 칸 단추 (옆 메뉴의 라이트/다크와 같은 모양).
        top_row = QHBoxLayout()
        segment = QFrame()
        segment.setObjectName("segmented")
        segment_box = QHBoxLayout(segment)
        segment_box.setContentsMargins(3, 3, 3, 3)
        segment_box.setSpacing(2)
        self._kind_group = QButtonGroup(self)
        self._kind_group.setExclusive(True)
        self.kind_buttons: Dict[str, QPushButton] = {}
        for kind, key, icon in KINDS:
            button = QPushButton(i18n.t(key))
            button.setObjectName("segment")
            button.setCheckable(True)
            button.setIcon(icons.icon(icon, theme.TEXT_MUTED))
            button.clicked.connect(self._load_selected)
            self._kind_group.addButton(button)
            self.kind_buttons[kind] = button
            segment_box.addWidget(button)
        self.kind_buttons[reports.DAILY].setChecked(True)
        top_row.addWidget(segment)
        top_row.addStretch(1)
        self.generate_btn = QPushButton(i18n.t("reports.generate"))
        self.generate_btn.setObjectName("primary")
        self.generate_btn.clicked.connect(self._generate)
        top_row.addWidget(self.generate_btn)
        root.addLayout(top_row)

        # 언제 만든 보고서인지 · 등급별 계정 수.
        self.tier_stack = visuals.ShareStack()
        self.band = visuals.SummaryBand(self.tier_stack, icon="doc", hue="report")
        root.addWidget(self.band)

        self.tabs = QTabWidget()
        holder = QWidget()
        holder.setObjectName("subPage")
        self.cards_box = QVBoxLayout(holder)
        self.cards_box.setContentsMargins(0, 8, 8, 8)
        self.cards_box.setSpacing(12)
        self.notes_label = QLabel()
        self.notes_label.setObjectName("caption")
        self.notes_label.setWordWrap(True)
        self.cards_box.addWidget(self.notes_label)
        self.empty_label = QLabel()
        self.empty_label.setObjectName("muted")
        self.empty_label.setWordWrap(True)
        self.cards_box.addWidget(self.empty_label)
        self.cards_box.addStretch(1)
        self.view_scroll = QScrollArea()
        self.view_scroll.setWidgetResizable(True)
        self.view_scroll.setFrameShape(QFrame.NoFrame)
        self.view_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.view_scroll.setWidget(holder)
        self.tabs.addTab(self.view_scroll, i18n.t("reports.view.tab_view"))

        self.viewer = QPlainTextEdit()
        self.viewer.setReadOnly(True)
        # 보고서는 열을 맞춰 쓰므로 고정폭 글꼴이 아니면 표가 어긋난다.
        self.viewer.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.tabs.addTab(self.viewer, i18n.t("reports.view.tab_raw"))

        # 왼쪽 날짜 목록 (점검 9) - 날마다 그날 가장 무거운 등급의 점.
        body = QHBoxLayout()
        body.setSpacing(12)
        days = QFrame()
        days.setObjectName("card")
        days.setProperty("hue", "report")
        days.setFixedWidth(DAY_LIST_WIDTH)
        days_box = QVBoxLayout(days)
        days_box.setContentsMargins(8, 12, 8, 8)
        days_box.setSpacing(6)
        self.day_title = QLabel(i18n.t("reports.view.days"))
        self.day_title.setObjectName("sectionTitle")
        self.day_title.setContentsMargins(6, 0, 0, 0)
        days_box.addWidget(self.day_title)
        self.day_list = QListWidget()
        self.day_list.setObjectName("dayList")
        self.day_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.day_list.currentItemChanged.connect(self._on_day_changed)
        days_box.addWidget(self.day_list, 1)
        body.addWidget(days)
        body.addWidget(self.tabs, 1)
        root.addLayout(body, 1)

        bottom = QHBoxLayout()
        self.path_label = QLabel("")
        self.path_label.setObjectName("caption")
        self.path_label.setWordWrap(True)
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bottom.addWidget(self.path_label, 1)
        close_btn = QPushButton(i18n.t("common.close"))
        close_btn.setProperty("role", "quiet")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)

    def _selected_kind(self) -> str:
        for kind, button in self.kind_buttons.items():
            if button.isChecked():
                return kind
        return reports.DAILY

    def _kind_label(self, kind: str) -> str:
        return next(i18n.t(key) for value, key, _icon in KINDS if value == kind)

    def _clear_cards(self) -> None:
        for card in self.section_cards:
            # deleteLater 만으로는 이벤트 고리가 돌 때까지 그 자리에 남아 새 카드 뒤에 겹쳐 보였다.
            self.cards_box.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self.section_cards = []
        self.account_table = None

    def _load_selected(self) -> None:
        """고른 종류의 날짜 목록을 채우고 가장 최근 날을 보인다."""

        self._fill_days()

    def _fill_days(self) -> None:
        kind = self._selected_kind()
        language = i18n.get_language()
        days = [(formatting.day_text(day), path)
                for day, path in reports.report_days(self._data_dir, kind, language)]
        if not days:
            # 날짜 파일이 없는 옛 자리 - 'latest' 하나라도 보인다.
            latest = reports.latest_path(self._data_dir, kind, language)
            if latest.exists():
                days = [(i18n.t("reports.view.latest"), latest)]
        hollow = dot_icon(theme.TEXT_FAINT, hollow=True)
        self.day_list.blockSignals(True)
        try:
            self.day_list.clear()
            for text, path in days:
                item = QListWidgetItem(hollow, text)
                item.setData(DAY_PATH_ROLE, str(path))
                item.setToolTip(path.name)
                self.day_list.addItem(item)
        finally:
            self.day_list.blockSignals(False)
        wanted = [path for _text, path in days[:DAY_DOTS]]
        self._waiting_days = {str(path) for path in wanted}
        if wanted:
            self._day_reader.start(wanted)
        if days:
            self.day_list.setCurrentRow(0)    # -> _on_day_changed -> _show_path
        else:
            self._show_path(None)

    def day_tiers_done(self) -> bool:
        """점을 칠하려 읽어 달라고 한 파일을 다 받았나 (시험이 기다린다)."""

        return not self._waiting_days

    def _on_day_changed(self, current, _previous=None) -> None:
        path = current.data(DAY_PATH_ROLE) if current is not None else None
        self._show_path(Path(path) if path else None)

    def _on_day_tiers(self, result) -> None:
        for row in range(self.day_list.count()):
            item = self.day_list.item(row)
            key = item.data(DAY_PATH_ROLE)
            if key not in result:
                continue
            tier, counts = result[key]
            item.setData(DAY_TIER_ROLE, tier)
            if tier:
                item.setIcon(dot_icon(theme.tier_color(tier)))
                item.setToolTip(" · ".join(f"{tiers.label(code)} {count}" for code, count in counts)
                                + "\n" + Path(key).name)
        self._waiting_days -= set(result)

    def _on_day_tiers_failed(self, _message: str) -> None:
        self._waiting_days.clear()

    def _show_path(self, path: Optional[Path]) -> None:
        kind = self._selected_kind()
        self._clear_cards()
        self.band.caption.setText(self._kind_label(kind))
        self.band.set_icon(next(icon for value, _key, icon in KINDS if value == kind))
        if path is None or not path.exists():
            self.viewer.setPlainText(i18n.t("reports.none"))
            self.path_label.setText("")
            self.band.set_value("-")
            self.band.sub.setText(i18n.t("reports.view.none_hint"))
            self.band.set_chips([])
            self.band.set_hue("report")
            self.tier_stack.set_parts([], 0)
            self.notes_label.setVisible(False)
            self.empty_label.setText(i18n.t("reports.none"))
            self.empty_label.setVisible(True)
            return
        text = path.read_text(encoding="utf-8")
        self.viewer.setPlainText(text)
        self.path_label.setText(str(path))
        parsed = report_view.parse(text)
        self._show_band(parsed, path)
        self.empty_label.setVisible(False)
        self.notes_label.setText("\n".join(parsed.preamble))
        self.notes_label.setVisible(bool(parsed.preamble))
        at = self.cards_box.count() - 1   # 맨 끝 늘임 앞
        if parsed.accounts is not None:
            self._add_card(self._accounts_card(parsed.accounts), at)
            at += 1
        for section in parsed.sections:
            card = SectionCard(section.title or i18n.t("reports.view.list"))
            body = QLabel(report_view.body_html(section.lines, theme.CHANGE_UP))
            body.setTextFormat(Qt.RichText)
            # 칸을 띄어쓰기로 맞춘 글 - 고정폭 (앱 QSS 의 글꼴이 서식 글의 글꼴을 덮으므로 칸에 직접).
            body.setStyleSheet(f"font-family: monospace; font-size: {theme.FONT_CAPTION + 1}px;")
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextSelectableByMouse)
            card.box.addWidget(body)
            self._add_card(card, at)
            at += 1

    def _add_card(self, card: SectionCard, at: int) -> None:
        self.cards_box.insertWidget(at, card)
        self.section_cards.append(card)

    def _show_band(self, parsed, path: Path) -> None:
        stamp = parsed.stamp or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
        # 파일에는 UTC ISO 로 적혀 있다 - 화면은 이 장비 시각, 요일까지 (점검 8).
        self.band.set_value(formatting.local_day_minute_text(stamp))
        self.band.sub.setText(f"{i18n.t('reports.view.local_time')} · {path.name}")
        self.band.sub.setToolTip(str(path))
        counts = parsed.tier_counts()
        total = sum(count for _tier, count in counts)
        self.tier_stack.set_parts(
            [(count, tier, f"{tiers.label(tier)} {count}") for tier, count in counts], total)
        self.band.set_chips([(f"{tiers.label(tier)} {count}", theme.tier_hue(tier), "")
                             for tier, count in counts])
        worst = counts[0][0] if counts else None
        self.band.set_hue(
            theme.tier_hue(worst) if worst and tiers.is_at_least(worst, tiers.WARN) else "report")

    def _accounts_card(self, table_data) -> SectionCard:
        """계정 사용률 표 - 등급은 알약, 용량은 등급 색 막대, inode·quota 는 옅은 막대."""

        card = SectionCard(i18n.t("reports.view.accounts"), "users")
        table = widgets.read_only_table(len(ACC_COLUMN_KEYS), row_height=32, stretch_column=None)
        table.setHorizontalHeaderLabels([i18n.t(key) for key in ACC_COLUMN_KEYS])
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(ACC_FS, QHeaderView.Stretch)
        header.setMinimumSectionSize(90)
        cells = widgets.CellDelegate(table)
        for column in (ACC_TIER, ACC_CAP, ACC_INODE, ACC_QUOTA):
            table.setItemDelegateForColumn(column, cells)
        table._cells = cells   # 표가 지워질 때까지 붙들어 둔다
        table.setRowCount(len(table_data.rows))
        for row, data in enumerate(table_data.rows):
            table.setItem(row, ACC_NAME, QTableWidgetItem(data.name))
            if data.tier is None:
                note = QTableWidgetItem(data.note)
                note.setForeground(QColor(theme.TEXT_MUTED))
                table.setItem(row, ACC_TIER, note)
                table.setSpan(row, ACC_TIER, 1, len(ACC_COLUMN_KEYS) - ACC_TIER)
                continue
            label = tiers.label(data.tier)
            tier_item = QTableWidgetItem(label)
            tier_item.setData(widgets.CellDelegate.CHIP_ROLE, (label, theme.tier_hue(data.tier)))
            table.setItem(row, ACC_TIER, tier_item)
            for column, value, kind in ((ACC_CAP, data.cap_pct, data.tier), (ACC_INODE, data.inode_pct, "neutral"),
                                        (ACC_QUOTA, data.quota_pct, "neutral")):
                item = QTableWidgetItem(f"{value:.1f}%" if value is not None else "-")
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if value is not None:
                    item.setData(widgets.CellDelegate.BAR_ROLE, (round(value / 100, 4), kind))
                table.setItem(row, column, item)
            table.setItem(row, ACC_FS, QTableWidgetItem(data.filesystem))
        # 줄 수만큼 세운다 - 표 안에서 또 굴리지 않게.
        height = table.horizontalHeader().sizeHint().height() + 2 * table.frameWidth() + 4
        height += sum(table.rowHeight(row) for row in range(table.rowCount()))
        table.setFixedHeight(height)
        card.box.addWidget(table)
        self.account_table = table
        for line in table_data.footer:
            footer = QLabel(line)
            footer.setObjectName("caption")
            footer.setWordWrap(True)
            card.box.addWidget(footer)
        return card

    def _generate(self) -> None:
        created = reports.generate(
            self._data_dir, self._config, kinds=[self._selected_kind()]
        )
        path = created.get(self._selected_kind())
        self._fill_days()     # 오늘 것이 새로 생겼거나 다시 쓰였다 - 목록과 점도 다시
        if path is not None:
            self.path_label.setText(i18n.t("reports.generated", path=path))
            self.toast.show_text(i18n.t("toast.report_made", kind=self._kind_label(self._selected_kind()),
                                        file=Path(path).name))
