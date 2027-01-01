"""서버 부하 이력을 보는 창.

## 왜 화면이 필요한가

같은 내용을 `smvwp_cli.py load` 가 이미 낸다. 그런데 폐쇄망이라 터미널 글자를
긁어 내오는 것 자체가 일이고, 무엇보다 **표를 정렬해 가며 보는 일**이 터미널
출력으로는 안 된다. "메모리 큰 것부터"와 "CPU 큰 것부터"를 오가는 것이 이
데이터를 읽는 방식의 절반이다.

## 이 창이 답하는 것

1. **낮에 상세 스캔을 돌려도 되나** - 시간대마다 다른 작업이 이미 얼마나 쓰나.
2. **그때 누가 서버를 썼나** - 우리 것과 남의 것을 갈라서.
3. **NFS 쪽은 어땠나** - 느렸다면 파일서버 탓인가 우리 슬롯 탓인가.

## 날짜마다 따로 (2026-12-30)

"최근 며칠을 고르면 시간대만 한 번 나옴 - 차라리 선이나 막대로, 날짜 단위로 각각". 첫 쪽이 날짜마다 한 줄 · 시간마다
막대다 (`load_days.DayChart`). 숫자는 '시간대별' 쪽의 표 - 기간 평균이나 고른 하루 (그림의 날을 누르면 그날).
표 넷이 한 화면에 쌓여 저마다 서너 줄만 보이던 것을 쪽으로 나눴다 - 날짜별 · 시간대별 · 작업 · NFS.

## 우리 스캔이 얹은 것을 먼저 (2026-12-08)

"부하 모니터링에도 우리 스토리지 작업이 주는 영향을 보고 싶다 - 다른 작업은 기본으로
가리고". 맨 위는 지금 도는 스캔의 우리 몫(5초마다, `scan_now`), 요약 아래는 스캔 중과
없을 때를 나란히 놓은 알약, 시간대 표 첫 칸은 우리 스캔 CPU, 작업 표는 우리 것만
(체크하면 다른 작업도).

## 우리를 뺀 나머지로 본다

돌려도 되는지 판단할 때 필요한 것은 우리가 쓴 양이 아니라 **남은 여유**다.
전체 사용률만 보면 우리 스캔이 만든 부하까지 "서버가 원래 바쁘다"로 읽혀서,
돌릴수록 못 돌릴 것 같아지는 이상한 결론이 나온다.
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import List, Optional

from ..qt.QtCore import QTimer
from ..qt.QtGui import QColor
from ..qt.QtWidgets import (
    QHeaderView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config as config_module
from .. import cycle, feedback, formatting, freshness, i18n, loadreport, nightly_scan, scan_store, store, tiers
from .. import usage_log
from ..scheduler import ThreadWorker
from . import dialogs, icons, now_strip, theme, widgets
from .load_days import DayChart, DayScroll, full_strength
from .overview_widgets import Chip, SwatchChip, blend
from .shell import Segmented

HOUR_COLUMNS = (
    "load.col.hour",
    "load.col.ours_cpu",
    "load.col.others_cpu",
    "load.col.load",
    "load.col.waiting",
    "load.col.samples",
)
JOB_COLUMNS = (
    "load.col.user",
    "load.col.job",
    "load.col.cpu_peak",
    "load.col.cpu_avg",
    "load.col.mem_peak",
    "load.col.samples",
)
MOUNT_COLUMNS = (
    "load.col.mount",
    "load.col.ops",
    "load.col.rtt",
    "load.col.queue",
)

HOUR_OURS, HOUR_OTHERS, HOUR_LOAD, HOUR_WAITING, HOUR_SAMPLES = range(1, 6)
# 이보다 오래 걸린 읽기는 경고로 남긴다 - 어느 단계가 느렸는지 피드백 코드로 받으려고.
SLOW_READ_SECONDS = 5.0

logger = logging.getLogger(__name__)
# 지금 도는 스캔을 다시 읽는 간격 (`scan_now.FLUSH_SECONDS`).
NOW_REFRESH_MS = 5000

# 고를 수 있는 기간. 90일은 상시 표본의 보존 기간과 맞춘다.
RANGE_DAYS = (7, 30, 90)
# 쪽 - 날짜별이 먼저.
PAGES = ("days", "hours", "jobs", "mounts")

# 비었을 때 까닭마다 한 줄 (`loadreport.why_empty`).
WHY_KEYS = {
    loadreport.EMPTY_OUT_OF_RANGE: "load.why.out_of_range",
    loadreport.EMPTY_NOT_COLLECTED: "load.why.not_collected",
    loadreport.EMPTY_OLD_COLLECTOR: "load.why.old_collector",
    loadreport.EMPTY_GONE: "load.why.gone",
    loadreport.OUTCOME_NO_PROC: "load.why.no_proc",
    loadreport.OUTCOME_BLANK: "load.why.blank",
    loadreport.OUTCOME_LOCKED: "load.why.locked",
    loadreport.OUTCOME_MEASURE_FAILED: "load.why.measure_failed",
    loadreport.OUTCOME_SAVE_FAILED: "load.why.save_failed",
    loadreport.OUTCOME_UNKNOWN: "load.why.unknown",
}

# 마지막 수집이 표본을 어떻게 했나 - 알약 글과 색. 남긴 것은 초록, 미룬 것은 노랑, 실패는
# 주황, 잴 수 없는 장비와 모르는 말은 흐리게.
OUTCOME_CHIPS = {
    loadreport.OUTCOME_SAVED: ("load.why.outcome.saved", "tier_normal"),
    loadreport.OUTCOME_NO_PROC: ("load.why.outcome.no_proc", "soft"),
    loadreport.OUTCOME_BLANK: ("load.why.outcome.blank", "tier_warn"),
    loadreport.OUTCOME_LOCKED: ("load.why.outcome.locked", "tier_warn"),
    loadreport.OUTCOME_MEASURE_FAILED: ("load.why.outcome.measure_failed", "tier_alert"),
    loadreport.OUTCOME_SAVE_FAILED: ("load.why.outcome.save_failed", "tier_alert"),
    loadreport.OUTCOME_UNKNOWN: ("load.why.outcome.unknown", "stale"),
    loadreport.OUTCOME_NONE: ("load.why.outcome.none", "stale"),
}


class _LoadReader(ThreadWorker):
    """DB 읽기를 작업 스레드로 뺀다 (NFS 위라 왕복이 있다)."""

    THREAD_NAME = "smvwp-load"

    def __init__(self, data_dir: Path, interval_seconds: int = 900, parent=None,
                 account_paths: Optional[List[str]] = None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._interval = interval_seconds
        # 켠 계정 - NFS 마운트 표는 이 계정들이 올라탄 마운트만 (2026-12-10, `server_days.mounts`)
        self._account_paths = account_paths

    def _account_mounts(self):
        """(심링크를 푼 계정 경로, 계정 아래에 걸린 마운트) - 작업 스레드에서 (NFS 위 realpath)."""

        if self._account_paths is None:
            return None, ()
        from .. import paths

        resolved = [paths._mount_comparable(Path(path)) for path in self._account_paths]
        try:
            nested = paths.account_mount_points(self._account_paths)
        except Exception:  # 마운트 표를 못 읽어도 조상 후보만으로 고른다
            logger.debug("계정 마운트 고르기 실패", exc_info=True)
            nested = set()
        return resolved, nested

    def run_async(self, days: int, by: str) -> bool:
        return self.start(days, by)

    def _work(self, days: int, by: str):
        since = loadreport.range_start(days)
        started = time.monotonic()
        accounts, nested = self._account_mounts()
        days_of = scan_store.server_days
        with scan_store.session(self._data_dir) as conn:
            # 스캔 중 · 없음과 시간대별도 날마다 묶어 둔 것에서 (`server_days.profile`) - 30일치
            # 표본을 한 줄씩(최대 20만 벌) 읽어 셈하느라 창 읽기가 5초를 넘었다 (2026-12-11 실기
            # `[SM V1211.2 W-DVGR0]`). 그 읽기 잠금은 그동안 남의 커밋도 세운다.
            profile = days_of.profile(conn, since)
            if not profile.samples:
                total, newest = scan_store.server_sample_overview(conn)
            else:
                read_profile = time.monotonic()
                # 작업 · 마운트는 날마다 묶어 둔 것에서 (`server_days`) - 30일치 표본을 GROUP BY
                # 로 두 번 훑느라 창이 한참 걸려 떴다 (2026-12-08 실기). 우리 것은 따로 고른다 -
                # 전체 상위 30 에서 고르면 남의 큰 작업에 밀려 빠진다.
                jobs, jobs_ours = days_of.jobs(conn, since, by=by, limit=30)
                read_jobs = time.monotonic()
                mounts = days_of.mounts(conn, since, accounts=accounts, nested=nested)
                done = time.monotonic()
                if done - started >= SLOW_READ_SECONDS:
                    # 넘겨받는 코드는 숫자를 뗀다 - 가장 오래 걸린 읽기를 자리 코드로 단다 (`fb` 가 품).
                    parts = ((read_profile - started, days_of.profile),
                             (read_jobs - read_profile, days_of.jobs), (done - read_jobs, days_of.mounts))
                    logger.warning(
                        "서버 부하 창 읽기가 오래 걸렸습니다 %.1f초 (%d일 - 표본 %d벌 · 시간대 %.1f초 · "
                        "작업 %.1f초 · 마운트 %.1f초)", done - started, days, profile.samples,
                        parts[0][0], parts[1][0], parts[2][0],
                        extra={feedback.SITES_KEY: _sites(max(parts, key=lambda part: part[0])[1])})
                return {
                    "samples": profile.samples,
                    "split": profile.split,
                    "hours": profile.hours,
                    "days": profile.days,
                    "idle_hours": profile.idle_hours,
                    "cpu_count": scan_store.newest_cpu_count(conn),
                    "jobs": jobs,
                    "jobs_ours": jobs_ours,
                    "mounts": mounts,
                }
        # 비었다 - 왜인가 (`loadreport.why_empty`). 마지막 수집의 기록과 df 표본 시각.
        with store.session(self._data_dir) as conn:
            df_at = store.newest_collected_at(conn)
        why = loadreport.why_empty(cycle.read_timing(self._data_dir), total, newest,
                                   df_at, self._interval)
        why.pending = len(cycle.read_pending_samples(self._data_dir))
        return {"samples": 0, "why": why}


def _sites(function) -> list:
    """함수가 정의된 자리 `[(파일, 줄)]` - 시험이 바꿔 끼운 것(정의 자리 없음)이면 빈 목록."""

    code = getattr(getattr(function, "__wrapped__", function), "__code__", None)
    return [(code.co_filename, code.co_firstlineno)] if code is not None else []


def _table(column_keys, height: int, bar_columns=(), bar_width: int = 150) -> QTableWidget:
    table = widgets.read_only_table(headers=[i18n.t(key) for key in column_keys])
    table.setMinimumHeight(height)
    # 막대가 들어가는 칸 - 숫자 넷이 나란히 있으면 어느 줄이 큰지 읽어야 알았다.
    if bar_columns:
        cells = widgets.CellDelegate(table)
        for column in bar_columns:
            table.setItemDelegateForColumn(column, cells)
            table.horizontalHeader().setSectionResizeMode(column, QHeaderView.Interactive)
            table.setColumnWidth(column, bar_width)
    return table


class LoadDialog(QDialog):
    def __init__(self, data_dir: Path, config: config_module.AppConfig, parent=None,
                 view_only: bool = False):
        super().__init__(parent)
        self._data_dir = data_dir
        self._config = config
        self._view_only = view_only
        # 스캔 세기 창에서 저장했나 - 닫힌 뒤 창이 설정을 다시 읽는다 (`MainWindow._open_load_dialog`).
        self.speed_changed = False
        self.setWindowTitle(i18n.t("load.title"))
        # 1080 화면(쓸 수 있는 세로 1000 남짓)에 맞춘다 - 지금 도는 스캔 카드가 서도 넘지 않게.
        self.resize(1040, 860)
        # 마지막으로 읽은 것 - '다른 작업도 보기' 를 켜고 끌 때 다시 읽지 않고 그린다.
        self._payload = None
        # 지금 도는 스캔 (`scan_now.read`) - 열려 있는 동안 5초마다.
        self.now = None
        self._now_reader = now_strip.NowReader(data_dir, self)
        self._now_reader.finished.connect(self.show_now)
        self._now_timer = QTimer(self)
        self._now_timer.setInterval(NOW_REFRESH_MS)
        self._now_timer.timeout.connect(self._now_reader.start)

        # 비었을 때의 까닭 (`loadreport.EmptyReason`) - 표본이 있으면 None.
        self.empty_reason = None
        self._reader = _LoadReader(data_dir, config.settings.collector_interval_seconds, self,
                                   account_paths=[account.path for account in config_module.enabled_accounts(config)])
        self._reader.finished.connect(self._on_loaded)
        self._reader.failed.connect(self._on_failed)

        self._build_ui()
        usage_log.record_soon(data_dir, usage_log.LOAD_VIEWED)
        self._reload()
        self._now_reader.start()
        self._now_timer.start()

    # -- 화면 ---------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(9)

        # 지금 도는 스캔 - 우리가 지금 얼마나 얹었나 (한 줄). 무슨 세기로 도는지는 아래 세기
        # 알약에 칠해진다. 돌 때만 보인다.
        self.now_card = QFrame()
        self.now_card.setObjectName("card")
        self.now_card.setProperty("hue", "scan")
        now_box = QHBoxLayout(self.now_card)
        now_box.setContentsMargins(14, 8, 14, 8)
        now_box.setSpacing(10)
        self.now_title = QLabel(i18n.t("now.heading"))
        self.now_title.setObjectName("sectionTitle")
        now_box.addWidget(self.now_title)
        self.now_strip = now_strip.NowStrip(strength=False, share_bar=True)
        now_box.addWidget(self.now_strip, 1)
        self.now_card.setVisible(False)
        root.addWidget(self.now_card)

        # 지금 세기 - 부하를 보고 그 자리에서 정하게 (2026-12-05 "8 16 32 메뉴를 못 찾겠다").
        speed = QHBoxLayout()
        speed.setSpacing(6)
        self.speed_chips = [Chip("", "doing"), Chip("", "soft"), Chip("", "soft")]
        for chip in self.speed_chips:
            chip.setToolTip(i18n.t("load.speed_tip"))
            speed.addWidget(chip)
        speed.addStretch(1)
        self.speed_btn = QPushButton(i18n.t("load.speed_btn"))
        self.speed_btn.setObjectName("primary")
        self.speed_btn.setIcon(icons.icon("gauge", theme.ON_ACCENT))
        self.speed_btn.setToolTip(i18n.t("load.speed_tip"))
        self.speed_btn.clicked.connect(self._open_speed)
        speed.addWidget(self.speed_btn)
        # 부하 시험 - 세기마다 잠깐씩 걸어 보고 낮 · 밤 추천 (2026-12-09, `loadtest_dialog`).
        self.loadtest_btn = QPushButton(i18n.t("load.loadtest_btn"))
        self.loadtest_btn.setIcon(icons.icon("gauge", theme.TEXT_MUTED))
        self.loadtest_btn.setToolTip(i18n.t("load.loadtest_tip"))
        self.loadtest_btn.clicked.connect(self._open_loadtest)
        speed.addWidget(self.loadtest_btn)
        root.addLayout(speed)
        self._show_speed()

        top = QHBoxLayout()
        top.setSpacing(8)
        self.pages = Segmented([(key, i18n.t(f"load.page.{key}")) for key in PAGES])
        self.pages.chosen.connect(self.show_page)
        top.addWidget(self.pages)
        top.addStretch(1)
        top.addWidget(QLabel(i18n.t("load.range_label")))
        self.range_combo = QComboBox()
        for days in RANGE_DAYS:
            self.range_combo.addItem(i18n.t("load.range_days", days=days), days)
        self.range_combo.currentIndexChanged.connect(self._reload)
        top.addWidget(self.range_combo)
        refresh = QPushButton(i18n.t("load.btn.refresh"))
        refresh.setProperty("role", "run")
        refresh.clicked.connect(self._reload)
        top.addWidget(refresh)
        root.addLayout(top)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)

        # 우리 스캔이 얹은 것 - 스캔 중과 없을 때를 나란히 (`loadreport.split_by_scan`).
        self.impact_row = QWidget()
        self.impact_row.setObjectName("impactRow")
        self.impact_row.setStyleSheet("QWidget#impactRow { background: transparent; }")
        impact = QHBoxLayout(self.impact_row)
        impact.setContentsMargins(0, 0, 0, 0)
        impact.setSpacing(6)
        self.impact_chips = [Chip("", "change_up"), Chip("", "soft"), Chip("", "soft"), Chip("", "soft")]
        for chip in self.impact_chips:
            impact.addWidget(chip)
        impact.addStretch(1)
        self.impact_row.setVisible(False)
        root.addWidget(self.impact_row)

        # 비었을 때 왜인가 - 마지막 수집 · 그 수집이 표본을 어떻게 했나 · 쌓인 표본.
        self.why_row = QWidget()
        why = QHBoxLayout(self.why_row)
        why.setContentsMargins(0, 0, 0, 0)
        why.setSpacing(6)
        self.why_collected = Chip("", "soft")
        self.why_outcome = Chip("", "stale")
        self.why_samples = Chip("", "stale")
        for chip in (self.why_collected, self.why_outcome, self.why_samples):
            why.addWidget(chip)
        why.addStretch(1)
        self.why_row.setVisible(False)
        root.addWidget(self.why_row)

        self.stack = QStackedWidget()
        for build in (self._days_page, self._hours_page, self._jobs_page, self._mounts_page):
            self.stack.addWidget(build())
        root.addWidget(self.stack, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close_btn = QPushButton(i18n.t("common.close"))
        close_btn.setProperty("role", "quiet")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)

    def show_page(self, key: str) -> None:
        self.pages.set_current(key)
        self.stack.setCurrentIndex(PAGES.index(key))

    @staticmethod
    def _page() -> tuple:
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        return page, box

    def _days_page(self) -> QWidget:
        """날짜마다 한 줄, 시간마다 막대 (`load_days`)."""

        page, box = self._page()
        head = QHBoxLayout()
        head.setSpacing(6)
        self.measure_choice = Segmented([(key, i18n.t(f"load.days.measure.{key}")) for key in loadreport.MEASURES])
        for key, button in self.measure_choice.buttons.items():
            button.setToolTip(i18n.t(f"load.days.measure_tip.{key}"))
        self.measure_choice.chosen.connect(self._show_measure)
        head.addWidget(self.measure_choice)
        head.addStretch(1)
        self.day_legend = [SwatchChip(lambda: widgets.bar_color("ours")),
                           SwatchChip(lambda: widgets.bar_color("others"))]
        window = SwatchChip(lambda: blend(theme.SCAN_DONE, 0.30, theme.BG), i18n.t("load.days.legend.window"))
        window.setToolTip(i18n.t("load.days.legend.window_tip"))
        for chip in self.day_legend + [window]:
            head.addWidget(chip)
        box.addLayout(head)

        self.day_chart = DayChart()
        self.day_chart.day_clicked.connect(self._open_day)
        box.addWidget(self.day_chart.axis())
        box.addWidget(DayScroll(self.day_chart), 1)
        self._show_measure(loadreport.MEASURE_CPU)
        return page

    def _show_measure(self, measure: str) -> None:
        self.measure_choice.set_current(measure)
        self.day_chart.set_measure(measure)
        keys = ("during", "idle") if measure == loadreport.MEASURE_NFS else ("ours", "others")
        for chip, key in zip(self.day_legend, keys):
            chip.set_text(i18n.t(f"load.days.legend.{key}"))

    def _hours_page(self) -> QWidget:
        """그 숫자들 - 기간 평균이나 고른 하루의 시간대 표."""

        page, box = self._page()
        head = QHBoxLayout()
        head.setSpacing(8)
        self.hours_caption = QLabel(i18n.t("load.hours_heading"))
        self.hours_caption.setObjectName("muted")
        head.addWidget(self.hours_caption)
        head.addStretch(1)
        head.addWidget(QLabel(i18n.t("load.hours.day_label")))
        self.day_combo = QComboBox()
        self.day_combo.addItem(i18n.t("load.hours.all_days"), "")
        self.day_combo.currentIndexChanged.connect(lambda _index: self._fill_hours_shown())
        head.addWidget(self.day_combo)
        box.addLayout(head)
        self.hours_table = _table(HOUR_COLUMNS, 130, bar_columns=(HOUR_OURS, HOUR_OTHERS), bar_width=250)
        box.addWidget(self.hours_table, 1)
        return page

    def _jobs_page(self) -> QWidget:
        page, box = self._page()
        jobs_head = QHBoxLayout()
        jobs_head.setSpacing(8)
        self.jobs_caption = QLabel(i18n.t("load.jobs_heading_ours"))
        self.jobs_caption.setObjectName("muted")
        jobs_head.addWidget(self.jobs_caption)
        jobs_head.addStretch(1)
        # 다른 작업은 기본으로 가린다 - 켜면 그 시간에 서버를 쓴 작업 전부 (우리 것은 '(우리)').
        self.others_check = QCheckBox(i18n.t("load.show_others"))
        self.others_check.setToolTip(i18n.t("load.show_others_tip"))
        self.others_check.toggled.connect(lambda _on: self._fill_jobs_shown())
        jobs_head.addWidget(self.others_check)
        jobs_head.addWidget(QLabel(i18n.t("load.sort_label")))
        self.sort_combo = QComboBox()
        self.sort_combo.addItem(i18n.t("load.sort.cpu"), scan_store.BUSIEST_BY_CPU)
        self.sort_combo.addItem(i18n.t("load.sort.mem"), scan_store.BUSIEST_BY_MEMORY)
        self.sort_combo.currentIndexChanged.connect(self._reload)
        jobs_head.addWidget(self.sort_combo)
        box.addLayout(jobs_head)
        self.jobs_table = _table(JOB_COLUMNS, 120, bar_columns=(2,))
        box.addWidget(self.jobs_table, 1)
        self.jobs_note = QLabel(i18n.t("load.jobs_note"))
        self.jobs_note.setObjectName("caption")
        self.jobs_note.setWordWrap(True)
        box.addWidget(self.jobs_note)
        return page

    def _mounts_page(self) -> QWidget:
        page, box = self._page()
        self.mounts_table = _table(MOUNT_COLUMNS, 110, bar_columns=(1,))
        box.addWidget(self.mounts_table, 1)
        self.mounts_note = QLabel(i18n.t("load.mounts_note"))
        self.mounts_note.setObjectName("caption")
        self.mounts_note.setWordWrap(True)
        box.addWidget(self.mounts_note)
        return page

    def _show_speed(self, clock=None) -> None:
        """세기 알약 셋 - 도는 스캔이 쓰는 것(없으면 지금 실행하면 쓸 것)을 칠한다."""

        settings = self._config.settings
        mode = now_strip.running_mode(self.now)
        running = bool(mode)
        if not mode:
            mode = nightly_scan.planned_mode(settings, (clock or datetime.now)())
        for chip, (text, kind, tip) in zip(self.speed_chips, now_strip.speed_chips(settings, mode, running)):
            chip.setText(text)
            chip.set_kind(kind)
            chip.setToolTip(tip)

    # -- 지금 도는 스캔 --
    def show_now(self, now) -> None:
        self.now = now
        self.now_card.setVisible(now is not None)
        if now is not None:
            self.now_strip.show_now(now)
        self._show_speed()

    def done(self, result) -> None:  # noqa: D401 - Qt 이름
        self._now_timer.stop()
        super().done(result)

    def _open_speed(self) -> None:
        from .speed_dialog import SpeedDialog

        dialog = SpeedDialog(self._data_dir, view_only=self._view_only, parent=self)
        if dialogs.run(dialog):
            self.speed_changed = True
            self._config = config_module.load_config(self._data_dir)
            self._show_speed()

    def _open_loadtest(self) -> None:
        from .loadtest_dialog import LoadTestDialog

        dialog = LoadTestDialog(self._data_dir, self._config, view_only=self._view_only, parent=self)
        dialogs.run(dialog)
        if dialog.speed_changed:
            self.speed_changed = True
            self._config = config_module.load_config(self._data_dir)
            self._show_speed()

    # -- 불러오기 -----------------------------------------------------
    def _reload(self) -> None:
        self.summary.setText(i18n.t("load.loading"))
        self._reader.run_async(
            self.range_combo.currentData(), self.sort_combo.currentData()
        )

    def _on_failed(self, message: str) -> None:
        self.summary.setText(i18n.t("load.failed", error=message))

    def _on_loaded(self, payload) -> None:
        if not payload["samples"]:
            # 빈 표를 그냥 두면 "서버가 한가하다"로 읽힌다. 사실은 아직 안 쌓인
            # 것이라, 그 둘을 반드시 갈라 말해야 한다 - 그리고 왜 안 쌓였는지도.
            self._show_why(payload.get("why"))
            self._payload = None
            self.impact_row.setVisible(False)
            for table in (self.hours_table, self.jobs_table, self.mounts_table):
                table.setRowCount(0)
            self._fill_days({"days": []})
            self.stack.setVisible(False)     # 빈 그림은 '한가하다' 로 읽힌다
            return

        self.empty_reason = None
        self._payload = payload
        self.why_row.setVisible(False)
        self._fill_summary(payload)
        self._fill_impact(payload["split"])
        self.stack.setVisible(True)
        self._fill_days(payload)
        self._fill_hours_shown()
        self._fill_jobs_shown()
        self._fill_mounts(payload["mounts"])

    def _show_why(self, reason) -> None:
        """빈 까닭 한 줄과 알약 셋. 긴 말(오류 문장·시각)은 알약의 툴팁에."""

        self.empty_reason = reason
        if reason is None:
            self.summary.setText(i18n.t("load.no_samples"))
            self.why_row.setVisible(False)
            return
        now = datetime.now(timezone.utc)
        newest_age = freshness.format_age(loadreport.age_seconds(reason.newest_at, now))
        df_age = freshness.format_age(loadreport.age_seconds(reason.df_at, now))
        self.summary.setText(i18n.t(
            WHY_KEYS.get(reason.kind, "load.why.unknown"), ago=newest_age, df_ago=df_age,
            host=reason.host or "?", outcome=reason.outcome, data_dir=str(self._data_dir)))

        if reason.collected_at:
            text = i18n.t("load.why.chip.collected",
                          ago=freshness.format_age(loadreport.age_seconds(reason.collected_at, now)))
            if reason.host:
                text += " · " + reason.host
            self.why_collected.setText(text)
            self.why_collected.set_kind("soft")
            self.why_collected.setToolTip(formatting.local_datetime_text(reason.collected_at))
        else:
            self.why_collected.setText(i18n.t("load.why.chip.never"))
            self.why_collected.set_kind("stale")
            self.why_collected.setToolTip("")

        self.why_outcome.setVisible(bool(reason.collected_at))
        key, kind = OUTCOME_CHIPS.get(reason.outcome_kind, OUTCOME_CHIPS[loadreport.OUTCOME_UNKNOWN])
        outcome = i18n.t(key)
        if reason.pending:
            outcome += " · " + i18n.t("load.why.pending", count=reason.pending)
        self.why_outcome.setText(outcome)
        self.why_outcome.set_kind(kind)
        self.why_outcome.setToolTip(reason.outcome or i18n.t("load.why.outcome_tip_none"))

        if reason.total:
            self.why_samples.setText(i18n.t("load.why.chip.samples", count=f"{reason.total:,}",
                                            ago=newest_age))
            self.why_samples.setToolTip(formatting.local_datetime_text(reason.newest_at))
        else:
            self.why_samples.setText(i18n.t("load.why.chip.no_samples"))
            self.why_samples.setToolTip("")
        self.why_row.setVisible(True)

    def _fill_summary(self, payload) -> None:
        """가장 한가한 때와 표본 수 - 우리 몫과 남의 몫은 바로 아래 알약에 있다."""

        samples = f"{payload['samples']:,}"
        quiet = loadreport.quietest_hours(payload["idle_hours"], limit=1)
        if not quiet:
            self.summary.setText(i18n.t("load.summary", samples=samples))
            return
        verdict = loadreport.daytime_verdict(quiet[0])
        self.summary.setText(i18n.t(
            "load.summary_best", hour=verdict.label, samples=samples,
            verdict=i18n.t("load.has_room" if verdict.room else "load.no_room")))

    def _fill_impact(self, split) -> None:
        """우리 스캔이 얹은 것 - 우리 CPU, 그리고 서버 바쁨 · 다른 작업 · I/O 대기를 스캔 중과
        없을 때로. 스캔이 돈 표본이 없으면 그 사실 하나."""

        with_scan, without = split["with_scan"], split["without_scan"]
        first, busy, others, waiting = self.impact_chips
        self.impact_row.setVisible(True)
        if not with_scan.samples:
            first.setText(i18n.t("load.impact.no_scan"))
            first.set_kind("stale")
            first.setToolTip(i18n.t("load.impact.no_scan_tip"))
            for chip in (busy, others, waiting):
                chip.setVisible(False)
            return
        first.setText(i18n.t("load.impact.ours", avg=_pct(with_scan.ours_cpu.average),
                             peak=_pct(with_scan.ours_cpu.peak)))
        first.set_kind("change_up")
        first.setToolTip(i18n.t("load.impact.ours_tip", samples=with_scan.samples))
        busy.setText(i18n.t("load.impact.busy", scan=_pct(with_scan.cpu_busy.average),
                            idle=_pct(without.cpu_busy.average)))
        busy.setToolTip(i18n.t("load.impact.busy_tip"))
        others.setText(i18n.t("load.impact.others", scan=_pct(with_scan.others_cpu.average),
                              idle=_pct(without.others_cpu.average)))
        others.setToolTip(i18n.t("load.impact.others_tip"))
        waiting.setText(i18n.t("load.impact.waiting", ours=_avg(with_scan.blocked_ours.average),
                               others=_avg(with_scan.blocked_others.average),
                               idle=_avg(without.blocked_others.average)))
        waiting.setToolTip(i18n.t("load.impact.waiting_tip"))
        for chip in (busy, others, waiting):
            chip.setVisible(True)

    def _fill_days(self, payload) -> None:
        """날짜별 그림과 '시간대별' 쪽의 날짜 고르개 - 고르던 날은 다시 읽어도 그대로."""

        days = payload["days"]
        self.day_chart.set_days(days, now=datetime.now(), in_window=full_strength(self._config.settings),
                                cpu_count=payload.get("cpu_count"))
        chosen = self.day_combo.currentData()
        self.day_combo.blockSignals(True)
        while self.day_combo.count() > 1:
            self.day_combo.removeItem(1)
        for item in reversed(days):
            if item.hours:
                self.day_combo.addItem(formatting.day_text(item.day), item.day.isoformat())
        self.day_combo.setCurrentIndex(max(0, self.day_combo.findData(chosen)))
        self.day_combo.blockSignals(False)

    def _open_day(self, day: str) -> None:
        """그림에서 누른 날의 시간대 표."""

        index = self.day_combo.findData(day)
        if index > 0:
            self.day_combo.setCurrentIndex(index)
            self.show_page("hours")

    def _fill_hours_shown(self) -> None:
        """기간 평균, 또는 고른 하루."""

        payload = self._payload or {}
        chosen = self.day_combo.currentData()
        if chosen:
            day = date.fromisoformat(chosen)
            buckets = next((item.buckets() for item in payload.get("days") or [] if item.day == day), [])
        else:
            buckets = payload.get("hours") or []
        self._fill_hours(buckets)

    def _fill_hours(self, buckets) -> None:
        table = self.hours_table
        table.setRowCount(len(buckets))
        for row, bucket in enumerate(buckets):
            table.setItem(row, 0, QTableWidgetItem(bucket.label))
            # 우리 스캔 CPU - 스캔이 돌던 표본만의 평균. 안 돈 시간대는 '-'.
            ours = _num(bucket.ours_cpu.average, "%")
            if bucket.ours_cpu.average is not None:
                ours.setData(widgets.CellDelegate.BAR_ROLE, (min(1.0, bucket.ours_cpu.average / 100), "ours"))
                ours.setToolTip(i18n.t("load.ours_cell_tip", samples=bucket.scan_samples,
                                       peak=_pct(bucket.ours_cpu.peak)))
            table.setItem(row, HOUR_OURS, ours)
            busy = _num(bucket.others_cpu.average, "%")
            if bucket.others_cpu.average is not None:
                busy.setData(widgets.CellDelegate.BAR_ROLE, (
                    min(1.0, bucket.others_cpu.average / 100),
                    "attention" if bucket.crowded else "others",
                ))
            table.setItem(row, HOUR_OTHERS, busy)
            table.setItem(row, HOUR_LOAD, _num(bucket.load_avg.average))
            table.setItem(row, HOUR_WAITING, _num(bucket.blocked_others.average))
            table.setItem(row, HOUR_SAMPLES, _num(bucket.samples, digits=0))
            if bucket.crowded:
                for column in range(table.columnCount()):
                    item = table.item(row, column)
                    if item is not None:
                        item.setForeground(QColor(theme.tier_text(tiers.WARN)))

    def _fill_jobs_shown(self) -> None:
        """우리 스캔 작업만(기본), 또는 '다른 작업도 보기' 면 그 시간에 서버를 쓴 작업 전부."""

        payload = self._payload or {}
        everything = self.others_check.isChecked()
        rows = list(payload.get("jobs" if everything else "jobs_ours") or [])
        if everything:
            self.jobs_caption.setText(i18n.t("load.jobs_heading"))
        elif rows or not payload:
            self.jobs_caption.setText(i18n.t("load.jobs_heading_ours"))
        else:
            self.jobs_caption.setText(i18n.t("load.jobs_none_ours"))
        self._fill_jobs(rows)

    def _fill_jobs(self, rows) -> None:
        table = self.jobs_table
        table.setRowCount(len(rows))
        # 한 작업이 여러 코어를 쓰면 100% 를 넘는다 - 가장 바쁜 작업이 칸을 다 채운다.
        busiest = max((entry["cpu_peak"] or 0 for entry in rows), default=0) or 1
        for row, entry in enumerate(rows):
            name = str(entry["comm"] or "-")
            if entry["is_ours"]:
                name += i18n.t("load.ours_suffix")
            table.setItem(row, 0, QTableWidgetItem(str(entry["user_name"] or "-")))
            job_item = QTableWidgetItem(name)
            if entry["cmdline"]:
                job_item.setToolTip(str(entry["cmdline"]))
            table.setItem(row, 1, job_item)
            peak = _num(entry["cpu_peak"], "%", digits=0)
            if entry["cpu_peak"] is not None:
                peak.setData(widgets.CellDelegate.BAR_ROLE,
                             (entry["cpu_peak"] / busiest, "ours" if entry["is_ours"] else "others"))
            table.setItem(row, 2, peak)
            table.setItem(row, 3, _num(entry["cpu_avg"], "%", digits=0))
            table.setItem(
                row, 4,
                widgets.NumericItem(
                    formatting.format_kb(entry["rss_peak"]), entry["rss_peak"] or 0
                ),
            )
            table.setItem(row, 5, _num(entry["samples"], digits=0))

    def _fill_mounts(self, rows) -> None:
        table = self.mounts_table
        table.setRowCount(len(rows))
        self.mounts_note.setText(i18n.t("load.mounts_note" if rows else "load.mounts_none"))
        most = max((entry["total_ops"] or 0 for entry in rows), default=0) or 1
        for row, entry in enumerate(rows):
            table.setItem(row, 0, QTableWidgetItem(str(entry["mount_point"])))
            ops = _num(entry["total_ops"], digits=0)
            if entry["total_ops"] is not None:
                ops.setData(widgets.CellDelegate.BAR_ROLE, (entry["total_ops"] / most, "accent"))
            table.setItem(row, 1, ops)
            table.setItem(row, 2, _num(entry["rtt_avg"], "ms", digits=2))
            queue_item = _num(entry["queue_avg"], "ms", digits=2)
            # 대기가 왕복보다 크면 병목이 파일서버가 아니라 우리 쪽 슬롯이다.
            # 그 구분이 다음에 병렬을 올릴지 내릴지를 가른다.
            rtt, queue = entry["rtt_avg"], entry["queue_avg"]
            if rtt is not None and queue is not None and queue > rtt:
                queue_item.setForeground(QColor(theme.tier_text(tiers.WARN)))
                queue_item.setToolTip(i18n.t("load.queue_tip"))
            table.setItem(row, 3, queue_item)


def _pct(value) -> str:
    return f"{value:.1f}%" if value is not None else i18n.t("common.unknown_value")


def _avg(value) -> str:
    return f"{value:.1f}" if value is not None else i18n.t("common.unknown_value")


def _num(value, suffix: str = "", digits: int = 1) -> widgets.NumericItem:
    """정렬이 되는 숫자 칸. 값이 없으면 '-' 로 두되 정렬용 값은 0."""

    if value is None:
        return widgets.NumericItem("-", 0)
    text = f"{value:,.{digits}f}{suffix}"
    return widgets.NumericItem(text, value)
