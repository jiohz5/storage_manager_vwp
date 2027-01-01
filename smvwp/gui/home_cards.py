"""홈 오른쪽 칸의 카드 셋 - 무엇부터 할까, 지난 스캔 대비 용량 변화, 오늘 밤 상세 스캔.

카드마다 받은 것을 그리고 누른 것을 신호로 알린다 - 창을 열고 쪽을 옮기는 것은 본 창이 한다. 셋이 세로를 나누는
법은 `HomeColumn` 이 쥔다.
"""

from __future__ import annotations

from typing import Optional

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtGui import QColor
from ..qt.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import action_guide, formatting, i18n, priority, scan_overview, scan_window, tiers
from . import theme, widgets
from .overview_widgets import Chip, LaneChart, LaneSpan
from .visuals import ActionDelegate, ChangeList

# 오른쪽 칸의 폭 - 쪽 폭의 이 몫, 많아야 · 적어도 이만큼. 남는 가로는 계정 표가 쓴다.
RIGHT_COLUMN_WIDTH, RIGHT_COLUMN_MIN = 400, 300
RIGHT_COLUMN_SHARE = 0.32

# '오늘 밤 상세 스캔' 은 적어도 이만큼의 계정 줄을 보인다 - 넘치는 줄은 카드 안에서 스크롤.
# 이만큼도 안 들어가는 낮은 창이면 '용량 변화' 카드를 먼저 접는다.
TONIGHT_MIN_ROWS = 4

# '무엇부터 할까' 에 적어도 이만큼(할 일 세 줄과 제목·안내)은 남긴다.
PRIORITY_MIN_HEIGHT = 250

# '용량 변화' 카드에 싣는 계정 수 - 더 보려면 상세 스캔 탭으로 간다.
CHANGES_SHOWN = 4


def _card_box(card: QFrame, spacing: int) -> QVBoxLayout:
    card.setObjectName("card")
    box = QVBoxLayout(card)
    box.setContentsMargins(16, 12, 16, 12)
    box.setSpacing(spacing)
    return box


def _label(name: str) -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    return label


