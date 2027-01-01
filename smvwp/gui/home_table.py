"""홈의 계정 표 - 한 줄이 한 계정, 급한 순서로.

- `AccountTable`: 표 하나 (열 · 정렬 · 칸). 무엇을 그릴지는 `home_summary.Home` 한 벌로 받는다.
- `AccountList`: 표와 그 위의 것들 (제목 · 안내 · 모두/손볼 것 · 읽는 중 막대), 찾기와 거르기.

이 표는 **훑어보는 목록**이다.

예전에는 열이 열둘이라 폭이 1,400px 필요했고, 창이 1,200 이면 그것만으로 가로 스크롤이 났다. 홈을 두 칸으로
나눈 뒤로는 표가 쓸 수 있는 폭이 더 줄어 더 심해졌다. 그래서 "어느 계정을 지금 봐야 하나"에 답하는 것만
남겼다. 나머지(경로, inode, quota, 수집 상태, 등급 글자)는 **계정을 두 번 누르면 열리는 상세 창**에 전부
있다 - 그것들은 한 계정을 정한 다음에 보는 값이다.

`파일시스템` 열은 뺐다. 값이 거의 항상 같아서(계정 대부분이 같은 파일시스템에 있다) 열 하나를 통째로 쓰면서
정보는 거의 주지 않았다. 대신 경로 툴팁에 넣는다 - 필요한 순간(어느 파일시스템인지 확인할 때)에만 보면 되는
값이다.
"""

from __future__ import annotations

from typing import Dict, Optional

from ..qt.QtCore import QEvent, Qt, QTimer, pyqtSignal
from ..qt.QtGui import QColor, QKeySequence
from ..qt.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QShortcut,
    QSizePolicy,
    QSpacerItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import forecast_notify, formatting, freshness, home_summary, i18n, priority, scan_overview, tiers
from . import shell, theme, widgets
from .empty_state import EmptyState
from .overview_widgets import Chip, MiniBar, ProgressLine
from .trend_view import Sparkline
from .visuals import CollectStrip

COLUMN_KEYS = [
    "dashboard.col.name",
    # 성격(프로젝트/백업)을 이름 바로 옆에 둔다. 이 열이 없으면 백업 계정이
    # 계속 느는 것을 보고 매번 놀라게 된다 - 백업은 단조 증가가 정상이고
    # 프로젝트는 과제가 끝나면 줄어야 정상이라, 같은 숫자를 다르게 읽어야 한다.
    "dashboard.col.kind",
    "dashboard.col.size",
    "dashboard.col.byte_pct",
    # 사용률 옆에 추세선을 둔다. "지금 82%" 보다 "두 주 만에 60%에서 82%로
    # 왔다" 가 훨씬 많은 것을 말하는데, 그 둘은 붙어 있어야 한 번에 읽힌다.
    "trend.col",
    "forecast.column",
    # 그 계정의 상세 스캔이 어디쯤인가 (`scan_overview.home_chip`). 실기에서 "어디까지
    # 스캔됐는지 모르겠다" 고 했다 - 계정을 훑는 자리에서 함께 보여야 한다.
    "dashboard.col.scan",
    # 수집이 멈춘 계정을 알리는 유일한 칸이라 남긴다 (시안에는 머리줄의 '마지막
    # 수집' 하나뿐이었다).
    "dashboard.col.collected_at",
]
(
    COL_NAME,
    COL_KIND,
    COL_SIZE,
    COL_BYTE,
    COL_TREND,
    COL_FORECAST,
    COL_SCAN,
    COL_TIME,
) = range(8)

# '상세 스캔' 칸의 옆 글이 먼저 받는 폭의 상한 (그 뒤는 진행 막대).
SCAN_NOTE_MAX = 200
# 사용률 칸 - 넓을 때, 좁을 때, 막대를 접고 숫자와 등급 알약만 둘 때.
BAR_WIDE, BAR_NARROW, BAR_FOLDED = 200, 164, 120

# 정렬 키를 만들 수 있는 열만 정렬을 허용한다. 막대·배지 열은 옆의 숫자
# 열(사용량, 사용률)로 정렬하면 되므로 굳이 열지 않는다.
SORTABLE_COLUMNS = (COL_NAME, COL_KIND, COL_SIZE, COL_BYTE, COL_TIME)

# 숫자 열은 오른쪽으로 붙인다. 여러 계정을 위에서 아래로 훑을 때 자릿수가
# 맞아야 "어느 쪽이 큰가"가 읽지 않고도 보인다. 왼쪽 정렬이면 `0.8 TB`와
# `12.4 TB`의 시작점이 같아 매번 숫자를 읽어야 한다. FULL 예상('9일')도 숫자다.
NUMERIC_COLUMNS = (COL_SIZE, COL_FORECAST)

# 찾기 칸: 줄이 이보다 많으면 글자마다가 아니라 멈춘 뒤 한 번 다시 그린다.
FILTER_IMMEDIATE_ROWS = 40
FILTER_DELAY_MS = 200

