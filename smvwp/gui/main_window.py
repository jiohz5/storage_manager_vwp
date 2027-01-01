"""메인 창 - 홈(현황) / 상세 스캔 두 탭.

DESIGN.md 2부 6절은 "대시보드 단일 화면(탭 없음)"으로 결정했었다. 실제로 써
보니 **상세 스캔 영역이 세로 공간을 너무 많이 가져가** 매일 보는 현황이 가끔
보는 스캔에 밀렸다. 스플리터로 비율을 조절하게 해 봤지만 그건 "매번 사용자가
정리해야 한다"는 뜻이라 근본 해결이 아니었다. 그래서 탭 둘로 나눴다 (3부
"화면 구조 - 단일 화면에서 탭 둘로" 참고).

유지되는 것:
- "한눈 요약 우선": 홈 최상단에 타일 넷(가장 찬 곳, 손볼 계정, 상세 스캔 한 바퀴,
  끝 예상) - 2026-11 개편 전에는 히어로 하나였다 (`_build_ui` 참고).
- 계정 등록/설정·보고서·검색은 여전히 다이얼로그다 (탭을 더 늘리지 않는다).

모든 표시 문자열은 `i18n.t`를 거친다. 언어를 바꾸면 `retranslate()`가 정적
문자열을, 이어지는 갱신이 동적 문자열을 다시 그린다 - 앱을 다시 시작할 필요가
없다.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from ..qt import sip
from ..qt.QtCore import QEvent, Qt, QTimer, pyqtSignal
from ..qt.QtGui import QColor, QKeySequence
from ..qt.QtWidgets import (
    QAction,
    QActionGroup,
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QShortcut,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from .. import config as config_module
from .. import formatting
from .. import action_guide
from .. import priority
from .. import scope
from .. import usage_log
from .. import (
    dashboard,
    feedback,
    scan_overview,
    scan_window,
    forecast_notify,
    freshness,
    i18n,
    store,
    tiers,
)
from ..scheduler import CollectorScheduler, DashboardWorker, ThreadWorker
from . import stall_watch
from . import dialogs, icons, shell, theme, widgets
from .overview_widgets import Chip, LaneChart, LaneSpan, MiniBar, ProgressLine, SegmentBar
from .visuals import ActionDelegate, ChangeList, CollectStrip
from .scan_tab import ScanTab
from .page_parts import TAB_KEYS as SCAN_PAGE_KEYS
from .page_parts import TAB_GROWTH as SCAN_TAB_GROWTH
from .page_parts import TAB_RUNS as SCAN_TAB_RUNS
from .page_parts import TAB_UNREAD as SCAN_TAB_UNREAD
from .account_dialog import AccountDialog
from .first_run import FirstRunDialog
from .reports_dialog import ReportsDialog

logger = logging.getLogger(__name__)

# 홈 오른쪽 칸('무엇부터 할까', '오늘 밤 상세 스캔')의 폭. 남는 가로는 계정 표가 쓴다.
RIGHT_COLUMN_WIDTH = 400

# '오늘 밤 상세 스캔' 은 적어도 이만큼의 계정 줄을 보인다 - 넘치는 줄은 카드 안에서 스크롤.
# 이만큼도 안 들어가는 낮은 창이면 '용량 변화' 카드를 먼저 접는다.
TONIGHT_MIN_ROWS = 4

# 처음 여는 창 크기. 옆 메뉴(252)와 오른쪽 칸(400)을 빼고도 계정 표 여덟 열이 가로
# 스크롤 없이 들어가는 폭이다 (1,200 에서는 표가 750 폭이라 옆으로 밀렸다). 화면이
# 그보다 작으면 화면에 맞춘다 - 실기 화면은 세로 1,080 이 최대다.
DEFAULT_SIZE = (1840, 960)
# 옆 메뉴를 뺀 오른쪽이 예전 최소 폭(960)이 되게.
MINIMUM_SIZE = (960 + shell.SIDEBAR_WIDTH, 700)


def default_size(screen) -> tuple:
    """`screen` 의 쓸 수 있는 영역 안에 드는 처음 창 크기 (가장자리 40 은 남긴다)."""

    width, height = DEFAULT_SIZE
    if screen is None:
        return DEFAULT_SIZE
    available = screen.availableGeometry()
    return (
        max(MINIMUM_SIZE[0], min(width, available.width() - 40)),
        max(MINIMUM_SIZE[1], min(height, available.height() - 40)),
    )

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

# 이 표는 **훑어보는 목록**이다.
#
# 예전에는 열이 열둘이라 폭이 1,400px 필요했고, 창이 1,200 이면 그것만으로
# 가로 스크롤이 났다. 홈을 두 칸으로 나눈 뒤로는 표가 쓸 수 있는 폭이 더
# 줄어 더 심해졌다.
#
# 그래서 "어느 계정을 지금 봐야 하나"에 답하는 것만 남겼다. 나머지(경로,
# inode, quota, 수집 상태, 등급 글자)는 **계정을 두 번 누르면 열리는 상세
# 창**에 전부 있다 - 그것들은 한 계정을 정한 다음에 보는 값이다.

# `파일시스템` 열은 뺐다. 값이 거의 항상 같아서(계정 대부분이 같은 파일시스템에
# 있다) 열 하나를 통째로 쓰면서 정보는 거의 주지 않았다. 대신 경로 툴팁에
# 넣는다 - 필요한 순간(어느 파일시스템인지 확인할 때)에만 보면 되는 값이다.

# 찾기 칸: 줄이 이보다 많으면 글자마다가 아니라 멈춘 뒤 한 번 다시 그린다.
# df 가 끝난 계정을 모아 그리는 간격 (ms). 사람 눈에는 바로이고, 몰려 와도 한 번 그린다.
MEASURED_DRAW_MS = 150
FILTER_IMMEDIATE_ROWS = 40
FILTER_DELAY_MS = 200
# 홈 표: '상세 스캔' 칸은 알약 + 옆 글이 들어갈 만큼은 늘 갖고 남는 폭을 다 받는다.
# FULL 예상은 글만큼, 이 범위 안에서.
SCAN_COLUMN_MIN = 210
# '상세 스캔' 칸의 옆 글이 먼저 받는 폭의 상한 (그 뒤는 진행 막대).
SCAN_NOTE_MAX = 200
FORECAST_COLUMN_MIN = 72
FORECAST_COLUMN_WANT = 130
FORECAST_COLUMN_MAX = 240
# 홈 타일의 '지금 재는 곳' 글 길이.
SCAN_PATH_CHARS = 60



def is_writable(data_dir: Path) -> bool:
    """이 사람이 데이터 폴더에 쓸 수 있나 (`os.access` 한 번). 폴더가 아직 없으면 그 위를 본다."""

    path = Path(data_dir)
    while not path.exists() and path != path.parent:
        path = path.parent
    return os.access(str(path), os.W_OK)

# 홈 표 보기 - 모두 / 손볼 것 (주의 이상).
VIEW_ALL, VIEW_ATTENTION = "all", "attention"
NEWLINE = chr(10)


def needs_attention(sample) -> bool:
    """손볼 계정 - 수집이 됐고 주의 이상. '손볼 계정' 타일의 수와 표 '손볼 것' 이 같은 기준."""

    return sample is not None and bool(getattr(sample, "ok", True)) and tiers.is_at_least(
        sample.overall_tier, tiers.WARN)


class _Tile(QFrame):
    """홈 맨 위의 타일 하나 - 이름, 큰 값, 그 옆 한마디, 막대나 알약, 설명 한두 줄.

    값을 먼저 세우고 설명은 작게 둔다. 표를 읽고 스스로 요약을 만들게 하는 대신
    답을 먼저 보여 주기 위한 자리다 (`widgets.StatCard` 와 같은 생각, 칸이 더 많다).
    `link` 면 눌러서 다른 쪽으로 간다 - 손 모양 커서와 테두리로 알린다.

    타일마다 색이 하나 있다 (2026-12 시안): 오른쪽 위에서 그 색이 옅게 번지고 (`set_hue`,
    QSS `[hue=...]`), 이름 오른쪽에 같은 색 아이콘 칸. 손볼 계정은 가장 급한 등급의 색이다.
    `aside` 는 오른쪽에 세우는 그림 (가장 찬 곳의 반원 계기판) - 그때는 아이콘 칸을 안 둔다."""

    clicked = pyqtSignal()

    def __init__(self, link: bool = False, icon: str = "", color: str = "",
                 aside: Optional[QWidget] = None, parent=None):
        super().__init__(parent)
        self._link = link
        self._icon = icon
        self.setObjectName("tileLink" if link else "card")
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
        head = QHBoxLayout()
        head.setSpacing(8)
        self.caption = QLabel()
        self.caption.setObjectName("statLabel")
        head.addWidget(self.caption, 1)
        self.icon_tile = shell.IconTile(icon, color or shell.HOME, 26) if icon else None
        if self.icon_tile is not None:
            head.addWidget(self.icon_tile, 0, Qt.AlignTop)
        box.addLayout(head)
        top = QHBoxLayout()
        top.setSpacing(10)
        # 바뀌면 잠깐 세어 간다 - 새로고침이 먹었다는 것이 숫자에서 보인다.
        self.value = widgets.CountingLabel("-")
        self.value.setObjectName("display")
        top.addWidget(self.value, 0, Qt.AlignBottom)
        self.side = QLabel()
        self.side.setObjectName("muted")
        self.side.setVisible(False)   # 쓰는 타일만 켠다 (빈 칸 몫 간격이 생기지 않게)
        top.addWidget(self.side, 0, Qt.AlignBottom)
        self.chips = QHBoxLayout()
        self.chips.setSpacing(6)
        top.addLayout(self.chips)
        top.addStretch(1)
        box.addLayout(top)
        self.bar = SegmentBar(8)
        self.bar.setVisible(False)
        box.addWidget(self.bar)
        self.detail = QLabel()
        self.detail.setObjectName("caption")
        self.detail.setWordWrap(True)
        box.addWidget(self.detail)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setVisible(False)
        box.addWidget(self.note)
        box.addStretch(1)
        self.set_hue(color)

    def set_hue(self, name: str) -> None:
        """물들 색 - 구역 이름(`home`, `scan`)이나 등급 알약 이름(`tier_alert`). 빈 글이면 물들지 않는다."""

        if self.property("hue") != name:
            self.setProperty("hue", name)
            self.style().unpolish(self)
            self.style().polish(self)
        if self.icon_tile is not None and name:
            self.icon_tile.set_icon(self._icon, name)

    def set_chips(self, chips) -> None:
        """`[(글, 알약 종류), ...]` - 지난 것은 지운다."""

        widgets.clear_layout(self.chips)
        for text, kind in chips:
            self.chips.addWidget(Chip(text, kind))

    def set_note(self, text: str, color: str = "") -> None:
        self.note.setText(text)
        self.note.setStyleSheet(
            f"font-weight: {theme.WEIGHT_BOLD}; color: {color or theme.TEXT_MUTED};"
            f" font-size: {theme.FONT_CAPTION + 1}px;"
        )
        self.note.setVisible(bool(text))

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        if self._link and event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


def evaluate_freshness(data_dir: Path, config) -> Dict[str, object]:
    """계정별 수집 신선도 `{계정id: 판정}` (읽기 전용). 꺼져 있으면 빈 dict."""

    if not config.settings.freshness_enabled:
        return {}
    return {item.account_id: item for item in freshness.evaluate_all(data_dir, config)}


class _FreshnessReader(ThreadWorker):
    """수집 신선도를 작업 스레드에서 판정한다.

    24시간치 표본을 계정마다 훑으므로, 데이터 디렉터리가 NFS 면 화면 스레드에서
    했을 때 창이 그만큼 늦게 떴다. 실패하면 경고가 안 뜰 뿐이다 (작업 스레드가
    로그에 남긴다)."""

    THREAD_NAME = "smvwp-freshness"

    def __init__(self, data_dir: Path, get_config, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._get_config = get_config

    def _work(self):
        return evaluate_freshness(self._data_dir, self._get_config())


class MainWindow(QMainWindow):
    def __init__(self, data_dir: Path, config: config_module.AppConfig,
                 view_only: Optional[bool] = None):
        super().__init__()
        self._data_dir = data_dir
        self._config = config
        # 보기 전용 - 데이터 폴더에 쓸 수 없는 사람(또는 `gui --view-only`). 수집과 상세
        # 스캔을 시작하지 않고, 수집기·야간 스캔이 써 둔 결과 파일을 읽기만 한다. 예전에는
        # 그런 사람의 창도 15분마다 수집을 시도했다가 권한 오류로 실패했다.
        self._view_only = (not is_writable(data_dir)) if view_only is None else bool(view_only)
        self._latest_samples: Dict[str, store.SampleRecord] = {}
        self._forecasts: Dict[str, object] = {}
        self._freshness: Dict[str, object] = {}
        self._trends: Dict[str, object] = {}
        i18n.set_language(config.settings.language)

        # 최소 크기를 함께 못박아, 창을 줄였을 때 표가 한 줄도 안 보이는 상태로
        # 무너지지 않게 한다. 그보다 좁으면 표가 옆으로 밀린다 (안 보이는 것보다 낫다).
        self.resize(*default_size(QApplication.primaryScreen()))
        self.setMinimumSize(*MINIMUM_SIZE)
        # 야간 상세 스캔.
        #
        # 두 갈래로 돌 수 있다. cron(`setup_cron.csh`)이 22:00에 띄우거나,
        # 이 창이 시간창을 지켜 스스로 시작하거나(`gui_auto_nightly_scan`).
        # 둘 다 켜 두어도 안전하다 - `scan_lock`이 프로세스를 가로질러 하나만
        # 돌게 막는다.
        #
        # 창이 시작한 스캔은 **창을 닫으면 함께 멈춘다**(`closeEvent`).
        #
        # **`_build_ui` 보다 먼저 만든다.** 화면을 짜는 쪽이 이 탭을 탭 띠에
        # 붙이고, `retranslate` 도 곧바로 이 탭에게 자기 문구를 채우라고 한다.
        self._scan_tab = ScanTab(data_dir, lambda: self._config, self)
        # 스캔 탭이 넘겨 준 상세 스캔 현황과 "지금 도는가" (홈 타일·오늘 밤 카드가 쓴다).
        self._overview = None
        # 홈 표에 지금 그려진 '상세 스캔' 칸(계정 -> 알약 열쇠)과 스토리지 줄 아래 계정 크기.
        # 현황은 30초마다(스캔이 돌면 5초마다) 오는데, 바뀐 칸만 다시 만든다.
        self._drawn_chips: Dict[str, object] = {}
        self._drawn_measured: Optional[dict] = None
        # 찾기 칸 - 계정이 많으면 글자마다 표를 다시 만들지 않고 잠깐 멈췄을 때 한 번.
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(FILTER_DELAY_MS)
        self._filter_timer.timeout.connect(lambda: self._render_table(self._latest_samples))
        self._scan_banner = None

        self._build_ui()

        # 신호는 화면을 짠 **뒤에** 잇는다 - 상태 줄 위젯이 `_build_ui` 안에서
        # 만들어지기 때문이다.
        self._scan_tab.status_message.connect(self.status_bar_label.setText)
        self._scan_tab.paths_rechecked.connect(self.status_bar_label.setText)
        if self._view_only:
            self._scan_tab.set_view_only(True)
            self.status_bar_label.setText(self._view_only_text())
        self._show_mode()
        self._scan_tab.banner_changed.connect(self._update_home_scan_banner)
        self._scan_tab.overview_changed.connect(self._on_overview_changed)
        self._scan_tab.new_runs_changed.connect(self._show_new_runs)
        self._scan_tab.unread_changed.connect(self._show_unread_count)
        self._scan_tab.page_changed.connect(lambda _index: self._show_page_header())
        self._scan_tab.tree_requested.connect(self._open_tree_page)
        self._scan_tab.speed_saved.connect(self._on_speed_saved)

        self.retranslate()

        # 수집 신선도는 **첫 수집을 돌리기 전에** 판정해야 한다. GUI를 열면
        # 스케줄러가 곧바로 한 번 수집하므로, 그 뒤에 보면 늘 "방금 수집됨"이
        # 되어 "그동안 cron이 안 돌았다"는 사실이 가려진다. 판정은 작업 스레드가
        # 하고(화면 스레드에서 하면 창이 늦게 뜬다), 첫 수집은 그 판정이 끝난 뒤에
        # 시작한다 (`_start_collecting`) - 작업자는 아래 수집기를 만든 뒤에 띄운다.
        self._collecting = False
        # 표본 읽기와 FULL 예측은 **GUI 스레드에서 하지 않는다.** 예측은
        # 계정마다 이력을 다시 훑으므로, 데이터 디렉터리가 NFS 위면 그동안
        # 창이 멈춘다 (스캔 상태 쪽은 이미 같은 이유로 스레드에 있다).
        # 백업 대조는 상세 스캔 탭과 한 기억을 쓴다 - 둘이 같은 대조를 따로 하지 않게.
        self._dashboard_worker = DashboardWorker(
            data_dir, get_config=lambda: self._config, parent=self,
            health_cache=self._scan_tab.health_cache,
        )
        self._dashboard_worker.finished.connect(self._on_dashboard_ready)
        self._dashboard_worker.failed.connect(self._on_dashboard_failed)
        self._dashboard_worker.progress.connect(self._on_dashboard_progress)
        # 홈이 보여 주는 가장 최근 표본 시각, 그리고 홈 읽기가 끝나면 견줄 시각
        # (`_on_collected_elsewhere`).
        self._dashboard_newest: Optional[str] = None
        self._newest_wanted: Optional[str] = None
        self._refresh_table_from_store()

        self._scheduler = CollectorScheduler(
            data_dir,
            get_config=lambda: self._config,
            on_finished=self._on_collection_finished,
            on_failed=self._on_collection_failed,
            on_measured=self._on_account_measured,
        )
        # df 가 끝난 계정을 모아 두었다가 한 번에 그린다 (계정 100개가 0.1초 안에 몰려도
        # 표를 100번 다시 세우지 않게).
        self._measured_count = 0
        self._closed = False
        self._measured_timer = QTimer(self)
        self._measured_timer.setSingleShot(True)
        self._measured_timer.setInterval(MEASURED_DRAW_MS)
        self._measured_timer.timeout.connect(self._draw_measured)
        self._freshness_reader = _FreshnessReader(
            data_dir, get_config=lambda: self._config, parent=self
        )
        self._freshness_reader.finished.connect(self._on_freshness_ready)
        self._freshness_reader.failed.connect(self._on_freshness_failed)
        self._freshness_reader.start()


    def _title(self) -> str:
        """창 제목 - 판, 그리고 보기 전용이면 그것, 계정을 골랐으면 누구 것 몇 개."""

        title = i18n.t("app.title_versioned", version=__version__)
        if scope.is_narrowed(self._config):
            return i18n.t("app.title_scoped", title=title, label=self._config.scope_label,
                          count=len(self._config.accounts))
        if self._view_only:
            return i18n.t("app.title_view_only", title=title)
        return title

    def _show_mode(self) -> None:
        """옆 메뉴 상표 밑 모드 알약 - 관리자 창인가 보기 전용인가, 툴팁은 무엇이 되나."""

        from .. import admin_user

        admins = admin_user.label(admin_user.admins_of(self._config.settings))
        if not self._view_only:
            user = admin_user.current_user() or admins
            self.sidebar.set_mode(i18n.t("shell.mode.admin", user=user), "done",
                                  i18n.t("shell.mode.admin_tip"))
            return
        text = (i18n.t("shell.mode.scoped", label=self._config.scope_label)
                if scope.is_narrowed(self._config) else i18n.t("shell.mode.view_only"))
        self.sidebar.set_mode(text, "soft", self._view_only_text() + "\n"
                              + i18n.t("shell.mode.view_only_tip", admins=admins))

    def _view_only_text(self) -> str:
        if scope.is_narrowed(self._config):
            return i18n.t("dashboard.view_only_scoped", label=self._config.scope_label,
                          count=len(self._config.accounts), total=len(self._config.all_accounts))
        return i18n.t("dashboard.view_only")

    def show_first_run_if_needed(self) -> None:
        """계정이 하나도 없으면 시작 안내를 띄운다.

        생성자가 아니라 별도 메서드로 둔 이유: 창이 화면에 뜨기 전에 모달
        다이얼로그를 띄우면 부모 없는 창처럼 보이고, 테스트에서도 창을 만들 때
        마다 모달이 뜨면 곤란하기 때문. 호출은 `smvwp_cli.py gui`가 `show()` 뒤에 한다."""

        if self._view_only:
            # 보기 전용은 사용 기록을 남기지 않고(`usage_log.set_enabled`), 계정 등록 안내도
            # 띄우지 않는다 - 등록해도 저장하지 못한다.
            return
        # 창을 실제로 띄운 경로에서만 부르는 메서드라(생성자는 시험도 부른다)
        # "사람이 이 도구를 열었다"를 여기서 남긴다. 시험이 창을 만들 때마다
        # 기록이 쌓이면 집계가 사람 것이 아니게 된다.
        usage_log.record_soon(self._data_dir, usage_log.GUI_OPENED)
        # 경로 표처럼 데이터 폴더를 모르는 부품도 남길 수 있게.
        usage_log.use_dir(self._data_dir)

        if self._config.accounts:
            return
        dialog = FirstRunDialog(self._data_dir, self._config, parent=self)
        dialogs.run(dialog)
        if dialog.open_accounts:
            self._open_account_dialog()

    # -- UI 구성 -----------------------------------------------------
    def _build_ui(self) -> None:
        """왼쪽 옆 메뉴, 오른쪽에 화면 머리와 두 쪽(홈 / 상세 스캔).

        ## 옆 메뉴로 (2026-12 시안 '관제실')

        위쪽 한 줄에 여덟 개가 몰려 있었고 (제목·홈/상세 탭·마지막 수집·찾기·보고서·
        계정관리·도구·새로고침), 상세 스캔에 들어가면 탭이 한 겹 더 있었다. 이동과 도구는
        옆 메뉴(`shell.Sidebar`)로 모으고 상세 스캔의 쪽들은 그 하위 메뉴가 된다. 화면 머리
        (`shell.PageHeader`)에는 그 화면의 이름과 거기서 하는 일만 둔다.

        ## 시안대로 (2026-11 개편)

        실기에서 "어디까지 스캔되고 스토리지가 어떤 상황인지 판단이 힘들다" 고 했다.
        홈은 이제 위에서부터 묻는 순서대로 놓는다: 타일 넷(가장 찬 곳, 손볼 계정,
        상세 스캔 한 바퀴, 끝 예상) - 계정 표 - 오른쪽에 무엇부터 할까와 오늘 밤
        상세 스캔. 탭 띠 대신 머리줄의 두 단추로 오가고, 자주 안 쓰는 창들(검색·
        추세·서버 부하·진단·데이터 폴더)은 '도구' 메뉴로 모은다.

        ## 탭 둘은 그대로다

        예전에 한 화면에 세로로 쌓았더니 상세 스캔이 세로를 너무 가져갔다 (DESIGN.md
        2부 6절). 쪽은 여전히 `QTabWidget` 이고 띠만 숨긴다 - 쪽을 찾는 코드
        (`indexOf(self._scan_page)`)가 그대로 돈다.
        """

        self._build_menu()

        central = QWidget()
        frame = QHBoxLayout(central)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)
        self._build_header()
        frame.addWidget(self.sidebar)
        main_area = QWidget()
        main_area.setObjectName("mainArea")
        outer = QVBoxLayout(main_area)
        outer.setContentsMargins(theme.PAD_CARD + 8, 20, theme.PAD_CARD + 8, theme.PAD_CARD)
        outer.setSpacing(theme.GAP_SECTION + 2)
        outer.addWidget(self.page_header)
        self.tabs = QTabWidget()
        self.tabs.tabBar().hide()
        outer.addWidget(self.tabs, 1)
        frame.addWidget(main_area, 1)
        self.setCentralWidget(central)
        # 누른 새로고침이 끝나면 오른쪽 아래에 잠깐 (상태 줄 글자는 눈이 안 간다), 쪽은 짧게 떠오른다.
        self.toast = shell.Toast(main_area)
        self.page_fade = shell.PageFade(self.tabs)
        self._manual_refresh_at = None

        home = QWidget()
        layout = QVBoxLayout(home)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.GAP_SECTION)
        layout.addLayout(self._build_tiles())

        columns = QHBoxLayout()
        columns.setSpacing(theme.GAP_SECTION)
        left = QVBoxLayout()
        left.setSpacing(8)

        list_head = QHBoxLayout()
        list_head.setSpacing(10)
        self.list_title = QLabel()
        self.list_title.setObjectName("sectionTitle")
        list_head.addWidget(self.list_title)
        self.list_hint = QLabel()
        self.list_hint.setObjectName("caption")
        self.list_hint.setWordWrap(True)
        list_head.addWidget(self.list_hint, 1)
        # 모두 / 손볼 것 - 계정이 많으면 급한 몇 줄이 정상 줄 사이에 묻힌다 (시안 v2).
        self._table_view = VIEW_ALL
        self._attention_count = 0
        self.table_view = shell.Segmented([(VIEW_ALL, ""), (VIEW_ATTENTION, "")])
        self.table_view.chosen.connect(self._set_table_view)
        list_head.addWidget(self.table_view, 0, Qt.AlignVCenter)
        left.addLayout(list_head)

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
        left.addWidget(self.loading_row)

        self.table = QTableWidget(0, len(COLUMN_KEYS))
        self.table.setObjectName(theme.TABLE_WITH_WIDGETS)
        self._configure_table_columns()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setAlternatingRowColors(False)  # 등급 색과 겹치면 판독을 방해한다
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setShowGrid(False)
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        # 한 계정에 대한 사실은 네 군데에 흩어져 있다 (사용률·추세·스캔·백업).
        # 두 번 누르면 그 넷을 한 창에 모아 준다.
        self.table.cellDoubleClicked.connect(self._open_account_detail)
        # 목록을 화살표로 훑다가 Enter 로 여는 사람이 있다. 마우스로만 열 수
        # 있으면 계정이 많을수록 손이 많이 간다.
        open_shortcut = QShortcut(QKeySequence(Qt.Key_Return), self.table)
        open_shortcut.setContext(Qt.WidgetShortcut)
        open_shortcut.activated.connect(
            lambda: self._open_account_detail(self.table.currentRow())
        )
        # 계정 표는 **Qt 내장 정렬을 쓰지 않는다.** 사용률 막대와 등급 배지가
        # 칸 위젯이라, Qt가 항목만 옮기고 위젯은 제자리에 두어 행과 위젯이
        # 어긋난다. 대신 정렬 키만 기억해 두고 표를 다시 그린다.
        # **기본은 사용률 내림차순.** 등록 순서로 두면 스무 개 넘는 목록에서
        # 정작 급한 계정이 가운데 어딘가에 있게 된다. 이 화면을 여는 이유가
        # "지금 어디가 급한가" 이므로 그 순서가 기본이어야 한다.
        self._sort_column = COL_BYTE
        self._sort_desc = True
        self._filter_text = ""
        self.table.setMinimumHeight(140)
        left.addWidget(self.table, 1)
        columns.addLayout(left, 1)

        right_column = QWidget()
        self.right_column = right_column
        right_column.installEventFilter(self)
        right_column.setFixedWidth(RIGHT_COLUMN_WIDTH)
        right = QVBoxLayout(right_column)
        self._right_box = right
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(theme.GAP_SECTION)
        right.addWidget(self._build_priority_card(), 1)
        right.addWidget(self._build_changes_card())
        right.addWidget(self._build_tonight_card())
        # 할 일 카드가 접히면 남는 세로는 여기가 받는다 - 아래 카드들이 위로 붙는다.
        right.addStretch(0)
        self._priority_folded = False
        self._priority_seen = False   # 할 일 계산을 한 번이라도 받았나 (전에는 '읽는 중')
        self._fold_priority(True)
        columns.addWidget(right_column)
        layout.addLayout(columns, 1)
        self.tabs.addTab(home, "")

        scan_tab = QWidget()
        scan_layout = QVBoxLayout(scan_tab)
        scan_layout.setContentsMargins(0, 0, 0, 0)
        scan_layout.addWidget(self._scan_tab, 1)
        # 쪽 묶음에 붙는 것은 이 컨테이너다 - `indexOf` 는 이것으로 해야 한다.
        # `self._scan_tab` 으로 물으면 -1 이 나온다 (실제로 그랬다).
        self._scan_page = scan_tab
        self.tabs.addTab(scan_tab, "")
        self.tabs.currentChanged.connect(self._on_page_changed)

        self.status_bar_label = QLabel("")
        self.statusBar().addPermanentWidget(self.status_bar_label)

    def _build_header(self) -> None:
        """옆 메뉴(이동·도구·스캔 상태·어둡게·언어)와 화면 머리의 동작들.

        화면 머리 오른쪽은 쪽마다 다르다 (`_show_page_header`): 홈은 마지막 수집·찾기·
        새로고침, 상세 스캔은 계정 고르기(그 계정을 보는 쪽에서만)와 새로고침."""

        tools = [("load", "pulse"), ("trend", "trend"), ("search", "search"),
                 ("data", "folder"), ("diagnose", "tool"), ("report", "warn")]
        self.sidebar = shell.Sidebar(SCAN_PAGE_KEYS, tools)
        # 오류 보고 - 이 창에서 난 경고·오류(화면 멈춤 포함)가 쌓이면 '진단' 아래 빨간 숫자.
        # 기록은 창을 띄울 때 붙인다 (`smvwp_cli.command_gui` -> `feedback.attach_log`).
        from .report_issue import LogBridge

        self._feedback_log = feedback.attached_log()
        self._log_bridge = LogBridge(self._feedback_log, self)
        self._log_bridge.changed.connect(self._show_report_badge)
        self.sidebar.page_chosen.connect(self._on_sidebar_chosen)
        self.sidebar.tool_chosen.connect(self._open_tool)
        self.sidebar.language_btn.setMenu(self.language_menu)
        # 라이트 / 다크 - 바로 바뀐다 (`_set_dark`). 이 PC 사용자의 env 파일에 남는다.
        self.sidebar.theme_choice.set_mode(theme.mode())
        self.sidebar.theme_choice.mode_chosen.connect(lambda name: self._set_dark(name == theme.DARK))
        # 옆 메뉴 아래 스캔 상태 칸 - 어느 화면에 있든 '진행 보기'·'안전 중지'.
        self.sidebar.status_card.open_progress.connect(self._scan_tab.open_progress)
        self.sidebar.status_card.stop_requested.connect(self._scan_tab.request_stop)

        self.page_header = shell.PageHeader()
        self.page_header.crumb_clicked.connect(self._on_crumb)
        self._counts_text = ""

        # 큰 창 안에 쌓인 쪽 (계정 상세 -> 폴더 펼쳐 보기 ...) - `(쪽, 온 곳)` 차례대로.
        # 예전에는 창 위에 창이 떴다 (2026-12-06 사용자 결정 '한 창 안에서 오가기').
        self._trail: List[tuple] = []
        self.back_btn = QPushButton()
        self.back_btn.setProperty("role", "quiet")
        self.back_btn.setIcon(icons.icon("back", theme.TEXT))
        self.back_btn.clicked.connect(self._go_back)

        # df 칩 - 표마다 '최근 수집' 을 읽지 않아도 지금 값이 언제 것인지 보인다. 수집이
        # 멈췄으면 '늦음' 알약이 따로 선다 (시각은 그대로, `_update_collected_label`).
        self.df_chip = shell.DfChip()

        # 계정이 스물을 넘으면 눈으로 찾는 것이 일이 된다. 이름이나 경로 조각을
        # 치면 그것만 남는다 - 표를 다시 그리기만 하므로 DB 를 다시 읽지 않는다.
        self.filter_edit = QLineEdit()
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setMinimumWidth(180)
        self.filter_edit.setMaximumWidth(240)
        self.filter_edit.textChanged.connect(self._on_filter_changed)

        # 가장 자주 쓰는 동작 하나만 강조한다 - 전부 강조하면 아무것도 강조되지 않는다.
        # 쪽을 바꿔도 같은 자리에 있다.
        self.collect_btn = QPushButton()
        self.collect_btn.setObjectName("primary")
        self.collect_btn.setIcon(icons.icon("refresh", theme.ON_ACCENT))
        self.collect_btn.clicked.connect(self._trigger_now)

        # 계정 고르기는 스캔 탭의 것을 빌려 화면 머리에 단다.
        self._account_bar = self._scan_tab.lend_account_bar()
        for widget in (self.df_chip, self.filter_edit, self.collect_btn, self._account_bar, self.back_btn):
            widget.setVisible(False)

    # 상세 스캔 쪽은 모두 고른 계정 하나를 본다 - 화면 머리에 늘 계정 고르기가 선다 (2026-12-17 사용자
    # "항상 모든 것은 선택한 계정 내에서 보여 줘야지, 계정 상관없이 모두 합친 값은 원하던 바가 아냐").
    # 현황 · 계정별은 계정 목록이라 고른 계정의 줄을 짚는다. 예전에는 정리 지침 · 용량 변화 · 큰 파일 ·
    # 큰 폴더 · run 에만 섰다.

    def _show_page_header(self) -> None:
        """화면 머리와 옆 메뉴를 지금 쪽에 맞춘다 - 어떤 길로 옮겨 왔든 (옆 메뉴, 홈
        타일, 살펴볼 것, 계정 두 번 누르기)."""

        page = self.tabs.currentWidget()
        if page in self._trail_pages():
            self._show_trail_header(page)
            return
        if page is self._scan_page:
            index = self._scan_tab.current_page()
            key = SCAN_PAGE_KEYS[index] if 0 <= index < len(SCAN_PAGE_KEYS) else SCAN_PAGE_KEYS[0]
            self.page_header.set_page(
                shell.SCAN, "moon", i18n.t(key), i18n.t(f"shell.scan.sub.{key.rsplit('.', 1)[-1]}"),
                crumb=i18n.t("tab.scan"),
            )
            self.page_header.set_actions([self._account_bar, self.collect_btn])
            self.sidebar.set_current(shell.SCAN, index)
        else:
            self.page_header.set_page(
                shell.HOME, "home", i18n.t("tab.home"),
                i18n.t("shell.home.sub", counts=self._counts_text) if self._counts_text else "",
            )
            self.page_header.set_actions([self.df_chip, self.filter_edit, self.collect_btn])
            self.sidebar.set_current(shell.HOME)

    # -- 창 안의 쪽 (계정 상세 · 폴더 펼쳐 보기 · 추세) -----------------------
    _PAGE_ICONS = (("AccountDetailDialog", "users"), ("TreeDialog", "folder"), ("TrendDialog", "trend"))

    def _trail_pages(self) -> list:
        return [page for page, _origin in self._trail]

    def _push_page(self, page) -> None:
        """대화상자를 큰 창 안의 쪽으로 연다 - 창 위에 창을 쌓지 않는다.

        화면 머리에 온 곳 이름(누르면 돌아감)과 '뒤로'. 쪽의 '닫기' 는 숨기고, 쪽이 스스로
        닫히면(Esc · `finished`) 뒤로 간 것과 같다. 옆 메뉴로 다른 곳에 가면 쌓인 쪽은 모두
        치운다 (`_on_page_changed`)."""

        page.setWindowFlags(Qt.Widget)
        page.use_as_page()
        self._trail.append((page, self.tabs.currentWidget()))
        page.finished.connect(lambda _result, page=page: self._close_page(page))
        page.windowTitleChanged.connect(lambda _title, page=page: self._on_page_title(page))
        self.tabs.addTab(page, "")
        self.tabs.setCurrentWidget(page)
        self._show_page_header()

    def _go_back(self) -> None:
        """맨 위 쪽을 치우고 온 곳으로."""

        if not self._trail:
            return
        page, origin = self._trail.pop()
        self.tabs.setCurrentWidget(origin)
        self._drop_page(page)
        self._show_page_header()

    def _close_page(self, page) -> None:
        """쪽이 스스로 닫혔다 (Esc, 상세 스캔으로 가기) - 맨 위면 뒤로, 이미 치웠으면 그만."""

        if page not in self._trail_pages():
            return
        while self._trail and page in self._trail_pages():
            self._go_back()

    def _clear_trail(self) -> None:
        while self._trail:
            page, _origin = self._trail.pop()
            self._drop_page(page)

    def _drop_page(self, page) -> None:
        index = self.tabs.indexOf(page)
        if index >= 0:
            self.tabs.removeTab(index)
        page.hide()
        dialogs.dismiss(page, linger=False)   # 읽는 중이면 결과가 나간 뒤에 지운다

    def _on_crumb(self) -> None:
        """화면 머리 위 작은 글 - 쌓인 쪽이면 온 곳으로, 상세 스캔 쪽이면 현황으로."""

        if self.tabs.currentWidget() in self._trail_pages():
            self._go_back()
        else:
            self._on_sidebar_chosen(shell.SCAN, 0)

    def _on_page_title(self, page) -> None:
        if self.tabs.currentWidget() is page:
            self._show_trail_header(page)

    def _page_name(self, page) -> str:
        """온 곳의 이름 - 화면 머리의 작은 글과 '뒤로' 의 툴팁."""

        if page is self._scan_page:
            index = self._scan_tab.current_page()
            key = SCAN_PAGE_KEYS[index] if 0 <= index < len(SCAN_PAGE_KEYS) else SCAN_PAGE_KEYS[0]
            return i18n.t(key)
        if page in self._trail_pages():
            return page.windowTitle()
        return i18n.t("tab.home")

    def _show_trail_header(self, page) -> None:
        origin = next((source for item, source in self._trail if item is page), None)
        root = self._trail[0][1] if self._trail else None
        color = shell.SCAN if root is self._scan_page else shell.HOME
        icon = dict(self._PAGE_ICONS).get(type(page).__name__, "doc")
        back_to = self._page_name(origin)
        self.page_header.set_page(color, icon, page.windowTitle(), "", crumb=back_to)
        self.back_btn.setToolTip(i18n.t("shell.back_to", page=back_to))
        self.page_header.set_actions([self.back_btn])

    def _on_sidebar_chosen(self, page: str, index: int) -> None:
        if page == shell.HOME:
            self.tabs.setCurrentIndex(0)
        elif page == shell.SCAN:
            self._scan_tab.show_page(max(0, index))
            self.tabs.setCurrentWidget(self._scan_page)
        elif page == shell.REPORTS:
            self._open_reports_dialog()
        elif page == shell.ACCOUNTS:
            self._open_account_dialog()
        self._show_page_header()

    def _open_tool(self, name: str) -> None:
        opener = {
            "load": self._open_load_dialog, "trend": self._open_trend_dialog,
            "search": self._open_search_dialog, "data": self._open_data_dialog,
            "diagnose": self._open_diagnostics, "report": self._open_report_issue,
        }.get(name)
        if opener is not None:
            opener()

    def _show_sidebar_status(self) -> None:
        """옆 메뉴 아래 스캔 상태 칸과 '상세 스캔' 옆 한 바퀴 %."""

        self.sidebar.status_card.show_state(
            self._overview, self._scan_banner,
            self._config.settings.detail_scan_window_start_hour, self._view_only,
        )
        self.sidebar.scan_head.set_note(f"{self._overview.percent}%" if self._overview is not None else "")
        self.sidebar.scan_head.set_progress(self._overview.percent if self._overview is not None else None)

    def _build_tiles(self) -> QHBoxLayout:
        """타일 넷 - 가장 찬 곳(반원 계기판), 손볼 계정, 상세 스캔 한 바퀴, 지난 스캔 대비.

        한 바퀴 끝 예상은 옆 메뉴 스캔 칸과 상세 스캔 현황에 있다 - 넷째 자리는 시안대로
        '지난 스캔 대비' (2026-12-06)."""

        row = QHBoxLayout()
        row.setSpacing(theme.GAP_SECTION)
        self.tiles: Dict[str, _Tile] = {}
        # 가장 찬 곳은 홈 파랑, 손볼 계정은 등급 색 (`_update_summary` 가 고른다), 상세
        # 스캔은 보라, 지난 스캔 대비는 변화의 청록.
        looks = {"fullest": ("", shell.HOME), "attention": ("warn", shell.HOME),
                 "scan": ("moon", shell.SCAN), "change": ("trend", "change")}
        self.fullest_gauge = shell.ArcGauge()
        for key in ("fullest", "attention", "scan", "change"):
            icon, color = looks[key]
            tile = _Tile(link=(key != "fullest"), icon=icon, color=color,
                         aside=self.fullest_gauge if key == "fullest" else None)
            row.addWidget(tile, 1)
            self.tiles[key] = tile
        self.tiles["scan"].bar.setVisible(True)
        # 손볼 계정 - 등급마다 계정 수만큼의 칸 (긴급·경고·주의·정상·수집 실패).
        # 예전에는 그 자리가 "정상 9개 · 사용률은 15분마다 df 로 잰 지금 값입니다" 한 줄이었다.
        self.tiles["attention"].bar.setVisible(True)
        # 지난 스캔 대비 - 늘어난 곳 합 / 줄어든 곳 합 두 칸.
        self.tiles["change"].bar.setVisible(True)
        self.tiles["scan"].clicked.connect(
            lambda: self.tabs.setCurrentIndex(self.tabs.indexOf(self._scan_page))
        )
        # 손볼 계정을 누르면 아래 표가 그 계정만, 지난 스캔 대비는 상세 스캔 › 용량 변화로.
        self.tiles["attention"].clicked.connect(lambda: self._set_table_view(VIEW_ATTENTION))
        self.tiles["change"].clicked.connect(
            lambda: self._on_sidebar_chosen(shell.SCAN, SCAN_TAB_GROWTH)
        )
        return row

    def _build_priority_card(self) -> QFrame:
        """처리 우선순위.

        사용률은 표에, 백업 상태는 헬스체크에, 튀는 파일은 상세 스캔 탭에 있었다.
        각각은 맞는 말인데 **"그래서 오늘 뭘 먼저 하지"** 에는 아무도 답하지
        않았다. 그 한 줄을 모은다."""

        self.priority_card = QFrame()
        self.priority_card.setObjectName("card")
        priority_box = QVBoxLayout(self.priority_card)
        priority_box.setContentsMargins(16, 12, 16, 12)
        priority_box.setSpacing(4)
        # 제목 줄 오른쪽에 건수를 붙이고 '줄을 누르면...' 은 목록 밑으로 - 오른쪽 칸에
        # 카드가 셋이라 할 일 줄이 들어갈 세로를 글 두 줄이 먹지 않게.
        head = QHBoxLayout()
        self.priority_title = QLabel()
        self.priority_title.setObjectName("sectionTitle")
        head.addWidget(self.priority_title)
        head.addStretch(1)
        self.priority_summary = QLabel()
        self.priority_summary.setObjectName("caption")
        self.priority_summary.setWordWrap(True)
        self.priority_summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(self.priority_summary, 1)
        # 할 일이 없으면 이 알약 하나 (점검 12) - 긴 문장은 툴팁.
        self.priority_ok = Chip("", "tier_normal")
        self.priority_ok.setVisible(False)
        head.addWidget(self.priority_ok)
        priority_box.addLayout(head)
        self.priority_hint = QLabel()
        self.priority_hint.setObjectName("caption")
        self.priority_list = QListWidget()
        self.priority_list.setObjectName("findings")
        self.priority_list.setFrameShape(QListWidget.NoFrame)
        self.priority_list.setSelectionMode(QListWidget.NoSelection)
        self.priority_list.setFocusPolicy(Qt.NoFocus)
        # 문장이 폭을 넘으면 옆으로 밀지 않고 접는다 - 가로 스크롤로 두면 문장
        # 뒤쪽("정리하면 800GB 빕니다")이 통째로 안 보인다.
        self.priority_list.setWordWrap(True)
        self.priority_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.priority_list.setResizeMode(QListWidget.Adjust)
        # 줄을 누르면 상황과 할 일이 뜬다. 손 모양 커서와 안내 한 줄로 누를 수
        # 있다는 것을 알린다 - 반응만 하고 아무 일이 없으면 고장으로 읽힌다.
        self.priority_list.viewport().setCursor(Qt.PointingHandCursor)
        self.priority_list.itemClicked.connect(self._on_priority_clicked)
        # 한 줄을 알약(종류) + 계정 + 값 + 설명으로 그린다 (`visuals.ActionDelegate`).
        self.priority_list.setMouseTracking(True)
        self.priority_list.setItemDelegate(ActionDelegate(self.priority_list))
        priority_box.addWidget(self.priority_list, 1)
        priority_box.addWidget(self.priority_hint)
        return self.priority_card

    def _fold_priority(self, folded: bool) -> None:
        """할 일 줄이 없으면 '무엇부터 할까' 를 제목 줄 하나로 접는다 (점검 12).

        할 일이 없을 때(또는 아직 못 읽었을 때) 오른쪽 칸 절반이 빈 면이었다 - '고장' 이나
        '읽는 중' 으로 읽혔다. 접히면 아래 카드들이 위로 붙고, 남는 세로는 맨 아래 빈
        늘임이 받는다. 할 일이 생기면 다시 편다."""

        self._priority_folded = folded
        self.priority_list.setVisible(not folded)
        self.priority_hint.setVisible(not folded)
        box = self._right_box
        box.setStretchFactor(self.priority_card, 0 if folded else 1)
        box.setStretch(box.count() - 1, 1 if folded else 0)
        self._fit_right_column()

    def _build_changes_card(self) -> QFrame:
        """지난 스캔 대비 용량 변화 - 계정마다 가운데 0 선 양쪽 막대.

        상세 스캔이 끝난 두 바퀴를 견준 것이다 (두 바퀴 모두 잰 곳끼리). 홈에는 '지금
        몇 % 찼나' 만 있고 '어디가 늘었나' 는 상세 스캔 탭 안쪽에 있었다 - 둘은 같이
        보여야 "왜 찼나" 가 이어진다. 줄을 누르면 그 계정의 용량 변화 탭으로 간다."""

        self.changes_card = QFrame()
        self.changes_card.setObjectName("card")
        box = QVBoxLayout(self.changes_card)
        box.setContentsMargins(16, 12, 16, 12)
        box.setSpacing(8)
        head = QHBoxLayout()
        self.changes_title = QLabel()
        self.changes_title.setObjectName("sectionTitle")
        head.addWidget(self.changes_title)
        head.addStretch(1)
        self.changes_hint = QLabel()
        self.changes_hint.setObjectName("caption")
        head.addWidget(self.changes_hint)
        box.addLayout(head)
        self.changes_list = ChangeList()
        self.changes_list.chosen.connect(self._open_growth)
        box.addWidget(self.changes_list)
        self.changes_empty = QLabel()
        self.changes_empty.setObjectName("muted")
        self.changes_empty.setWordWrap(True)
        box.addWidget(self.changes_empty)
        return self.changes_card

    # 홈 카드에 싣는 계정 수 - 더 보려면 상세 스캔 탭으로 간다.
    CHANGES_SHOWN = 4

    def _show_changes(self, overview) -> None:
        compared = [item for item in overview.accounts if item.change_kb is not None]
        compared.sort(key=lambda item: (-abs(item.change_kb), item.name))
        rows = []
        for item in compared[:self.CHANGES_SHOWN]:
            tip = i18n.t(
                "home.changes.tip", name=item.name,
                previous=formatting.format_kb(item.previous_kb),
                current=formatting.format_kb(item.measured_kb),
                delta=formatting.format_kb_delta(item.change_kb),
            )
            if item.change_excluded:
                tip += "\n" + i18n.t("home.changes.excluded", count=item.change_excluded)
            rows.append((item.account_id, item.name, item.change_kb, tip))
        self.changes_list.set_rows(rows)
        self.changes_list.setVisible(bool(rows))
        self.changes_empty.setText(i18n.t("home.changes.empty"))
        self.changes_empty.setVisible(not rows)
        self._fit_right_column()

    # '무엇부터 할까' 에 적어도 이만큼(할 일 세 줄과 제목·안내)은 남긴다.
    PRIORITY_MIN_HEIGHT = 250

    def _fit_right_column(self) -> None:
        """오른쪽 칸 세로가 모자라면 '용량 변화' 카드를 접는다 - 할 일 줄이 먼저다.

        1366x768 같은 낮은 창에서 카드 셋이 나눠 가지면 할 일이 한 줄 반만 보였다.
        같은 내용은 상세 스캔 탭의 용량 변화에 있다."""

        if not hasattr(self, "right_column"):
            return
        spacing = theme.GAP_SECTION
        priority_height = (self.priority_card.sizeHint().height() if self._priority_folded
                           else self.PRIORITY_MIN_HEIGHT)
        # '오늘 밤' 카드는 줄 칸을 뺀 몫(제목 · 막대)과 줄 칸으로 나눠 잰다. 줄 칸은 다 보이면
        # 그만큼, 모자라면 남는 만큼 (적어도 `TONIGHT_MIN_ROWS` 줄) 이고 나머지는 스크롤.
        scroll = self.tonight_scroll
        shown = scroll.sizeHint().expandedTo(scroll.minimumSize()).boundedTo(scroll.maximumSize())
        chrome = self.tonight_card.layout().sizeHint().height() - shown.height()
        natural = self._tonight_rows_height()
        least = self._tonight_rows_height(TONIGHT_MIN_ROWS)
        column = self.right_column.height()
        changes = self.changes_card.sizeHint().height()
        show_changes = column >= priority_height + changes + chrome + least + 2 * spacing
        self.changes_card.setVisible(show_changes)
        room = column - priority_height - chrome - spacing - (changes + spacing if show_changes else 0)
        scroll.setFixedHeight(max(least, min(natural, room)))

    def _tonight_rows_height(self, count: Optional[int] = None) -> int:
        """'오늘 밤' 줄 칸에서 앞 `count` 줄(없으면 다)이 쓰는 세로."""

        rows = [self.tonight_rows.itemAt(index).widget() for index in range(self.tonight_rows.count())]
        rows = [row for row in rows if row is not None][:count]
        if not rows:
            return 0
        width = self.tonight_scroll.viewport().width()
        heights = [row.heightForWidth(width) if row.hasHeightForWidth() and width > 0
                   else row.sizeHint().height() for row in rows]
        return sum(heights) + self.tonight_rows.spacing() * (len(rows) - 1)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt 규약
        # 창의 크기 바뀜은 칸 배치보다 먼저 온다 - 오른쪽 칸 자신의 크기 바뀜을 듣는다.
        if watched is getattr(self, "right_column", None) and event.type() == QEvent.Resize:
            self._fit_right_column()
        table = getattr(self, "table", None)
        if table is not None and watched is table.viewport() and event.type() == QEvent.Resize:
            self._fit_home_columns()
        return super().eventFilter(watched, event)

    def _fit_home_columns(self) -> None:
        """홈 표의 남는 폭을 나눈다 - FULL 예상은 글만큼(넘치면 줄임), 나머지는 '상세 스캔'.

        좁으면 FULL 예상이 먼저 줄고(툴팁에 전체), '상세 스캔' 은 알약이 들어갈 만큼은
        지킨다. 표가 꽉 차므로 넓은 화면에서 빈 칸이 생기지 않는다."""

        table = self.table
        header = table.horizontalHeader()
        others = sum(table.columnWidth(column) for column in range(table.columnCount())
                     if column not in (COL_SCAN, COL_FORECAST) and not table.isColumnHidden(column))
        free = table.viewport().width() - others
        wanted = max(table.sizeHintForColumn(COL_FORECAST), header.sectionSizeHint(COL_FORECAST))
        # 자리가 있으면 글만큼(적어도 FORECAST_COLUMN_WANT), 모자라면 머리글 폭까지 먼저 준다 -
        # 옆으로 밀려 '최근 수집' 이 잘리는 것보다 낫다 (전체는 툴팁).
        forecast = max(header.minimumSectionSize(),
                       min(max(wanted, FORECAST_COLUMN_WANT), FORECAST_COLUMN_MAX,
                           free - SCAN_COLUMN_MIN))
        scan = max(SCAN_COLUMN_MIN, free - forecast)
        if table.columnWidth(COL_FORECAST) != forecast:
            table.setColumnWidth(COL_FORECAST, forecast)
        if table.columnWidth(COL_SCAN) != scan:
            table.setColumnWidth(COL_SCAN, scan)

    def _open_growth(self, account_id: str) -> None:
        self._scan_tab.open_growth(account_id)
        self.tabs.setCurrentIndex(self.tabs.indexOf(self._scan_page))

    def _build_tonight_card(self) -> QFrame:
        """오늘 밤 상세 스캔 - 22~06 막대 위에 도는 순서와 계정마다 끝날 어림."""

        self.tonight_card = QFrame()
        self.tonight_card.setObjectName("card")
        box = QVBoxLayout(self.tonight_card)
        box.setContentsMargins(16, 12, 16, 12)
        box.setSpacing(8)
        head = QHBoxLayout()
        self.tonight_title = QLabel()
        self.tonight_title.setObjectName("sectionTitle")
        head.addWidget(self.tonight_title)
        head.addStretch(1)
        self.tonight_window = QLabel()
        self.tonight_window.setObjectName("caption")
        head.addWidget(self.tonight_window)
        box.addLayout(head)
        # 갈래마다 한 줄 - 예전 막대 하나는 함께 도는 갈래를 겹쳐 칠해 맨 위의 것만 보였다 (2026-12-24)
        self.tonight_bar = LaneChart(compact=True)
        box.addWidget(self.tonight_bar)
        # 계정 줄은 카드 안의 스크롤 칸에 - 밤에 도는 계정이 스물이 넘으면 줄들이 오른쪽 칸
        # 세로에 눌려 서로 겹쳐 잘렸다 (2026-12-15 실기). 칸 높이는 `_fit_right_column` 이 정한다.
        self.tonight_list = QWidget()
        self.tonight_list.setObjectName("tonightList")
        self.tonight_list.setStyleSheet("QWidget#tonightList { background: transparent; }")
        self.tonight_rows = QVBoxLayout(self.tonight_list)
        self.tonight_rows.setContentsMargins(0, 0, 0, 0)
        self.tonight_rows.setSpacing(6)
        self.tonight_scroll = QScrollArea()
        self.tonight_scroll.setWidgetResizable(True)
        self.tonight_scroll.setFrameShape(QFrame.NoFrame)
        self.tonight_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tonight_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.tonight_scroll.viewport().setAutoFillBackground(False)
        self.tonight_scroll.setWidget(self.tonight_list)
        box.addWidget(self.tonight_scroll)
        # 도는 순서와 시각을 어떻게 냈는지는 카드 툴팁으로 - 오른쪽 칸 세로를 두 줄
        # 설명이 먹으면 할 일 줄이 그만큼 덜 보인다.
        self.tonight_note = QLabel()
        self.tonight_note.setObjectName("caption")
        self.tonight_note.setWordWrap(True)
        self.tonight_note.setVisible(False)
        box.addWidget(self.tonight_note)
        return self.tonight_card

    # 정렬 키를 만들 수 있는 열만 정렬을 허용한다. 막대·배지 열은 옆의 숫자
    # 열(사용량, 사용률)로 정렬하면 되므로 굳이 열지 않는다.
    SORTABLE_COLUMNS = (COL_NAME, COL_KIND, COL_SIZE, COL_BYTE, COL_TIME)

    def _on_header_clicked(self, column: int) -> None:
        if column not in self.SORTABLE_COLUMNS:
            return
        if self._sort_column == column:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_column = column
            # 숫자 열은 큰 것부터, 글자 열은 가나다순으로 시작하는 것이 자연스럽다.
            self._sort_desc = column not in (COL_NAME, COL_KIND)
        self.table.horizontalHeader().setSortIndicator(
            column, Qt.DescendingOrder if self._sort_desc else Qt.AscendingOrder
        )
        # 다시 **그리기만** 한다. 예전에는 `_refresh_table_from_store()`를 불러
        # 표본을 다시 읽고 FULL 예측까지 새로 계산했는데, 예측은 30일치 표본
        # (계정당 약 2,880행)을 읽는 작업이라 데이터 디렉터리가 NFS 위면
        # **헤더를 누를 때마다 창이 멈췄다.** 정렬은 이미 들고 있는 값의
        # 순서만 바꾸는 일이라 다시 읽을 이유가 없다.
        self._render_table(self._latest_samples)

    def _sorted_accounts(self, latest) -> list:
        """정렬 기준에 맞춰 계정 순서를 정한다.

        값이 없는 계정(아직 수집 전)은 항상 뒤로 보낸다 - 오름차순에서 빈 것이
        맨 위를 차지하면 정작 보려던 것이 밀린다."""

        accounts = list(self._config.accounts)
        column = self._sort_column
        if column is None:
            return accounts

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
            if column == COL_TIME:
                return (0, sample.collected_at or "")
            return (0, 0)

        ordered = sorted(accounts, key=key)
        if self._sort_desc:
            # 값 없음(1, ...)은 뒤에 그대로 두고 값 있는 것만 뒤집는다.
            with_value = [a for a in ordered if key(a)[0] == 0]
            without = [a for a in ordered if key(a)[0] == 1]
            ordered = list(reversed(with_value)) + without
        return ordered


    def _configure_table_columns(self) -> None:
        """열마다 폭 정책을 따로 준다.

        전부 `Stretch`로 두면 열 개수로 폭이 균등 분배되어, 값이 짧은 열이
        공간을 낭비하는 동안 정작 긴 이름이 잘린다. 남는 폭은 **이름**이
        가져간다 - 사람이 계정을 가리킬 때 쓰는 유일한 이름이라 잘리면 곤란한
        유일한 열이다."""

        header = self.table.horizontalHeader()
        # 폭이 모자랄 때 어떤 열도 글자 한 자 폭까지 찌그러지지 않게 한다
        # (그 상태가 되면 가로 스크롤이 생기는데, 아무것도 안 보이는 것보다 낫다).
        header.setMinimumSectionSize(72)
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        # 남는 폭은 **'상세 스캔'** 이 가져간다 (`_fit_home_columns`). 알약 옆 글('11/27(금)
        # 밤 · 34번째')이 그 폭을 쓰므로 넓은 화면에서도 비어 보이지 않는다. 예전에는 FULL
        # 예상이 Stretch 로 남는 폭을 다 먹어 1920 화면에서 '-' 하나 든 칸이 400px 넘게 비었다.
        # 이름은 Stretch 로 두지 않는다 - 옆 열들이 먼저 가져간 뒤 이름만 최소 폭으로
        # 찌그러져 `tc_layout...` 이 됐다.
        # 막대가 들어가는 칸은 내용 기준으로 재면 너무 좁아진다.
        header.setSectionResizeMode(COL_BYTE, QHeaderView.Fixed)
        self.table.setColumnWidth(COL_BYTE, 200)
        # '상세 스캔' 과 FULL 예상은 직접 폭을 준다 - 남는 폭을 나누는 것은 `_fit_home_columns`.
        header.setSectionResizeMode(COL_SCAN, QHeaderView.Fixed)
        self.table.setColumnWidth(COL_SCAN, SCAN_COLUMN_MIN)
        header.setSectionResizeMode(COL_FORECAST, QHeaderView.Fixed)
        self.table.setColumnWidth(COL_FORECAST, FORECAST_COLUMN_MIN)
        # 내용대로 잡는 칸의 폭이 바뀌면(그리기 뒤) 남는 폭을 다시 나눈다. 우리가 정하는
        # 두 칸의 바뀜은 듣지 않는다 - 서로 부르며 돌지 않게.
        header.sectionResized.connect(
            lambda index, _old, _new: index not in (COL_SCAN, COL_FORECAST)
            and self._fit_home_columns())
        self.table.viewport().installEventFilter(self)
        header.setStretchLastSection(False)
        header.setHighlightSections(False)
        # 헤더를 눌러 정렬한다. Qt 내장 정렬 대신 직접 하는 이유는 위 주석 참고.
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(COL_BYTE, Qt.DescendingOrder)
        header.sectionClicked.connect(self._on_header_clicked)

        # 행 배경(등급 색)은 델리게이트가 그린다. 자세한 이유는
        # widgets.TierRowDelegate 참고.
        self._row_tints: Dict[int, str] = {}
        self.table.setItemDelegate(
            widgets.TierRowDelegate(self._row_tints.get, self.table)
        )

    def _build_menu(self) -> None:
        """언어 메뉴 - 즉시 전환된다 (재시작 불필요).

        메뉴 줄에 두지 않고 옆 메뉴 아래 지구 단추에 붙인다 (`_build_header`). 메뉴
        줄에 `언어` 하나만 있어 창 맨 위 한 줄을 통째로 썼다."""

        self.language_menu = QMenu(self)
        self._language_actions = {}
        group = QActionGroup(self)
        group.setExclusive(True)
        for code in i18n.available_languages():
            action = QAction(i18n.language_name(code), self, checkable=True)
            action.setChecked(code == i18n.get_language())
            action.triggered.connect(lambda _checked, c=code: self._change_language(c))
            group.addAction(action)
            self.language_menu.addAction(action)
            self._language_actions[code] = action


    # -- 다국어 ------------------------------------------------------
    def retranslate(self) -> None:
        """언어에 따라 달라지는 정적 문자열을 다시 채운다. 동적 문자열(표 내용,
        상태 줄)은 이어지는 갱신 호출이 알아서 다시 그린다."""

        # 판을 제목에 - 실기에서 "그 고친 것이 들어갔나" 를 git 없이 본다.
        self.setWindowTitle(self._title())
        self.language_menu.setTitle(i18n.t("menu.language"))
        self.tabs.setTabText(0, i18n.t("tab.home"))
        self.tabs.setTabText(1, i18n.t("tab.scan"))
        self.sidebar.retranslate()
        self._show_mode()
        for name in self.sidebar.tool_items:
            self.sidebar.set_tool_text(name, i18n.t(f"shell.tool.{name}"))
        self._show_report_badge()
        self.list_title.setText(i18n.t("dashboard.list_title"))
        self.list_hint.setText(i18n.t("dashboard.list_hint"))
        self.filter_edit.setPlaceholderText(i18n.t("dashboard.filter"))
        self.collect_btn.setText(i18n.t("dashboard.btn.collect_now"))
        self.back_btn.setText(i18n.t("common.back"))
        self.collect_btn.setToolTip(i18n.t("dashboard.btn.collect_now_tooltip"))
        for key, caption_key in (("fullest", "home.tile.fullest"), ("attention", "home.tile.attention"),
                                 ("scan", "home.tile.scan"), ("change", "home.tile.change")):
            self.tiles[key].caption.setText(i18n.t(caption_key))
        self.tiles["attention"].setToolTip(
            i18n.t("dashboard.df_caveat") + NEWLINE + i18n.t("home.tile.attention_tip")
        )
        self.tiles["change"].setToolTip(i18n.t("home.tile.change_tip"))
        self.table_view.setToolTip(i18n.t("home.view.tip"))
        self._show_view_counts()
        note = i18n.t("home.tonight.note", days=self._config.settings.detail_scan_max_age_days)
        self.tonight_note.setText(note)
        self.tonight_card.setToolTip(note)
        self.changes_title.setText(i18n.t("home.changes.title"))
        self.changes_hint.setText(i18n.t("home.changes.hint"))
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in COLUMN_KEYS])
        self._align_header()
        self.priority_title.setText(i18n.t("priority.heading"))
        self.priority_hint.setText(i18n.t("priority.hint"))
        if not self._priority_seen:
            self.priority_summary.setText(i18n.t("dashboard.loading_start"))
        self._update_collected_label()
        self._scan_tab.retranslate()
        if self._overview is not None:
            self._show_overview(self._overview)
        self._show_sidebar_status()
        self._show_page_header()

    def _set_dark(self, dark: bool) -> None:
        """어두운 화면 켜고 끄기 - 창을 다시 열지 않고 바로 바꾼다.

        팔레트와 QSS 는 `theme.restyle` 이 앱 전체에 한 번에 입힌다. 그릴 때 정한 색
        (표 글자색, 알약, 행 색, 타일 막대, 오늘 밤 번호)은 다시 그려야 바뀐다 - 언어를
        바꿀 때와 같은 길이고, 디스크는 다시 읽지 않는다 (읽어 둔 값으로 그린다).
        고른 것은 `config.json` 이 아니라 이 PC 사용자의 env 파일
        (`~/.storage_manager_vwp/env` 의 `STORAGE_MANAGER_THEME=`)에 남긴다 - 데이터 폴더는
        여러 사람이 같이 쓴다."""

        name = theme.DARK if dark else theme.LIGHT
        self.sidebar.theme_choice.set_mode(name)
        if name == theme.mode():
            return
        theme.use(name)
        theme.save_mode(name)
        theme.restyle(QApplication.instance())
        self.sidebar.restyle()
        self.collect_btn.setIcon(icons.icon("refresh", theme.ON_ACCENT))
        self.back_btn.setIcon(icons.icon("back", theme.TEXT))
        self.priority_ok.set_kind(self.priority_ok.kind)
        self._render_table(self._latest_samples)
        self._update_collected_label()
        if self._overview is not None:
            self._show_overview(self._overview)
        self._scan_tab.retheme()
        for widget in self.findChildren(QWidget):
            QWidget.update(widget)   # PySide6 의 표 · 목록은 update(index) 만 받는다

    def _change_language(self, language: str) -> None:
        if language == i18n.get_language():
            return
        i18n.set_language(language)
        self._config.settings.language = language
        try:
            config_module.save_config(self._data_dir, self._config)
        except config_module.ConfigError:
            # 저장에 실패해도 이번 세션의 화면 전환은 그대로 진행한다 (표시
            # 설정일 뿐이라 데이터 무결성과 무관).
            pass
        for code, action in self._language_actions.items():
            action.setChecked(code == language)
        # 쌓인 쪽은 글을 다시 입힐 수 없다 - 온 곳(홈 · 상세 스캔)으로 돌아간다.
        while self._trail:
            self._go_back()
        self.retranslate()
        self._render_table(self._latest_samples)
        self._scan_tab.refresh()

    # -- 데이터 갱신 ----------------------------------------------------
    def _refresh_priority(self, plan) -> None:
        """무엇부터 손댈지.

        급한 것이 위다. **빈 목록을 '문제 없음' 으로 읽히게 두지 않는다** -
        아직 스캔이 안 돈 계정이 있으면 그 사실을 적는다."""

        self.priority_title.setText(i18n.t("priority.heading"))
        self.priority_hint.setText(i18n.t("priority.hint"))
        self.priority_list.clear()
        self.priority_summary.setVisible(True)
        self.priority_ok.setVisible(False)
        self._priority_seen = True

        if plan is None:
            self.priority_summary.setText(i18n.t("priority.unavailable"))
            self._fold_priority(True)
            return

        if plan.actions:
            # 비울 양을 모르면 그 말을 뺀다 - "정리하면 - 빕니다" 는 고장으로 읽혔다.
            self.priority_summary.setText(
                i18n.t(
                    "priority.summary",
                    count=len(plan.actions),
                    critical=plan.critical_count,
                    freeable=formatting.format_kb(plan.reclaimable_kb),
                )
                if plan.reclaimable_kb else
                i18n.t("priority.summary_short", count=len(plan.actions),
                       critical=plan.critical_count)
            )
        else:
            # 할 일이 없다는 것도 말한다 - 빈 목록은 고장으로 읽힌다. 알약 하나, 문장은 툴팁.
            self.priority_summary.setText("")
            self.priority_summary.setVisible(False)
            self.priority_ok.setText(i18n.t("priority.all_clear"))
            self.priority_ok.setToolTip(i18n.t("priority.nothing"))
            self.priority_ok.set_kind("tier_normal")
            self.priority_ok.setVisible(True)

        for action in plan.actions:
            item = QListWidgetItem(self._priority_text(action))
            item.setData(ActionDelegate.CARD_ROLE, action_guide.card(action))
            if action.critical:
                item.setForeground(QColor(theme.tier_text(tiers.EMERGENCY)))
            elif action.level == priority.LEVEL_HIGH:
                item.setForeground(QColor(theme.tier_text(tiers.ALERT)))
            if action.path:
                item.setToolTip(action.path)
            item.setData(Qt.UserRole, action)
            self.priority_list.addItem(item)

        if getattr(plan, "coarse_count", 0):
            # 판정의 정밀도를 밝힌다. 성긴 판정을 정밀한 것처럼 내놓으면
            # "확인됨"이 실제보다 강하게 읽히고, 그 위에서 정리가 결정된다.
            note = QListWidgetItem(
                i18n.t("priority.coarse", count=plan.coarse_count)
            )
            note.setForeground(QColor(theme.TEXT_MUTED))
            note.setData(Qt.UserRole, action_guide.for_coarse(plan.coarse_count))
            self.priority_list.addItem(note)

        if plan.accounts_without_scan:
            # 판단에 못 쓴 것이 있으면 반드시 말한다. 안 그러면 짧은 목록이
            # "볼 것이 없다" 로 읽힌다.
            note = QListWidgetItem(
                i18n.t(
                    "priority.unscanned",
                    count=len(plan.accounts_without_scan),
                    names=", ".join(plan.accounts_without_scan[:3]),
                )
            )
            note.setForeground(QColor(theme.TEXT_MUTED))
            note.setData(
                Qt.UserRole, action_guide.for_unscanned(plan.accounts_without_scan)
            )
            self.priority_list.addItem(note)

        self._fold_priority(self.priority_list.count() == 0)

    def _priority_text(self, action) -> str:
        """할 일 한 줄을 사람 문장으로. 안내 창과 같은 문장을 쓴다."""

        return action_guide.headline(action)

    def _on_priority_clicked(self, item) -> None:
        """한 줄을 누르면 그 상황과 할 일을 자세히 보여 준다.

        커서를 올리면 줄이 반응하는데 눌러도 아무 일이 없었다 - 사람은 거기서
        "그래서 뭘 하라는 거지" 를 묻는다."""

        data = item.data(Qt.UserRole)
        if data is None:
            return
        from .action_dialog import ActionDialog

        if isinstance(data, action_guide.Guide):
            dialog = ActionDialog(
                self._data_dir, lambda: self._config, guide=data, parent=self
            )
            kind = data.kind
        else:
            dialog = ActionDialog(
                self._data_dir, lambda: self._config, action=data, parent=self
            )
            kind = data.kind
        usage_log.record_soon(self._data_dir, usage_log.GUIDE_OPENED, detail=kind)
        dialog.open_scan_requested.connect(self._show_account_in_scan_tab)
        dialog.status_message.connect(self.status_bar_label.setText)
        dialog.open_requested.connect(self._open_requested)
        dialogs.run(dialog)

    def _refresh_table_from_store(self, at_least: Optional[str] = None) -> None:
        """대시보드 데이터를 **요청만** 한다. 실제 읽기는 백그라운드에서 돈다.

        예전에는 여기서 DB를 열고 FULL 예측까지 계산했다. 15분마다 수집이
        끝날 때 불리므로, 데이터 디렉터리가 NFS 위면 사용자는 15분마다 한 번씩
        멈추는 창을 보게 됐다. 결과는 `_on_dashboard_ready` 가 받는다.

        `at_least` 는 창이 방금 본 가장 새 표본 시각 - 홈 결과 파일이 그보다 옛것이면
        작업자가 DB 에서 읽는다 (`home_view.load`)."""

        self._dashboard_worker.refresh_async(at_least)
        # 단계가 오기 전에는 '읽고 있다' 만 보여 준다 (막대가 흐른다).
        self.loading_bar.setRange(0, 0)
        self.loading_label.setText(i18n.t("dashboard.loading_start"))
        self.loading_row.setVisible(True)
        if not self._latest_samples:
            self.tiles["fullest"].detail.setText(i18n.t("dashboard.loading_start"))

    def _on_dashboard_progress(self, index: int, total: int, key: str) -> None:
        self.loading_bar.setRange(0, total)
        self.loading_bar.setValue(index - 1)
        self.loading_label.setText(
            i18n.t("dashboard.loading", step=i18n.t(key), index=index, total=total)
        )
        self.loading_row.setVisible(True)

    def _on_dashboard_ready(self, data) -> None:
        stall_watch.mark("홈 데이터")
        self.loading_row.setVisible(False)
        # 방금 df 로 받은 지금 값이 홈의 표본보다 새면 그것을 남긴다 (`keep_newer`).
        samples = dashboard.keep_newer(data.samples, self._latest_samples)
        self._latest_samples = samples
        self._forecasts = data.forecasts
        # 표를 그리기 **전에** 받아 둔다 - 그리는 쪽이 칸마다 여기서 꺼내 간다.
        self._trends = getattr(data, "trends", {}) or {}
        self._render_table(samples)
        self._refresh_priority(getattr(data, "plan", None))
        # 상세 스캔 현황의 '지금 쓰는 양' 도 같은 표본으로 본다 (따로 읽지 않는다).
        self._scan_tab.set_latest_samples(samples)
        self._dashboard_newest = getattr(data, "newest", None)
        wanted, self._newest_wanted = self._newest_wanted, None
        if wanted is not None and not dashboard.already_shows(self._dashboard_newest, wanted):
            self._refresh_table_from_store(wanted)
        if data.forecast_failed:
            # 예측 칸이 비는 이유가 "표본이 모자라서"인지 "계산이 터져서"인지
            # 화면만 봐서는 구분이 안 된다. 후자면 말해 준다.
            self.status_bar_label.setText(i18n.t("dashboard.forecast_failed"))

    def _on_dashboard_failed(self, message: str) -> None:
        self.loading_row.setVisible(False)
        # 읽기에 실패해도 이미 그려진 화면은 그대로 둔다 - 지우면 사용자는
        # 데이터가 사라진 줄 안다.
        self.status_bar_label.setText(
            i18n.t("dashboard.collect_error", message=message)
        )

    def _on_freshness_failed(self, _message: str) -> None:
        self._start_collecting()

    def _on_freshness_ready(self, result) -> None:
        self._freshness = result or {}
        # 표가 이미 그려졌으면 경고를 얹어 다시 그린다 (표본은 이미 손에 있다).
        if self._latest_samples:
            self._render_table(self._latest_samples)
        self._start_collecting()

    def _start_collecting(self) -> None:
        """첫 수집과 15분 타이머를 시작한다 - 신선도 판정이 끝난 뒤 한 번만."""

        if self._collecting:
            return
        self._collecting = True
        if self._view_only:
            # 수집하지 않는다 - 남이 써 둔 결과 파일을 수집 간격의 1/3 마다 다시 읽는다.
            self._view_timer = QTimer(self)
            self._view_timer.timeout.connect(self._refresh_table_from_store)
            self._view_timer.start(max(60, self._config.settings.collector_interval_seconds // 3) * 1000)
            # 보기 전용이어도 표는 지금 값으로 - df 만 묻고 남기지 않는다.
            self._scheduler.trigger_now(live=True)
            return
        self._scheduler.start(run_immediately=True)

    def _freshness_warning(self) -> Optional[str]:
        """요약줄에 띄울 수집 경고. 없으면 None."""

        problems = [f for f in self._freshness.values() if f.needs_attention]
        if not problems:
            return None

        stalled = [f for f in problems if f.status in (freshness.STATUS_STALE, freshness.STATUS_NEVER)]
        if stalled:
            oldest = max(
                (f for f in stalled if f.age_seconds is not None),
                key=lambda f: f.age_seconds,
                default=None,
            )
            age_text = (
                freshness.format_age(oldest.age_seconds)
                if oldest is not None
                else i18n.t("freshness.never")
            )
            return i18n.t("freshness.stale_summary", count=len(stalled), age=age_text)

        gappy = [f for f in problems if f.status == freshness.STATUS_GAPPY]
        worst = min(gappy, key=lambda f: f.coverage_pct or 0)
        return i18n.t(
            "freshness.gappy_summary",
            count=len(gappy),
            coverage=int(worst.coverage_pct or 0),
            hours=self._config.settings.freshness_window_hours,
        )

    def _on_filter_changed(self, text: str) -> None:
        self._filter_text = (text or "").strip().lower()
        # 줄이 적으면 바로 (금방 끝난다). 많으면 칸 위젯 수백 개를 글자마다 다시 만들어
        # 치는 동안 칸이 굳는다 - 멈춘 뒤 한 번만.
        if self.table.rowCount() <= FILTER_IMMEDIATE_ROWS:
            self._filter_timer.stop()
            self._render_table(self._latest_samples)
        else:
            self._filter_timer.start()

    def _set_table_view(self, key: str) -> None:
        """표에 모두 / 손볼 것만 (표 머리의 고르기, '손볼 계정' 타일)."""

        self.table_view.set_current(key)
        if key == self._table_view:
            return
        self._table_view = key
        self._render_table(self._latest_samples)

    def _show_view_counts(self) -> None:
        self.table_view.set_text(VIEW_ALL, i18n.t("home.view.all", count=len(self._config.accounts)))
        self.table_view.set_text(VIEW_ATTENTION, i18n.t("home.view.attention", count=self._attention_count))

    def _visible_accounts(self, accounts, latest=None) -> list:
        """'손볼 것' 이면 주의 이상인 계정만, 찾기 칸에 친 글자가 이름이나 경로에 든 계정만."""

        if self._table_view == VIEW_ATTENTION:
            latest = self._latest_samples if latest is None else latest
            accounts = [account for account in accounts if needs_attention(latest.get(account.account_id))]
        if not self._filter_text:
            return accounts
        needle = self._filter_text
        return [
            account for account in accounts
            if needle in account.name.lower() or needle in account.path.lower()
        ]

    def _render_table(self, latest: Dict[str, store.SampleRecord]) -> None:
        every = self._sorted_accounts(latest)
        accounts = self._visible_accounts(every, latest)
        # 거른 상태를 말해 준다. 안 그러면 "계정이 사라졌다" 로 읽힌다.
        if self._table_view == VIEW_ATTENTION and not self._filter_text and not accounts:
            hint = i18n.t("home.view.none")
        elif self._filter_text or self._table_view == VIEW_ATTENTION:
            hint = i18n.t("dashboard.list_filtered", shown=len(accounts), total=len(every))
        else:
            hint = i18n.t("dashboard.list_hint")
        self.list_hint.setText(hint)
        layout = self._storage_layout(accounts, latest)
        self.table.setRowCount(len(layout))

        dash = i18n.t("common.none")
        # 행 수가 줄어든 경우 이전 행의 색이 남지 않도록 매번 비운다.
        self._row_tints.clear()
        measured = {
            item.account_id: item.measured_kb
            for item in (getattr(self._overview, "accounts", None) or [])
        }
        self._drawn_measured = measured
        self._drawn_chips = {}

        for row, (account, members) in enumerate(layout):
            # 칸 위젯은 줄을 다시 쓸 때 남는다 - 스토리지 줄이 생기고 없어지며 같은 행이
            # 다른 종류의 줄이 되므로, 이 줄이 다시 세울 칸의 위젯은 먼저 걷는다.
            for column in (COL_BYTE, COL_TREND, COL_TIME):
                if self.table.cellWidget(row, column) is not None:
                    self.table.removeCellWidget(row, column)
            if account is None:
                self._fill_storage_row(row, members, latest)
                continue
            sample = latest.get(account.account_id)
            name_item = QTableWidgetItem(account.name)
            # 정렬을 켜면 행 번호가 설정 순서와 달라진다. 행에서 계정을 찾을 때는
            # 반드시 이 id를 쓴다 (이름은 겹칠 수 있어 식별자가 못 된다).
            name_item.setData(Qt.UserRole, account.account_id)
            # 경로 열을 뺀 대신 경로·파일시스템·마운트 지점을 여기 붙인다.
            # 전체는 계정 상세 창에 그대로 있다.
            name_item.setToolTip(formatting.path_tooltip(account, sample))
            self.table.setItem(row, COL_NAME, name_item)
            # 성격은 수집 결과와 무관하므로 표본이 없어도 항상 채운다.
            kind_item = QTableWidgetItem(i18n.t(f"account.kind.{account.kind}"))
            kind_item.setToolTip(i18n.t("accounts.kind_hint"))
            self.table.setItem(row, COL_KIND, kind_item)

            if sample is None:
                for column in (COL_SIZE, COL_FORECAST):
                    item = QTableWidgetItem(dash)
                    self._style_value_item(item, column)
                    self.table.setItem(row, column, item)
                self.table.setCellWidget(row, COL_BYTE, widgets.UsageBar(None, tiers.UNKNOWN))
                self.table.setCellWidget(row, COL_TREND, self._spark_for(account.account_id))
                self.table.setCellWidget(row, COL_SCAN, self._scan_cell(account.account_id))
                # "아직 수집 전"은 '-' 로 두면 고장으로 읽힌다.
                self.table.setItem(
                    row, COL_TIME, QTableWidgetItem(i18n.t("dashboard.not_collected"))
                )
                continue

            if members:
                # 스토리지 줄 아래의 계정 - 스토리지의 숫자는 위 줄이 한 번 말한다.
                name_item.setText("    " + account.name)
                self._fill_member_row(row, account, sample, measured.get(account.account_id))
                continue

            # 퍼센트 왼쪽에 실제 크기를 둔다. "95%"만으로는 남은 것이 5GB인지
            # 5TB인지 알 수 없어 급한 정도를 판단할 수 없다.
            size_item = QTableWidgetItem(
                formatting.format_size_pair(sample.used_kb, sample.total_kb)
            )
            size_item.setToolTip(formatting.size_tooltip(sample))
            self._style_value_item(size_item, COL_SIZE)
            self.table.setItem(row, COL_SIZE, size_item)

            usage_bar = widgets.UsageBar(sample.byte_pct, sample.overall_tier, show_tier=True)
            # 등급 배지 열을 뺀 대신 등급 글자를 여기 붙인다 - 색만으로는
            # 경계값이 어느 쪽인지 말해 주지 못한다.
            usage_bar.setToolTip(
                tiers.display_text(sample.overall_tier, sample.byte_pct)
                + "\n" + formatting.size_tooltip(sample)
            )
            self.table.setCellWidget(row, COL_BYTE, usage_bar)
            self.table.setCellWidget(
                row, COL_TREND, self._spark_for(account.account_id, sample.overall_tier)
            )
            forecast = self._forecasts.get(account.account_id)
            forecast_item = QTableWidgetItem(formatting.format_forecast_cell(forecast))
            self._style_value_item(forecast_item, COL_FORECAST)
            forecast_item.setToolTip(
                formatting.format_forecast_tooltip(
                    forecast, self._config.settings.full_prediction_window_hours
                )
            )
            # 임박했으면 등급 색으로 눈에 띄게 한다.
            if forecast is not None and forecast.imminent.ok:
                imminent_tier = forecast_notify.forecast_tier(
                    forecast.imminent.hours_to_full, self._config.settings
                )
                if imminent_tier is not None:
                    forecast_item.setForeground(QColor(theme.tier_text(imminent_tier)))
            # 예측이 하나도 서지 않았으면 (`늘지 않음`, `표본 부족`) 흐리게 둔다.
            if not formatting.forecast_has_estimate(forecast):
                forecast_item.setForeground(QColor(theme.TEXT_FAINT))
            self.table.setItem(row, COL_FORECAST, forecast_item)
            self.table.setCellWidget(row, COL_SCAN, self._scan_cell(account.account_id))

            self._fill_time_cell(row, account, sample)

            # 주의 이상인 행만 옅게 칠한다. 정상까지 칠하면 색이 배경 소음이
            # 되어 정작 문제 있는 행이 묻힌다.
            self._tint_row(row, sample.overall_tier if sample.ok else tiers.UNKNOWN)

        self._summarize(every, latest)
        self._fit_home_columns()

    def _fill_time_cell(self, row: int, account, sample) -> None:
        """'최근 수집' 칸 - 계정 줄과 스토리지 아래 계정 줄이 같이 쓴다."""

        # 절대 시각보다 "얼마나 오래됐나"가 판단에 직접 쓰인다. 원본
        # 타임스탬프는 툴팁에 남긴다.
        #
        # 나이는 **지금** 센다 - 판정(`_freshness`)이 들고 있는 나이는 판정한 때의 것이다.
        # 예전에는 그것을 그대로 써서, 새로고침으로 df 를 방금 읽어도 칸은 창을 열 때의
        # '14분 전' 이었다 (`freshness.shown_age`).
        status_info = self._freshness.get(account.account_id)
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
        self.table.setItem(row, COL_TIME, time_item)
        # 지난 24시간을 한 시간 한 칸으로 (`visuals.CollectStrip`). 예전에는 24시간 중
        # 26% 만 모였을 때 '방금' 을 주황으로 칠했다 - 방금 모았다면서 경고 색이라
        # 무슨 뜻인지 읽히지 않았다. 빈 시간은 빈 칸으로 보인다. 실패한 표본은 칸 없이
        # 시각과 알약만 둔다 (그쪽이 할 말이 크다).
        hourly = status_info.hourly if (sample.ok and status_info is not None) else None
        if hourly or chip:
            if hourly:
                tip = i18n.t(
                    "freshness.strip_tip", hours=self._config.settings.freshness_window_hours,
                    coverage=int(status_info.coverage_pct or 0),
                ) + "\n" + tip
            strip = CollectStrip(hourly or [], text, alert=bool(chip), tooltip=tip, chip=chip)
            time_item.setText("")
            self.table.setCellWidget(row, COL_TIME, strip)

    def _storage_layout(self, accounts, latest) -> list:
        """표의 줄들 `[(계정 또는 None, 묶음), ...]` - 같은 스토리지의 계정들은 스토리지
        줄(계정 None) 하나 아래로 모은다.

        `df` 는 계정이 아니라 파일시스템을 잰다. 한 스토리지에 계정이 여럿이면 똑같은
        96% 가 여러 줄 떴고, 어느 계정이 그 스토리지를 채웠는지는 어디에도 없었다.
        묶음의 자리는 정렬에서 그 묶음의 첫 계정이 오는 자리다 - 정렬은 그대로 듣는다.
        묶음 안은 상세 스캔이 잰 크기가 큰 계정부터 (모르면 정렬 순서대로)."""

        groups = priority.storage_groups(
            [latest[a.account_id] for a in accounts if a.account_id in latest]
        )
        group_of = {account_id: tuple(group) for group in groups for account_id in group}
        measured = {
            item.account_id: item.measured_kb or 0
            for item in (getattr(self._overview, "accounts", None) or [])
        }
        by_id = {account.account_id: account for account in accounts}
        layout, done = [], set()
        for account in accounts:
            group = group_of.get(account.account_id)
            if group is None:
                layout.append((account, None))
                continue
            if group in done:
                continue
            done.add(group)
            members = [by_id[account_id] for account_id in group if account_id in by_id]
            order = {member.account_id: index for index, member in enumerate(accounts)}
            members.sort(key=lambda member: (-measured.get(member.account_id, 0),
                                             order[member.account_id]))
            layout.append((None, members))
            layout.extend((member, members) for member in members)
        return layout

    def _fill_storage_row(self, row: int, members, latest) -> None:
        """스토리지 줄 - 마운트 지점과 계정 수, 사용량·사용률·추세·FULL 예상 (한 번만)."""

        sample = latest[members[0].account_id]
        name = QTableWidgetItem(i18n.t(
            "home.storage_row", mount=sample.mount_point or sample.filesystem, count=len(members),
        ))
        font = name.font()
        font.setBold(True)
        name.setFont(font)
        name.setToolTip("\n".join(
            [f"{sample.filesystem} · {sample.mount_point}"] + [member.name for member in members]
        ))
        self.table.setItem(row, COL_NAME, name)
        self.table.setItem(row, COL_KIND, QTableWidgetItem(""))
        size_item = QTableWidgetItem(formatting.format_size_pair(sample.used_kb, sample.total_kb))
        size_item.setToolTip(formatting.size_tooltip(sample))
        self._style_value_item(size_item, COL_SIZE)
        self.table.setItem(row, COL_SIZE, size_item)
        usage_bar = widgets.UsageBar(sample.byte_pct, sample.overall_tier, show_tier=True)
        usage_bar.setToolTip(tiers.display_text(sample.overall_tier, sample.byte_pct))
        self.table.setCellWidget(row, COL_BYTE, usage_bar)
        self.table.setCellWidget(row, COL_TREND, self._spark_for(members[0].account_id, sample.overall_tier))
        forecast = self._forecasts.get(members[0].account_id)
        forecast_item = QTableWidgetItem(formatting.format_forecast_cell(forecast))
        self._style_value_item(forecast_item, COL_FORECAST)
        forecast_item.setToolTip(formatting.format_forecast_tooltip(
            forecast, self._config.settings.full_prediction_window_hours))
        if not formatting.forecast_has_estimate(forecast):
            forecast_item.setForeground(QColor(theme.TEXT_FAINT))
        self.table.setItem(row, COL_FORECAST, forecast_item)
        if self.table.cellWidget(row, COL_SCAN) is not None:
            self.table.removeCellWidget(row, COL_SCAN)
        for column in (COL_SCAN, COL_TIME):
            self.table.setItem(row, column, QTableWidgetItem(""))
        self._tint_row(row, sample.overall_tier)

    def _fill_member_row(self, row: int, account, sample, measured_kb) -> None:
        """스토리지 줄 아래의 계정 - 상세 스캔이 잰 그 계정의 크기와 스토리지 안 비중.

        스토리지의 사용률·추세·FULL 예상은 위 줄이 한 번 말한다. 계정 줄에 같은 96% 를
        되풀이하면 "이 계정이 96%" 로 읽힌다."""

        dash = i18n.t("common.none")
        used = sample.used_kb or 0
        if measured_kb and used:
            share = measured_kb / used
            # 비중은 옆 막대가 말한다 - 크기 칸에는 크기만.
            size_item = QTableWidgetItem(formatting.format_kb(measured_kb))
            size_item.setToolTip(i18n.t("home.account_share_tip", pct=f"{share * 100:.0f}"))
            self.table.setCellWidget(row, COL_BYTE, MiniBar(
                min(1.0, share), theme.ACCENT, f"{share * 100:.0f}%"))
        else:
            size_item = QTableWidgetItem(dash)
            size_item.setToolTip(i18n.t("home.account_share_unknown"))
            self.table.setItem(row, COL_BYTE, QTableWidgetItem(""))
        self._style_value_item(size_item, COL_SIZE)
        self.table.setItem(row, COL_SIZE, size_item)
        self.table.setItem(row, COL_TREND, QTableWidgetItem(""))
        self.table.setItem(row, COL_FORECAST, QTableWidgetItem(""))
        self.table.setCellWidget(row, COL_SCAN, self._scan_cell(account.account_id))
        self._fill_time_cell(row, account, sample)

    def _summarize(self, accounts, latest) -> None:
        """히어로의 요약을 낸다.

        **거른 목록이 아니라 늘 전체를 본다.** 찾기 칸에 한 계정만 남겨 놓고
        "모든 계정 정상" 을 읽으면, 보이지 않는 곳이 꽉 차 있어도 괜찮은 줄
        안다 - 멈춘 데이터를 보고 정상이라고 판단하는 것과 같은 종류의 사고다.
        """

        worst_tier = tiers.NORMAL
        worst_account_label: Optional[str] = None
        warn_or_worse_count = 0
        # 타일의 큰 숫자에 쓸 값 (가장 높은 사용률과 그 계정), 등급마다 계정 수.
        self._worst_pct: Optional[float] = None
        self._worst_account_name: Optional[str] = None
        self._worst_account_id: Optional[str] = None
        self._worst_tier = tiers.UNKNOWN
        self._tier_counts: Dict[str, int] = {}
        self._ok_count = 0
        self._failed_count = 0

        for account in accounts:
            sample = latest.get(account.account_id)
            if sample is None:
                continue
            if sample.byte_pct is not None and (
                self._worst_pct is None or sample.byte_pct > self._worst_pct
            ):
                self._worst_pct = sample.byte_pct
                self._worst_account_name = account.name
                self._worst_account_id = account.account_id
                self._worst_tier = sample.overall_tier
            if not sample.ok:
                self._failed_count += 1
                continue
            self._ok_count += 1
            self._tier_counts[sample.overall_tier] = self._tier_counts.get(sample.overall_tier, 0) + 1
            if needs_attention(sample):
                warn_or_worse_count += 1
            if tiers.severity(sample.overall_tier) > tiers.severity(worst_tier):
                worst_tier = sample.overall_tier
                worst_account_label = (
                    f"{account.name} "
                    f"({tiers.display_text(sample.overall_tier, sample.byte_pct)})"
                )

        self._update_summary(warn_or_worse_count, worst_account_label, worst_tier)

    # 숫자 열은 오른쪽으로 붙인다. 여러 계정을 위에서 아래로 훑을 때 자릿수가
    # 맞아야 "어느 쪽이 큰가"가 읽지 않고도 보인다. 왼쪽 정렬이면 `0.8 TB`와
    # `12.4 TB`의 시작점이 같아 매번 숫자를 읽어야 한다. FULL 예상('9일')도 숫자다.
    NUMERIC_COLUMNS = (COL_SIZE, COL_FORECAST)

    # 값이 없다는 뜻의 문구들. 실제 값과 같은 색으로 두면 눈이 먼저 가는 곳이
    # 흐려진다 - 대부분의 행이 `확인불가`인 환경(inode 미지원 파일시스템)에서
    # 특히 그렇다.
    @staticmethod
    def _is_placeholder(text: str) -> bool:
        return text in {
            i18n.t("common.none"),
            i18n.t("common.unknown_value"),
        }

    def _style_value_item(self, item, column: int) -> None:
        if column in self.NUMERIC_COLUMNS:
            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if self._is_placeholder(item.text()):
            item.setForeground(QColor(theme.TEXT_FAINT))

    def _align_header(self) -> None:
        """머리글을 그 칸 값과 같은 쪽으로 (점검 11) - 숫자 칸은 오른쪽, 나머지는 왼쪽.

        머리글은 모두 가운데였고 값은 왼쪽·오른쪽이 섞여, 머리글과 값이 서로 다른 줄에
        서 있었다."""

        for column in range(self.table.columnCount()):
            item = self.table.horizontalHeaderItem(column)
            if item is not None:
                side = Qt.AlignRight if column in self.NUMERIC_COLUMNS else Qt.AlignLeft
                item.setTextAlignment(side | Qt.AlignVCenter)




    def _tint_row(self, row: int, tier: str) -> None:
        """행 배경 색을 기록한다 (실제로 칠하는 것은 델리게이트).

        정상/확인불가는 칠하지 않는다 - 계정 대부분이 정상인 것이 보통이라
        전부 칠하면 색이 배경 소음이 되어 문제 있는 행이 오히려 묻힌다."""

        background = theme.row_tint(tier)
        if background is None:
            self._row_tints.pop(row, None)
        else:
            self._row_tints[row] = background

    def _update_summary(
        self, warn_or_worse_count: int, worst_account_label: Optional[str], worst_tier: str
    ) -> None:
        """머리줄의 계정 수·마지막 수집과 타일 둘(가장 찬 곳, 손볼 계정).

        **거른 목록이 아니라 늘 전체를 본다** (`_summarize`)."""

        self._counts_text = i18n.t(
            "home.counts", accounts=len(self._config.accounts), storages=self._storage_count() or "-",
        )
        if self.tabs.currentWidget() is not self._scan_page:
            self.page_header.set_subtitle(i18n.t("shell.home.sub", counts=self._counts_text))
        # 옆 메뉴 '홈' 옆에 손볼 계정 수 - 다른 화면에 있어도 급한 것이 있다는 것이 보인다.
        self.sidebar.home_item.set_badge(
            str(warn_or_worse_count) if warn_or_worse_count else "",
            widgets.UsageBar.PILL_TIERS.get(worst_tier, "tier_warn"),
        )
        self._update_collected_label()
        self._attention_count = warn_or_worse_count
        self._show_view_counts()

        fullest = self.tiles["fullest"]
        attention = self.tiles["attention"]
        # 손볼 계정은 가장 급한 등급의 색으로 물든다 (모두 정상이면 초록, 읽은 것이 없으면 안 물듦).
        attention.set_hue(theme.tier_hue(worst_tier) if self._ok_count else "")
        if not self._config.accounts:
            fullest.value.setText(i18n.t("common.none"))
            fullest.detail.setText(i18n.t("dashboard.no_accounts"))
            fullest.set_chips([])
            self.fullest_gauge.set_value(None, tiers.UNKNOWN)
            attention.value.setText("0")
            attention.set_chips([])
            return

        pct = self._worst_pct
        fullest.value.setText(f"{pct:.1f}%" if pct is not None else i18n.t("common.none"))
        tier = self._worst_tier
        kind = widgets.UsageBar.PILL_TIERS.get(tier, "tier_normal")
        fullest.set_chips([(tiers.label(tier), kind)] if pct is not None else [])
        self.fullest_gauge.set_value(pct, tier)
        forecast = self._forecasts.get(self._worst_account_id) if self._worst_account_id else None
        fullest.detail.setText(
            i18n.t("home.tile.fullest_detail", account=self._worst_account_name,
                   forecast=formatting.format_forecast_cell(forecast))
            if self._worst_account_name else ""
        )

        attention.value.setText(str(warn_or_worse_count))
        attention.side.setVisible(True)
        attention.side.setText(i18n.t("home.tile.attention_of", total=len(self._config.accounts)))
        chips = []
        for tier_code in (tiers.FULL, tiers.EMERGENCY, tiers.ALERT, tiers.WARN):
            count = self._tier_counts.get(tier_code, 0)
            if count or tier_code in (tiers.EMERGENCY, tiers.ALERT, tiers.WARN):
                chips.append((
                    i18n.t("home.tile.attention_chip", tier=tiers.label(tier_code), count=count),
                    widgets.UsageBar.PILL_TIERS[tier_code],
                ))
        attention.set_chips(chips)
        detail = i18n.t("home.tile.attention_detail", normal=self._tier_counts.get(tiers.NORMAL, 0))
        if self._failed_count:
            detail += i18n.t("home.tile.attention_failed", failed=self._failed_count)
        attention.detail.setText(detail)
        # 계정 하나에 한 몫 - 급한 등급부터 왼쪽에. 정상은 등급 색 그대로 두면 막대가
        # 초록 일색이 되어 급한 칸이 묻히므로 옅은 색, 수집 실패는 빈 칸(점선 없는 회색).
        segments = []
        for tier_code in (tiers.FULL, tiers.EMERGENCY, tiers.ALERT, tiers.WARN):
            count = self._tier_counts.get(tier_code, 0)
            if count:
                segments.append((count, 1.0, theme.tier_color(tier_code), theme.BORDER,
                                 i18n.t("home.tile.attention_chip", tier=tiers.label(tier_code),
                                        count=count)))
        normal = self._tier_counts.get(tiers.NORMAL, 0)
        if normal:
            segments.append((normal, 1.0, theme.tier_chip(tiers.NORMAL)[0], theme.BORDER,
                             i18n.t("home.tile.attention_detail", normal=normal)))
        if self._failed_count:
            segments.append((self._failed_count, 0.0, theme.BORDER, theme.BORDER,
                             i18n.t("home.tile.attention_failed", failed=self._failed_count).strip(" ·-")))
        attention.bar.set_segments(segments)

    def _update_collected_label(self) -> None:
        """화면 머리의 df 칩 - 지금 보이는 값을 언제 df 로 읽었나.

        수집이 멈췄으면 '늦음' 알약이 따로 선다 - 멈춘 데이터를 보고 "정상" 이라고
        판단하는 것이 가장 위험하다. 시각은 그대로 둔다 (점검 10, 예전에는 경고 문장이
        시각 자리를 차지했다). 긴 경고 문장은 툴팁에."""

        stamps = [sample.collected_at for sample in self._latest_samples.values() if sample.collected_at]
        newest = max(stamps, key=lambda stamp: formatting.to_local(stamp) or datetime.min) if stamps else None
        moment = formatting.to_local(newest) if newest else None
        if moment is None:
            text, state, tip = i18n.t("home.collected_never"), shell.DfChip.NEVER, ""
        else:
            age = (datetime.now(moment.tzinfo) - moment).total_seconds()
            text = i18n.t("home.df.text", time=moment.strftime("%H:%M"), age=freshness.format_age(age))
            state = shell.DfChip.FRESH
            tip = i18n.t("home.df.tip", time=moment.strftime("%Y-%m-%d %H:%M:%S"))
        late = ""
        warning = self._freshness_warning()
        if warning:
            state = shell.DfChip.LATE
            # 띄엄띄엄 모인 것(빈 시간)과 멈춘 것(늦음)은 다른 말이다.
            stalled = any(f.status in (freshness.STATUS_STALE, freshness.STATUS_NEVER)
                          for f in self._freshness.values() if f.needs_attention)
            late = i18n.t("home.df.late" if stalled else "home.df.gaps")
            tip = warning + ("\n" + tip if tip else "")
        self.df_chip.show_state(text, state, late, tip)

    def _storage_count(self) -> int:
        """지금 보고 있는 **스토리지** 수 (계정이 아니라).

        `priority._storage_key` 와 같은 기준으로 센다 - 같은 파일시스템·마운트·
        크기면 한 자리다. 판단이 두 곳에서 갈리면 우선순위 줄과 이 숫자가
        서로 다른 말을 하게 된다."""

        keys = set()
        for sample in self._latest_samples.values():
            if getattr(sample, "ok", True) is False:
                continue
            keys.add(priority._storage_key(sample))
        return len(keys)

    # -- 상세 스캔 현황 (스캔 탭이 넘겨 준다) -------------------------------
    def _show_new_runs(self, count: int) -> None:
        """옆 메뉴 'run 폴더' 옆 '새 N' - 지난 스캔 뒤 새로 생긴 run (그 쪽을 안 열어도 보인다)."""

        item = self.sidebar.scan_items[SCAN_TAB_RUNS]
        item.set_badge(i18n.t("shell.badge.new", count=count) if count else "", "change_up")
        item.setToolTip(i18n.t("shell.badge.new_runs_tip", count=count) if count else "")

    def _show_unread_count(self, account: str, count: int) -> None:
        """옆 메뉴 '못 읽은 곳 · 뺀 곳' 옆의 수 - 고른 계정에서 못 읽은 곳 (참고 · 뺀 곳은 세지 않는다)."""

        item = self.sidebar.scan_items[SCAN_TAB_UNREAD]
        item.set_badge("" if not count else f"{count:,}" if count < 1000 else "999+", "tier_warn")
        item.setToolTip(i18n.t("shell.badge.unread_tip", account=account, count=f"{count:,}") if count else "")

    def _on_overview_changed(self, overview) -> None:
        self._overview = overview
        self._show_overview(overview)

    def _show_overview(self, overview) -> None:
        """타일 둘(한 바퀴, 끝 예상), 오늘 밤 카드, 표의 '상세 스캔' 칸."""

        scan = self.tiles["scan"]
        scan.value.setText(f"{overview.percent}%")
        scan.side.setVisible(True)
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
        self._show_scan_tile_detail()
        self._show_change_tile(overview)

        self._show_tonight(overview)
        self._show_changes(overview)
        self._show_sidebar_status()
        # 스토리지 줄 아래 계정의 크기는 상세 스캔 현황에서 온다 - 그 크기가 바뀌었을 때만
        # 표를 다시 세운다. 예전에는 현황이 올 때마다(스캔 중 5초마다) 표 전체를 칸 위젯까지
        # 다시 만들었다 (계정 100개면 화면 스레드에서 0.1초 넘게, 실기는 더).
        measured = {item.account_id: item.measured_kb for item in overview.accounts}
        if (self._latest_samples and measured != self._drawn_measured
                and priority.storage_groups(list(self._latest_samples.values()))):
            self._render_table(self._latest_samples)
            return
        for row in range(self.table.rowCount()):
            account_id = self._account_id_at_row(row)
            if account_id and self._chip_key(account_id) != self._drawn_chips.get(account_id):
                self.table.setCellWidget(row, COL_SCAN, self._scan_cell(account_id))

    def _show_change_tile(self, overview) -> None:
        """'지난 스캔 대비' 타일 - 가장 많이 변한 계정 하나(큰 숫자 · 옆 이름)와 늘어난 · 줄어든 계정
        수 (막대 두 칸). 계정마다는 오른쪽 '용량 변화' 카드, 폴더까지는 상세 스캔 › 용량 변화 (타일을
        누르면 간다).

        **계정들을 더하지 않는다** (2026-12-21 사용자 "등록한 계정이 여러 파트 것일 수 있어 이들을
        통계 내는 과정이 필요 없다" - 예전에는 큰 숫자가 모든 계정 변화의 합, 막대가 늘어난 곳 합 /
        줄어든 곳 합이었다). 계정마다의 값은 `change_kb` (`scan_store.comparable_change` - 두 바퀴 다
        잰 곳끼리)."""

        tile = self.tiles["change"]
        compared = [item for item in overview.accounts if item.change_kb is not None]
        if not compared:
            tile.value.setText(i18n.t("common.none"))
            self._set_change_look(tile.value, "")
            tile.side.setVisible(False)
            tile.bar.set_segments([])
            tile.detail.setText(i18n.t("home.changes.empty"))
            return
        top = max(compared, key=lambda item: (abs(item.change_kb), item.change_kb))
        tile.value.setText(formatting.format_kb_delta(top.change_kb))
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
            return "\n".join(f"{item.name}  {formatting.format_kb_delta(item.change_kb)}" for item in ordered)

        segments = []
        if grew:
            segments.append((len(grew), 1.0, theme.CHANGE_UP_FILL, theme.BORDER,
                             i18n.t("home.tile.change_grew", count=len(grew)) + "\n" + names(grew)))
        if shrank:
            segments.append((len(shrank), 1.0, theme.CHANGE_DOWN_FILL, theme.BORDER,
                             i18n.t("home.tile.change_shrank", count=len(shrank)) + "\n" + names(shrank)))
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

    def _show_scan_tile_detail(self) -> None:
        """한 바퀴 타일의 설명 - 도는 중이면 어디를 재는지, 다 돌았으면 다음 바퀴가 언제인지, 아니면 상태별 계정 수."""

        scan = self.tiles["scan"]
        state = self._scan_banner
        if state is not None and state.running:
            scan.detail.setText(
                i18n.t("scan.scanning_now", path=self._short_scan_path(state.path))
                if state.path else i18n.t("scan.started")
            )
            scan.detail.setToolTip(state.path or "")
            return
        scan.detail.setToolTip("")
        overview = self._overview
        if overview is None:
            scan.detail.setText("")
            return
        if overview.next_start is not None:
            scan.detail.setText(i18n.t("shell.status.next_pass", when=scan_overview.next_start_text(overview)))
            return
        scan.detail.setText(i18n.t(
            "home.tile.scan_legend",
            done=overview.count(scan_overview.DONE), doing=overview.count(scan_overview.DOING),
            waiting=overview.count(scan_overview.WAITING), unseen=overview.count(scan_overview.UNSEEN),
        ))

    def _short_scan_path(self, path: str) -> str:
        """`계정 · 계정 안 경로` (가운데를 줄여 60자 안). 실기 경로는 길어 타일에서 세 줄로 접혔다."""

        owner = max(
            (account for account in self._config.accounts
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

    def _show_tonight(self, overview) -> None:
        widgets.clear_layout(self.tonight_rows)
        if not overview.nights:
            self.tonight_title.setText(
                i18n.t("home.tonight.title", night=i18n.t("overview.night.tonight"))
            )
            self.tonight_window.setText("")
            self.tonight_bar.setVisible(False)
            empty = QLabel(i18n.t("home.tonight.empty"))
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.tonight_rows.addWidget(empty)
            self._fit_right_column()
            return
        night = overview.nights[0]
        settings = self._config.settings
        axis_start, _axis_end = scan_overview.night_axis(
            night, settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour,
            scan_window.weekend_through(settings))
        self.tonight_title.setText(i18n.t(
            "home.tonight.title", night=scan_overview.night_name(night, overview.now),
        ))
        self.tonight_window.setText(i18n.t(
            "home.tonight.window", start=scan_overview.clock(axis_start),
            end=scan_overview.clock(night.closes),
        ))
        coverage = {item.account_id: item for item in overview.accounts}
        colors = theme.account_colors(scan_overview.color_order(self._config))   # 현황의 카드들과 같은 색
        self.tonight_bar.setVisible(True)
        self.tonight_bar.set_plan(axis_start, night.closes, max((slot.lane for slot in night.slots), default=0) + 1, [
            LaneSpan(slot.lane, slot.start, slot.end, colors.get(slot.account_id, theme.ACCOUNT_OTHER), slot.name,
                     slot.account_id, f"{scan_overview.slot_name(slot)}\n{scan_overview.slot_text(slot)}",
                     carries=slot.carries_over, resumes=slot.resumes) for slot in night.slots],
            now=overview.now if night.opens <= overview.now else None)
        for slot in night.slots:
            self.tonight_rows.addWidget(self._tonight_row(
                slot, coverage.get(slot.account_id), colors.get(slot.account_id, theme.ACCOUNT_OTHER), overview.now,
            ))
        self._fit_right_column()

    def _tonight_row(self, slot, item, color: str, now) -> QWidget:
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

    def _chip_key(self, account_id: str):
        """그 계정의 '상세 스캔' 칸에 들어갈 것 `(글, 종류, 옆 글)` - 없으면 None."""

        overview = self._overview
        if overview is None:
            return None
        item = next((entry for entry in overview.accounts if entry.account_id == account_id), None)
        if item is None:
            return None
        text, kind, note = scan_overview.home_chip(item, overview)
        return text, kind, note, item.done_dirs, item.total_dirs, item.estimated_total

    def _scan_cell(self, account_id: str) -> QWidget:
        """표의 '상세 스캔' 칸 - 알약(어디쯤인가)과 옆 글(오늘 밤 몇 번째 등).

        알약은 줄지 않는다 - 옆 글이 길면 옆 글을 '…' 로 줄인다 (예전에는 알약이 눌려
        '하는 중 950/1000' 이 '= 중 950/10(' 로 잘렸다)."""

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        box = QHBoxLayout(container)
        box.setContentsMargins(4, 8, 4, 8)
        box.setSpacing(8)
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
                label = widgets.ElidedLabel(note, natural_max=SCAN_NOTE_MAX)
                label.setObjectName("caption")
                box.addWidget(label)
            # 이번 바퀴 진행 - 넓은 화면에서 칸이 비지 않게. 좁으면 줄어 사라진다.
            box.addWidget(ProgressLine(
                done / total if total else 0.0,
                theme.ACCENT if done < total else theme.TEXT_FAINT,
                i18n.t("home.scan_line_tip", done=f"{done:,}", total=f"{total:,}",
                       estimated=i18n.t("home.scan_line_estimated") if estimated else ""),
            ), 1)
        return container

    # -- 이벤트 핸들러 --------------------------------------------------
    def _trigger_now(self) -> None:
        # 큰 파일·큰 폴더·run 이 아직 있나도 다시 본다 (stat 만) - 지운 것이 다음 스캔까지
        # 목록과 합계에 남지 않게 (`path_check`). df 와 따로 돈다.
        self._scan_tab.recheck_paths()
        if self._view_only:
            # 남기지는 못해도 df 는 묻는다 - 표는 지금 값, 추세·스캔은 남이 써 둔 결과 파일.
            self.status_bar_label.setText(i18n.t("dashboard.view_only_live"))
            self._refresh_table_from_store()
            self._scan_tab.refresh()
            self._measured_count = 0
            self._manual_refresh_at = time.monotonic()
            self._scheduler.trigger_now(live=True)
            return
        usage_log.record_soon(self._data_dir, usage_log.REFRESHED)
        if not self._scheduler.trigger_now():
            self.status_bar_label.setText(i18n.t("dashboard.already_measuring"))
            return
        self._manual_refresh_at = time.monotonic()
        self.status_bar_label.setText(i18n.t("dashboard.collecting"))
        self._measured_count = 0

    def _on_account_measured(self, record) -> None:
        """계정 하나의 df 가 끝났다 - 수집 한 바퀴를 기다리지 않고 그 줄부터 고친다.

        예전에는 새로고침을 누르면 df 뒤의 저장·알림·FULL 예측·홈 계산(30일 표본 읽기)과
        홈 다시 읽기까지 다 끝나야 표가 바뀌었다. df 는 계정마다 몇 초 안에 끝나는데
        화면은 그 몇 배를 기다렸다. 추세·예측 칸은 홈을 다시 읽을 때 함께 바뀐다."""

        if self._closed or record is None or not getattr(record, "account_id", None):
            return
        latest = dict(self._latest_samples or {})
        latest[record.account_id] = record
        self._latest_samples = latest
        self._measured_count += 1
        total = len(config_module.enabled_accounts(self._config))
        self.status_bar_label.setText(
            i18n.t("dashboard.measuring", done=min(self._measured_count, total), total=total))
        if not self._measured_timer.isActive():
            self._measured_timer.start()

    def _draw_measured(self) -> None:
        if self._latest_samples and not self._closed:
            self._render_table(self._latest_samples)

    def _toast_refreshed(self, records, seconds: float) -> None:
        """누른 새로고침이 끝났다 - 몇 계정을 몇 초에 읽었나 (못 읽은 것이 있으면 그 수도)."""

        failed = sum(1 for record in records if not record.ok)
        text = i18n.t("toast.refreshed", count=len(records), seconds=f"{seconds:.1f}")
        if failed:
            text += " · " + i18n.t("toast.refresh_failed_some", failed=failed)
        self.toast.show_text(text, "error" if records and failed == len(records) else "done")

    def _on_collection_finished(self, records: Optional[List[store.SampleRecord]]) -> None:
        self._measured_count = 0
        pressed, self._manual_refresh_at = self._manual_refresh_at, None
        if pressed is not None:
            if records is None:
                self.toast.show_text(i18n.t("toast.elsewhere"))
            else:
                self._toast_refreshed(records, time.monotonic() - pressed)
        # 수집 신선도를 다시 판정한다. 예전에는 창을 열 때 한 번뿐이라 '수집이 멈춰 있습니다'
        # 와 '최근 수집' 칸의 막대가 창을 연 순간에 굳어 있었다 (작업 스레드, 겹치면 건너뜀).
        self._freshness_reader.start()
        if getattr(records, "live", False):
            # df 만 다시 읽었다 (저장 안 함) - 표는 이미 `_on_account_measured` 가 고쳤다.
            failed = sum(1 for r in records if not r.ok)
            key = "dashboard.live_view_only" if self._view_only else "dashboard.live_elsewhere"
            self.status_bar_label.setText(i18n.t(key, count=len(records), failed=failed))
            if not self._view_only:
                self._on_collected_elsewhere(self._scheduler.newest_elsewhere())
            return
        if records is None:
            # 다른 곳(cron 등)이 방금 수집해서 건너뛰었다 (`CollectorWorker`).
            self.status_bar_label.setText(i18n.t("dashboard.collected_elsewhere"))
            self._on_collected_elsewhere(self._scheduler.newest_elsewhere())
            return
        # 방금 수집한 것보다 옛 홈을 보이지 않게, 그 시각을 알려 준다.
        self._refresh_table_from_store(
            max((r.collected_at for r in records), key=dashboard._utc, default=None)
        )
        failed = sum(1 for r in records if not r.ok)
        if failed:
            self.status_bar_label.setText(
                i18n.t("dashboard.collected_with_failures", count=len(records), failed=failed)
            )
        else:
            self.status_bar_label.setText(i18n.t("dashboard.collected", count=len(records)))

    def _on_collected_elsewhere(self, newest: Optional[str]) -> None:
        """남이 방금 수집한 표본을 홈이 이미 보여 주고 있으면 다시 읽지 않는다.

        창을 열면 홈 읽기와 첫 수집이 함께 시작되는데, cron 이 방금 수집했으면 창의
        수집은 건너뛴다. 그래도 늘 새로고침해서 창을 열 때마다 홈을 두 번 읽었다.
        홈 읽기가 아직 도는 중이면(창을 열 때는 대개 그렇다) 끝난 뒤에 견준다."""

        if newest is not None and self._dashboard_worker.is_running():
            self._newest_wanted = newest
            return
        if not dashboard.already_shows(self._dashboard_newest, newest):
            self._refresh_table_from_store(newest)

    def _on_collection_failed(self, message: str) -> None:
        self.status_bar_label.setText(i18n.t("dashboard.collect_error", message=message))
        if self._manual_refresh_at is not None:
            self._manual_refresh_at = None
            self.toast.show_text(i18n.t("toast.refresh_error", message=message), "error")

    def _open_account_dialog(self) -> None:
        if self._view_only:
            # 보기 전용(또는 계정을 고른) 창은 설정을 저장하지 않는다 - 고쳐 놓고 저장에서
            # 막히게 하지 않고 처음부터 말한다.
            from .. import admin_user

            self.toast.show_text(i18n.t("accounts.view_only_blocked", admins=admin_user.label(
                admin_user.admins_of(self._config.settings))))
            return
        usage_log.record_soon(self._data_dir, usage_log.ACCOUNTS_OPENED)
        dialog = AccountDialog(self._data_dir, self._config, parent=self)
        before = len(self._config.accounts)
        if dialogs.run(dialog):
            self._config = config_module.load_config(self._data_dir)
            # 계정 수가 언제 어떻게 늘었나. "몇 명이 쓰나" 와 함께 이 도구가
            # 자리를 잡는지 보여 주는 숫자다 - 이름은 정의만 되어 있고 한 번도
            # 기록되지 않았다.
            usage_log.record_soon(
                self._data_dir, usage_log.ACCOUNT_CHANGED,
                detail=f"{before}->{len(self._config.accounts)}",
            )
            i18n.set_language(self._config.settings.language)
            for code, action in self._language_actions.items():
                action.setChecked(code == i18n.get_language())
            self.retranslate()
            self._refresh_table_from_store()
            self._scan_tab.refresh()
            self._scheduler.restart_with_current_interval()

    def _open_reports_dialog(self) -> None:
        usage_log.record_soon(self._data_dir, usage_log.REPORT_VIEWED)
        dialogs.run(ReportsDialog(self._data_dir, self._config, parent=self))

    def _open_search_dialog(self) -> None:
        # 검색을 **했다는 사실**만 남긴다. 무엇을 찾았는지는 남기지 않는다 -
        # 운영 판단에 필요한 것은 이 기능을 쓰는 사람이 있느냐까지다.
        from .search_dialog import SearchDialog

        usage_log.record_soon(self._data_dir, usage_log.SEARCH_USED)
        dialogs.run(SearchDialog(self._data_dir, self._config, parent=self))

    def _spark_for(self, account_id: str, tier: str = tiers.UNKNOWN):
        """표 칸에 들어갈 작은 추세선.

        이력이 없으면 빈 것을 준다 - 칸을 비워 두면 열이 들쭉날쭉해 보이고,
        "이 계정만 뭔가 잘못됐나" 로 읽힌다."""

        from .trend_view import Sparkline

        spark = Sparkline()
        spark.set_series(self._trends.get(account_id), tier)
        return spark

    def _open_trend_dialog(self) -> None:
        """지금 고른 계정의 용량 추세.

        표의 작은 선은 모양만 말한다 - 숫자와 축이 필요하면 여기로 온다."""

        from .trend_dialog import TrendDialog

        dialogs.run(TrendDialog(
            self._data_dir, self._config,
            account_id=self._account_id_at_row(self.table.currentRow()) or "",
            parent=self,
        ))

    def _open_data_dialog(self) -> None:
        """데이터 폴더 창. 읽기는 창 안의 작업 스레드가 한다."""

        from .data_dialog import DataFolderDialog

        usage_log.record_soon(self._data_dir, usage_log.DATA_VIEWED)
        dialogs.run(DataFolderDialog(self._data_dir, self._config, parent=self))

    def _open_load_dialog(self) -> None:
        """서버 부하 이력 창 - 위쪽에 지금 스캔 세기와 '스캔 세기' 단추 (`speed_dialog`).

        수집기가 남긴 기록만 읽는다 - 창을 연다고 새로 재지 않는다."""

        from .load_dialog import LoadDialog

        dialog = LoadDialog(self._data_dir, self._config, parent=self, view_only=self._view_only)
        dialogs.run(dialog)
        if dialog.speed_changed:
            self._on_speed_saved()

    def _on_speed_saved(self) -> None:
        """스캔 세기를 저장했다 (부하 창이든 상세 스캔 머리든) - 창이 쥔 설정도 새로
        (상세 스캔·창이 띄우는 스캔이 쓴다)."""

        self._config = config_module.load_config(self._data_dir)
        self._scan_tab.show_speed()
        self._scan_tab.refresh()

    def _open_diagnostics(self):
        """'진단' 창 - 점검은 자식 프로세스가 (`diagnostics_dialog`), 창은 굳지 않는다.

        2026-12-16 실기: 화면 스레드에서 점검을 다 하고 QMessageBox 로 띄우다 창이 세그폴트로
        꺼졌다. 모달이 아니라 다시 누르면 같은 창을 앞으로 가져와 다시 점검한다."""

        from .diagnostics_dialog import DiagnosticsDialog

        dialog = getattr(self, "_diagnostics_dialog", None)
        if dialog is None or sip.isdeleted(dialog):
            dialog = DiagnosticsDialog(self._data_dir, parent=self)
            self._diagnostics_dialog = dialog
        dialog.start()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _open_report_issue(self):
        """넘길 한 줄과 복사 단추만 - 자세한 줄은 `logs/feedback-<호스트>.log` 에."""

        from .report_issue import ReportIssueDialog

        dialog = ReportIssueDialog(self._feedback_log, self, data_dir=self._data_dir)
        dialogs.run(dialog)
        return dialog

    def _show_report_badge(self) -> None:
        """옆 메뉴 '오류 보고' 오른쪽 빨간 숫자 - 적힌 줄 수 (같은 자리는 1분에 한 번)."""

        item = self.sidebar.tool_items.get("report")
        log = self._feedback_log
        if item is None:
            return
        if log is None or not log.reported:
            item.set_badge("")
            item.setToolTip(i18n.t("report_issue.badge_none"))
            return
        item.set_badge(str(log.reported) if log.reported < 100 else "99+", "alarm")
        item.setToolTip(i18n.t("report_issue.badge_tip", error=log.counts["E"],
                               warn=log.counts["W"], slow=log.slow))



    def _open_account_detail(self, row: int, _column: int = 0) -> None:
        """계정 하나에 대해 아는 것 전부를 한 창에 모아 보여 준다."""

        account_id = self._account_id_at_row(row)
        if account_id:
            self._open_account_detail_for(account_id)

    def _open_account_detail_for(self, account_id: str) -> None:
        """계정 하나의 상세 - 큰 창 안의 쪽으로 (홈 표에서 걸러 숨긴 계정이어도 연다)."""

        from .account_detail_dialog import AccountDetailDialog

        usage_log.record_soon(self._data_dir, usage_log.ACCOUNT_VIEWED)
        page = AccountDetailDialog(
            self._data_dir, lambda: self._config, account_id, parent=self
        )
        # 창의 탭을 옮기는 것은 창의 일이다 - 쪽이 직접 만지면 둘을 따로 옮길 수 없게 된다.
        page.open_scan_requested.connect(self._show_account_in_scan_tab)
        page.open_requested.connect(self._open_requested)
        self._push_page(page)

    def _open_tree_page(self, account_id: str) -> None:
        """폴더 펼쳐 보기 - 큰 창 안의 쪽으로 (계정 상세 · 상세 스캔에서)."""

        from .tree_dialog import TreeDialog

        self._push_page(TreeDialog(self._data_dir, self._config, account_id=account_id, parent=self))

    def _open_trend_page(self, account_id: str) -> None:
        from .trend_dialog import TrendDialog

        self._push_page(TrendDialog(self._data_dir, self._config, account_id=account_id, parent=self))

    def _open_requested(self, kind: str, account_id: str) -> None:
        """안내 창 · 계정 상세가 '이것을 열어 달라' 했다 - 큰 창 안의 쪽으로 연다.

        예전에는 대화상자 안에서 다음 대화상자를 열어 안내 -> 계정 -> 폴더 펼쳐 보기처럼
        창이 겹겹이 쌓였다 (닫을 때도 하나씩). 그다음에는 앞 창을 닫고 다음 창을 열었는데,
        그러면 폴더를 보다가 계정 상세로 돌아갈 길이 없었다. 이제 계정 상세 · 폴더 펼쳐 보기 ·
        추세는 큰 창 안의 쪽이고 화면 머리의 '뒤로' 로 온 곳에 돌아간다. 안내 창은 닫힌 뒤에
        연다 (그래서 한 박자 뒤)."""

        QTimer.singleShot(0, lambda: self._open_now(kind, account_id))

    def _open_now(self, kind: str, account_id: str) -> None:
        from .account_detail_dialog import OPEN_ACCOUNT, OPEN_SETTINGS, OPEN_TREE, OPEN_TREND

        if kind == OPEN_SETTINGS:
            self._open_account_dialog()
        elif kind == OPEN_ACCOUNT:
            self._open_account_detail_for(account_id)
        elif kind == OPEN_TREE:
            self._open_tree_page(account_id)
        elif kind == OPEN_TREND:
            self._open_trend_page(account_id)

    def _show_account_in_scan_tab(self, account_id: str) -> None:
        self._scan_tab.select_account(account_id)
        self.tabs.setCurrentIndex(self.tabs.indexOf(self._scan_page))

    def _account_id_at_row(self, row: int):
        """표의 행 번호로 계정 id를 찾는다 (정렬돼 있어도 안전)."""

        if row < 0:
            return None
        item = self.table.item(row, COL_NAME)
        return item.data(Qt.UserRole) if item is not None else None

    def _on_table_selection_changed(self) -> None:
        """홈 표에서 행을 고르면 상세 스캔 탭의 계정도 같이 맞춘다."""

        account_id = self._account_id_at_row(self.table.currentRow())
        if account_id:
            # 콤보를 맞추는 것도, 증감 표를 다시 그리는 것도 탭이 알아서 한다.
            self._scan_tab.select_account(account_id)
















    def _update_home_scan_banner(self, state) -> None:
        """스캔 탭이 보내 온 "지금 도는가" - 한 바퀴 타일의 설명 줄에 쓴다.

        스캔 탭이 위젯을 직접 만지지 않고 값만 보내 온다 - 그래야 두 화면을
        따로 옮길 수 있다."""

        self._scan_banner = state
        self._show_scan_tile_detail()
        self._show_sidebar_status()

    def _on_page_changed(self, _index: int) -> None:
        """옆 메뉴와 화면 머리를 지금 쪽에 맞춘다. 찾기 칸은 홈 표에만 듣는다.

        쌓인 쪽 밖(홈 · 상세 스캔)으로 옮겨 왔으면 쌓인 쪽은 모두 치운다 - 옆 메뉴, 타일,
        '상세 스캔에서 보기' 어느 길로 왔든."""

        if self._trail and self.tabs.currentWidget() not in self._trail_pages():
            self._clear_trail()
        self._show_page_header()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt 콜백 이름 규칙)
        """창을 닫을 때 우리가 띄운 작업을 확실히 정리한다.

        예전에는 중지 '요청'만 써 두고 바로 닫았는데, 그러면 `du`가 계속 돌았다.
        요청은 체크포인트 **사이**에서만 확인되는데 시간의 대부분은 `du`가 도는
        중이고, 창이 닫히면 파이썬이 종료되면서 daemon 스레드는 잘리지만 자식
        프로세스는 init에 재부모화되어 끝까지 돈다. 사용자에게는 "껐는데도
        파일서버가 계속 느린" 상태로 나타난다.
        """

        if self._scan_tab.is_scan_running():
            answer = QMessageBox.question(
                self,
                i18n.t("scan.close_while_running_title"),
                i18n.t("scan.close_while_running_body"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return

        self._scheduler.stop()
        # 닫힌 뒤 끝나는 df 가 숨은 창의 표를 다시 세우지 않게.
        self._closed = True
        self._measured_timer.stop()
        self._scan_tab.shutdown()
        # 맡겨 둔 사용 기록을 마저 쓴다 (`usage_log.record_soon`). 오래 붙잡지는 않는다.
        usage_log.flush(timeout=2.0)
        super().closeEvent(event)