class PriorityCard(QFrame):
    """처리 우선순위.

    사용률은 표에, 백업 상태는 헬스체크에, 튀는 파일은 상세 스캔 탭에 있었다.
    각각은 맞는 말인데 **"그래서 오늘 뭘 먼저 하지"** 에는 아무도 답하지
    않았다. 그 한 줄을 모은다."""

    chosen = pyqtSignal(object)   # 누른 줄 - `priority.Action` 이나 `action_guide.Guide`
    folded_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        box = _card_box(self, 4)
        # 제목 줄 오른쪽에 건수 · 지금 할 것 · 비울 수 있는 양을 알약으로. 한 문장이던 때는 두세 줄로 접혔다
        # ("할 일 10건 · 지금 조치 0건 · 정리하면 853.1 GB 빕니다", 2027-01). '줄을 누르면...' 은 목록 밑으로 -
        # 오른쪽 칸에 카드가 셋이라 할 일 줄이 들어갈 세로를 글이 먹지 않게.
        head = QHBoxLayout()
        head.setSpacing(6)
        self.title = _label("sectionTitle")
        head.addWidget(self.title)
        # 할 일이 없거나 못 읽었을 때의 한마디 (있을 때는 알약이 말한다).
        self.summary = widgets.ElidedLabel()
        self.summary.setObjectName("caption")
        self.summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(self.summary, 1)
        self.freeable = widgets.SizedLabel()
        self.freeable.setObjectName("caption")
        head.addWidget(self.freeable)
        self.critical_chip = Chip("", "tier_emergency")
        head.addWidget(self.critical_chip)
        self.count_chip = Chip("", "soft")
        head.addWidget(self.count_chip)
        # 할 일이 없으면 이 알약 하나 (점검 12) - 긴 문장은 툴팁.
        self.ok_chip = Chip("", "tier_normal")
        head.addWidget(self.ok_chip)
        for part in (self.freeable, self.critical_chip, self.count_chip, self.ok_chip):
            part.setVisible(False)
        box.addLayout(head)
        self.hint = _label("caption")
        self.list = QListWidget()
        self.list.setObjectName("findings")
        self.list.setFrameShape(QListWidget.NoFrame)
        self.list.setSelectionMode(QListWidget.NoSelection)
        self.list.setFocusPolicy(Qt.NoFocus)
        # 문장이 폭을 넘으면 옆으로 밀지 않고 접는다 - 가로 스크롤로 두면 문장
        # 뒤쪽("정리하면 800GB 빕니다")이 통째로 안 보인다.
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setResizeMode(QListWidget.Adjust)
        # 줄을 누르면 상황과 할 일이 뜬다. 손 모양 커서와 안내 한 줄로 누를 수
        # 있다는 것을 알린다 - 반응만 하고 아무 일이 없으면 고장으로 읽힌다.
        self.list.viewport().setCursor(Qt.PointingHandCursor)
        self.list.itemClicked.connect(self._on_clicked)
        # 한 줄을 알약(종류) + 계정 + 값 + 설명으로 그린다 (`visuals.ActionDelegate`).
        self.list.setMouseTracking(True)
        self.list.setItemDelegate(ActionDelegate(self.list))
        box.addWidget(self.list, 1)
        box.addWidget(self.hint)
        self.folded = False
        self._seen = False   # 할 일 계산을 한 번이라도 받았나 (전에는 '읽는 중')
        self._plan = None
        self._fold(True)

    def retranslate(self) -> None:
        self.title.setText(i18n.t("priority.heading"))
        self.hint.setText(i18n.t("priority.hint"))
        self.freeable.setToolTip(i18n.t("priority.freeable_tip"))
        self.critical_chip.setToolTip(i18n.t("priority.critical_tip"))
        # 할 일 줄의 글은 만들 때의 말이다 - 말을 바꾸면 다음 수집(15분)까지 옛 말로 남았다 (2027-01).
        self._draw()

    def restyle(self) -> None:
        self._draw()   # 줄의 글자색은 만들 때의 색이다

    def _fold(self, folded: bool) -> None:
        """할 일 줄이 없으면 제목 줄 하나로 접는다 (점검 12).

        할 일이 없을 때(또는 아직 못 읽었을 때) 오른쪽 칸 절반이 빈 면이었다 - '고장' 이나
        '읽는 중' 으로 읽혔다. 접히면 아래 카드들이 위로 붙고, 남는 세로는 맨 아래 빈
        늘임이 받는다 (`HomeColumn`). 할 일이 생기면 다시 편다."""

        self.folded = folded
        self.list.setVisible(not folded)
        self.hint.setVisible(not folded)
        self.folded_changed.emit()

    def show_plan(self, plan) -> None:
        """무엇부터 손댈지 (`priority.Plan`, 못 냈으면 None).

        급한 것이 위다. **빈 목록을 '문제 없음' 으로 읽히게 두지 않는다** -
        아직 스캔이 안 돈 계정이 있으면 그 사실을 적는다."""

        self._seen = True
        self._plan = plan
        self._draw()

    def _draw(self) -> None:
        plan = self._plan
        actions = plan.actions if plan is not None else []
        self.list.clear()
        self.summary.setText("" if plan is not None else
                             i18n.t("priority.unavailable" if self._seen else "dashboard.loading_start"))
        self.summary.setVisible(plan is None)
        self.count_chip.setText(i18n.t("priority.chip.count", count=len(actions)))
        self.count_chip.setVisible(bool(actions))
        critical = plan.critical_count if plan is not None else 0
        self.critical_chip.setText(i18n.t("priority.chip.critical", count=critical))
        self.critical_chip.setVisible(bool(critical))
        # 비울 양을 모르면 말하지 않는다 - "정리하면 - 빕니다" 는 고장으로 읽혔다.
        freeable = plan.reclaimable_kb if plan is not None else 0
        self.freeable.setText(i18n.t("priority.freeable", size=formatting.format_kb(freeable)))
        self.freeable.setVisible(bool(freeable))
        # 할 일이 없다는 것도 말한다 - 빈 목록은 고장으로 읽힌다. 알약 하나, 문장은 툴팁.
        self.ok_chip.setText(i18n.t("priority.all_clear"))
        self.ok_chip.setToolTip(i18n.t("priority.nothing"))
        self.ok_chip.setVisible(plan is not None and not actions)
        if plan is None:
            self._fold(True)
            return

        for action in plan.actions:
            # 안내 창과 같은 문장을 쓴다.
            item = QListWidgetItem(action_guide.headline(action))
            item.setData(ActionDelegate.CARD_ROLE, action_guide.card(action))
            if action.critical:
                item.setForeground(QColor(theme.tier_text(tiers.EMERGENCY)))
            elif action.level == priority.LEVEL_HIGH:
                item.setForeground(QColor(theme.tier_text(tiers.ALERT)))
            if action.path:
                item.setToolTip(action.path)
            item.setData(Qt.UserRole, action)
            self.list.addItem(item)

        if getattr(plan, "coarse_count", 0):
            # 판정의 정밀도를 밝힌다. 성긴 판정을 정밀한 것처럼 내놓으면
            # "확인됨"이 실제보다 강하게 읽히고, 그 위에서 정리가 결정된다.
            self._add_note(i18n.t("priority.coarse", count=plan.coarse_count),
                           action_guide.for_coarse(plan.coarse_count))

        if plan.accounts_without_scan:
            # 판단에 못 쓴 것이 있으면 반드시 말한다. 안 그러면 짧은 목록이
            # "볼 것이 없다" 로 읽힌다.
            self._add_note(
                i18n.t(
                    "priority.unscanned",
                    count=len(plan.accounts_without_scan),
                    names=", ".join(plan.accounts_without_scan[:3]),
                ),
                action_guide.for_unscanned(plan.accounts_without_scan),
            )

        self._fold(self.list.count() == 0)

    def _add_note(self, text: str, guide) -> None:
        note = QListWidgetItem(text)
        note.setForeground(QColor(theme.TEXT_MUTED))
        note.setData(Qt.UserRole, guide)
        self.list.addItem(note)

    def _on_clicked(self, item) -> None:
        """한 줄을 누르면 그 상황과 할 일을 자세히 보여 준다.

        커서를 올리면 줄이 반응하는데 눌러도 아무 일이 없었다 - 사람은 거기서
        "그래서 뭘 하라는 거지" 를 묻는다."""

        data = item.data(Qt.UserRole)
        if data is not None:
            self.chosen.emit(data)


