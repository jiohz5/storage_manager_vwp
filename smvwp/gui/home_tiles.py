"""홈 맨 위의 타일 넷 - 가장 찬 곳(반원 계기판), 손볼 계정, 상세 스캔 한 바퀴, 지난 스캔 대비.

값은 창이 건네고(`home_summary.Summary`, `scan_overview`) 여기서는 그리기만 한다. 누르면 `chosen` 이 어느 타일인지
알린다 - 어디로 갈지는 창이 정한다.
"""

from __future__ import annotations

from typing import Dict, Optional

from ..qt.QtCore import QSize, Qt, pyqtSignal
from ..qt.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QSpacerItem, QVBoxLayout, QWidget

from .. import formatting, i18n, scan_overview, tiers
from . import shell, theme, widgets
from .overview_widgets import Chip, SegmentBar

NEWLINE = chr(10)
# '지금 재는 곳' 글 길이.
SCAN_PATH_CHARS = 60
FULLEST, ATTENTION, SCAN, CHANGE = "fullest", "attention", "scan", "change"
HEAD_HEIGHT = 26


class Tile(QFrame):
    """타일 하나 - 이름, 큰 값, 그 옆 한마디, 막대나 알약, 설명 한 줄.

    값을 먼저 세우고 설명은 작게 둔다. 표를 읽고 스스로 요약을 만들게 하는 대신
    답을 먼저 보여 주기 위한 자리다 (`widgets.StatCard` 와 같은 생각, 칸이 더 많다).
    `link` 면 눌러서 다른 쪽으로 간다 - 손 모양 커서와 테두리로 알린다.

    타일마다 색이 하나 있다 (2026-12 시안): 오른쪽 위에서 그 색이 옅게 번지고 (`set_hue`,
    QSS `[hue=...]`), 이름 오른쪽에 같은 색 아이콘 칸. 손볼 계정은 가장 급한 등급의 색이다.
    `aside` 는 오른쪽에 세우는 그림 (가장 찬 곳의 반원 계기판) - 그때는 아이콘 칸을 안 두고, 등급 알약이 이름
    옆으로 올라가며, 설명이 두 줄(`detail` · `more`)이다.

    넷의 폭은 늘 같고 글이 폭을 넓히지 않는다. 좁아지면 `aside` 가 먼저 접히고 (`fit`), 옆 한마디와 설명은
    '…' 로 줄고(전체는 툴팁), 알약은 수만 남는다 - 1280 창에서 '96.3%' 가 '96.' 으로, 알약이 글자 중간에서
    잘렸다 (2027-01)."""

    clicked = pyqtSignal()
    SIDE_MAX = 220

    def __init__(self, link: bool = False, icon: str = "", color: str = "",
                 aside: Optional[QWidget] = None, parent=None):
        super().__init__(parent)
        self._link = link
        self._icon = icon
        self._aside = aside
        self._chips: list = []
        self.setObjectName("tileLink" if link else "card")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        if link:
            self.setCursor(Qt.PointingHandCursor)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 14)
        outer.setSpacing(14)
        box = QVBoxLayout()
        box.setSpacing(6)
        outer.addLayout(box, 1)
        if aside is not None:
            outer.addWidget(aside, 0, Qt.AlignVCenter)
        self.chips = QHBoxLayout()
        self.chips.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        # 아이콘이 없는 타일도 값이 같은 높이에 선다.
        head.addSpacerItem(QSpacerItem(0, HEAD_HEIGHT, QSizePolicy.Fixed, QSizePolicy.Fixed))
        self.caption = QLabel()
        self.caption.setObjectName("statLabel")
        head.addWidget(self.caption, 0 if aside is not None else 1)
        if aside is not None:
            head.addLayout(self.chips)
            head.addStretch(1)
        self.icon_tile = shell.IconTile(icon, color or shell.HOME, HEAD_HEIGHT) if icon else None
        if self.icon_tile is not None:
            head.addWidget(self.icon_tile, 0, Qt.AlignTop)
        box.addLayout(head)
        top = QHBoxLayout()
        top.setSpacing(10)
        # 바뀌면 잠깐 세어 간다 - 새로고침이 먹었다는 것이 숫자에서 보인다.
        self.value = widgets.CountingLabel("-")
        self.value.setObjectName("display")
        top.addWidget(self.value, 0, Qt.AlignBottom)
        # 큰 값의 단위 (`+1.6 TB` 의 TB) - 표와 같은 색 알약.
        self.unit = Chip("", "unit_gb")
        self.unit.setVisible(False)
        top.addWidget(self.unit, 0, Qt.AlignVCenter)
        self.side = widgets.ElidedLabel(natural_max=self.SIDE_MAX)
        self.side.setObjectName("muted")
        self.side.setVisible(False)   # 쓰는 타일만 켠다 (빈 칸 몫 간격이 생기지 않게)
        top.addWidget(self.side, 0, Qt.AlignBottom)
        if aside is None:
            top.addLayout(self.chips)
        top.addStretch(1)
        self._top = top
        box.addLayout(top)
        self.bar = SegmentBar(8)
        self.bar.setVisible(False)
        box.addWidget(self.bar)
        self.detail = widgets.ElidedLabel()
        self.detail.setObjectName("caption")
        box.addWidget(self.detail)
        self.more = widgets.ElidedLabel()
        self.more.setObjectName("caption")
        self.more.setVisible(aside is not None)
        box.addWidget(self.more)
        box.addStretch(1)
        self.set_hue(color)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt 규약
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().resizeEvent(event)
        self.fit()

    def fit(self) -> None:
        """폭에 맞춰 옆 그림을 접고 편다, 알약을 글이나 수로."""

        margins = self.layout().contentsMargins()
        room = self.width() - margins.left() - margins.right()
        if self._aside is not None:
            words = max([self.value.sizeHint().width(), self.more.fontMetrics().horizontalAdvance(self.more.text()) + 2,
                         self.caption.sizeHint().width() + self._chips_width(short=False) + 8])
            self._aside.setVisible(words + self.layout().spacing() + self._aside.width() <= room)
            return
        least = self.value.sizeHint().width() + self._top.spacing()
        self._show_chips(short=least + self._chips_width(short=False) > room)

    def _chips_width(self, short: bool) -> int:
        made = [Chip(little if short else text, kind) for text, kind, little in self._chips]
        return sum(chip.sizeHint().width() for chip in made) + self.chips.spacing() * max(0, len(made) - 1)

    def _show_chips(self, short: bool) -> None:
        texts = [(little if short else text, kind) for text, kind, little in self._chips]
        drawn = [self.chips.itemAt(index).widget() for index in range(self.chips.count())]
        if [(chip.text(), chip.kind) for chip in drawn] == texts:
            return
        widgets.clear_layout(self.chips)
        for (text, kind), (full, _kind, _little) in zip(texts, self._chips):
            chip = Chip(text, kind)
            chip.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            if text != full:
                chip.setToolTip(full)
            self.chips.addWidget(chip)

    def set_hue(self, name: str) -> None:
        """물들 색 - 구역 이름(`home`, `scan`)이나 등급 알약 이름(`tier_alert`). 빈 글이면 물들지 않는다."""

        if self.property("hue") != name:
            self.setProperty("hue", name)
            self.style().unpolish(self)
            self.style().polish(self)
        if self.icon_tile is not None and name:
            self.icon_tile.set_icon(self._icon, name)

    def set_chips(self, chips) -> None:
        """`[(글, 알약 종류, 좁을 때의 글), ...]` - 지난 것은 지운다."""

        self._chips = list(chips)
        self._show_chips(short=False)
        self.fit()

    def set_size_value(self, text: str) -> None:
        """크기를 큰 값으로 - 단위는 색 알약 (`+1.6` 과 TB). 크기가 아닌 글이면 글 그대로."""

        pieces = widgets.unit_pieces(text)
        unit = pieces[0][1] if pieces is not None and len(pieces) == 1 else ""
        self.value.setText(pieces[0][0] if unit else text)
        self.unit.setVisible(bool(unit))
        if unit:
            self.unit.setText(unit)
            self.unit.set_kind(widgets.UNIT_KINDS[unit])

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        if self._link and event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


