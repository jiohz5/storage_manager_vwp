"""야간 상세 스캔 탭.

## 왜 창에서 떼어 냈는가

`main_window.py` 가 1,772줄에 클래스 하나였다. 그중 스캔 화면이 660줄로 가장
큰 덩어리인데, 홈 탭과 섞여 있어 어느 쪽을 고치든 다른 쪽을 읽어야 했다.

떼어 내면서 **경계를 신호로 바꿨다.** 예전에는 이 코드가 홈 탭의 배너 위젯과
창의 상태 줄을 직접 만졌는데, 그러면 둘을 따로 옮길 수 없다. 지금은 값만
내보내고 그리기는 창이 한다:

- `status_message` - 상태 줄에 쓸 한 줄
- `banner_changed` - 홈 탭 배너에 필요한 값 (`BannerState`)

## 설정을 붙잡아 두지 않는다

`self._config` 로 들고 있으면 계정 대화상자에서 설정이 바뀌었을 때 낡은 것을
계속 쓴다. `get_config()` 로 그때그때 받아 온다 - 작업 스레드들이 이미 같은
방식이다.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from typing import Optional

from ..qt.QtCore import Qt, QTimer, pyqtSignal
from ..qt.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import auto_scan, config as config_module, cron_status, formatting, i18n
from .. import nightly_scan, path_check, pick_scan, procio, run_history, scan_digest, scan_overview, scan_store
from .. import cleanup_guide, qt, scan_window, unread, usage_log
from ..scheduler import NightlyScanWorker, ScanStatusWorker, ThreadWorker
from .guide_page import GuidePage
from .accounts_page import AccountsPage
from .empty_state import EmptyState
from .files_page import LargeDirsPage, LargeFilesPage
from .growth_page import GrowthPage
from .overview_page import OverviewPage
from .page_parts import (
    TAB_ACCOUNTS, TAB_DIRS, TAB_GROWTH, TAB_GUIDE, TAB_KEYS, TAB_LARGE, TAB_OVERVIEW, TAB_OWNERS, TAB_RECENT, TAB_RUNS,
    TAB_SUMMARY, TAB_UNREAD, TAB_VERIFY, entry_for, status_text,
)
from .people_page import PeoplePage
from .recent_page import RecentPage
from .runs_page import RunsPage
from .scan_progress_dialog import ScanProgressDialog
from .summary_page import SummaryPage
from .overview_widgets import Chip
from .unread_page import UnreadPage
from .verify_page import VerifyPage
from . import dialogs, icons, now_strip, path_actions, stall_watch, theme

logger = logging.getLogger(__name__)


# 백업 대조를 못 읽었으면 이만큼 뒤에 다시 (스냅샷은 5초마다 오지만 대조는 NFS 에서 수 MB).
HEALTH_RETRY_SECONDS = 60.0


class _HealthWorker(ThreadWorker):
    """백업 대조(`health.check_all`)를 작업 스레드에서 - 정리 지침과 run 폴더의 백업 칸이 쓴다.

    야간 스캔이 남긴 결과가 입력과 같으면 그것을 읽을 뿐이지만, 어긋나면 두 계정의 기록을
    전부 읽는다 (NFS 에서 수 MB). 창이 굳지 않게 스레드에서, 다시 대조할 것이 있으면 그 대조는 자식
    프로세스에서 (`apart` - 2026-12-14, 스레드여도 GIL 을 쥐어 화면이 멈췄다).

    DB 가 바빠 못 읽으면 실패로 알린다 (`KEEP_LAST_ON_BUSY` 를 쓰지 않는다) - 지난 결과로 답하면 탭이 새 바퀴를
    견준 것인 줄 알고 다시 보지 않는다. 지난 것은 탭이 들고 있다."""

    THREAD_NAME = "smvwp-health"
    COALESCE = True

    def _work(self, data_dir, config, cache):
        from .. import health

        return health.check_all(data_dir, config, cache=cache, apart=True)


class _RunInsideWorker(ThreadWorker):
    """run 하나 안의 큰 폴더 (`scan_store.subtree`) - 고를 때마다 한 번, 마지막 것만."""

    THREAD_NAME = "smvwp-run-inside"
    COALESCE = True

    def _work(self, data_dir, account_id, generation, path, min_kb):
        with scan_store.session(data_dir) as conn:
            rows = scan_store.subtree(conn, account_id, generation, path, min_kb)
            return path, [dict(row) for row in rows]

# 스캔이 도는 동안에는 촘촘히, 멈춰 있으면 느슨하게 본다. 조회 하나가 계정마다
# 십여 개의 쿼리라 NFS 위에서는 이 간격이 그대로 부담이 된다.
SCAN_STATUS_REFRESH_MS = 5000
SCAN_STATUS_IDLE_REFRESH_MS = 30000

# 시간창에 들어왔는지 확인하는 주기. 1분이면 22:00 시작이 최대 1분 늦을 뿐이라
# 밤 단위 작업에는 충분하고, 더 자주 볼 이유가 없다.
AUTO_SCAN_CHECK_MS = 60_000

# cron 등록 여부를 다시 확인하는 주기.
#
# `crontab -l` 은 로컬 명령이라 몇 밀리초면 끝나지만, 5초마다 프로세스를 띄울
# 이유는 없다. 사람이 터미널에서 등록하고 창으로 돌아오는 데 걸리는 시간을
# 생각하면 몇 분이면 충분하다. 스캔 버튼을 누를 때도 한 번 더 본다 - 방금
# 고치고 눌렀을 가능성이 가장 높은 순간이라서다.
CRON_RECHECK_MS = 3 * 60_000


class _CronRead:
    """작업 스레드가 읽은 crontab 을 담아 두는 상자 - 스레드는 탭이 아니라 이것만 쥔다.

    예전에는 스레드의 일이 탭의 메서드라 스레드가 탭(위젯)을 쥐었다. 탭을 놓은 뒤에도 `crontab -l`
    이 아직 돌면 마지막 참조가 그 스레드에 남아, 끝날 때 탭이 **주 스레드 밖에서** 지워졌다 - 표의
    Qt 타이머가 주 스레드 목록에 매달린 채 남아 다음 이벤트 처리에서 세그폴트 (리눅스 PySide6, CI
    2026-12-17 - gdb `QTimerInfoList::activateTimers`). 탭은 새로고침 때 여기서 꺼낸다
    (`ScanTab._take_cron_read`)."""

    def __init__(self):
        self.checking = False
        self.status = None
        self.fresh = False

    def read(self) -> None:
        try:
            status = cron_status.read_status()
        except Exception:  # pragma: no cover - 진단 표시가 창을 죽이면 안 된다
            logger.exception("cron 상태를 읽지 못했습니다")
            status = None
        # 값을 먼저, 표시를 나중에 - 탭이 `fresh` 를 보면 값은 이미 있다.
        self.status = status
        self.fresh = True
        self.checking = False


@dataclass
class BannerState:
    """홈 탭 배너에 필요한 것 전부.

    위젯이 아니라 값으로 넘긴다 - 그래야 이 탭이 홈 탭의 위젯 이름을 몰라도
    된다."""

    running: bool = False
    path: str = ""
    done: int = 0
    total: int = 0
    # 도는 스캔의 종류 (`scan_runs.triggered_by` - cron·daytime·gui·terminal). 옆 메뉴 칸이
    # '밤 스캔 도는 중' 만 쓰던 것 - 낮 스캔도 그렇게 보였다 (2026-12-08).
    kind: str = ""


def running_kind(latest, mine: bool = False, story=None) -> str:
    """도는 스캔의 종류. 도는 실행의 이야기(`story` - 잠금을 쥔 실행을 바로 읽은 것)가 있으면 그것, 없으면 마지막
    실행 행이 '도는 중' 일 때 그 행의 것 (결과 파일은 30초마다라 막 시작한 실행이 아직 없다). 그것도 없으면
    모른다(빈 글). 이 창이 띄운 것이면 'gui'."""

    if mine:
        return "gui"
    if story is not None and story.triggered_by:
        return story.triggered_by
    if latest and str(latest.get("status") or "") == "running":
        return str(latest.get("triggered_by") or "")
    return ""


def new_run_count(snapshot) -> int:
    """지난 스캔 뒤 새로 생긴 과제 run 폴더 수 - 모든 계정 (옆 메뉴 'run 폴더' 의 '새 N')."""

    if snapshot is None:
        return 0
    return sum(int((getattr(entry, "runs", None) or {}).get("new") or 0)
               for entry in (getattr(snapshot, "accounts", None) or ()))


class ScanTab(QFrame):
    """야간 상세 스캔 화면 하나. 창은 이것을 탭에 붙이고 신호만 듣는다.

    `QWidget` 이 아니라 `QFrame` 인 이유: 테마의 카드 스타일(`QFrame#card`)이
    QFrame 에만 붙는다. 떼어 낼 때 QWidget 으로 두었더니 테두리와 배경이
    조용히 사라졌다 - 화면은 뜨고 동작도 하니 시험은 아무것도 못 잡는다.
    """

    status_message = pyqtSignal(str)
    banner_changed = pyqtSignal(object)   # BannerState
    # 상세 스캔 현황 (`scan_overview.Overview`). 홈도 같은 숫자를 쓴다 - 따로 읽지
    # 않게 이 탭이 30초(스캔 중 5초)마다 읽은 것을 넘긴다.
    overview_changed = pyqtSignal(object)
    # 새로고침에서 목록 경로를 다시 본 결과 한 줄 (`recheck_paths`) - 창이 상태 줄에 쓴다.
    paths_rechecked = pyqtSignal(str)
    # 보이는 쪽이 바뀌었다 (옆 메뉴로 골랐든, 살펴볼 것을 눌러 옮겨 갔든) - 창이 옆 메뉴와
    # 화면 머리를 맞춘다.
    page_changed = pyqtSignal(int)
    # 폴더 펼쳐 보기를 열어 달라 (계정 id) - 큰 창이 창 안의 쪽으로 연다. 듣는 이가 없으면
    # (이 탭만 띄운 시험) 예전처럼 창으로.
    tree_requested = pyqtSignal(str)
    # 지난 스캔 뒤 새로 생긴 run 폴더 수 (모든 계정) - 옆 메뉴 'run 폴더' 의 '새 N'.
    new_runs_changed = pyqtSignal(int)
    unread_changed = pyqtSignal(str, int)      # (고른 계정 이름, 못 읽은 곳 수)
    # 머리의 '스캔 세기' 에서 세기를 저장했다 - 창이 설정을 다시 읽는다.
    speed_saved = pyqtSignal()

    def __init__(self, data_dir: Path, get_config, parent: QWidget = None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._get_config = get_config
        self._scan_snapshot = None
        self._cron_status = None
        self._auto_scan_started_key = None
        # 홈이 읽은 최신 표본 - 잰 합계를 지금 쓰는 양과 견줄 때 쓴다 (`set_latest_samples`).
        self._latest_samples = {}
        self.overview = None
        # 쪽마다 마지막으로 그린 입력 (`_draw_page`). 같으면 다시 그리지 않는다.
        self._drawn: dict = {}
        self._drawn_once = False
        # 보기 전용 창은 스캔을 시작·중지하지 않는다 (`set_view_only`).
        self._view_only = False
        # 지금 도는 스캔 (`scan_now.read`) - 도는 동안만 읽는다. 머리의 우리 몫 알약과 세기 칠하기.
        self._now = None
        self._running = False

        # 백업 대조 - 정리 지침과 run 폴더의 백업 칸 (`_refresh_health`).
        self._health_summary = None
        self._health_failed = False
        self._health_cache: dict = {}
        self._health_key = None
        # 못 읽었을 때 다시 해 볼 시각 (`HEALTH_RETRY_SECONDS`) - 시험이 시계를 바꾼다.
        self._health_retry_at = 0.0
        self._clock = time.monotonic
        self._health_version = 0
        # run 안 큰 폴더 - 지금 보여 주려는 run `(경로, 이름표, KB, 기준 KB)`.
        self._inside_wanted = None

        self._build()
        # 세기 알약 - 접힌 한 줄의 알약도 처음부터 차 있게 (창이 다시 칠하기 전에도).
        self.show_speed()

        self._health_worker = _HealthWorker(self)
        self._health_worker.finished.connect(self._on_health_ready)
        self._health_worker.failed.connect(self._on_health_failed)
        self._inside_worker = _RunInsideWorker(self)
        self._inside_worker.finished.connect(self._on_inside_ready)
        self._inside_worker.failed.connect(self._on_inside_failed)

        self._scan_worker = NightlyScanWorker(data_dir, get_config=get_config)
        self._scan_worker.finished.connect(self._on_scan_finished)
        self._scan_worker.failed.connect(self._on_scan_failed)

        # 스캔 상태 조회는 계정마다 십여 개의 쿼리를 던진다. NFS 위에서는
        # 그것만으로 창이 멈추므로 **GUI 스레드에서 하지 않는다.**
        self._status_worker = ScanStatusWorker(data_dir, get_config, self)
        self._status_worker.finished.connect(self._on_scan_status_ready)
        self._status_worker.failed.connect(self._on_scan_status_failed)
        self._status_worker.progress.connect(self._on_scan_status_progress)
        self._now_reader = now_strip.NowReader(data_dir, self)
        self._now_reader.finished.connect(self._on_now_ready)
        self._now_reader.failed.connect(lambda message: logger.warning("지금 도는 스캔 읽기 실패: %s", message))

        # 새로고침 때 큰 파일·큰 폴더·run 이 아직 있나 (`recheck_paths`) - NFS 면 stat 도
        # 기다리므로 작업 스레드에서.
        self._recheck = path_actions.PathRecheck(self)
        self._recheck.finished.connect(self._on_paths_rechecked)
        self._recheck.failed.connect(lambda message: logger.warning("경로 다시 보기 실패: %s", message))

        self._scan_status_timer = QTimer(self)
        self._scan_status_timer.timeout.connect(self.refresh)
        self._scan_status_timer.start(SCAN_STATUS_IDLE_REFRESH_MS)

        self._cron_read = _CronRead()
        self._check_cron_async()

        # cron 은 이 창 **밖에서** 바뀐다. 사람이 안내를 보고 터미널에서
        # `setup_cron.csh` 를 돌리면, 창은 그 사실을 스스로 알아채야 한다.
        # 한 번만 읽고 끝내면 빨간 글씨가 사실과 어긋난 채 남는다.
        self._cron_timer = QTimer(self)
        self._cron_timer.timeout.connect(self._check_cron_async)
        self._cron_timer.start(CRON_RECHECK_MS)

        self._auto_scan_timer = QTimer(self)
        self._auto_scan_timer.timeout.connect(self._maybe_start_nightly_scan)
        self._auto_scan_timer.start(AUTO_SCAN_CHECK_MS)
        self._maybe_start_nightly_scan()

        self.refresh()

    # -- 창이 부르는 것들 ---------------------------------------------

    def is_scan_running(self) -> bool:
        return self._scan_worker.is_running()

    def select_account(self, account_id) -> None:
        """홈 표에서 고른 계정을 이쪽에도 맞춘다.

        콤보가 실제로 바뀌면 `currentIndexChanged` 가 증감 표까지 이어서
        갱신하므로 여기서 더 할 일이 없다. 안 바뀌었으면 직접 다시 그린다."""

        index = self.scan_account_combo.findData(account_id)
        if index >= 0 and index != self.scan_account_combo.currentIndex():
            self.scan_account_combo.setCurrentIndex(index)
            return
        self._draw_pages()

    def show_page(self, index: int) -> None:
        """쪽 하나를 보인다 (옆 메뉴의 하위 메뉴가 부른다)."""

        if 0 <= index < self.detail_tabs.count():
            self.detail_tabs.setCurrentIndex(index)

    def current_page(self) -> int:
        return self.detail_tabs.currentIndex()

    def open_progress(self) -> None:
        """진행 상황 창 (옆 메뉴 아래 스캔 상태 칸의 '진행 보기')."""

        self._open_scan_progress()

    def request_stop(self) -> None:
        """안전 중지 (옆 메뉴 아래 스캔 상태 칸). 보기 전용 창은 멈추지 않는다."""

        if not self._view_only:
            self._request_scan_stop()

    def lend_account_bar(self) -> QWidget:
        """계정 고르기 줄(이름·계정·폴더 펼쳐 보기)을 창의 화면 머리로 빌려준다.

        탭만 따로 띄우면(시험) 쪽 카드 맨 위에 그대로 있다."""

        self._pages_head.removeWidget(self.account_bar)
        self._pages_head_holder.setVisible(False)
        return self.account_bar

    def open_growth(self, account_id) -> None:
        """그 계정의 용량 변화 쪽을 연다 (홈의 '지난 스캔 대비 용량 변화' 카드)."""

        self._on_account_opened(account_id)

    def shutdown(self) -> None:
        """창을 닫을 때. 타이머를 멈추고, 우리가 띄운 스캔을 정리한다."""

        self._scan_status_timer.stop()
        self._auto_scan_timer.stop()
        self._cron_timer.stop()
        if self._scan_worker.is_running():
            self._stop_scan_for_shutdown()

    def retranslate(self) -> None:
        self.scan_account_label.setText(i18n.t("scan.account_label"))
        self._sync_scan_account_combo()
        self.scan_run_btn.setText(i18n.t("scan.btn.run_now"))
        self.scan_run_btn.setToolTip(i18n.t("scan.btn.run_now_tooltip"))
        self.scan_stop_btn.setText(i18n.t("scan.btn.stop"))
        self.scan_stop_btn.setToolTip(i18n.t("scan.btn.stop_tooltip"))
        self.scan_detail_btn.setText(i18n.t("scan.btn.progress"))
        self.scan_detail_btn.setToolTip(i18n.t("scan.btn.progress_tooltip"))
        self.speed_btn.setText(i18n.t("now.speed.btn"))
        self.speed_btn.setToolTip(i18n.t("now.speed.btn_tip"))
        self.show_speed()
        self.compact_warn_chip.setText(i18n.t("scan.status.cron_warn"))
        self._apply_status_mode()
        self.tree_btn.setText(i18n.t("tree.btn.open"))
        for page in self._pages:
            page.retranslate()
        for index, key in enumerate(TAB_KEYS):
            self.detail_tabs.setTabText(index, i18n.t(key))

    def retheme(self) -> None:
        """화면 색이 바뀌었다 - 읽어 둔 스냅샷으로 쪽들을 다시 그린다. 표 글자색과
        알약은 그릴 때 정해지므로 다시 그려야 바뀐다. 디스크는 다시 읽지 않는다."""

        self.unread_page.retheme()      # 이 쪽의 목록은 스냅샷에 없다 - 가진 것으로
        if self._scan_snapshot is not None:
            self._drawn.clear()
            self._drawn_once = False
            self._on_scan_status_ready(self._scan_snapshot)

    def _build(self) -> None:
        """상세 스캔 화면.

        ## 한 범주가 한 탭을 통째로 쓴다

        처음에는 표 넷을 세로로 쌓았고, 다음에는 세부만 탭으로 나눴다. 둘 다
        "여러 칸이 한눈에 보이되 칸마다 몇 줄 안 보이는" 화면이었다 - 위에
        카드와 상태가 300px 을 먹고, 증가 경로와 큰 파일은 반씩 나눠 경로
        뒤쪽(정작 다른 부분)이 잘렸다.

        그래서 **늘 보이는 것은 지금 상태 몇 줄뿐**이고, 나머지는 범주마다
        한 탭씩 전폭·전고를 쓴다:

        - 요약: 카드 넷과 살펴볼 것. 누르면 해당 계정의 세부 탭으로 간다.
        - 계정별: 진행·측정량·남은 시간.
        - 증가 경로 / 큰 파일: 고른 계정 하나.

        ## 계정 선택은 탭 줄 오른쪽에

        증가 경로·큰 파일·폴더 펼쳐 보기가 모두 "고른 계정" 을 쓴다. 그 선택이
        어느 한 탭 안에 있으면 다른 탭에서 무엇을 보고 있는지 모른다.

        `QTabWidget` 의 모서리 위젯으로 두지 않는다. 모서리 위젯의 높이는 탭
        높이로 잘리는데, 콤보가 세로로 잘리는 사고가 이미 세 번 있었다. 탭 띠
        (`QTabBar`)와 쪽 묶음(`QStackedWidget`)을 따로 두고 한 줄에 놓으면 줄
        높이가 둘 중 큰 쪽을 따른다.
        """

        # 2026-12 시안: 카드 둘 - 위는 지금 상태(상세 스캔 보라로 물든 카드), 아래는 고른
        # 쪽. 쪽 고르기는 옆 메뉴의 하위 메뉴가 한다 (`show_page`) - 탭 띠는 숨긴 채 쪽
        # 번호만 쥔다 (탭이 두 겹이던 것이 한 겹이 된다).
        self.setFrameShape(QFrame.NoFrame)
        self.setObjectName("scanArea")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(theme.GAP_SECTION)
        self.status_card = QFrame()
        self.status_card.setObjectName("card")
        self.status_card.setProperty("hue", "scan")
        outer.addWidget(self.status_card)

        box = QVBoxLayout(self.status_card)
        box.setContentsMargins(16, 14, 16, 12)
        box.setSpacing(4)

        # -- 머리: 지금 상태 한 줄 + 동작 --------------------------------
        #
        # 예전에는 "상세 스캔 - 밤마다 ..." 제목을 세웠는데 바깥 탭 이름과 같은
        # 말이었다. 그 자리에 **지금 상태**를 세운다 - 이 화면을 열면 가장
        # 먼저 묻는 것이다.
        head = QHBoxLayout()
        head.setSpacing(8)
        self.scan_headline_label = QLabel()
        self.scan_headline_label.setObjectName("sectionTitle")
        head.addWidget(self.scan_headline_label)
        # 접힌 한 줄에만 - 지금 쓰는(쓸) 세기 알약 하나와 cron 경고 (`_apply_status_mode`).
        self.compact_speed_chip = Chip("", "doing")
        self.compact_speed_chip.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.compact_speed_chip.setVisible(False)
        head.addWidget(self.compact_speed_chip)
        self.compact_warn_chip = Chip("", "tier_warn")
        self.compact_warn_chip.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.compact_warn_chip.setVisible(False)
        head.addWidget(self.compact_warn_chip)
        head.addStretch(1)

        self.scan_detail_btn = QPushButton()
        self.scan_detail_btn.setProperty("role", "open")
        self.scan_detail_btn.clicked.connect(self._open_scan_progress)
        self.scan_run_btn = QPushButton()
        self.scan_run_btn.setProperty("role", "run")
        self.scan_run_btn.clicked.connect(self._trigger_scan_now)
        self.scan_stop_btn = QPushButton()
        # 중지는 되돌릴 수 없는 성격의 동작이라 색으로 구분해 둔다 (강제 종료는
        # 아니지만, 실수로 누르면 진행 중인 밤을 날린다).
        self.scan_stop_btn.setObjectName("danger")
        self.scan_stop_btn.clicked.connect(self._request_scan_stop)
        # 세기를 바꾸는 단추는 실행 단추 곁에 (2026-12-08 "실행 쪽에도 부하 설정이 보였으면 -
        # 세팅하고 바로 실행"). 세기 알약은 아래 cron 줄 앞에 선다.
        self.speed_btn = QPushButton()
        self.speed_btn.setProperty("role", "open")
        self.speed_btn.setIcon(icons.icon("gauge", theme.TEXT_MUTED))
        self.speed_btn.clicked.connect(self._open_speed)
        for button in (self.speed_btn, self.scan_detail_btn, self.scan_run_btn, self.scan_stop_btn):
            head.addWidget(button)
        # 표가 있는 쪽에서 카드를 펼치고 접는 작은 단추 (2026-12-21) - 현황 · 요약에서는 숨는다.
        self.status_toggle = QToolButton()
        self.status_toggle.setObjectName("statusToggle")
        self.status_toggle.setAutoRaise(True)
        self.status_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.status_toggle.setCursor(Qt.PointingHandCursor)
        self.status_toggle.clicked.connect(self._toggle_status)
        head.addWidget(self.status_toggle)
        box.addLayout(head)

        # 아래는 표가 있는 쪽에서 접히는 몫 (`status_details`, 2026-12-21 사용자 "이용자한테 어떻게
        # 사용성이 다가올까"). 모든 쪽 맨 위에 110px 남짓한 카드가 서서 900 높이 창에서 표가 열한 줄만
        # 보였고, 같은 것이 옆 메뉴 아래 상태 칸에도 있다. 접으면 머리 한 줄 + 지금 세기 알약 하나.
        self.status_details = QWidget()
        self.status_details.setObjectName("statusDetails")
        details = QVBoxLayout(self.status_details)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(4)
        box.addWidget(self.status_details)
        # 사람이 펼쳐 둔 것 - 표 쪽을 옮겨 다녀도 그대로, 다시 접을 때까지.
        self._status_open = False
        self._cron_warn_text = ""

        # 도는 동안 - 우리가 서버에 얼마나 얹었나 (몇 초마다 잰 우리 CPU · 서버 바쁨 · 다른 작업 ·
        # NFS · 판정). 무슨 스캔이 몇으로 어디를 - 는 '진행 보기'.
        self.now_strip = now_strip.NowStrip(strength=False)
        self.now_strip.setVisible(False)
        details.addWidget(self.now_strip)

        # 숫자들. 한 줄에 모자라면 접힌다 - 잘라 버리면 뒤쪽 CPU 가 안 보인다.
        self.scan_status_label = QLabel()
        self.scan_status_label.setObjectName("muted")
        self.scan_status_label.setWordWrap(True)
        details.addWidget(self.scan_status_label)
        # 첫 읽기 동안 계정을 몇째까지 읽었나. 그다음부터는 기억해 둔 값으로
        # 금방 끝나므로 보이지 않는다 (`ScanStatusWorker`).
        self.first_load_bar = QProgressBar()
        self.first_load_bar.setTextVisible(False)
        self.first_load_bar.setFixedHeight(6)
        self.first_load_bar.setRange(0, 0)
        box.addWidget(self.first_load_bar)

        # 지금 어느 경로를 훑고 있는지. 한 디렉터리가 몇 분씩 걸릴 수 있어서
        # "실행 중"만 떠 있으면 멈춘 것인지 진행 중인지 구분되지 않는다.
        self.scan_current_label = QLabel()
        self.scan_current_label.setObjectName("caption")
        self.scan_current_label.setWordWrap(True)
        self.scan_current_label.setVisible(False)
        details.addWidget(self.scan_current_label)

        # cron 등록 여부. 야간 스캔이 안 도는 가장 흔한 이유가 "등록이 안 된
        # 것"인데, 그 사실은 아무 데도 드러나지 않아 사람은 프로그램이 고장 난
        # 줄 안다. 다음 날 아침 보고서가 비어 있어야 알아채고, 그때는 이미
        # 하룻밤을 버린 뒤다.
        #
        # 그 앞에 세기 알약 셋 - 평일 밤 · 주말 밤 · 낮. 지금 실행하면 쓰는 것(도는 중이면 쓰고
        # 있는 것)에 ▶ 와 색. 줄을 따로 세우면 1080 화면 세로 예산을 넘는다 (`ScanTabHeightTests`).
        schedule = QHBoxLayout()
        schedule.setSpacing(6)
        self.speed_chips = [Chip("", "soft") for _row in now_strip.SPEED_ROWS]
        for chip in self.speed_chips:
            # 글 폭만 - cron 줄이 비어 숨으면 알약 셋이 줄을 다 차지해 늘어났다.
            chip.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            schedule.addWidget(chip)
        self.cron_status_label = QLabel()
        self.cron_status_label.setObjectName("caption")
        self.cron_status_label.setWordWrap(True)
        schedule.addWidget(self.cron_status_label, 1)
        # cron 글이 숨으면 남는 폭은 여기로 - 없으면 알약 사이가 벌어진다.
        schedule.addStretch()
        details.addLayout(schedule)

        # 도는 동안만 보이는 진행 막대. 분모가 도중에 늘 수 있다는 사실은
        # 상태 줄 툴팁에 적는다 (DESIGN.md 1부 "과장하지 않는 UI").
        self.scan_progress = QProgressBar()
        self.scan_progress.setRange(0, 0)
        self.scan_progress.setTextVisible(False)
        self.scan_progress.setFixedHeight(6)
        self.scan_progress.setVisible(False)
        box.addWidget(self.scan_progress)

        # -- 쪽 번호 (띠는 숨김) + 계정 고르기 ---------------------------------
        self.detail_tabs = QTabBar(self)
        self.detail_tabs.setObjectName("subTabs")
        self.detail_tabs.setVisible(False)

        # 계정이 하나도 없으면 쪽 열둘이 저마다 빈 표를 세우는 대신 이것 하나 (`_sync_scan_account_combo`).
        self.no_accounts = EmptyState("users", "scan")
        self.no_accounts.setVisible(False)
        outer.addWidget(self.no_accounts, 1)
        pages_card = self.pages_card = QFrame()
        pages_card.setObjectName("card")
        pages_box = QVBoxLayout(pages_card)
        pages_box.setContentsMargins(16, 12, 16, 12)
        pages_box.setSpacing(8)
        outer.addWidget(pages_card, 1)

        # 계정 고르기 - 창에서는 화면 머리 오른쪽에 선다 (`lend_account_bar`).
        self.account_bar = QWidget()
        self.account_bar.setObjectName("accountBar")
        strip = QHBoxLayout(self.account_bar)
        strip.setContentsMargins(0, 0, 0, 0)
        strip.setSpacing(8)
        self.scan_account_label = QLabel()
        self.scan_account_label.setObjectName("muted")
        self.scan_account_combo = QComboBox()
        self.scan_account_combo.setMinimumWidth(220)
        self.scan_account_combo.currentIndexChanged.connect(self._on_scan_account_chosen)
        # 계정 안을 파고드는 화면. 증가 경로를 보다가 "그래서 그 300GB 가
        # 어디야" 를 묻게 되므로 계정 선택 바로 옆에 둔다.
        self.tree_btn = QPushButton(i18n.t("tree.btn.open"))
        self.tree_btn.setProperty("role", "open")
        self.tree_btn.clicked.connect(self._open_tree)
        strip.addWidget(self.scan_account_label, 0, Qt.AlignVCenter)
        strip.addWidget(self.scan_account_combo, 0, Qt.AlignVCenter)
        strip.addWidget(self.tree_btn, 0, Qt.AlignVCenter)
        self._pages_head_holder = QWidget()
        self._pages_head_holder.setObjectName("accountBar")
        self._pages_head = QHBoxLayout(self._pages_head_holder)
        self._pages_head.setContentsMargins(0, 0, 0, 0)
        self._pages_head.addStretch(1)
        self._pages_head.addWidget(self.account_bar)
        pages_box.addWidget(self._pages_head_holder)

        self.detail_stack = QStackedWidget()
        self.detail_stack.setObjectName("subPages")
        pages_box.addWidget(self.detail_stack, 1)
        from .shell import PageFade

        self.page_fade = PageFade(self.detail_stack)
        self.detail_tabs.currentChanged.connect(self.detail_stack.setCurrentIndex)
        # 보이지 않던 쪽은 보일 때 그린다 - 그사이 입력이 바뀌었을 때만 (`_draw_page`).
        self.detail_tabs.currentChanged.connect(self._draw_page)
        self.detail_tabs.currentChanged.connect(self.page_changed)

        # 쪽은 그리기만 한다. 사람이 쪽에서 무엇을 고르면 신호로 알려 오고,
        # 계정 선택과 탭 옮기기는 여기서 한다 (쪽은 신호로만 알린다).
        self.overview_page = OverviewPage()
        # 정리 지침 - 무엇부터 어떻게 비우나 (`cleanup_guide`). 다른 계정 쪽처럼 위 콤보로 고른
        # 계정 하나 (2026-12-17 '모든 계정' 은 없앴다 - "항상 모든 것은 선택한 계정 내에서").
        self.guide_page = GuidePage()
        self.summary_page = SummaryPage()
        self.accounts_page = AccountsPage()
        self.growth_page = GrowthPage()
        self.large_page = LargeFilesPage()
        self.dirs_page = LargeDirsPage()
        # 과제 run 폴더마다 합계와 지난 스캔 대비 - 위 콤보로 고른 계정 하나. run 을 고르면 그 안의
        # 큰 폴더가 팝업에 선다.
        self.runs_page = RunsPage()
        self.runs_page.enable_inside(True)
        self.runs_page.run_selected.connect(self._on_run_selected)
        # 사람별 - 고른 계정을 사람으로 나눈다 (2026-12-17 - 예전에는 모든 계정을 사람으로 모았다).
        self.owners_page = PeoplePage()
        # 검증별 - 고른 계정의 DRC · LVS 같은 검증 (2026-12-13, 2026-12-17 계정 하나). 결과 파일은 누를
        # 때만 읽는다.
        self.verify_page = VerifyPage()
        # 최근 늘어난 곳 - 하루 · 일주일 · 한 달 사이 크기를 바꾼 폴더 · 큰 파일 (2026-12-16), 고른 계정
        # 하나 (2026-12-17).
        self.recent_page = RecentPage()
        self.recent_page.chosen.connect(self._on_finding_chosen)
        # 못 읽은 곳 · 뺀 곳 - 고른 계정의 크기에 빠져 있는 것 전부 (2026-12-29). 목록은 보일 때 읽는다.
        self.unread_page = UnreadPage()
        # 순서는 `TAB_KEYS` 그대로다.
        self._pages = (
            self.overview_page, self.summary_page, self.recent_page, self.accounts_page,
            self.guide_page, self.growth_page, self.large_page, self.dirs_page, self.runs_page,
            self.owners_page, self.verify_page, self.unread_page,
        )
        for page, key in zip(self._pages, TAB_KEYS):
            self.detail_stack.addWidget(page)
            self.detail_tabs.addTab(i18n.t(key))
        self.summary_page.finding_chosen.connect(self._on_finding_chosen)
        self.summary_page.unread_chosen.connect(self._open_unread)
        for page in (self.overview_page, self.accounts_page):
            page.unread_opened.connect(self._on_unread_opened)
        self.accounts_page.account_selected.connect(self._on_account_selected)
        self.accounts_page.account_opened.connect(self._on_account_opened)
        self.overview_page.account_selected.connect(self._on_account_selected)
        self.overview_page.account_opened.connect(self._on_account_opened)
        # 주인 알약 · 줄 끝 '사람별' 단추 -> 사람별 쪽의 그 사람 (2026-12-21).
        for page in self._pages:
            paths = getattr(page, "paths", None)
            if isinstance(paths, path_actions.PathTable) and paths.owner_column is not None:
                paths.on_owner = self._open_person
        self.detail_tabs.currentChanged.connect(self._apply_status_mode)
        self.detail_tabs.setCurrentIndex(TAB_OVERVIEW)
        self._apply_status_mode()

    # -- 맨 위 상태 카드 접기 ----------------------------------------------
    # 현황 · 요약은 '지금 어디까지' 를 보러 오는 쪽이라 카드를 다 편다. 나머지(표가 있는 쪽)는 접는다.
    STATUS_FULL_PAGES = (TAB_OVERVIEW, TAB_SUMMARY)

    def status_folded(self) -> bool:
        return self.current_page() not in self.STATUS_FULL_PAGES and not self._status_open

    def _toggle_status(self) -> None:
        self._status_open = not self._status_open
        self._apply_status_mode()

    def _apply_status_mode(self, *_args) -> None:
        """표 쪽이면 카드를 머리 한 줄로 - 지금 세기 알약 하나와 (있으면) cron 경고 알약을 그 줄에."""

        if not hasattr(self, "detail_tabs"):
            return   # 아직 짓는 중
        table_page = self.current_page() not in self.STATUS_FULL_PAGES
        folded = self.status_folded()
        self.status_details.setVisible(not folded)
        self.status_toggle.setVisible(table_page)
        self.status_toggle.setText(i18n.t("scan.status.less" if self._status_open else "scan.status.more"))
        self.status_toggle.setIcon(icons.icon("up" if self._status_open else "down", theme.TEXT_MUTED, 14))
        self.status_toggle.setToolTip(i18n.t("scan.status.toggle_tip"))
        self.compact_speed_chip.setVisible(folded and bool(self.compact_speed_chip.text()))
        self.compact_warn_chip.setVisible(folded and bool(self._cron_warn_text))
        self.status_card.layout().setContentsMargins(16, 10 if folded else 14, 16, 8 if folded else 12)

    def _on_unread_opened(self, account_id: str) -> None:
        """현황 · 계정별 표의 '못 읽은 곳' -> 그 계정의 목록."""

        self._on_finding_chosen(account_id, TAB_UNREAD)

    def _open_unread(self, group: str) -> None:
        """요약의 '못 읽은 곳 N' · '뺀 곳 N' -> 그 쪽의 그 묶음."""

        self.detail_tabs.setCurrentIndex(TAB_UNREAD)
        self.unread_page.show_group(group)

    def _open_person(self, name: str) -> None:
        """다른 표의 주인 -> 사람별 쪽에서 그 사람 (고른 계정은 그대로)."""

        self.detail_tabs.setCurrentIndex(TAB_OWNERS)
        self.owners_page.select_person(name)

    def _current_target_text(self, latest_run) -> str:
        """지금 훑고 있는 경로 한 줄."""

        if not latest_run:
            return ""
        try:
            path = latest_run["current_path"]
            account_id = latest_run["current_account_id"]
        except (KeyError, IndexError):
            return ""
        if not path:
            return ""
        account = config_module.find_account(self._get_config(), account_id) if account_id else None
        return i18n.t(
            "scan.current_target",
            account=account.name if account else i18n.t("common.none"),
            path=path,
        )

    def _open_tree(self) -> None:
        """지금 고른 계정을 펼쳐 보는 창.

        다시 스캔하지 않는다 - 야간 스캔이 남긴 기록만 읽는다."""

        account_id = self.scan_account_combo.currentData() or ""
        if qt.signal_connected(self, "tree_requested"):   # receivers() 는 바인딩마다 받는 것이 다르다
            self.tree_requested.emit(account_id)
            return
        from .tree_dialog import TreeDialog

        dialogs.run(TreeDialog(self._data_dir, self._get_config(), account_id=account_id, parent=self))

    def _open_scan_progress(self) -> None:
        account = self._selected_account()
        dialog = ScanProgressDialog(
            self._data_dir,
            self._get_config(),
            account_id=account.account_id if account else None,
            parent=self,
        )
        dialogs.run(dialog)

    # -- 상세 스캔 영역 --------------------------------------------------

    def _selected_account(self) -> Optional[config_module.Account]:
        """증가 경로를 보여줄 계정.

        탭을 나누면서 선택 수단이 두 개가 됐다: 홈 탭의 표와 상세 스캔 탭의
        콤보. **콤보를 진실의 원천으로 삼고** 표에서 고르면 콤보를 따라오게
        한다 - 상세 스캔 탭만 열어 놓고도 계정을 바꿀 수 있어야 하기 때문이다
        (탭을 나눠 놓고 "선택은 저쪽 탭에서 하세요"는 말이 안 된다)."""

        account_id = self.scan_account_combo.currentData()
        return config_module.find_account(self._get_config(), account_id) if account_id else None

    def _sync_scan_account_combo(self) -> None:
        """계정 목록이 바뀌면 콤보를 다시 채운다 (현재 선택은 유지)."""

        current = self.scan_account_combo.currentData()
        self.scan_account_combo.blockSignals(True)
        self.scan_account_combo.clear()
        for account in self._get_config().accounts:
            self.scan_account_combo.addItem(account.name, account.account_id)
        index = self.scan_account_combo.findData(current)
        self.scan_account_combo.setCurrentIndex(index if index >= 0 else 0)
        self.scan_account_combo.blockSignals(False)
        somebody = bool(self._get_config().accounts)
        self.no_accounts.setVisible(not somebody)
        self.status_card.setVisible(somebody)
        self.pages_card.setVisible(somebody)
        self.account_bar.setEnabled(somebody)

    def refresh(self) -> None:
        """스캔 상태 조회를 **요청만** 한다. 실제 읽기는 백그라운드에서 돈다.

        예전에는 여기서 바로 DB를 읽었는데, 계정마다 십여 개의 쿼리라 데이터
        디렉터리가 NFS 위면 그동안 창이 통째로 멈췄다. 결과는
        `_on_scan_status_ready`가 받는다."""

        self._take_cron_read()
        self._render_cron_status()
        self._status_worker.refresh_async()

    def _on_scan_status_failed(self, message: str) -> None:
        self.first_load_bar.setVisible(False)
        self.scan_status_label.setText(i18n.t("scan.status_error", message=message))

    def _on_scan_status_progress(self, index: int, total: int, _key: str) -> None:
        """첫 읽기 동안만 보여 준다 - 이미 그린 것이 있으면 조용히 새로 읽는다."""

        if self._scan_snapshot is not None:
            return
        self.first_load_bar.setRange(0, total)
        self.first_load_bar.setValue(index - 1)
        self.first_load_bar.setVisible(True)
        self.scan_status_label.setText(
            i18n.t("scan.loading_accounts", index=index, total=total)
        )

    def _on_scan_status_ready(self, snapshot) -> None:
        """백그라운드가 읽어 온 스냅샷을 화면에 그린다 (GUI 스레드)."""

        stall_watch.mark("상세 스캔 상태")
        self.first_load_bar.setVisible(False)
        self._scan_snapshot = snapshot
        self.new_runs_changed.emit(new_run_count(snapshot))
        self._tell_unread()
        running = snapshot.is_running or self._scan_worker.is_running()

        latest = snapshot.latest_run
        pending_total = sum(
            item.pending_baseline_count for item in snapshot.accounts
        )
        done_total = sum(item.baseline_done for item in snapshot.accounts)
        total_total = sum(item.baseline_total for item in snapshot.accounts)
        # 낮 · 손으로 연 스캔이면 그것이 맡은 계정들만 (계정 둘을 골라 돌려도 모든 계정의 진행이 보였다).
        live = getattr(snapshot, "live", None) if running else None
        if live is not None:
            done_total, total_total = run_history.live_totals(live, snapshot.accounts)
        # 머리 한 줄 - 지금 도는가(무슨 스캔이), 안 돈다면 지난번은 어떻게 끝났나.
        night = getattr(snapshot, "night", None)
        story = live or (night if night is not None and night.running else None)
        # 진행률은 시간으로 - 폴더 수로는 작은 폴더 수백 개를 먼저 재고 90% 라 한다 (`run_history.time_share`).
        share = run_history.time_share(snapshot.accounts, story if running else None)
        if share is None and total_total:      # 시간을 모른다 (판을 바꾼 직후) - 폴더 수로
            share = min(1.0, done_total / total_total)
        percent = int(share * 100) if share is not None else None
        kind = running_kind(latest, self._scan_worker.is_running(), story) if running else ""
        if running:
            kind_name = run_history.run_kind(live) if live is not None else now_strip.kind_text(kind)
            headline = (
                i18n.t("scan.headline.running_pct", kind=kind_name, percent=percent)
                if percent is not None
                else i18n.t("scan.headline.running", kind=kind_name)
            )
        elif latest:
            # 상태 이름('중지됨') 대신 왜 끝났는지 - '밤 시간 끝' · '모두 끝냄' · '2개 못 끝냄' (`run_history`).
            last = next(iter(getattr(snapshot, "history", None) or ()), None)
            ended = (run_history.ending(last).chip if last is not None and last.run_id == latest.get("run_id")
                     else status_text(latest["status"]))
            headline = i18n.t("scan.headline.idle", status=ended)
        else:
            headline = i18n.t("scan.headline.never")
        self.scan_headline_label.setText(headline)

        # 그 밑의 숫자들.
        #
        # 진행률을 숫자와 막대로 함께 보여준다. 분모(total)는 진행 중 늘어날
        # 수 있지만 (시간 초과로 디렉터리를 쪼개면 작업이 추가된다) 그 사실을
        # **툴팁에 적어 두면** 숫자를 지어내는 것이 아니다. 문장에 매번 붙여
        # 두었더니 상태 줄이 두 줄로 접혀 탭 자리를 먹었다.
        parts = []
        if percent is not None:
            self.scan_progress.setRange(0, 100)
            self.scan_progress.setValue(percent)
        else:
            self.scan_progress.setRange(0, 0)
        if total_total:
            parts.append(i18n.t("scan.progress_counts", done=done_total, total=total_total,
                                percent="-" if percent is None else f"{percent}%"))
        # 멈춰 있어도 남은 작업은 보여 준다 - 아침에 멈춘 밤은 다음 밤에
        # 이어서 돈다는 뜻이다.
        if pending_total:
            parts.append(i18n.t("scan.pending_tasks", count=pending_total))
        if latest:
            parts.append(
                i18n.t(
                    "scan.latest_started",
                    started_at=formatting.local_minute_text(latest["started_at"]),
                )
            )
        if snapshot.window_description:
            parts.append(snapshot.window_description)
        cpu_text = formatting.scan_cpu_text(latest)
        if cpu_text:
            parts.append(cpu_text)
        self.scan_status_label.setText("  ·  ".join(parts))
        self.scan_status_label.setToolTip(
            i18n.t("scan.progress_tip") if total_total else ""
        )

        # 지금 어느 경로를 훑고 있는지. `du` 하나가 몇 분씩 걸릴 수 있어서,
        # "실행 중"만 떠 있으면 멈춘 것인지 진행 중인지 구분되지 않는다.
        current = self._current_target_text(latest) if running else ""
        self.scan_current_label.setText(current)
        self.scan_current_label.setVisible(bool(current))

        # 홈 탭 배너는 창의 것이다. 값만 넘기고 그리기는 창이 한다 -
        # 탭이 다른 탭의 위젯을 직접 만지면 둘을 따로 옮길 수 없게 된다.
        path = ""
        if running and latest:
            try:
                path = latest["current_path"] or ""
            except (KeyError, IndexError):
                path = ""
        self.banner_changed.emit(
            BannerState(running=running, path=path, done=done_total, total=total_total, kind=kind)
        )

        # 막대는 도는 동안에만 보인다. 멈춰 있는데도 계속 떠 있으면 "뭔가
        # 돌고 있나?"라는 오해를 만든다.
        self.scan_progress.setVisible(running)

        # 도는 동안만 촘촘히 본다. 멈춰 있으면 30초로 늦춰 NFS 부담을 줄인다.
        wanted = SCAN_STATUS_REFRESH_MS if running else SCAN_STATUS_IDLE_REFRESH_MS
        if self._scan_status_timer.interval() != wanted:
            self._scan_status_timer.start(wanted)

        # 낮 cron 스캔이 도는 중이면 그것을 멈추고 고른 계정을 먼저 잴 수 있다 (`_trigger_scan_now`).
        self._running_kind = kind
        self.scan_run_btn.setEnabled((not running or kind == nightly_scan.TRIGGER_DAYTIME) and not self._view_only)
        self.scan_stop_btn.setEnabled(running and not self._view_only)
        self._running = running
        # 우리 몫 - 도는 동안만 (`view/now/` 작은 파일 몇 개, 작업 스레드).
        if running:
            self._now_reader.start()
        else:
            self._on_now_ready(None)
        # 현황은 홈도 쓴다 - 늘 낸다. 쪽은 **지금 보이는 것만** 다시 그린다 (처음 한 번은
        # 전부). 예전에는 30초마다(스캔이 도는 동안은 5초마다) 여섯 쪽을 다 다시 그렸다 -
        # 큰 파일 표 수백 줄과 주인 찾기까지. 그동안 단추가 굳었다 ("버튼 간 버벅임").
        self._refresh_overview(draw=False)
        self._refresh_health(snapshot)
        self._draw_pages(everything=not self._drawn_once)
        self._drawn_once = True

    # -- 백업 대조와 정리 지침 ---------------------------------------------
    @property
    def health_cache(self) -> dict:
        """백업 대조의 기억 (`health.check_all` 의 cache) - 홈 읽기가 함께 쓴다 (`DashboardWorker`)."""

        return self._health_cache

    def _refresh_health(self, snapshot) -> None:
        """끝난 세대나 계정 설정이 바뀌었으면 백업 대조를 다시 읽는다 (작업 스레드).

        스냅샷은 5초(멈춰 있으면 30초)마다 오지만 대조의 입력은 하루 한 번 바뀐다."""

        config = self._get_config()
        key = (tuple((entry.account_id, entry.last_completed_generation)
                     for entry in snapshot.accounts),
               tuple((item.account_id, item.name, item.path, item.kind, item.backup_account_id,
                      item.enabled) for item in config.accounts))
        if key == self._health_key or self._clock() < self._health_retry_at:
            return
        self._health_key = key
        self._health_worker.start(self._data_dir, config, self._health_cache)

    def _on_health_ready(self, summary) -> None:
        self._health_retry_at = 0.0
        if summary is not None and summary.older:
            # 지난 바퀴의 대조다. 스캔이 끝나며 새것을 남겨도 세대는 더 안 바뀐다 - 1분마다 다시 본다 (그때는
            # 남겨 둔 것의 열쇠만 읽는다).
            self._health_key = None
            self._health_retry_at = self._clock() + HEALTH_RETRY_SECONDS
        if summary is self._health_summary and not self._health_failed:
            return
        self._health_summary = summary
        self._health_failed = False
        self._health_version += 1
        self.runs_page.set_health(summary.items if summary is not None else ())
        self._draw_pages()

    def _on_health_failed(self, message: str) -> None:
        logger.warning("백업 대조를 읽지 못했습니다 (%s): %s", "정리 지침의 백업 단계가 빕니다"
                       if self._health_summary is None else "지난 것을 보이고 1분 뒤 다시 봅니다", message)
        # 열쇠를 지워 다시 하게 한다 - 예전에는 시작할 때 열쇠를 적어 둬 입력이 바뀔 때까지(하루)
        # 다시 하지 않았다 (2026-12-13 검토). 곧바로 되풀이하지 않게 1분 쉰다.
        self._health_key = None
        self._health_retry_at = self._clock() + HEALTH_RETRY_SECONDS
        self._health_failed = True
        self._health_version += 1
        self._draw_pages()

    def _guide_account_id(self) -> Optional[str]:
        """정리 지침이 볼 계정 - 위 콤보의 계정."""

        account = self._selected_account()
        return account.account_id if account is not None else None

    def _draw_guide(self) -> None:
        snapshot = self._scan_snapshot
        if self._health_summary is None and not self._health_failed:
            self.guide_page.show_guide(None)
            return
        config = self._get_config()
        account_id = self._guide_account_id()
        guide = cleanup_guide.build(self._health_summary, snapshot, config.accounts,
                                    cold_days=config.settings.detail_scan_cold_days,
                                    account_id=account_id)
        scanned = [entry.current_scan_at for entry in snapshot.accounts
                   if entry.current_scan_at and account_id in (None, entry.account_id)]
        self.guide_page.show_guide(
            guide, scanned_at=formatting.local_minute_text(max(scanned)) if scanned else "")

    # -- run 안 큰 폴더 ----------------------------------------------------
    def _on_run_selected(self, path: str, label: str, size_kb: int) -> None:
        """run 폴더 표에서 run 하나를 골랐다 - 그 안의 큰 폴더를 읽는다."""

        config = self._get_config()
        min_kb = config.settings.detail_scan_run_min_kb or 1024 * 1024
        owners = [item for item in config.accounts
                  if path == item.path.rstrip("/") or path.startswith(item.path.rstrip("/") + "/")]
        account = max(owners, key=lambda item: len(item.path), default=None)
        entry = entry_for(self._scan_snapshot, account.account_id) if account else None
        generation = getattr(entry, "last_completed_generation", None)
        panel = self.runs_page.inside
        self._inside_wanted = (path, label, size_kb, min_kb)
        if not generation:
            panel.show_rows(path, label, size_kb, [], min_kb)
            return
        panel.show_loading(label)
        self._inside_worker.start(self._data_dir, account.account_id, generation, path, min_kb)

    def _on_inside_ready(self, result) -> None:
        path, rows = result
        wanted = self._inside_wanted
        if wanted is None or wanted[0] != path:
            return   # 그사이 다른 run 을 골랐다 - 그것이 곧 온다
        _path, label, size_kb, min_kb = wanted
        self.runs_page.inside.show_rows(path, label, size_kb, rows, min_kb)

    def _on_inside_failed(self, message: str) -> None:
        logger.warning("run 안 큰 폴더를 읽지 못했습니다: %s", message)
        wanted = self._inside_wanted
        if wanted is not None:
            path, label, size_kb, min_kb = wanted
            self.runs_page.inside.show_rows(path, label, size_kb, [], min_kb)

    # -- 현황 ------------------------------------------------------------
    def recheck_paths(self) -> bool:
        """새로고침 - 지금 고른 계정의 큰 파일·큰 폴더·run 이 아직 있나 본다 (lstat 만).

        스캔 결과는 다음 스캔까지 그대로라, 지운 것이 목록과 합계에 남아 지운 사람이 확인할
        길이 없었다. 없어진 것은 각 쪽이 '없어짐' 으로 맨 아래에 두고 합계에서 뺀다
        (`path_check`). 크기를 다시 재지는 않는다 - 폴더 안 일부를 지운 것은 다음 스캔이 잰다."""

        self.unread_page.look_again()
        paths = self._paths_to_recheck()
        return bool(paths) and self._recheck.start(paths)

    def _paths_to_recheck(self) -> list:
        """고른 계정의 큰 파일, 큰 폴더, run, 못 읽은 곳 · 뺀 곳 (그 순서). 스캔이 이미 없다고 한 run 은 뺀다."""

        snapshot = self._scan_snapshot
        if snapshot is None:
            return []
        account = self._selected_account()
        paths = []
        entry = entry_for(snapshot, account.account_id if account else None)
        if entry is not None:
            paths.extend(item[0] for item in (getattr(entry, "large_files", None) or ()))
            paths.extend(row[0] for row in (getattr(entry, "large_dirs", None) or ()))
        entries = [entry] if entry is not None else []
        for each in entries:
            for row in ((getattr(each, "runs", None) or {}).get("rows") or ()):
                if row.get("note") != scan_store.RUN_NOTE_GONE:
                    paths.append(row.get("path"))
        paths.extend(place.path for place in self.unread_page.listed(account))
        wanted = list(dict.fromkeys(path for path in paths if path))
        return wanted[:path_check.RECHECK_LIMIT]

    def _on_paths_rechecked(self, result) -> None:
        self._draw_pages()
        if result is None:
            return
        text = i18n.t("paths.rechecked", checked=result.checked, gone=len(result.gone))
        if result.skipped:
            text += "  ·  " + i18n.t("paths.recheck_skipped", count=result.skipped)
        self.paths_rechecked.emit(text)

    def set_latest_samples(self, samples) -> None:
        """홈이 읽은 최신 표본을 받는다 - 현황의 '지금 쓰는 양' 에 쓴다."""

        self._latest_samples = dict(samples or {})
        self._refresh_overview()

    # -- 쪽 그리기 ------------------------------------------------------------
    # 고른 계정의 스냅샷 줄만 보는 쪽 - 계정이나 그 줄이 바뀌면 다시 그린다. 2026-12-17 부터는 상세 스캔
    # 쪽 모두가 고른 계정 하나를 본다 ("항상 모든 것은 선택한 계정 내에서") - 나머지 쪽도 그리는 입력에
    # 고른 계정을 넣는다 (`_page_input`).
    ACCOUNT_PAGES = (TAB_GROWTH, TAB_LARGE, TAB_DIRS, TAB_OWNERS, TAB_VERIFY)

    def _page_input(self, index: int):
        """그 쪽이 그리는 데 쓰는 것 전부. 지난번과 같으면 다시 그릴 까닭이 없다."""

        snapshot = self._scan_snapshot
        if index == TAB_RUNS:
            # 요약의 run 목록은 **객체 그대로** 넣는다 - 같은 것이면 견주기가 곧 끝난다. 예전에는
            # 그릴지 볼 때마다 계정 전부의 `repr(entry.runs)` 를 만들었다.
            account = self._selected_account()
            entry = entry_for(snapshot, account.account_id if account else None)
            shown = (entry.account_id, entry.account_name, entry.current_measured_kb,
                     entry.runs) if entry is not None else None
            return (account, path_check.version(), shown)
        if index in self.ACCOUNT_PAGES:
            account = self._selected_account()
            # 새로고침이 없어진 것을 찾으면 그 줄이 '없어짐' 으로 바뀌어야 한다 (`recheck_paths`).
            return (account, entry_for(snapshot, account.account_id if account else None),
                    path_check.version())
        if index == TAB_UNREAD:
            # 목록을 다시 읽을 까닭이 되는 것만 - 도는 동안 상태는 5초마다 새것이다.
            account = self._selected_account()
            entry = entry_for(snapshot, account.account_id if account else None)
            return (account, entry is not None, *(getattr(entry, name, None) for name in (
                "last_completed_generation", "left_out", "failed_count", "unavailable_reason")),
                tuple((item.name, item.path) for item in self._get_config().accounts), path_check.version())
        if index == TAB_OVERVIEW:
            return (self.overview, getattr(snapshot, "night", None), getattr(snapshot, "history", None),
                    getattr(snapshot, "live", None))
        if index == TAB_GUIDE:
            return (id(snapshot), self._health_version, path_check.version(), self._guide_account_id(),
                    self._get_config().settings.detail_scan_cold_days,
                    tuple((item.account_id, item.name) for item in self._get_config().accounts))
        if index == TAB_ACCOUNTS:
            return (snapshot, self._get_config().accounts, getattr(self, "_running", False))
        # 요약 · 최근 늘어난 곳 - 고른 계정이 바뀌면 다시 그린다.
        return (snapshot, self._get_config().settings, self.scan_account_combo.currentData())

    def _draw_page(self, index: int, force: bool = False) -> None:
        if self._scan_snapshot is None or not 0 <= index < len(self._pages):
            return
        wanted = self._page_input(index)
        if not force and index in self._drawn and self._drawn[index] == wanted:
            return
        self._drawn[index] = wanted
        if index == TAB_OVERVIEW:
            if self.overview is not None:
                config = self._get_config()
                self.overview_page.show_overview(self.overview, config.settings, config)
            self.overview_page.show_history(getattr(self._scan_snapshot, "history", None))
            self.overview_page.show_live(getattr(self._scan_snapshot, "live", None), self._scan_worker.is_running())
            # 지난밤 - 계정마다 (2026-12-17) - 고른 계정의 줄을 짚는다.
            self.overview_page.show_night(getattr(self._scan_snapshot, "night", None),
                                          self.scan_account_combo.currentData() or "")
        elif index == TAB_GUIDE:
            self._draw_guide()
        elif index == TAB_SUMMARY:
            self._refresh_digest(self._scan_snapshot)
        elif index == TAB_ACCOUNTS:
            self.accounts_page.show_accounts(
                self._scan_snapshot, self._get_config().accounts, getattr(self, "_running", False))
        elif index == TAB_GROWTH:
            self._refresh_growth_table()
        elif index == TAB_LARGE:
            self.large_page.show_account(self._scan_snapshot, self._selected_account())
        elif index == TAB_DIRS:
            self.dirs_page.show_account(self._scan_snapshot, self._selected_account())
        elif index == TAB_RUNS:
            self.runs_page.cold_days = self._get_config().settings.detail_scan_cold_days
            self.runs_page.show_account(self._scan_snapshot, self._selected_account(),
                                        self._get_config().accounts)
        elif index == TAB_OWNERS:
            self.owners_page.show_account(self._scan_snapshot, self._selected_account())
        elif index == TAB_VERIFY:
            self.verify_page.show_runs(self._scan_snapshot, self._get_config().accounts,
                                       self._selected_account())
        elif index == TAB_RECENT:
            self.recent_page.show_history(getattr(self._scan_snapshot, "recent", None),
                                          self._get_config().accounts, account=self._selected_account())
        elif index == TAB_UNREAD:
            account = self._selected_account()
            self.unread_page.show_account(
                self._data_dir, account, entry_for(self._scan_snapshot, account.account_id if account else None),
                self._get_config().accounts)

    def _draw_pages(self, everything: bool = False) -> None:
        """지금 보이는 쪽을 (바뀌었으면) 그린다. `everything` 이면 모든 쪽."""

        # 창은 떠 있는데 이 탭이 안 보이면(홈을 보는 중) 아무 쪽도 그리지 않는다 - 탭이
        # 보일 때 그린다 (`showEvent`). 창이 안 뜬 때(시험)는 예전대로.
        if not everything and self.window().isVisible() and not self.isVisible():
            return
        current = self.detail_stack.currentIndex()
        for index in range(len(self._pages)):
            if everything or index == current:
                self._draw_page(index)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 규약
        super().showEvent(event)
        self._draw_pages()

    def _refresh_overview(self, draw: bool = True) -> None:
        """스냅샷으로 현황을 내 그리고, 홈에도 넘긴다. 계산은 가볍다 (DB 를 읽지 않는다)."""

        if self._scan_snapshot is None:
            return
        config = self._get_config()
        try:
            overview = scan_overview.build(
                self._scan_snapshot, config, latest_samples=self._latest_samples,
                now=datetime.now(),
            )
        except Exception:
            # 현황 하나 때문에 탭 전체가 서면 안 된다 - 나머지 쪽은 그대로 보인다.
            logger.exception("상세 스캔 현황을 내지 못했습니다")
            return
        self.overview = overview
        self.overview_changed.emit(overview)
        if draw and self.detail_stack.currentIndex() == TAB_OVERVIEW:
            self._draw_page(TAB_OVERVIEW)

    # -- 요약 ------------------------------------------------------------
    def _refresh_digest(self, snapshot) -> None:
        """카드 넷과 살펴볼 것 목록 - 화면 머리에서 고른 계정 하나 (2026-12-17 "항상 모든 것은 선택한
        계정 내에서"). 계정이 하나도 없을 때만 모든 계정(= 빈 요약)."""

        account = self._selected_account()
        self.summary_page.show_digest(
            scan_digest.build(snapshot, self._get_config().settings,
                              account_id=account.account_id if account else None),
            root=account.path if account else "")
        self.summary_page.show_night(getattr(snapshot, "night", None),
                                     account.account_id if account else "", account.name if account else "")
        self.summary_page.show_unread(self._tally())

    def _tally(self) -> unread.Tally:
        """고른 계정의 못 읽은 곳 · 뺀 곳 수 - 상태가 이미 센 것 (목록을 읽지 않는다)."""

        account = self._selected_account()
        entry = entry_for(self._scan_snapshot, account.account_id if account else None)
        return unread.tally(entry, account.path) if entry is not None else unread.Tally()

    def _tell_unread(self) -> None:
        """옆 메뉴의 알약 - 고른 계정의 것."""

        account = self._selected_account()
        self.unread_changed.emit(account.name if account else "", self._tally().unread)

    def _refresh_large_files(self) -> None:
        self.large_page.show_account(self._scan_snapshot, self._selected_account())

    def _refresh_growth_table(self) -> None:
        self.growth_page.show_account(self._scan_snapshot, self._selected_account())

    # -- 쪽에서 온 신호 ---------------------------------------------------
    def _on_finding_chosen(self, account_id: str, tab: int) -> None:
        """살펴볼 것 한 줄 -> 그 계정의 해당 탭."""

        self.select_account(account_id)
        self.detail_tabs.setCurrentIndex(tab)

    def _on_account_selected(self, account_id: str) -> None:
        """현황 표에서 고른 계정을 탭 줄의 계정 선택에도 맞춘다."""

        index = self.scan_account_combo.findData(account_id)
        if index >= 0 and index != self.scan_account_combo.currentIndex():
            self.scan_account_combo.setCurrentIndex(index)

    def _on_account_opened(self, account_id: str) -> None:
        """현황 표에서 두 번 누른 계정의 증가 경로로 간다."""

        self.select_account(account_id)
        self.detail_tabs.setCurrentIndex(TAB_GROWTH)

    def _on_scan_account_chosen(self) -> None:
        """콤보에서 계정을 고르면 현황 표의 해당 행도 함께 짚어 준다.

        예전에는 표 -> 콤보 방향만 맞췄다. 그러면 콤보로 계정을 바꿔도 표는
        엉뚱한 행이 선택된 채 남아, **두 조작이 서로 다른 것을 가리키는 것처럼**
        보였다. 표를 눌러서 바꿀 수 있다는 것도 그래서 눈에 안 들어왔다.
        """

        # 계정을 바꾸면 지금 보이는 쪽만 다시 그린다 - 나머지는 보일 때 (`_draw_page`).
        self._draw_pages()
        self._tell_unread()
        self.accounts_page.mark_account(self.scan_account_combo.currentData())
        self.overview_page.mark_account(self.scan_account_combo.currentData() or "")

    def _trigger_scan_now(self) -> None:
        if self._view_only:
            return
        # 안내를 보고 방금 cron 을 등록한 뒤 누르는 경우가 많다. 그때 빨간
        # 글씨가 그대로 남아 있으면 등록이 안 된 줄 알고 또 돌리게 된다.
        self._check_cron_async()
        if not self._get_config().accounts:
            QMessageBox.information(
                self,
                i18n.t("accounts.none_selected_title"),
                i18n.t("accounts.none_selected_body"),
            )
            return
        makes_way = bool(getattr(self, "_running", False))
        if self._scan_worker.is_running() or (makes_way and self._running_kind != nightly_scan.TRIGGER_DAYTIME):
            self.status_message.emit(i18n.t("scan.already_running"))
            return
        picked = self._pick_accounts(makes_way)
        if not picked:
            return
        if not self._scan_worker.run_async(bypass_window=True, only=picked, make_way=makes_way):
            self.status_message.emit(i18n.t("scan.already_running"))
            return
        # 손으로 돌린 스캔만 남긴다. cron 이 돈 것은 `scan_runs` 에 이미 있고,
        # 여기서 알고 싶은 것은 **사람이 직접 돌리는 일이 있는가**다.
        usage_log.record_soon(self._data_dir, usage_log.SCAN_STARTED)
        # 22시에 손으로 돌렸으면 그 밤은 처리된 것이다 - 표시해 두지 않으면
        # 자동 쪽이 같은 밤을 한 번 더 시작한다.
        self._remember_scan_window()
        self.status_message.emit(i18n.t("pick.making_way" if makes_way else "pick.started", count=len(picked)))
        # 무엇을 재는지 바로 보이게 - 현황 맨 위 '지금 도는 스캔' (다음 새로고침이 채운다).
        self.show_page(TAB_OVERVIEW)
        self.overview_page.scroll.verticalScrollBar().setValue(0)
        self.refresh()

    def _pick_accounts(self, makes_way: bool) -> list:
        """잴 계정을 고르게 한다 - 고른 계정 id 들 (그만두면 빈 것)."""

        from .pick_scan_dialog import PickScanDialog

        config = self._get_config()
        dialog = PickScanDialog(
            pick_scan.choices(self.overview, config), config.settings,
            preselected=self.scan_account_combo.currentData() or "",
            colors=theme.account_colors(scan_overview.color_order(config)), makes_way=makes_way, parent=self)
        return dialog.picked() if dialogs.run(dialog) == QDialog.Accepted else []

    def _check_cron_async(self) -> None:
        """cron 상태를 백그라운드에서 다시 읽는다.

        겹쳐 돌리지 않는다. `crontab` 이 느린 장비에서 요청이 쌓이면 그때부터
        더 나빠질 뿐이고, 어차피 다음 주기에 최신값을 읽는다."""

        # 보기 전용 창은 이 계정의 (빈) crontab 을 읽지 않는다 - 그리기도 `_render_cron_status`
        # 가 관리자의 것으로 한다 (읽는 사이 보기 전용이 돼도).
        if self._view_only:
            self._cron_status = self._admin_cron()
            return
        box = self._cron_read
        if box.checking:
            return
        box.checking = True
        # 스레드에는 상자만 준다 - 위젯은 여기서 건드리지 않고(GUI 스레드에서만), 탭도 쥐지 않는다
        # (`_CronRead`). 그리기는 다음 새로고침이 한다.
        threading.Thread(target=box.read, name="smvwp-cron-check", daemon=True).start()

    def _take_cron_read(self) -> None:
        """작업 스레드가 새로 읽은 crontab 이 있으면 꺼낸다 (GUI 스레드)."""

        box = self._cron_read
        if box.fresh:
            box.fresh = False
            self._cron_status = box.status

    def _admin_cron(self):
        """보기 전용 창의 cron - 관리자 계정의 것이라 읽지 않는다 (`cron_status.for_admin`)."""

        from .. import admin_user

        return cron_status.for_admin(admin_user.label(admin_user.admins_of(self._get_config().settings)))

    def _render_cron_status(self) -> None:
        status = self._admin_cron() if self._view_only else self._cron_status
        # 현황 쪽 '스캔 일정' 카드의 crontab 알약도 같은 것으로 (2026-12-07).
        overview_page = getattr(self, "overview_page", None)
        if overview_page is not None:
            overview_page.set_cron_status(status)
        if status is None:
            self.cron_status_label.setVisible(False)
            self._cron_warn_text = ""
            self._apply_status_mode()
            return
        auto = self._get_config().settings.gui_auto_nightly_scan
        key = cron_status.summary_key(status)
        # 창이 밤을 지키는 설정이면 야간 줄이 없는 것이 정상이다 - 그때까지
        # 경고하면 "고치라"는 잘못된 신호가 된다.
        if auto and key == "cron.nightly_missing":
            key = "cron.nightly_by_gui"
        self.cron_status_label.setText(i18n.t(key, user=status.owner))
        warn = key in ("cron.none", "cron.nightly_missing")
        # 접힌 한 줄에서도 보이게 - 밤 스캔이 안 도는 가장 흔한 까닭이다.
        self._cron_warn_text = self.cron_status_label.text() if warn else ""
        self.compact_warn_chip.setToolTip(self._cron_warn_text)
        self._apply_status_mode()
        label = self.cron_status_label
        label.setObjectName("captionWarn" if warn else "caption")
        # objectName 을 바꿔도 **이미 그려진 위젯**은 스타일을 다시 안 고른다.
        # 이 라벨이 그렇다 - 첫 렌더 때는 cron 상태가 아직 안 와서 이름을 안
        # 바꾸고, 이름은 30초 뒤 타이머에서 바뀐다. `setStyleSheet("")` 로
        # 되물리려 했었는데 빈 스타일시트가 그대로 빈 것이면 Qt 는 아무것도
        # 하지 않는다. unpolish/polish 가 정식 방법이다.
        style = label.style()
        style.unpolish(label)
        style.polish(label)
        label.setVisible(True)

    def set_view_only(self, view_only: bool) -> None:
        """보기 전용 - 스캔 단추를 끄고 스스로 시작하지 않는다 (데이터 폴더에 쓸 수 없다)."""

        self._view_only = bool(view_only)
        for button in (self.scan_run_btn, self.scan_stop_btn):
            button.setEnabled(False)
            button.setToolTip(i18n.t("scan.view_only_tip") if view_only else button.toolTip())
        if self._view_only:
            # 이 계정의 crontab 은 비어 있다 - '수집 없음 · 밤 없음' 경고 대신 '관리자의 cron'.
            self._cron_status = self._admin_cron()
            self._render_cron_status()

    # -- 세기와 우리 몫 --------------------------------------------------
    def show_speed(self, clock=None) -> None:
        """세기 알약 셋 - 도는 스캔이 있으면 그 세기, 없으면 지금 실행하면 쓸 세기를 칠한다."""

        settings = self._get_config().settings
        mode = now_strip.running_mode(self._now) if self._running else ""
        running = bool(mode)
        if not mode:
            mode = nightly_scan.planned_mode(settings, (clock or datetime.now)())
        compact = ("", "")
        for chip, (text, kind, tip) in zip(self.speed_chips, now_strip.speed_chips(settings, mode, running)):
            chip.setText(text)
            chip.set_kind(kind)
            chip.setToolTip(tip)
            if kind == "doing":
                compact = (text, tip)
        # 접힌 한 줄의 세기 알약 - 지금 쓰는(쓸) 것 하나만.
        self.compact_speed_chip.setText(compact[0])
        self.compact_speed_chip.setToolTip(compact[1])
        self._apply_status_mode()

    def _on_now_ready(self, now) -> None:
        """지금 도는 스캔 - 없거나(다른 장비의 옛 판 등) 멈췄으면 알약 줄을 숨긴다."""

        self._now = now if self._running else None
        self.now_strip.setVisible(self._now is not None)
        if self._now is not None:
            self.now_strip.show_now(self._now)
        self.show_speed()

    def _open_speed(self) -> None:
        """스캔 세기 창 - 보기 전용이면 보기만. 저장하면 창이 설정을 다시 읽는다 (`speed_saved`)."""

        from .speed_dialog import SpeedDialog

        dialog = SpeedDialog(self._data_dir, view_only=self._view_only, parent=self)
        if dialogs.run(dialog):
            self.speed_saved.emit()

    def _maybe_start_nightly_scan(self) -> None:
        """시간창에 들어왔으면 스스로 시작한다 (밤마다 한 번).

        판단은 `auto_scan.should_start`에 있다 - Qt 없이 시험할 수 있어야
        하기 때문이다. 여기서는 그 답에 따라 실행만 한다.
        """

        if self._view_only:
            return

        now = datetime.now()
        latest = self._scan_snapshot.latest_run if self._scan_snapshot is not None else None
        if not auto_scan.should_start(
            now,
            self._get_config().settings,
            self._scan_worker.is_running(),
            self._auto_scan_started_key,
            last_run_started_at=(latest or {}).get("started_at"),
        ):
            return
        # 시작을 **먼저** 기록한다. 아래 호출이 잠금 때문에 실패하더라도(cron이
        # 이미 돌고 있는 경우) 이 밤은 이미 처리된 것으로 봐야 한다 - 안 그러면
        # 1분마다 다시 시도한다.
        self._remember_scan_window(now)
        if self._scan_worker.run_async(bypass_window=False):
            self.status_message.emit(i18n.t("scan.auto_started"))
            self.refresh()

    def _remember_scan_window(self, now=None) -> None:
        """이 밤에 스캔을 시작했다고 표시한다.

        수동 실행에서도 부른다 - 22시에 손으로 돌린 뒤 자동이 또 시작하면
        같은 밤을 두 번 훑게 된다."""

        settings = self._get_config().settings
        key = auto_scan.window_key(
            now or datetime.now(),
            settings.detail_scan_window_start_hour,
            settings.detail_scan_window_end_hour,
            scan_window.weekend_through(settings),
        )
        if key is not None:
            self._auto_scan_started_key = key

    def _request_scan_stop(self) -> None:
        if self._scan_worker.request_stop():
            usage_log.record_soon(self._data_dir, usage_log.SCAN_STOPPED)
            self.status_message.emit(i18n.t("scan.stop_requested"))
        else:
            self.status_message.emit(i18n.t("scan.nothing_running"))
        self.refresh()

    def _on_scan_finished(self, summary) -> None:
        if not summary.started:
            self.status_message.emit(i18n.t("scan.not_started", reason=summary.reason))
        elif summary.picked:
            self.status_message.emit(pick_scan.finished_text(summary))
        else:
            self.status_message.emit(i18n.t("scan.finished", status=status_text(summary.status)))
        self.refresh()

    def _on_scan_failed(self, message: str) -> None:
        self.status_message.emit(i18n.t("scan.failed", message=message))
        self.refresh()

    def _stop_scan_for_shutdown(self) -> None:
        """스캔을 멈추고 흔적을 정리한다 (창을 닫는 경로 전용).

        순서가 중요하다. 먼저 중지 요청을 써 둬야, 자식을 죽인 뒤 스캐너가
        잠깐 더 진행하더라도 다음 체크포인트에서 확실히 멈춘다."""

        # **이 창이 시작한 실행만** 멈춘다. 예전에는 잠금을 쥔 실행이면 누구
        # 것이든 멈추고 '가장 최근 실행' 을 마감했다 - 창의 작업 스레드가
        # 후처리(보고서)를 하는 사이 cron 이 잠금을 잡았다면, 창을 닫는 것만으로
        # 그 밤의 cron 스캔이 멈췄다.
        run_id = nightly_scan.stop_own_run(self._data_dir)
        # 진행 중이던 디렉터리 하나의 결과는 잃지만, 그 체크포인트는 pending으로
        # 남아 다음 스캔이 거기서 이어받는다. 창을 닫는 사람의 의도는 "그만"이다.
        terminated = procio.terminate_children()
        if run_id is not None:
            try:
                nightly_scan.mark_interrupted_run(self._data_dir, run_id)
            except Exception:  # pragma: no cover - 종료 경로에서 예외로 막히면 안 된다
                logger.exception("창을 닫으며 스캔 실행을 마감하지 못했습니다")
        if terminated:
            self.status_message.emit(i18n.t("scan.stopped_on_close", count=terminated))