# 보기 - 모두 / 손볼 것 (주의 이상).
VIEW_ALL, VIEW_ATTENTION = "all", "attention"


class AccountTable(QTableWidget):
    """계정 표. `render(home, accounts)` 로 받은 계정만 그린다 - 정렬은 안에서, 거르기는 밖에서 (`AccountList`)."""

    account_chosen = pyqtSignal(str)   # 줄을 골랐다
    account_opened = pyqtSignal(str)   # 두 번 누름 · Enter
    sorted_by = pyqtSignal()           # 머리글을 눌러 차례가 바뀌었다 - 다시 그려 달라

    def __init__(self, parent=None):
        super().__init__(0, len(COLUMN_KEYS), parent)
        self.setObjectName(theme.TABLE_WITH_WIDGETS)
        # 지금 그려진 것 한 벌, 그려진 '상세 스캔' 칸(계정 -> 알약 열쇠), 스토리지 줄 아래 계정 크기.
        # 현황은 30초마다(스캔이 돌면 5초마다) 오는데, 바뀐 칸만 다시 만든다.
        self._home: Optional[home_summary.Home] = None
        self._drawn_chips: Dict[str, object] = {}
        self._drawn_measured: Optional[dict] = None
        self._widths: Optional[Dict[int, int]] = None   # 잰 폭 (`_measure`) - 내용이 바뀌면 비운다
        self._time_folded = self._name_folded = 0
        self._fitting = False
        # 계정 표는 **Qt 내장 정렬을 쓰지 않는다.** 사용률 막대와 등급 배지가
        # 칸 위젯이라, Qt가 항목만 옮기고 위젯은 제자리에 두어 행과 위젯이
        # 어긋난다. 대신 정렬 키만 기억해 두고 표를 다시 그린다.
        # **기본은 사용률 내림차순.** 등록 순서로 두면 스무 개 넘는 목록에서
        # 정작 급한 계정이 가운데 어딘가에 있게 된다. 이 화면을 여는 이유가
        # "지금 어디가 급한가" 이므로 그 순서가 기본이어야 한다.
        self._sort_column = COL_BYTE
        self._sort_desc = True
        self._set_up_columns()
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.setAlternatingRowColors(False)  # 등급 색과 겹치면 판독을 방해한다
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(44)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setMinimumHeight(140)
        self.itemSelectionChanged.connect(self._on_selection)
        # 한 계정에 대한 사실은 네 군데에 흩어져 있다 (사용률·추세·스캔·백업).
        # 두 번 누르면 그 넷을 한 창에 모아 준다.
        self.cellDoubleClicked.connect(self.open_row)
        # 목록을 화살표로 훑다가 Enter 로 여는 사람이 있다. 마우스로만 열 수
        # 있으면 계정이 많을수록 손이 많이 간다.
        shortcut = QShortcut(QKeySequence(Qt.Key_Return), self)
        shortcut.setContext(Qt.WidgetShortcut)
        shortcut.activated.connect(lambda: self.open_row(self.currentRow()))

    # -- 열 --------------------------------------------------------------
    def _set_up_columns(self) -> None:
        """폭은 모두 `fit_columns` 가 준다 - Qt 가 내용대로 잡게 두면 좁은 창에서 표가 옆으로 밀린다."""

        header = self.horizontalHeader()
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setStretchLastSection(False)
        header.setHighlightSections(False)
        # 헤더를 눌러 정렬한다. Qt 내장 정렬 대신 직접 하는 이유는 `__init__` 참고.
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(COL_BYTE, Qt.DescendingOrder)
        header.sectionClicked.connect(self._on_header_clicked)

        # 행 배경(등급 색)은 델리게이트가 그린다. 자세한 이유는
        # widgets.TierRowDelegate 참고.
        self._row_tints: Dict[int, str] = {}
        self.setItemDelegate(widgets.TierRowDelegate(self._row_tints.get, self))

    def retranslate(self) -> None:
        """머리글 - 그 칸 값과 같은 쪽으로 (점검 11): 숫자 칸은 오른쪽, 나머지는 왼쪽.

        머리글은 모두 가운데였고 값은 왼쪽·오른쪽이 섞여, 머리글과 값이 서로 다른 줄에
        서 있었다."""

        self.setHorizontalHeaderLabels([i18n.t(key) for key in COLUMN_KEYS])
        for column in range(self.columnCount()):
            item = self.horizontalHeaderItem(column)
            if item is not None:
                side = Qt.AlignRight if column in NUMERIC_COLUMNS else Qt.AlignLeft
                item.setTextAlignment(side | Qt.AlignVCenter)
        self._widths = None
        self.fit_columns()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 규약 (보이는 칸이 바뀔 때 온다)
        super().resizeEvent(event)
        self.fit_columns()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        # 창에 들어오며 글꼴(QSS)이 정해진다 - 그 전에 잰 폭은 버린다.
        super().showEvent(event)
        self._widths = None
        self.fit_columns()

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._widths = None

    def _measure(self) -> Dict[int, int]:
        """열마다 값이 잘리지 않는 폭. 내용이 바뀔 때만 다시 잰다 (창 크기를 끄는 동안은 나누기만)."""

        header = self.horizontalHeader()
        for column in range(self.columnCount()):
            self.setColumnHidden(column, False)   # 접힌 열의 머리글은 0 으로 재진다
        # 글 칸만 글로 잰다 - 막대 · 띠 · 알약 칸은 아래에서 위젯에게 묻는다.
        widths = {column: max(self.sizeHintForColumn(column), header.sectionSizeHint(column))
                  for column in (COL_KIND, COL_SIZE, COL_TREND, COL_FORECAST)}
        # 계정 이름은 통째로 - 스토리지 줄('/user/vol1 · 계정 2개')은 모자라면 줄인다 (툴팁에 전체).
        names = [(bool(self.account_at(row)), self.sizeHintForIndex(self.model().index(row, COL_NAME)).width())
                 for row in range(self.rowCount())]
        least = header.sectionSizeHint(COL_NAME)
        widths[COL_NAME] = max([least] + [width for _account, width in names])
        self._name_folded = max([least] + [width for account, width in names if account])
        widths[COL_BYTE] = BAR_WIDE
        pad = 2 * theme.CELL_WIDGET_PAD   # 칸 위젯은 이만큼 좁아진다
        strips = self._cells(COL_TIME)
        widths[COL_TIME] = max([header.sectionSizeHint(COL_TIME)]
                               + [strip.width_when(False) + pad for strip in strips])
        widths[COL_SCAN] = max([header.sectionSizeHint(COL_SCAN)]
                               + [cell.minimumSizeHint().width() + pad for cell in self._cells(COL_SCAN)])
        self._time_folded = max([header.sectionSizeHint(COL_TIME)]
                                + [strip.width_when(True) + pad for strip in strips])
        return widths

    def _cells(self, column: int) -> list:
        cells = (self.cellWidget(row, column) for row in range(self.rowCount()))
        return [cell for cell in cells if cell is not None]

    def fit_columns(self) -> None:
        """표가 옆으로 밀리지 않게 폭을 나눈다.

        모자라면 나중에 봐도 되는 것부터 접는다 - 수집 띠(글은 남는다), 막대 폭, 성격, 추세, 최근 수집, 막대.
        접힌 값은 계정을 두 번 누르면 나오는 상세에 다 있다. 계정 이름 · 사용량 · 사용률 · FULL 예상 · 스캔
        알약은 줄이지도 접지도 않는다. 남으면 '상세 스캔' 이 받는다 - 옆 글과 진행 막대가 그 폭을 쓴다.

        전에는 폭이 모자라면 FULL 예상을 머리글 폭까지 눌러 값이 '약 32일 / 약 …' 두 줄이 되고, 그래도 넘쳐
        1600 창에서 표가 옆으로 밀렸다 (2027-01)."""

        if self._fitting:
            return
        self._fitting = True
        try:
            if self._widths is None:
                self._widths = self._measure()
            widths = dict(self._widths)
            room = self.viewport().width()
            need = sum(widths.values())
            for column, width in ((COL_TIME, self._time_folded), (COL_BYTE, BAR_NARROW), (COL_KIND, 0),
                                  (COL_TREND, 0), (COL_TIME, 0), (COL_BYTE, BAR_FOLDED),
                                  (COL_NAME, self._name_folded)):
                if need <= room:
                    break
                need -= widths[column] - width
                widths[column] = width
            widths[COL_SCAN] += max(0, room - need)
            for strip in self._cells(COL_TIME):
                strip.set_compact(widths[COL_TIME] < self._widths[COL_TIME])
            for column, width in widths.items():
                self.setColumnHidden(column, not width)
                if width and self.columnWidth(column) != width:
                    self.setColumnWidth(column, width)
        finally:
            self._fitting = False

    # -- 정렬 · 고르기 -----------------------------------------------------
    def _on_header_clicked(self, column: int) -> None:
        if column not in SORTABLE_COLUMNS:
            return
        if self._sort_column == column:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_column = column
            # 숫자 열은 큰 것부터, 글자 열은 가나다순으로 시작하는 것이 자연스럽다.
            self._sort_desc = column not in (COL_NAME, COL_KIND)
        self.horizontalHeader().setSortIndicator(
            column, Qt.DescendingOrder if self._sort_desc else Qt.AscendingOrder
        )
        # 다시 **그리기만** 한다. 예전에는 표본을 다시 읽고 FULL 예측까지 새로 계산했는데,
        # 예측은 30일치 표본(계정당 약 2,880행)을 읽는 작업이라 데이터 디렉터리가 NFS 위면
        # **헤더를 누를 때마다 창이 멈췄다.** 정렬은 이미 들고 있는 값의
        # 순서만 바꾸는 일이라 다시 읽을 이유가 없다.
        self.sorted_by.emit()

    def sorted_accounts(self, accounts, latest) -> list:
        """정렬 기준에 맞춰 계정 순서를 정한다.

        값이 없는 계정(아직 수집 전)은 항상 뒤로 보낸다 - 오름차순에서 빈 것이
        맨 위를 차지하면 정작 보려던 것이 밀린다."""

        accounts = list(accounts)
        column = self._sort_column

        def key(account):
            sample = latest.get(account.account_id)
            if column == COL_KIND:
                # 성격은 표시 라벨이 아니라 코드로 정렬한다. 언어를 바꾸면
                # 정렬 순서가 따라 바뀌는 것은 사용자가 기대하지 않는 동작이다.
                # 다른 갈래와 같은 (그룹, 값) 모양을 유지한다 - 비교 대상이
                # 섞이면 파이썬이 타입 오류를 낸다.
                return (0, account.kind)
            if column == COL_NAME:
                return (0, account.name.lower())
            if sample is None:
                return (1, 0)
            if column == COL_SIZE:
                return (0, sample.used_kb or 0)
            if column == COL_BYTE:
                return (0, sample.byte_pct if sample.byte_pct is not None else -1)
            return (0, sample.collected_at or "")

        ordered = sorted(accounts, key=key)
        if self._sort_desc:
            # 값 없음(1, ...)은 뒤에 그대로 두고 값 있는 것만 뒤집는다.
            with_value = [a for a in ordered if key(a)[0] == 0]
            without = [a for a in ordered if key(a)[0] == 1]
            ordered = list(reversed(with_value)) + without
        return ordered

    def account_at(self, row: int) -> Optional[str]:
        """표의 행 번호로 계정 id를 찾는다 (정렬돼 있어도 안전)."""

        if row < 0:
            return None
        item = self.item(row, COL_NAME)
        return item.data(Qt.UserRole) if item is not None else None

    def _on_selection(self) -> None:
        account_id = self.account_at(self.currentRow())
        if account_id:
            self.account_chosen.emit(account_id)

    def open_row(self, row: int, _column: int = 0) -> None:
        account_id = self.account_at(row)
        if account_id:
            self.account_opened.emit(account_id)

    # -- 그리기 ------------------------------------------------------------
    def render_accounts(self, home, accounts) -> None:
        """`accounts` 만 그린다 (차례 그대로 - 같은 스토리지 계정은 한데 모은다)."""

        self._home = home
        latest, measured = home.samples, home.measured
        layout = home_summary.storage_rows(accounts, latest, measured)
        self.setRowCount(len(layout))
        # 행 수가 줄어든 경우 이전 행의 색이 남지 않도록 매번 비운다.
        self._row_tints.clear()
        self._drawn_measured = measured
        self._drawn_chips = {}
        for row, (account, members) in enumerate(layout):
            # 칸 위젯은 줄을 다시 쓸 때 남는다 - 스토리지 줄이 생기고 없어지며 같은 행이
            # 다른 종류의 줄이 되므로, 이 줄이 다시 세울 칸의 위젯은 먼저 걷는다.
            for column in (COL_BYTE, COL_TREND, COL_TIME):
                if self.cellWidget(row, column) is not None:
                    self.removeCellWidget(row, column)
            if account is None:
                self._fill_storage_row(row, members)
                continue
            sample = latest.get(account.account_id)
            self._fill_name(row, account, sample, inside=bool(members) and sample is not None)
            if sample is None:
                self._fill_empty_row(row, account)
            elif members:
                # 스토리지 줄 아래의 계정 - 스토리지의 숫자는 위 줄이 한 번 말한다.
                self._fill_member_row(row, account, sample, measured.get(account.account_id))
            else:
                self._fill_account_row(row, account, sample)
        self._widths = None
        self.fit_columns()

    def show_overview(self, overview) -> bool:
        """상세 스캔 현황이 새로 왔다. 바뀐 '상세 스캔' 칸만 다시 만든다.

        스토리지 줄 아래 계정의 크기는 현황에서 온다 - 그 크기가 바뀌었으면 줄의 차례도 바뀔 수 있어 거짓을 준다
        (표를 다시 세워 달라). 예전에는 현황이 올 때마다(스캔 중 5초마다) 표 전체를 칸 위젯까지 다시 만들었다
        (계정 100개면 화면 스레드에서 0.1초 넘게, 실기는 더)."""

        if self._home is None:
            return True
        self._home = self._home._replace(overview=overview)
        if (self._home.samples and self._home.measured != self._drawn_measured
                and priority.storage_groups(list(self._home.samples.values()))):
            return False
        for row in range(self.rowCount()):
            account_id = self.account_at(row)
            if account_id and self._chip_key(account_id) != self._drawn_chips.get(account_id):
                self.setCellWidget(row, COL_SCAN, self.scan_cell(account_id))
                self._widths = None
        if self._widths is None:
            self.fit_columns()
        return True

    def _fill_name(self, row: int, account, sample, inside: bool) -> None:
        # 스토리지 줄 아래의 계정은 한 단 들여 쓴다.
        item = QTableWidgetItem("    " + account.name if inside else account.name)
        # 정렬을 켜면 행 번호가 설정 순서와 달라진다. 행에서 계정을 찾을 때는
        # 반드시 이 id를 쓴다 (이름은 겹칠 수 있어 식별자가 못 된다).
        item.setData(Qt.UserRole, account.account_id)
        # 경로 열을 뺀 대신 경로·파일시스템·마운트 지점을 여기 붙인다.
        # 전체는 계정 상세 창에 그대로 있다.
        item.setToolTip(formatting.path_tooltip(account, sample))
        self.setItem(row, COL_NAME, item)
        # 성격은 수집 결과와 무관하므로 표본이 없어도 항상 채운다.
        kind = QTableWidgetItem(i18n.t(f"account.kind.{account.kind}"))
        kind.setToolTip(i18n.t("accounts.kind_hint"))
        self.setItem(row, COL_KIND, kind)

    def _fill_empty_row(self, row: int, account) -> None:
        """아직 한 번도 수집하지 않은 계정."""

        for column in (COL_SIZE, COL_FORECAST):
            self._set_value(row, column, i18n.t("common.none"))
        self.setCellWidget(row, COL_BYTE, widgets.UsageBar(None, tiers.UNKNOWN))
        self.setCellWidget(row, COL_TREND, self._spark(account.account_id))
        self.setCellWidget(row, COL_SCAN, self.scan_cell(account.account_id))
        # "아직 수집 전"은 '-' 로 두면 고장으로 읽힌다.
        self.setItem(row, COL_TIME, QTableWidgetItem(i18n.t("dashboard.not_collected")))

    def _fill_account_row(self, row: int, account, sample) -> None:
        # 등급 배지 열을 뺀 대신 등급 글자를 막대 툴팁에 붙인다 - 색만으로는
        # 경계값이 어느 쪽인지 말해 주지 못한다.
        self._fill_usage(row, account.account_id, sample,
                         bar_tip=tiers.display_text(sample.overall_tier, sample.byte_pct)
                         + "\n" + formatting.size_tooltip(sample))
        self.setCellWidget(row, COL_SCAN, self.scan_cell(account.account_id))
        self._fill_time_cell(row, account, sample)
        # 주의 이상인 행만 옅게 칠한다. 정상까지 칠하면 색이 배경 소음이
        # 되어 정작 문제 있는 행이 묻힌다.
        self._tint_row(row, sample.overall_tier if sample.ok else tiers.UNKNOWN)

    def _fill_usage(self, row: int, account_id: str, sample, bar_tip: str) -> None:
        """사용량 · 사용률 · 추세 · FULL 예상 - 계정 줄과 스토리지 줄이 같이 쓴다."""

        # 퍼센트 왼쪽에 실제 크기를 둔다. "95%"만으로는 남은 것이 5GB인지
        # 5TB인지 알 수 없어 급한 정도를 판단할 수 없다.
        self._set_value(row, COL_SIZE, formatting.format_size_pair(sample.used_kb, sample.total_kb),
                        formatting.size_tooltip(sample))
        bar = widgets.UsageBar(sample.byte_pct, sample.overall_tier, show_tier=True)
        bar.setToolTip(bar_tip)
        self.setCellWidget(row, COL_BYTE, bar)
        self.setCellWidget(row, COL_TREND, self._spark(account_id, sample.overall_tier))
        forecast = self._home.forecasts.get(account_id)
        cell = self._set_value(
            row, COL_FORECAST, formatting.format_forecast_cell(forecast),
            formatting.format_forecast_tooltip(
                forecast, self._home.config.settings.full_prediction_window_hours))
        # 예측이 하나도 서지 않았으면 (`늘지 않음`, `표본 부족`) 흐리게, 임박했으면 등급 색으로.
        if not formatting.forecast_has_estimate(forecast):
            cell.setForeground(QColor(theme.TEXT_FAINT))
        elif forecast.imminent.ok:
            imminent = forecast_notify.forecast_tier(forecast.imminent.hours_to_full, self._home.config.settings)
            if imminent is not None:
                cell.setForeground(QColor(theme.tier_text(imminent)))

    def _fill_storage_row(self, row: int, members) -> None:
        """스토리지 줄 - 마운트 지점과 계정 수, 사용량·사용률·추세·FULL 예상 (한 번만)."""

        sample = self._home.samples[members[0].account_id]
        name = QTableWidgetItem(i18n.t(
            "home.storage_row", mount=sample.mount_point or sample.filesystem, count=len(members),
        ))
        font = name.font()
        font.setBold(True)
        name.setFont(font)
        name.setToolTip("\n".join(
            [f"{sample.filesystem} · {sample.mount_point}"] + [member.name for member in members]
        ))
        self.setItem(row, COL_NAME, name)
        self.setItem(row, COL_KIND, QTableWidgetItem(""))
        self._fill_usage(row, members[0].account_id, sample,
                         bar_tip=tiers.display_text(sample.overall_tier, sample.byte_pct))
        if self.cellWidget(row, COL_SCAN) is not None:
            self.removeCellWidget(row, COL_SCAN)
        for column in (COL_SCAN, COL_TIME):
            self.setItem(row, column, QTableWidgetItem(""))
        self._tint_row(row, sample.overall_tier)

    def _fill_member_row(self, row: int, account, sample, measured_kb) -> None:
        """스토리지 줄 아래의 계정 - 상세 스캔이 잰 그 계정의 크기와 스토리지 안 비중.

        스토리지의 사용률·추세·FULL 예상은 위 줄이 한 번 말한다. 계정 줄에 같은 96% 를
        되풀이하면 "이 계정이 96%" 로 읽힌다."""

        used = sample.used_kb or 0
        if measured_kb and used:
            share = measured_kb / used
            # 비중은 옆 막대가 말한다 - 크기 칸에는 크기만.
            self._set_value(row, COL_SIZE, formatting.format_kb(measured_kb),
                            i18n.t("home.account_share_tip", pct=f"{share * 100:.0f}"))
            self.setCellWidget(row, COL_BYTE, MiniBar(
                min(1.0, share), theme.ACCENT, f"{share * 100:.0f}%"))
        else:
            self._set_value(row, COL_SIZE, i18n.t("common.none"), i18n.t("home.account_share_unknown"))
            self.setItem(row, COL_BYTE, QTableWidgetItem(""))
        self.setItem(row, COL_TREND, QTableWidgetItem(""))
        self.setItem(row, COL_FORECAST, QTableWidgetItem(""))
        self.setCellWidget(row, COL_SCAN, self.scan_cell(account.account_id))
        self._fill_time_cell(row, account, sample)

    def _set_value(self, row: int, column: int, text: str, tip: str = "") -> QTableWidgetItem:
        """값 한 칸 - 숫자 열은 오른쪽, 값이 없다는 글은 흐리게.

        실제 값과 같은 색으로 두면 눈이 먼저 가는 곳이 흐려진다 - 대부분의 행이 `확인불가`인
        환경(inode 미지원 파일시스템)에서 특히 그렇다."""

        item = QTableWidgetItem(text)
        if column in NUMERIC_COLUMNS:
            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if text in (i18n.t("common.none"), i18n.t("common.unknown_value")):
            item.setForeground(QColor(theme.TEXT_FAINT))
        item.setToolTip(tip)
        self.setItem(row, column, item)
        return item

    def _fill_time_cell(self, row: int, account, sample) -> None:
        """'최근 수집' 칸 - 계정 줄과 스토리지 아래 계정 줄이 같이 쓴다."""

        # 절대 시각보다 "얼마나 오래됐나"가 판단에 직접 쓰인다. 원본
        # 타임스탬프는 툴팁에 남긴다.
        #
        # 나이는 **지금** 센다 - 판정(`freshness`)이 들고 있는 나이는 판정한 때의 것이다.
        # 예전에는 그것을 그대로 써서, 새로고침으로 df 를 방금 읽어도 칸은 창을 열 때의
        # '14분 전' 이었다 (`freshness.shown_age`).
        status_info = self._home.freshness.get(account.account_id)
        stored_at = getattr(status_info, "latest_at", None)
        age = freshness.shown_age(stored_at, sample.collected_at)
        text = (freshness.format_age(age) if age is not None
                else formatting.local_minute_text(sample.collected_at))
        time_item = QTableWidgetItem(text)
        tip = formatting.local_datetime_text(sample.collected_at)
        stored_age = freshness.shown_age(stored_at, None)
        if age is not None and stored_age is not None and stored_age - age >= 60:
            # 화면 값은 방금 df 로 읽은 것이고 남긴 표본은 그보다 옛것이다 (남이 수집 중이거나 보기 전용).
            tip += "\n" + i18n.t("dashboard.time_live_tip", stored=freshness.format_age(stored_age))
        stale = status_info is not None and status_info.status in (
            freshness.STATUS_STALE, freshness.STATUS_NEVER)
        # 시각은 늘 보통 색이다 (점검 10) - 늦음·실패는 그 뒤 알약으로 따로. 예전에는 시각
        # 글자를 주황으로 칠했고, 실패하면 '수집 실패' 가 시각 자리를 차지했다.
        # 수집 실패는 열을 따로 두지 않고 여기서 말한다. 실패하면 숫자가 낡은 것이므로,
        # 사람이 보는 곳은 결국 "언제 잰 값인가" 다.
        chip = ""
        if not sample.ok:
            chip = i18n.t("dashboard.collect_error_short")
            tip = i18n.t("dashboard.collect_failed", message=sample.error_message) + "\n" + tip
        elif stale:
            chip = i18n.t("home.df.late")
        time_item.setToolTip(tip)
        self.setItem(row, COL_TIME, time_item)
        # 지난 24시간을 한 시간 한 칸으로 (`visuals.CollectStrip`). 예전에는 24시간 중
        # 26% 만 모였을 때 '방금' 을 주황으로 칠했다 - 방금 모았다면서 경고 색이라
        # 무슨 뜻인지 읽히지 않았다. 빈 시간은 빈 칸으로 보인다. 실패한 표본은 칸 없이
        # 시각과 알약만 둔다 (그쪽이 할 말이 크다).
        hourly = status_info.hourly if (sample.ok and status_info is not None) else None
        if hourly or chip:
            if hourly:
                tip = i18n.t(
                    "freshness.strip_tip", hours=self._home.config.settings.freshness_window_hours,
                    coverage=int(status_info.coverage_pct or 0),
                ) + "\n" + tip
            strip = CollectStrip(hourly or [], text, alert=bool(chip), tooltip=tip, chip=chip)
            time_item.setText("")
            self.setCellWidget(row, COL_TIME, strip)

    def _tint_row(self, row: int, tier: str) -> None:
        """행 배경 색을 기록한다 (실제로 칠하는 것은 델리게이트).

        정상/확인불가는 칠하지 않는다 - 계정 대부분이 정상인 것이 보통이라
        전부 칠하면 색이 배경 소음이 되어 문제 있는 행이 오히려 묻힌다."""

        background = theme.row_tint(tier)
        if background is None:
            self._row_tints.pop(row, None)
        else:
            self._row_tints[row] = background

    def _spark(self, account_id: str, tier: str = tiers.UNKNOWN) -> Sparkline:
        """표 칸에 들어갈 작은 추세선.

        이력이 없으면 빈 것을 준다 - 칸을 비워 두면 열이 들쭉날쭉해 보이고,
        "이 계정만 뭔가 잘못됐나" 로 읽힌다."""

        spark = Sparkline()
        spark.set_series(self._home.trends.get(account_id), tier)
        return spark

    def _chip_key(self, account_id: str):
        """그 계정의 '상세 스캔' 칸에 들어갈 것 `(글, 종류, 옆 글)` - 없으면 None."""

        overview = self._home.overview
        if overview is None:
            return None
        item = next((entry for entry in overview.accounts if entry.account_id == account_id), None)
        if item is None:
            return None
        text, kind, note = scan_overview.home_chip(item, overview)
        return text, kind, note, item.done_dirs, item.total_dirs, item.estimated_total

    @staticmethod
    def _gap(box) -> None:
        box.addSpacerItem(QSpacerItem(8, 0, QSizePolicy.Maximum, QSizePolicy.Minimum))

    def scan_cell(self, account_id: str) -> QWidget:
        """'상세 스캔' 칸 - 알약(어디쯤인가)과 옆 글(오늘 밤 몇 번째 등).

        알약은 줄지 않는다 - 옆 글이 길면 옆 글을 '…' 로 줄인다 (예전에는 알약이 눌려
        '하는 중 950/1000' 이 '= 중 950/10(' 로 잘렸다)."""

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        box = QHBoxLayout(container)
        box.setContentsMargins(4, 8, 2, 8)
        box.setSpacing(0)   # 틈은 `_gap` 으로 - 좁으면 틈부터 없어진다
        key = self._chip_key(account_id)
        self._drawn_chips[account_id] = key
        if key is None:
            dash = QLabel(i18n.t("common.none"))
            dash.setObjectName("muted")
            box.addWidget(dash)
            box.addStretch(1)
        else:
            text, kind, note, done, total, estimated = key
            chip = Chip(text, kind)
            chip.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            box.addWidget(chip)
            if note:
                # 옆 글은 자리가 있으면 다 보이고(남는 폭은 아래 막대), 모자라면 먼저 줄어든다.
                label = widgets.ElidedLabel(note, natural_max=SCAN_NOTE_MAX, whole=True)
                label.setObjectName("caption")
                self._gap(box)
                box.addWidget(label)
            # 이번 바퀴 진행 - 넓은 화면에서 칸이 비지 않게. 좁으면 줄어 사라진다.
            self._gap(box)
            box.addWidget(ProgressLine(
                done / total if total else 0.0,
                theme.ACCENT if done < total else theme.TEXT_FAINT,
                i18n.t("home.scan_line_tip", done=f"{done:,}", total=f"{total:,}",
                       estimated=i18n.t("home.scan_line_estimated") if estimated else ""),
            ), 1)
        return container