def short_scan_path(path: str, accounts) -> str:
    """`계정 · 계정 안 경로` (가운데를 줄여 60자 안). 실기 경로는 길어 타일에서 세 줄로 접혔다."""

    owner = max(
        (account for account in accounts
         if path == account.path or path.startswith(account.path.rstrip("/\\") + "/")
         or path.startswith(account.path.rstrip("/\\") + "\\")),
        key=lambda account: len(account.path), default=None,
    )
    text = (f"{owner.name} · {formatting.relative_path(path, owner.path)}"
            if owner is not None else path)
    if len(text) > SCAN_PATH_CHARS:
        half = (SCAN_PATH_CHARS - 1) // 2
        text = text[:half] + "…" + text[-half:]
    return text


class HomeTiles(QWidget):
    """타일 넷 한 줄.

    한 바퀴 끝 예상은 옆 메뉴 스캔 칸과 상세 스캔 현황에 있다 - 넷째 자리는 시안대로
    '지난 스캔 대비' (2026-12-06)."""

    chosen = pyqtSignal(str)   # 누른 타일 (`ATTENTION` · `SCAN` · `CHANGE`)

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.GAP_SECTION)
        self.tiles: Dict[str, Tile] = {}
        # 가장 찬 곳은 홈 파랑, 손볼 계정은 등급 색 (`show_usage` 가 고른다), 상세
        # 스캔은 보라, 지난 스캔 대비는 변화의 청록.
        looks = {FULLEST: ("", shell.HOME), ATTENTION: ("warn", shell.HOME),
                 SCAN: ("moon", shell.SCAN), CHANGE: ("trend", "change")}
        self.gauge = shell.ArcGauge()
        for key, (icon, color) in looks.items():
            tile = Tile(link=(key != FULLEST), icon=icon, color=color,
                        aside=self.gauge if key == FULLEST else None)
            tile.clicked.connect(lambda key=key: self.chosen.emit(key))
            row.addWidget(tile, 1)
            self.tiles[key] = tile
        self.tiles[SCAN].bar.setVisible(True)
        # 손볼 계정 - 등급마다 계정 수만큼의 칸 (긴급·경고·주의·정상·수집 실패).
        # 예전에는 그 자리가 "정상 9개 · 사용률은 15분마다 df 로 잰 지금 값입니다" 한 줄이었다.
        self.tiles[ATTENTION].bar.setVisible(True)
        # 지난 스캔 대비 - 늘어난 계정 수 / 줄어든 계정 수 두 칸.
        self.tiles[CHANGE].bar.setVisible(True)

    def retranslate(self) -> None:
        for key, tile in self.tiles.items():
            tile.caption.setText(i18n.t(f"home.tile.{key}"))
        self.tiles[ATTENTION].setToolTip(
            i18n.t("dashboard.df_caveat") + NEWLINE + i18n.t("home.tile.attention_tip")
        )
        self.tiles[CHANGE].setToolTip(i18n.t("home.tile.change_tip"))

    def show_loading(self) -> None:
        """아직 아무것도 못 읽었다 - 고장이 아니라 읽는 중이라고 말한다."""

        self.tiles[FULLEST].detail.setText(i18n.t("dashboard.loading_start"))

    # -- 가장 찬 곳 · 손볼 계정 ------------------------------------------
    def show_usage(self, summary, accounts: int, forecast=None) -> None:
        """`summary` 는 `home_summary.summarize`, `forecast` 는 가장 찬 계정의 FULL 예상."""

        fullest = self.tiles[FULLEST]
        attention = self.tiles[ATTENTION]
        # 손볼 계정은 가장 급한 등급의 색으로 물든다 (모두 정상이면 초록, 읽은 것이 없으면 안 물듦).
        attention.set_hue(theme.tier_hue(summary.most_urgent) if summary.ok else "")
        if not accounts:
            fullest.value.setText(i18n.t("common.none"))
            fullest.detail.setText(i18n.t("home.empty.title"))
            fullest.more.setText("")
            fullest.set_chips([])
            self.gauge.set_value(None, tiers.UNKNOWN)
            attention.value.setText("0")
            attention.set_chips([])
            return

        pct, tier = summary.fullest_pct, summary.fullest_tier
        fullest.value.setText(f"{pct:.1f}%" if pct is not None else i18n.t("common.none"))
        kind = widgets.UsageBar.PILL_TIERS.get(tier, "tier_normal")
        # 누구인지와 언제 차는지는 줄을 나눈다 - 한 글로 두면 '약 32일 / 약 92일' 가운데에서 접혔다.
        fullest.detail.setText(summary.fullest_name)
        fullest.more.setText(i18n.t("home.tile.fullest_forecast", forecast=formatting.format_forecast_cell(forecast))
                             if summary.fullest_name else "")
        fullest.setToolTip(formatting.format_forecast_sentence(forecast) if summary.fullest_name else "")
        fullest.set_chips([(tiers.label(tier), kind, tiers.label(tier))] if pct is not None else [])
        self.gauge.set_value(pct, tier)

        attention.value.setText(str(summary.attention))
        attention.side.setVisible(True)
        attention.side.setText(i18n.t("home.tile.attention_of", total=accounts))
        # 그 등급의 계정이 있을 때만 - '긴급 0' 이 가장 붉은 알약으로 먼저 보였다 (2027-01).
        attention.set_chips([
            (i18n.t("home.tile.attention_chip", tier=tiers.label(tier_code), count=summary.count(tier_code)),
             widgets.UsageBar.PILL_TIERS[tier_code], str(summary.count(tier_code)))
            for tier_code in (tiers.FULL, tiers.EMERGENCY, tiers.ALERT, tiers.WARN) if summary.count(tier_code)])
        normal = summary.count(tiers.NORMAL)
        detail = i18n.t("home.tile.attention_detail", normal=normal)
        if summary.failed:
            detail += i18n.t("home.tile.attention_failed", failed=summary.failed)
        attention.detail.setText(detail)
        attention.bar.set_segments(self._tier_segments(summary))

    @staticmethod
    def _tier_segments(summary) -> list:
        """계정 하나에 한 몫 - 급한 등급부터 왼쪽에. 정상은 등급 색 그대로 두면 막대가
        초록 일색이 되어 급한 칸이 묻히므로 옅은 색, 수집 실패는 빈 칸(점선 없는 회색)."""

        segments = []
        for tier_code in (tiers.FULL, tiers.EMERGENCY, tiers.ALERT, tiers.WARN):
            count = summary.count(tier_code)
            if count:
                segments.append((count, 1.0, theme.tier_color(tier_code), theme.BORDER,
                                 i18n.t("home.tile.attention_chip", tier=tiers.label(tier_code),
                                        count=count)))
        normal = summary.count(tiers.NORMAL)
        if normal:
            segments.append((normal, 1.0, theme.tier_chip(tiers.NORMAL)[0], theme.BORDER,
                             i18n.t("home.tile.attention_detail", normal=normal)))
        if summary.failed:
            segments.append((summary.failed, 0.0, theme.BORDER, theme.BORDER,
                             i18n.t("home.tile.attention_failed", failed=summary.failed).strip(" ·-")))
        return segments

    # -- 상세 스캔 한 바퀴 -------------------------------------------------
    def show_scan(self, overview, banner, accounts) -> None:
        """한 바퀴 몇 % · 계정마다 한 칸, 그 밑 설명 (`show_scan_detail`)."""

        scan = self.tiles[SCAN]
        scan.value.setText(scan_overview.percent_text(overview))
        scan.side.setVisible(overview.percent is not None)
        visible = [item for item in overview.accounts if item.state != scan_overview.UNSEEN]
        scan.side.setText(i18n.t(
            "home.tile.scan_counts", finished=overview.count(scan_overview.DONE), accounts=len(visible),
        ))
        from .overview_page import state_colors

        scan.bar.set_segments([
            (1, 1.0 if item.state in (scan_overview.DONE, scan_overview.UNSEEN) else item.fraction,
             *state_colors(item.state), item.name)
            for item in overview.accounts
        ])
        self.show_scan_detail(overview, banner, accounts)

    def show_scan_detail(self, overview, banner, accounts) -> None:
        """한 바퀴 타일의 설명 - 도는 중이면 어디를 재는지, 다 돌았으면 다음 바퀴가 언제인지, 아니면 상태별 계정 수."""

        scan = self.tiles[SCAN]
        # 전체 경로는 타일의 툴팁으로 (설명 줄의 툴팁은 줄였을 때의 글이다).
        scan.setToolTip(banner.path or "" if banner is not None and banner.running else "")
        if banner is not None and banner.running:
            scan.detail.setText(
                i18n.t("scan.scanning_now", path=short_scan_path(banner.path, accounts))
                if banner.path else i18n.t("scan.started")
            )
            return
        if overview is None or overview.percent is None:
            scan.detail.setText("" if overview is None else i18n.t("home.tile.scan_nothing"))
            return
        if overview.next_start is not None:
            scan.detail.setText(i18n.t("shell.status.next_pass", when=scan_overview.next_start_text(overview)))
            return
        scan.detail.setText(i18n.t(
            "home.tile.scan_legend",
            done=overview.count(scan_overview.DONE), doing=overview.count(scan_overview.DOING),
            waiting=overview.count(scan_overview.WAITING), unseen=overview.count(scan_overview.UNSEEN),
        ))

    # -- 지난 스캔 대비 ----------------------------------------------------
    def show_change(self, overview) -> None:
        """가장 많이 변한 계정 하나(큰 숫자 · 옆 이름)와 늘어난 · 줄어든 계정
        수 (막대 두 칸). 계정마다는 오른쪽 '용량 변화' 카드, 폴더까지는 상세 스캔 › 용량 변화 (타일을
        누르면 간다).

        **계정들을 더하지 않는다** (2026-12-21 사용자 "등록한 계정이 여러 파트 것일 수 있어 이들을
        통계 내는 과정이 필요 없다" - 예전에는 큰 숫자가 모든 계정 변화의 합, 막대가 늘어난 곳 합 /
        줄어든 곳 합이었다). 계정마다의 값은 `change_kb` (`scan_store.comparable_change` - 두 바퀴 다
        잰 곳끼리)."""

        tile = self.tiles[CHANGE]
        compared = [item for item in overview.accounts if item.change_kb is not None]
        if not compared:
            tile.set_size_value(i18n.t("common.none"))
            self._set_change_look(tile.value, "")
            tile.side.setVisible(False)
            tile.bar.set_segments([])
            tile.detail.setText(i18n.t("home.changes.empty"))
            return
        top = max(compared, key=lambda item: (abs(item.change_kb), item.change_kb))
        tile.set_size_value(formatting.format_kb_delta(top.change_kb))
        self._set_change_look(tile.value, "up" if top.change_kb > 0 else "down" if top.change_kb < 0 else "")
        tile.side.setVisible(top.change_kb != 0)
        tile.side.setText(top.name)
        tile.value.setToolTip(i18n.t(
            "home.tile.change_top_up" if top.change_kb >= 0 else "home.tile.change_top_down",
            name=top.name, delta=formatting.format_kb_delta(top.change_kb)))
        grew = [item for item in compared if item.change_kb > 0]
        shrank = [item for item in compared if item.change_kb < 0]

        def names(items) -> str:
            ordered = sorted(items, key=lambda item: -abs(item.change_kb))
            return NEWLINE.join(f"{item.name}  {formatting.format_kb_delta(item.change_kb)}" for item in ordered)

        segments = []
        if grew:
            segments.append((len(grew), 1.0, theme.CHANGE_UP_FILL, theme.BORDER,
                             i18n.t("home.tile.change_grew", count=len(grew)) + NEWLINE + names(grew)))
        if shrank:
            segments.append((len(shrank), 1.0, theme.CHANGE_DOWN_FILL, theme.BORDER,
                             i18n.t("home.tile.change_shrank", count=len(shrank)) + NEWLINE + names(shrank)))
        tile.bar.set_segments(segments)
        if top.change_kb == 0:
            tile.detail.setText(i18n.t("home.tile.change_flat"))
        else:
            tile.detail.setText(i18n.t("home.tile.change_counts", count=len(compared),
                                       grew=len(grew), shrank=len(shrank)))

    @staticmethod
    def _set_change_look(label, change: str) -> None:
        """큰 숫자의 색 - 늘면 청록, 줄면 회청 (QSS `QLabel#display[change=...]`, 테마를 따라간다)."""

        if label.property("change") != change:
            label.setProperty("change", change)
            label.style().unpolish(label)
            label.style().polish(label)