class ChangesCard(QFrame):
    """지난 스캔 대비 용량 변화 - 계정마다 가운데 0 선 양쪽 막대.

    상세 스캔이 끝난 두 바퀴를 견준 것이다 (두 바퀴 모두 잰 곳끼리). 홈에는 '지금
    몇 % 찼나' 만 있고 '어디가 늘었나' 는 상세 스캔 탭 안쪽에 있었다 - 둘은 같이
    보여야 "왜 찼나" 가 이어진다. 줄을 누르면 그 계정의 용량 변화 탭으로 간다."""

    chosen = pyqtSignal(str)   # 누른 계정

    def __init__(self, parent=None):
        super().__init__(parent)
        box = _card_box(self, 8)
        head = QHBoxLayout()
        self.title = _label("sectionTitle")
        head.addWidget(self.title)
        head.addStretch(1)
        self.hint = _label("caption")
        head.addWidget(self.hint)
        box.addLayout(head)
        self.list = ChangeList()
        self.list.chosen.connect(self.chosen)
        box.addWidget(self.list)
        self.empty = _label("muted")
        self.empty.setWordWrap(True)
        box.addWidget(self.empty)

    def retranslate(self) -> None:
        self.title.setText(i18n.t("home.changes.title"))
        self.hint.setText(i18n.t("home.changes.hint"))

    def show_overview(self, overview) -> None:
        compared = [item for item in overview.accounts if item.change_kb is not None]
        compared.sort(key=lambda item: (-abs(item.change_kb), item.name))
        rows = []
        for item in compared[:CHANGES_SHOWN]:
            tip = i18n.t(
                "home.changes.tip", name=item.name,
                previous=formatting.format_kb(item.previous_kb),
                current=formatting.format_kb(item.measured_kb),
                delta=formatting.format_kb_delta(item.change_kb),
            )
            if item.change_excluded:
                tip += "\n" + i18n.t("home.changes.excluded", count=item.change_excluded)
            rows.append((item.account_id, item.name, item.change_kb, tip))
        self.list.set_rows(rows)
        self.list.setVisible(bool(rows))
        self.empty.setText(i18n.t("home.changes.empty"))
        self.empty.setVisible(not rows)