class AccountList(QWidget):
    """계정 표 한 벌 - 제목과 안내, 모두/손볼 것, 읽는 중 막대, 표."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._home: Optional[home_summary.Home] = None
        self._attention = 0
        self._filter_text = ""
        self._view = VIEW_ALL
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.title = QLabel()
        self.title.setObjectName("sectionTitle")
        head.addWidget(self.title)
        self.hint = widgets.ElidedLabel()
        self.hint.setObjectName("caption")
        head.addWidget(self.hint, 1)
        # 모두 / 손볼 것 - 계정이 많으면 급한 몇 줄이 정상 줄 사이에 묻힌다 (시안 v2).
        self.view = shell.Segmented([(VIEW_ALL, ""), (VIEW_ATTENTION, "")])
        self.view.chosen.connect(self.set_view)
        head.addWidget(self.view, 0, Qt.AlignVCenter)
        box.addLayout(head)

        # 데이터를 읽는 동안의 진행. 실기(NFS)에서 창은 바로 떴지만 홈 데이터가
        # 보이기까지 15초쯤 걸렸고, 그동안 아무 표시가 없어 멈춘 줄 알았다.
        self.loading_row = QWidget()
        loading_box = QHBoxLayout(self.loading_row)
        loading_box.setContentsMargins(0, 0, 0, 0)
        loading_box.setSpacing(10)
        self.loading_label = QLabel()
        self.loading_label.setObjectName("caption")
        self.loading_bar = QProgressBar()
        self.loading_bar.setTextVisible(False)
        self.loading_bar.setFixedHeight(6)
        loading_box.addWidget(self.loading_label)
        loading_box.addWidget(self.loading_bar, 1)
        self.loading_row.setVisible(False)
        box.addWidget(self.loading_row)

        self.table = AccountTable()
        self.table.sorted_by.connect(self.redraw)
        box.addWidget(self.table, 1)
        # 계정이 하나도 없을 때 표 자리에 - 무엇을 하면 되는지와 단추.
        self.empty = EmptyState("users", shell.HOME)
        self.empty.setVisible(False)
        box.addWidget(self.empty, 1)

        # 찾기 - 계정이 많으면 글자마다 표를 다시 만들지 않고 잠깐 멈췄을 때 한 번.
        self.filter_timer = QTimer(self)
        self.filter_timer.setSingleShot(True)
        self.filter_timer.setInterval(FILTER_DELAY_MS)
        self.filter_timer.timeout.connect(self.redraw)

    def retranslate(self) -> None:
        self.title.setText(i18n.t("dashboard.list_title"))
        self.hint.setText(i18n.t("dashboard.list_hint"))
        self.view.setToolTip(i18n.t("home.view.tip"))
        self.table.retranslate()

    def show_counts(self, accounts: int, attention: int) -> None:
        self.view.set_text(VIEW_ALL, i18n.t("home.view.all", count=accounts))
        self.view.set_text(VIEW_ATTENTION, i18n.t("home.view.attention", count=attention))

    # -- 읽는 중 -------------------------------------------------------------
    def show_loading(self, step: str = "", index: int = 0, total: int = 0) -> None:
        """단계가 오기 전에는 '읽고 있다' 만 보여 준다 (막대가 흐른다)."""

        self.loading_bar.setRange(0, total)
        if step:
            self.loading_bar.setValue(index - 1)
            self.loading_label.setText(i18n.t("dashboard.loading", step=step, index=index, total=total))
        else:
            self.loading_label.setText(i18n.t("dashboard.loading_start"))
        self.loading_row.setVisible(True)

    def hide_loading(self) -> None:
        self.loading_row.setVisible(False)

    # -- 거르기 --------------------------------------------------------------
    def set_filter(self, text: str) -> None:
        self._filter_text = (text or "").strip().lower()
        # 줄이 적으면 바로 (금방 끝난다). 많으면 칸 위젯 수백 개를 글자마다 다시 만들어
        # 치는 동안 칸이 굳는다 - 멈춘 뒤 한 번만.
        if self.table.rowCount() <= FILTER_IMMEDIATE_ROWS:
            self.filter_timer.stop()
            self.redraw()
        else:
            self.filter_timer.start()

    def set_view(self, key: str) -> None:
        """표에 모두 / 손볼 것만 (표 머리의 고르기, '손볼 계정' 타일)."""

        self.view.set_current(key)
        if key == self._view:
            return
        self._view = key
        self.redraw()

    def _visible(self, accounts, latest) -> list:
        """'손볼 것' 이면 주의 이상인 계정만, 찾기 칸에 친 글자가 이름이나 경로에 든 계정만."""

        if self._view == VIEW_ATTENTION:
            accounts = [account for account in accounts
                        if home_summary.needs_attention(latest.get(account.account_id))]
        if not self._filter_text:
            return accounts
        needle = self._filter_text
        return [
            account for account in accounts
            if needle in account.name.lower() or needle in account.path.lower()
        ]

    # -- 그리기 --------------------------------------------------------------
    def show_home(self, home) -> None:
        self._home = home
        self.redraw()

    def redraw(self) -> None:
        """손에 든 것으로 다시 그린다 (차례 · 거르기만 바뀌었다)."""

        if self._home is None:
            return
        latest = self._home.samples
        nobody = not self._home.config.accounts
        for part in (self.table, self.hint, self.view):
            part.setVisible(not nobody)
        self.empty.setVisible(nobody)
        every = self.table.sorted_accounts(self._home.config.accounts, latest)
        accounts = self._visible(every, latest)
        # 거른 상태를 말해 준다. 안 그러면 "계정이 사라졌다" 로 읽힌다.
        if self._view == VIEW_ATTENTION and not self._filter_text and not accounts:
            hint = i18n.t("home.view.none")
        elif self._filter_text or self._view == VIEW_ATTENTION:
            hint = i18n.t("dashboard.list_filtered", shown=len(accounts), total=len(every))
        else:
            hint = i18n.t("dashboard.list_hint")
        self.hint.setText(hint)
        self.table.render_accounts(self._home, accounts)

    def show_overview(self, overview) -> None:
        if self._home is not None:
            self._home = self._home._replace(overview=overview)
        if not self.table.show_overview(overview):
            self.redraw()
