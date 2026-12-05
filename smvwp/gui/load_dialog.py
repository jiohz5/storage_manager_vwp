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

## 우리를 뺀 나머지로 본다

돌려도 되는지 판단할 때 필요한 것은 우리가 쓴 양이 아니라 **남은 여유**다.
전체 사용률만 보면 우리 스캔이 만든 부하까지 "서버가 원래 바쁘다"로 읽혀서,
돌릴수록 못 돌릴 것 같아지는 이상한 결론이 나온다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QHeaderView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config as config_module
from .. import cycle, formatting, freshness, i18n, loadreport, scan_store, store, tiers, usage_log
from ..scheduler import ThreadWorker
from . import icons, theme, widgets
from .overview_widgets import Chip

HOUR_COLUMNS = (
    "load.col.hour",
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

# 고를 수 있는 기간. 90일은 상시 표본의 보존 기간과 맞춘다.
RANGE_DAYS = (7, 30, 90)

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

    def __init__(self, data_dir: Path, interval_seconds: int = 900, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._interval = interval_seconds

    def run_async(self, days: int, by: str) -> bool:
        return self.start(days, by)

    def _work(self, days: int, by: str):
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with scan_store.session(self._data_dir) as conn:
            samples = scan_store.server_samples(conn, since=since, limit=200000)
            if not samples:
                total, newest = scan_store.server_sample_overview(conn)
            else:
                return {
                    "samples": len(samples),
                    "split": loadreport.split_by_scan(samples),
                    "hours": loadreport.hourly_profile(samples),
                    "jobs": scan_store.busiest_processes(conn, since=since, by=by, limit=30),
                    "mounts": scan_store.mount_activity(conn, since=since),
                }
        # 비었다 - 왜인가 (`loadreport.why_empty`). 마지막 수집의 기록과 df 표본 시각.
        with store.session(self._data_dir) as conn:
            df_at = store.newest_collected_at(conn)
        why = loadreport.why_empty(cycle.read_timing(self._data_dir), total, newest,
                                   df_at, self._interval)
        why.pending = len(cycle.read_pending_samples(self._data_dir))
        return {"samples": 0, "why": why}


def _table(column_keys, height: int, bar_columns=()) -> QTableWidget:
    table = widgets.read_only_table(headers=[i18n.t(key) for key in column_keys])
    table.setMinimumHeight(height)
    # 막대가 들어가는 칸 - 숫자 넷이 나란히 있으면 어느 줄이 큰지 읽어야 알았다.
    if bar_columns:
        cells = widgets.CellDelegate(table)
        for column in bar_columns:
            table.setItemDelegateForColumn(column, cells)
            table.horizontalHeader().setSectionResizeMode(column, QHeaderView.Interactive)
            table.setColumnWidth(column, 150)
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
        self.resize(1000, 720)

        # 비었을 때의 까닭 (`loadreport.EmptyReason`) - 표본이 있으면 None.
        self.empty_reason = None
        self._reader = _LoadReader(data_dir, config.settings.collector_interval_seconds, self)
        self._reader.finished.connect(self._on_loaded)
        self._reader.failed.connect(self._on_failed)

        self._build_ui()
        usage_log.record_soon(data_dir, usage_log.LOAD_VIEWED)
        self._reload()

    # -- 화면 ---------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(9)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel(i18n.t("load.range_label")))
        self.range_combo = QComboBox()
        for days in RANGE_DAYS:
            self.range_combo.addItem(i18n.t("load.range_days", days=days), days)
        self.range_combo.setCurrentIndex(1)
        self.range_combo.currentIndexChanged.connect(self._reload)
        top.addWidget(self.range_combo)

        top.addWidget(QLabel(i18n.t("load.sort_label")))
        self.sort_combo = QComboBox()
        self.sort_combo.addItem(i18n.t("load.sort.cpu"), scan_store.BUSIEST_BY_CPU)
        self.sort_combo.addItem(i18n.t("load.sort.mem"), scan_store.BUSIEST_BY_MEMORY)
        self.sort_combo.currentIndexChanged.connect(self._reload)
        top.addWidget(self.sort_combo)

        refresh = QPushButton(i18n.t("load.btn.refresh"))
        refresh.setProperty("role", "run")
        refresh.clicked.connect(self._reload)
        top.addWidget(refresh)
        top.addStretch(1)
        root.addLayout(top)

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
        root.addLayout(speed)
        self._show_speed()

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)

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

        self.hours_caption = QLabel(i18n.t("load.hours_heading"))
        self.hours_caption.setObjectName("muted")
        root.addWidget(self.hours_caption)
        self.hours_table = _table(HOUR_COLUMNS, 150, bar_columns=(1,))
        root.addWidget(self.hours_table)

        self.jobs_caption = QLabel(i18n.t("load.jobs_heading"))
        self.jobs_caption.setObjectName("muted")
        root.addWidget(self.jobs_caption)
        self.jobs_table = _table(JOB_COLUMNS, 150, bar_columns=(2,))
        root.addWidget(self.jobs_table)
        self.jobs_note = QLabel(i18n.t("load.jobs_note"))
        self.jobs_note.setObjectName("caption")
        self.jobs_note.setWordWrap(True)
        root.addWidget(self.jobs_note)

        self.mounts_caption = QLabel(i18n.t("load.mounts_heading"))
        self.mounts_caption.setObjectName("muted")
        root.addWidget(self.mounts_caption)
        self.mounts_table = _table(MOUNT_COLUMNS, 110, bar_columns=(1,))
        root.addWidget(self.mounts_table)
        self.mounts_note = QLabel(i18n.t("load.mounts_note"))
        self.mounts_note.setObjectName("caption")
        self.mounts_note.setWordWrap(True)
        root.addWidget(self.mounts_note)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close_btn = QPushButton(i18n.t("common.close"))
        close_btn.setProperty("role", "quiet")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)

    def _show_speed(self) -> None:
        settings = self._config.settings
        self.speed_chips[0].setText(i18n.t("load.speed.night", volumes=settings.nightly_parallel_accounts,
                                           workers=settings.checkpoint_workers))
        self.speed_chips[1].setText(i18n.t("load.speed.weekend", volumes=settings.weekend_parallel_accounts,
                                           workers=settings.checkpoint_workers))
        self.speed_chips[2].setText(i18n.t("load.speed.day", volumes=settings.daytime_parallel_volumes,
                                           workers=settings.daytime_walk_workers))

    def _open_speed(self) -> None:
        from .speed_dialog import SpeedDialog

        dialog = SpeedDialog(self._data_dir, view_only=self._view_only, parent=self)
        if dialog.exec_():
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
            for table in (self.hours_table, self.jobs_table, self.mounts_table):
                table.setRowCount(0)
            return

        self.empty_reason = None
        self.why_row.setVisible(False)
        self._fill_summary(payload)
        self._fill_hours(payload["hours"])
        self._fill_jobs(payload["jobs"])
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
        split = payload["split"]
        quiet = loadreport.quietest_hours(payload["hours"], limit=1)
        best = i18n.t("common.none")
        if quiet:
            verdict = loadreport.daytime_verdict(quiet[0])
            best = i18n.t(
                "load.best_hour",
                hour=verdict.label,
                verdict=i18n.t("load.has_room" if verdict.room else "load.no_room"),
            )
        self.summary.setText(
            i18n.t(
                "load.summary",
                samples=f"{payload['samples']:,}",
                idle=_pct(split["without_scan"].others_cpu.average),
                busy=_pct(split["with_scan"].others_cpu.average),
                best=best,
            )
        )

    def _fill_hours(self, buckets) -> None:
        table = self.hours_table
        table.setRowCount(len(buckets))
        for row, bucket in enumerate(buckets):
            label = bucket.label
            if not bucket.scan_free:
                # 이 표시가 없으면 "새벽은 한가하다"를 그대로 믿게 되는데,
                # 사실 그 한가함 안에 우리 스캔이 들어 있다.
                label += i18n.t("load.mixed_suffix")
            table.setItem(row, 0, QTableWidgetItem(label))
            busy = _num(bucket.others_cpu.average, "%")
            if bucket.others_cpu.average is not None:
                busy.setData(widgets.CellDelegate.BAR_ROLE, (
                    min(1.0, bucket.others_cpu.average / 100),
                    "attention" if bucket.crowded else "accent",
                ))
            table.setItem(row, 1, busy)
            table.setItem(row, 2, _num(bucket.load_avg.average))
            table.setItem(row, 3, _num(bucket.blocked_others.average))
            table.setItem(row, 4, _num(bucket.samples, digits=0))
            if bucket.crowded:
                for column in range(table.columnCount()):
                    item = table.item(row, column)
                    if item is not None:
                        item.setForeground(QColor(theme.tier_text(tiers.WARN)))
            elif not bucket.scan_free:
                for column in range(table.columnCount()):
                    item = table.item(row, column)
                    if item is not None:
                        item.setForeground(QColor(theme.TEXT_MUTED))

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
                peak.setData(widgets.CellDelegate.BAR_ROLE, (entry["cpu_peak"] / busiest, "accent"))
            table.setItem(row, 2, peak)
            table.setItem(row, 3, _num(entry["cpu_avg"], "%", digits=0))
            table.setItem(
                row, 4,
                widgets.NumericItem(
                    formatting.format_kb(entry["rss_peak"]), entry["rss_peak"] or 0
                ),
            )
            table.setItem(row, 5, _num(entry["samples"], digits=0))
            if entry["is_ours"]:
                for column in range(table.columnCount()):
                    item = table.item(row, column)
                    if item is not None:
                        item.setForeground(QColor(theme.TEXT_MUTED))

    def _fill_mounts(self, rows) -> None:
        table = self.mounts_table
        table.setRowCount(len(rows))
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


def _num(value, suffix: str = "", digits: int = 1) -> widgets.NumericItem:
    """정렬이 되는 숫자 칸. 값이 없으면 '-' 로 두되 정렬용 값은 0."""

    if value is None:
        return widgets.NumericItem("-", 0)
    text = f"{value:,.{digits}f}{suffix}"
    return widgets.NumericItem(text, value)
