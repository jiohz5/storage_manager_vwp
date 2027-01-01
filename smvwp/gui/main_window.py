"""본 창 - 옆 메뉴와 두 쪽(홈 / 상세 스캔)을 놓고, 읽은 것을 나눠 주고, 창을 연다.

그리는 것은 저마다의 파일이 한다: 홈 타일 `home_tiles`, 계정 표 `home_table`, 오른쪽 카드 `home_cards`,
상세 스캔 `scan_tab`, 옆 메뉴와 화면 머리 `shell`, 창 안에 쌓이는 쪽 `page_trail`. 홈의 셈은 `home_summary`.

DESIGN.md 2부 6절은 "대시보드 단일 화면(탭 없음)"으로 결정했었다. 실제로 써
보니 **상세 스캔 영역이 세로 공간을 너무 많이 가져가** 매일 보는 현황이 가끔
보는 스캔에 밀렸다. 스플리터로 비율을 조절하게 해 봤지만 그건 "매번 사용자가
정리해야 한다"는 뜻이라 근본 해결이 아니었다. 그래서 탭 둘로 나눴다 (3부
"화면 구조 - 단일 화면에서 탭 둘로" 참고).

유지되는 것:
- "한눈 요약 우선": 홈 최상단에 타일 넷(가장 찬 곳, 손볼 계정, 상세 스캔 한 바퀴,
  지난 스캔 대비) - 2026-11 개편 전에는 히어로 하나였다 (`_build_home` 참고).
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
from ..qt.QtCore import QTimer
from ..qt.QtWidgets import (
    QAction,
    QActionGroup,
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from .. import config as config_module
from .. import (
    action_guide,
    dashboard,
    feedback,
    formatting,
    freshness,
    home_summary,
    i18n,
    scope,
    store,
    usage_log,
)
from ..scheduler import CollectorScheduler, DashboardWorker, ThreadWorker
from . import dialogs, icons, shell, stall_watch, theme, widgets
from .account_dialog import AccountDialog
from .first_run import FirstRunDialog
from .home_page import HomePage
from .home_tiles import CHANGE, SCAN
from .page_parts import TAB_GROWTH as SCAN_TAB_GROWTH
from .page_parts import TAB_KEYS as SCAN_PAGE_KEYS
from .page_parts import TAB_RUNS as SCAN_TAB_RUNS
from .page_parts import TAB_UNREAD as SCAN_TAB_UNREAD
from .page_trail import PageTrail
from .reports_dialog import ReportsDialog
from .scan_tab import ScanTab

logger = logging.getLogger(__name__)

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


# df 가 끝난 계정을 모아 그리는 간격 (ms). 사람 눈에는 바로이고, 몰려 와도 한 번 그린다.
MEASURED_DRAW_MS = 150


def is_writable(data_dir: Path) -> bool:
    """이 사람이 데이터 폴더에 쓸 수 있나 (`os.access` 한 번). 폴더가 아직 없으면 그 위를 본다."""

    path = Path(data_dir)
    while not path.exists() and path != path.parent:
        path = path.parent
    return os.access(str(path), os.W_OK)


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
        self._scan_banner = None
        self._summary = home_summary.Summary()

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
        # 큰 창 안에 쌓이는 쪽 (계정 상세 -> 폴더 펼쳐 보기 ...).
        self._trail = PageTrail(self.tabs, self)
        self._trail.changed.connect(self._show_page_header)

        self.tabs.addTab(self._build_home(), "")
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

    def _build_home(self) -> QWidget:
        """홈 쪽(`home_page.HomePage`)을 세우고 누른 것이 어디로 가는지 잇는다."""

        home = self.home_page = HomePage()
        self.home_tiles, self.account_list, self.home_column = home.tiles, home.accounts, home.column
        self.table = self.account_list.table
        self.home_tiles.chosen.connect(self._on_tile)
        # 홈 표에서 행을 고르면 상세 스캔 탭의 계정도 같이 맞춘다 - 콤보를 맞추는 것도, 증감 표를
        # 다시 그리는 것도 탭이 알아서 한다.
        self.table.account_chosen.connect(self._scan_tab.select_account)
        self.table.account_opened.connect(self._open_account_detail_for)
        self.account_list.empty.action.connect(self._open_account_dialog)
        self._scan_tab.no_accounts.action.connect(self._open_account_dialog)
        self.home_column.priority.chosen.connect(self._open_guide)
        self.home_column.changes.chosen.connect(self._open_growth)
        return home

    def _on_tile(self, key: str) -> None:
        """타일을 누르면 - 지난 스캔 대비는 상세 스캔 › 용량 변화로, 한 바퀴는 현황으로 (손볼 계정은 홈 안에서)."""

        if key == CHANGE:
            self._on_sidebar_chosen(shell.SCAN, SCAN_TAB_GROWTH)
        elif key == SCAN:
            self._show_scan_page()

    def _show_scan_page(self) -> None:
        self.tabs.setCurrentWidget(self._scan_page)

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

        self.back_btn = QPushButton()
        self.back_btn.setProperty("role", "quiet")
        self.back_btn.setIcon(icons.icon("back", theme.TEXT))
        self.back_btn.clicked.connect(lambda: self._trail.back())

        # df 칩 - 표마다 '최근 수집' 을 읽지 않아도 지금 값이 언제 것인지 보인다. 수집이
        # 멈췄으면 '늦음' 알약이 따로 선다 (시각은 그대로, `_update_collected_label`).
        self.df_chip = shell.DfChip()

        # 계정이 스물을 넘으면 눈으로 찾는 것이 일이 된다. 이름이나 경로 조각을
        # 치면 그것만 남는다 - 표를 다시 그리기만 하므로 DB 를 다시 읽지 않는다.
        self.filter_edit = QLineEdit()
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setMinimumWidth(180)
        self.filter_edit.setMaximumWidth(240)
        self.filter_edit.textChanged.connect(lambda text: self.account_list.set_filter(text))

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
        if page in self._trail:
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
    # 창 안에 쌓이는 쪽의 화면 머리 그림 (계정 상세 · 폴더 펼쳐 보기 · 추세)
    _PAGE_ICONS = (("AccountDetailDialog", "users"), ("TreeDialog", "folder"), ("TrendDialog", "trend"))

    def _on_crumb(self) -> None:
        """화면 머리 위 작은 글 - 쌓인 쪽이면 온 곳으로, 상세 스캔 쪽이면 현황으로."""

        if self.tabs.currentWidget() in self._trail:
            self._trail.back()
        else:
            self._on_sidebar_chosen(shell.SCAN, 0)

    def _page_name(self, page) -> str:
        """온 곳의 이름 - 화면 머리의 작은 글과 '뒤로' 의 툴팁."""

        if page is self._scan_page:
            index = self._scan_tab.current_page()
            key = SCAN_PAGE_KEYS[index] if 0 <= index < len(SCAN_PAGE_KEYS) else SCAN_PAGE_KEYS[0]
            return i18n.t(key)
        if page in self._trail:
            return page.windowTitle()
        return i18n.t("tab.home")

    def _show_trail_header(self, page) -> None:
        color = shell.SCAN if self._trail.root is self._scan_page else shell.HOME
        icon = dict(self._PAGE_ICONS).get(type(page).__name__, "doc")
        back_to = self._page_name(self._trail.origin_of(page))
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
        percent = self._overview.percent if self._overview is not None else None
        self.sidebar.scan_head.set_note("" if percent is None else f"{percent}%")
        self.sidebar.scan_head.set_progress(percent)

    def _open_growth(self, account_id: str) -> None:
        self._scan_tab.open_growth(account_id)
        self._show_scan_page()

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
        self.filter_edit.setPlaceholderText(i18n.t("dashboard.filter"))
        self.collect_btn.setText(i18n.t("dashboard.btn.collect_now"))
        self.back_btn.setText(i18n.t("common.back"))
        self.collect_btn.setToolTip(i18n.t("dashboard.btn.collect_now_tooltip"))
        self.home_tiles.retranslate()
        self.account_list.retranslate()
        self.account_list.show_counts(len(self._config.accounts), self._summary.attention)
        self.home_column.retranslate(self._config.settings.detail_scan_max_age_days)
        self._update_collected_label()
        self._scan_tab.retranslate()
        self._tell_no_accounts()
        if self._overview is not None:
            self._show_overview(self._overview)
        self._show_sidebar_status()
        self._show_page_header()

    def _tell_no_accounts(self) -> None:
        """계정이 하나도 없을 때 홈의 표 자리와 상세 스캔에 서는 안내 - 더할 수 있는 사람에게만 단추."""

        from .. import admin_user

        if self._view_only:
            hint = i18n.t("home.empty.view_only", admins=admin_user.label(admin_user.admins_of(self._config.settings)))
            button = ""
        else:
            hint, button = i18n.t("home.empty.hint"), i18n.t("home.empty.button")
        for place in (self.account_list.empty, self._scan_tab.no_accounts):
            place.say(i18n.t("home.empty.title"), hint, button)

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
        self.home_column.priority.restyle()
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
        self._trail.close_all()
        self.retranslate()
        self._render_table(self._latest_samples)
        self._scan_tab.refresh()

    # -- 데이터 갱신 ----------------------------------------------------
    def _refresh_priority(self, plan) -> None:
        self.home_column.show_plan(plan)

    def _open_guide(self, chosen) -> None:
        """'무엇부터 할까' 의 한 줄을 눌렀다 - 그 상황과 할 일을 자세히."""

        from .action_dialog import ActionDialog

        what = {"guide": chosen} if isinstance(chosen, action_guide.Guide) else {"action": chosen}
        dialog = ActionDialog(self._data_dir, lambda: self._config, parent=self, **what)
        usage_log.record_soon(self._data_dir, usage_log.GUIDE_OPENED, detail=chosen.kind)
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
        self.account_list.show_loading()
        if not self._latest_samples:
            self.home_tiles.show_loading()

    def _on_dashboard_progress(self, index: int, total: int, key: str) -> None:
        self.account_list.show_loading(i18n.t(key), index, total)

    def _on_dashboard_ready(self, data) -> None:
        stall_watch.mark("홈 데이터")
        self.account_list.hide_loading()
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
        self.account_list.hide_loading()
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

    def _render_table(self, latest: Dict[str, store.SampleRecord]) -> None:
        """계정 표와 타일 둘(가장 찬 곳 · 손볼 계정)을 손에 든 값으로 다시 그린다 - 아무것도 읽지 않는다."""

        self.home_page.show_home(home_summary.Home(
            self._config, latest, self._forecasts, self._trends, self._freshness, self._overview))
        self._show_summary(home_summary.summarize(self._config.accounts, latest))

    def _show_summary(self, summary) -> None:
        """머리줄의 계정 수·마지막 수집과 타일 둘(가장 찬 곳, 손볼 계정)."""

        self._summary = summary
        # 아직 df 를 한 번도 못 읽었으면 스토리지 수는 말하지 않는다 ('스토리지 -곳').
        storages = home_summary.storage_count(self._latest_samples)
        self._counts_text = i18n.t("home.counts" if storages else "home.counts_short",
                                   accounts=len(self._config.accounts), storages=storages)
        if self.tabs.currentWidget() is not self._scan_page:
            self.page_header.set_subtitle(i18n.t("shell.home.sub", counts=self._counts_text))
        # 옆 메뉴 '홈' 옆에 손볼 계정 수 - 다른 화면에 있어도 급한 것이 있다는 것이 보인다.
        self.sidebar.home_item.set_badge(
            str(summary.attention) if summary.attention else "",
            widgets.UsageBar.PILL_TIERS.get(summary.most_urgent, "tier_warn"),
        )
        self._update_collected_label()
        self.account_list.show_counts(len(self._config.accounts), summary.attention)
        self.home_tiles.show_usage(summary, len(self._config.accounts), self._forecasts.get(summary.fullest_id))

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
        warning = freshness.warning_text(self._freshness.values(),
                                         self._config.settings.freshness_window_hours)
        if warning:
            state = shell.DfChip.LATE
            # 띄엄띄엄 모인 것(빈 시간)과 멈춘 것(늦음)은 다른 말이다.
            stalled = any(f.status in (freshness.STATUS_STALE, freshness.STATUS_NEVER)
                          for f in self._freshness.values() if f.needs_attention)
            late = i18n.t("home.df.late" if stalled else "home.df.gaps")
            tip = warning + ("\n" + tip if tip else "")
        self.df_chip.show_state(text, state, late, tip)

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
        """타일 둘(한 바퀴, 지난 스캔 대비), 오른쪽 카드 둘, 표의 '상세 스캔' 칸."""

        self.home_tiles.show_scan(overview, self._scan_banner, self._config.accounts)
        self.home_tiles.show_change(overview)
        self.home_column.show_overview(overview, self._config)
        self._show_sidebar_status()
        self.account_list.show_overview(overview)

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

    def _open_trend_dialog(self) -> None:
        """지금 고른 계정의 용량 추세.

        표의 작은 선은 모양만 말한다 - 숫자와 축이 필요하면 여기로 온다."""

        from .trend_dialog import TrendDialog

        dialogs.run(TrendDialog(
            self._data_dir, self._config,
            account_id=self.table.account_at(self.table.currentRow()) or "",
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
        self._trail.push(page)

    def _open_tree_page(self, account_id: str) -> None:
        """폴더 펼쳐 보기 - 큰 창 안의 쪽으로 (계정 상세 · 상세 스캔에서)."""

        from .tree_dialog import TreeDialog

        self._trail.push(TreeDialog(self._data_dir, self._config, account_id=account_id, parent=self))

    def _open_trend_page(self, account_id: str) -> None:
        from .trend_dialog import TrendDialog

        self._trail.push(TrendDialog(self._data_dir, self._config, account_id=account_id, parent=self))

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
        self._show_scan_page()


    def _update_home_scan_banner(self, state) -> None:
        """스캔 탭이 보내 온 "지금 도는가" - 한 바퀴 타일의 설명 줄에 쓴다.

        스캔 탭이 위젯을 직접 만지지 않고 값만 보내 온다 - 그래야 두 화면을
        따로 옮길 수 있다."""

        self._scan_banner = state
        self.home_tiles.show_scan_detail(self._overview, state, self._config.accounts)
        self._show_sidebar_status()

    def _on_page_changed(self, _index: int) -> None:
        """옆 메뉴와 화면 머리를 지금 쪽에 맞춘다. 찾기 칸은 홈 표에만 듣는다."""

        self._trail.leave_if_outside()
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