class TonightCard(QFrame):
    """오늘 밤 상세 스캔 - 22~06 막대 위에 도는 순서와 계정마다 끝날 어림."""

    def __init__(self, parent=None):
        super().__init__(parent)
        box = _card_box(self, 8)
        head = QHBoxLayout()
        self.title = _label("sectionTitle")
        head.addWidget(self.title)
        head.addStretch(1)
        self.window_label = _label("caption")
        head.addWidget(self.window_label)
        box.addLayout(head)
        # 갈래마다 한 줄 - 예전 막대 하나는 함께 도는 갈래를 겹쳐 칠해 맨 위의 것만 보였다 (2026-12-24)
        self.bar = LaneChart(compact=True)
        box.addWidget(self.bar)
        # 계정 줄은 카드 안의 스크롤 칸에 - 밤에 도는 계정이 스물이 넘으면 줄들이 오른쪽 칸
        # 세로에 눌려 서로 겹쳐 잘렸다 (2026-12-15 실기). 칸 높이는 `HomeColumn.fit` 이 정한다.
        inner = QWidget()
        inner.setObjectName("tonightList")
        inner.setStyleSheet("QWidget#tonightList { background: transparent; }")
        self.rows = QVBoxLayout(inner)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(6)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setWidget(inner)
        box.addWidget(self.scroll)

    def set_note(self, text: str) -> None:
        """도는 순서와 시각을 어떻게 냈는지 - 카드 툴팁으로. 오른쪽 칸 세로를 두 줄 설명이 먹으면 할 일 줄이
        그만큼 덜 보인다."""

        self.setToolTip(text)

    def rows_height(self, count: Optional[int] = None) -> int:
        """줄 칸에서 앞 `count` 줄(없으면 다)이 쓰는 세로."""

        rows = [self.rows.itemAt(index).widget() for index in range(self.rows.count())]
        rows = [row for row in rows if row is not None][:count]
        if not rows:
            return 0
        width = self.scroll.viewport().width()
        heights = [row.heightForWidth(width) if row.hasHeightForWidth() and width > 0
                   else row.sizeHint().height() for row in rows]
        return sum(heights) + self.rows.spacing() * (len(rows) - 1)

    def whole_rows(self, room: int) -> int:
        """`room` 안에 통째로 들어가는 줄들의 세로 - 마지막 줄이 허리에서 잘려 보이지 않게."""

        count = self.rows.count()
        while count > 1 and self.rows_height(count) > room:
            count -= 1
        return self.rows_height(count)

    def chrome_height(self) -> int:
        """줄 칸을 뺀 몫 (제목 · 막대)."""

        scroll = self.scroll
        shown = scroll.sizeHint().expandedTo(scroll.minimumSize()).boundedTo(scroll.maximumSize())
        return self.layout().sizeHint().height() - shown.height()

    def show_overview(self, overview, config) -> None:
        widgets.clear_layout(self.rows)
        if not overview.nights:
            self.title.setText(
                i18n.t("home.tonight.title", night=i18n.t("overview.night.tonight"))
            )
            self.window_label.setText("")
            self.bar.setVisible(False)
            empty = QLabel(i18n.t("home.tonight.empty"))
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.rows.addWidget(empty)
            return
        night = overview.nights[0]
        settings = config.settings
        axis_start, _axis_end = scan_overview.night_axis(
            night, settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour,
            scan_window.weekend_through(settings))
        self.title.setText(i18n.t(
            "home.tonight.title", night=scan_overview.night_name(night, overview.now),
        ))
        self.window_label.setText(i18n.t(
            "home.tonight.window", start=scan_overview.clock(axis_start),
            end=scan_overview.clock(night.closes),
        ))
        coverage = {item.account_id: item for item in overview.accounts}
        colors = theme.account_colors(scan_overview.color_order(config))   # 현황의 카드들과 같은 색
        self.bar.setVisible(True)
        self.bar.set_plan(axis_start, night.closes, max((slot.lane for slot in night.slots), default=0) + 1, [
            LaneSpan(slot.lane, slot.start, slot.end, colors.get(slot.account_id, theme.ACCOUNT_OTHER), slot.name,
                     slot.account_id, f"{scan_overview.slot_name(slot)}\n{scan_overview.slot_text(slot)}",
                     carries=slot.carries_over, resumes=slot.resumes) for slot in night.slots],
            now=overview.now if night.opens <= overview.now else None)
        for slot in night.slots:
            self.rows.addWidget(self._row(
                slot, coverage.get(slot.account_id), colors.get(slot.account_id, theme.ACCOUNT_OTHER), overview.now,
            ))

    def _row(self, slot, item, color: str, now) -> QWidget:
        row = QWidget()
        # 카드 위에 얹히는 줄이라 자기 바탕(창 바탕색)을 그리면 회색 띠가 된다.
        row.setStyleSheet("background: transparent;")
        box = QHBoxLayout(row)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        number = QLabel(str(item.order) if item is not None and item.order else "·")
        number.setAlignment(Qt.AlignCenter)
        number.setFixedSize(24, 24)
        number.setStyleSheet(
            f"background: {color}; color: {theme.ink_on(color)}; "
            f"border-radius: 6px; font-weight: {theme.WEIGHT_HEAVY};"
        )
        box.addWidget(number)
        text = QVBoxLayout()
        text.setSpacing(0)
        # 긴 계정 이름 · 까닭은 '…' 로 줄이고 전체는 툴팁 - 끝 시각을 밀어내지 않게.
        name = widgets.ElidedLabel(scan_overview.slot_name(slot))
        name.setStyleSheet(f"font-weight: {theme.WEIGHT_BOLD};")
        text.addWidget(name)
        why = widgets.ElidedLabel(scan_overview.tonight_why(item, now) if item is not None else "")
        why.setObjectName("caption")
        text.addWidget(why)
        box.addLayout(text, 1)
        end = QLabel(
            i18n.t("home.tonight.carry") if slot.carries_over
            else i18n.t("home.tonight.end", time=scan_overview.clock(slot.end))
        )
        end.setStyleSheet(
            f"font-weight: {theme.WEIGHT_BOLD}; color: "
            f"{theme.CHIPS['stale'][1] if slot.carries_over else theme.TEXT};"
        )
        box.addWidget(end)
        return row


class HomeColumn(QWidget):
    """카드 셋을 세로로 쌓고 모자란 세로를 나눈다."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(RIGHT_COLUMN_WIDTH)
        self._box = QVBoxLayout(self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(theme.GAP_SECTION)
        self.priority = PriorityCard()
        self.changes = ChangesCard()
        self.tonight = TonightCard()
        self._box.addWidget(self.priority, 1)
        self._box.addWidget(self.changes)
        self._box.addWidget(self.tonight)
        # 할 일 카드가 접히면 남는 세로는 여기가 받는다 - 아래 카드들이 위로 붙는다.
        self._box.addStretch(0)
        self.priority.folded_changed.connect(self._on_folded)
        self._on_folded()

    @staticmethod
    def width_for(page: int) -> int:
        """홈 쪽의 폭이 이만하면 이 칸은 얼마나 - 좁은 창에서는 계정 표에 먼저 준다."""

        return max(RIGHT_COLUMN_MIN, min(RIGHT_COLUMN_WIDTH, int(page * RIGHT_COLUMN_SHARE)))

    def retranslate(self, scan_days: int) -> None:
        self.priority.retranslate()
        self.changes.retranslate()
        self.tonight.set_note(i18n.t("home.tonight.note", days=scan_days))

    def show_plan(self, plan) -> None:
        self.priority.show_plan(plan)

    def show_overview(self, overview, config) -> None:
        self.tonight.show_overview(overview, config)
        self.changes.show_overview(overview)
        self.fit()

    def _on_folded(self) -> None:
        folded = self.priority.folded
        self._box.setStretchFactor(self.priority, 0 if folded else 1)
        self._box.setStretch(self._box.count() - 1, 1 if folded else 0)
        self.fit()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        # 창의 크기 바뀜은 칸 배치보다 먼저 온다 - 이 칸 자신의 크기 바뀜을 듣는다.
        super().resizeEvent(event)
        self.fit()

    def fit(self) -> None:
        """세로가 모자라면 '용량 변화' 카드를 접는다 - 할 일 줄이 먼저다.

        1366x768 같은 낮은 창에서 카드 셋이 나눠 가지면 할 일이 한 줄 반만 보였다.
        같은 내용은 상세 스캔 탭의 용량 변화에 있다."""

        spacing = theme.GAP_SECTION
        priority_height = self.priority.sizeHint().height() if self.priority.folded else PRIORITY_MIN_HEIGHT
        # '오늘 밤' 카드는 줄 칸을 뺀 몫(제목 · 막대)과 줄 칸으로 나눠 잰다. 줄 칸은 다 보이면
        # 그만큼, 모자라면 남는 만큼 (적어도 `TONIGHT_MIN_ROWS` 줄) 이고 나머지는 스크롤.
        chrome = self.tonight.chrome_height()
        natural = self.tonight.rows_height()
        least = self.tonight.rows_height(TONIGHT_MIN_ROWS)
        changes = self.changes.sizeHint().height()
        show_changes = self.height() >= priority_height + changes + chrome + least + 2 * spacing
        self.changes.setVisible(show_changes)
        room = self.height() - priority_height - chrome - spacing - (changes + spacing if show_changes else 0)
        self.tonight.scroll.setFixedHeight(max(least, natural if natural <= room else self.tonight.whole_rows(room)))
