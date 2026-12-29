"""계정 하나를 한 창에서 보는 곳 (홈 표에서 두 번 누르면 열린다).

## 왜 필요한가

한 계정에 대한 사실이 화면 네 군데에 흩어져 있었다 - 사용률과 예측은 홈 표,
추세는 추세 창, 밤새 잰 것과 큰 파일은 상세 스캔 탭, 백업 여부는 우선순위
카드. "이 계정 왜 이래?" 하나에 답하려면 네 군데를 오가야 했다.

여기서는 그 넷을 한 화면에 놓는다. 왼쪽은 **숫자 몇 개**(지금·예측·정리),
오른쪽은 **시간과 목록**(추세선과 표들)이다.

## 읽기는 작업 스레드에서

표본·추세·예측·스캔 상태·헬스체크를 한 번에 읽는다. 데이터 디렉터리가 NFS
위면 그 전부가 왕복이라 GUI 스레드에서 하면 창이 굳는다. 무엇을 못 읽었는지는
`account_detail` 이 알려 주고, 여기서는 그대로 말한다 - 조용히 비워 두면
"없다"로 읽힌다.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtGui import QColor
from ..qt.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import account_detail, config as config_module
from .. import formatting, i18n, partial_read, quota, tiers
from ..scheduler import ThreadWorker
from . import scan_pages, theme, widgets
from .overview_widgets import Chip
from .trend_view import TrendChart

logger = logging.getLogger(__name__)

TAB_KEYS = ("detail.tab.large", "detail.tab.growth", "detail.tab.health")
(TAB_LARGE, TAB_GROWTH, TAB_HEALTH) = range(3)

# 백업 판정 알약 - 안 간 것은 짙게, 알 수 없는 것은 돌빛(자료가 모자람), 할 것 없는 것은 옅게.
HEALTH_CHIPS = {
    "backed_up": "tier_normal", "missing": "tier_alert", "partial": "tier_warn",
    "unseen": "stale", "no_backup_dir": "soft", "no_link": "soft",
}

HEALTH_COLUMN_KEYS = ("detail.health.col.task", "detail.health.col.status",
                      "detail.health.col.size", "detail.health.col.reclaim")


# 다른 창을 열어 달라는 종류 (`open_requested`). 큰 창(`MainWindow._open_requested`)이 연다.
OPEN_ACCOUNT = "account"
OPEN_TREE = "tree"
OPEN_TREND = "trend"
# 계정 관리(설정) 창 - 백업 계정의 담기는 위치를 적으라는 안내가 연다 (`priority.ACT_NO_ROOTS`).
OPEN_SETTINGS = "settings"

class DetailReader(ThreadWorker):
    THREAD_NAME = "smvwp-account-detail"

    def __init__(self, data_dir: Path, get_config, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._get_config = get_config

    def run_async(self, account_id: str) -> bool:
        return self.start(account_id)

    def _work(self, account_id: str):
        return account_detail.read(self._data_dir, self._get_config(), account_id)


class AccountDetailDialog(QDialog):
    """계정 하나에 대해 아는 것 전부."""

    # 이 창은 탭을 바꿀 수 없다 (창의 것이다). 값만 내보내고 창이 옮긴다.
    open_scan_requested = pyqtSignal(str)
    # 다른 창을 열어 달라 `(종류, 계정id)` - 이 창은 닫히고 큰 창이 연다 (창 위에 창을 쌓지
    # 않는다). 종류는 `OPEN_TREE` / `OPEN_TREND`.
    open_requested = pyqtSignal(str, str)

    def __init__(self, data_dir: Path, get_config, account_id: str, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._get_config = get_config
        self._account_id = account_id
        self._detail = None
        # 큰 창 안의 쪽으로 열렸나 (`use_as_page`) - 그러면 다른 것을 열어도 닫히지 않는다.
        self.as_page = False
        # 1080 세로에서도 들어가야 한다.
        self.resize(1000, 660)

        self._reader = DetailReader(data_dir, get_config, self)
        self._reader.finished.connect(self._on_loaded)
        self._reader.failed.connect(self._on_failed)

        self._build()
        self._show_account_name()
        self.status_label.setText(i18n.t("detail.loading"))
        self._reader.run_async(account_id)

    # -- 만들기 ----------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.name_label = QLabel()
        self.name_label.setObjectName("title")
        head.addWidget(self.name_label)
        self.badge_holder = QHBoxLayout()
        head.addLayout(self.badge_holder)
        head.addStretch(1)

        self.tree_btn = QPushButton(i18n.t("tree.btn.open"))
        self.tree_btn.setProperty("role", "open")
        self.tree_btn.clicked.connect(self._open_tree)
        self.trend_btn = QPushButton(i18n.t("detail.btn.trend"))
        self.trend_btn.setProperty("role", "open")
        self.trend_btn.clicked.connect(self._open_trend)
        self.scan_btn = QPushButton(i18n.t("detail.btn.scan"))
        self.scan_btn.setProperty("role", "run")
        self.scan_btn.clicked.connect(self._go_to_scan)
        self.close_btn = QPushButton(i18n.t("common.close"))
        self.close_btn.setProperty("role", "quiet")
        self.close_btn.clicked.connect(self.accept)
        for button in (self.tree_btn, self.trend_btn, self.scan_btn, self.close_btn):
            head.addWidget(button)
        root.addLayout(head)

        self.path_label = QLabel()
        self.path_label.setObjectName("caption")
        self.path_label.setWordWrap(True)
        # 경로는 복사해서 터미널로 가져가는 일이 잦다.
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.path_label)

        self.status_label = QLabel()
        self.status_label.setObjectName("muted")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        body = QHBoxLayout()
        body.setSpacing(14)
        body.addLayout(self._build_left(), 0)
        body.addLayout(self._build_right(), 1)
        root.addLayout(body, 1)

    def _card(self, title: str):
        """제목 한 줄 + 값들이 들어가는 카드 하나."""

        card = QFrame()
        card.setObjectName("card")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(6)
        label = QLabel(title)
        label.setObjectName("sectionTitle")
        box.addWidget(label)
        return card, box, label

    def _build_left(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(10)
        # 왼쪽은 숫자 몇 개다. 넓힐 값이 없으므로 폭을 묶고 남는 가로는
        # 추세선과 표에 준다.
        column.setContentsMargins(0, 0, 0, 0)

        card, box, self.now_title = self._card(i18n.t("detail.now_heading"))
        card.setFixedWidth(330)
        self.usage_label = QLabel("-")
        self.usage_label.setObjectName("display")
        box.addWidget(self.usage_label)
        self.usage_bar = widgets.UsageBar(None, tiers.UNKNOWN)
        self.usage_bar.setFixedHeight(18)
        box.addWidget(self.usage_bar)
        # 막대는 값이 올 때 새로 만들어 끼운다 (색과 비율을 생성자에서 받는다).
        self._now_box = box
        self.facts = QGridLayout()
        self.facts.setHorizontalSpacing(10)
        self.facts.setVerticalSpacing(3)
        self.facts.setColumnStretch(1, 1)
        box.addLayout(self.facts)
        self._fact_rows = {}
        for key in ("capacity", "free", "inode", "quota", "collected"):
            caption = QLabel(i18n.t(f"detail.{key}"))
            caption.setObjectName("caption")
            value = QLabel("-")
            row = self.facts.rowCount()
            self.facts.addWidget(caption, row, 0)
            self.facts.addWidget(value, row, 1)
            self._fact_rows[key] = (caption, value)
        self.sample_error = QLabel()
        self.sample_error.setObjectName("captionWarn")
        self.sample_error.setWordWrap(True)
        self.sample_error.setVisible(False)
        box.addWidget(self.sample_error)
        column.addWidget(card)

        card, box, self.forecast_title = self._card(i18n.t("detail.forecast_heading"))
        card.setFixedWidth(330)
        self.forecast_label = QLabel("-")
        self.forecast_label.setWordWrap(True)
        box.addWidget(self.forecast_label)
        column.addWidget(card)

        card, box, self.scan_title = self._card(i18n.t("detail.scan_heading"))
        card.setFixedWidth(330)
        # 잰 용량을 크게, 지난 스캔 대비를 알약으로 - 예전에는 "261109 스캔 · 잰 용량
        # 32.8 TB · 지난 스캔 대비 +2.1 TB" 한 줄 글이었다.
        value_row = QHBoxLayout()
        value_row.setSpacing(8)
        self.scan_value = QLabel("-")
        self.scan_value.setObjectName("statValue")
        value_row.addWidget(self.scan_value, 0, Qt.AlignBottom)
        self.scan_delta = Chip("", "soft")
        self.scan_delta.setVisible(False)
        value_row.addWidget(self.scan_delta, 0, Qt.AlignVCenter)
        value_row.addStretch(1)
        box.addLayout(value_row)
        self.scan_label = QLabel("-")
        self.scan_label.setObjectName("caption")
        self.scan_label.setWordWrap(True)
        box.addWidget(self.scan_label)
        self.scan_trouble = QLabel()
        self.scan_trouble.setObjectName("captionWarn")
        self.scan_trouble.setWordWrap(True)
        self.scan_trouble.setVisible(False)
        box.addWidget(self.scan_trouble)
        column.addWidget(card)

        card, box, self.health_title = self._card(i18n.t("detail.health_heading"))
        card.setFixedWidth(330)
        self.health_label = QLabel("-")
        self.health_label.setWordWrap(True)
        box.addWidget(self.health_label)
        column.addWidget(card)

        column.addStretch(1)
        return column

    def _build_right(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(8)

        self.trend_summary = QLabel()
        self.trend_summary.setObjectName("muted")
        self.trend_summary.setWordWrap(True)
        column.addWidget(self.trend_summary)

        self.chart = TrendChart()
        self.chart.setMinimumHeight(150)
        column.addWidget(self.chart)

        strip = QHBoxLayout()
        self.tabs = QTabBar()
        self.tabs.setObjectName("subTabs")
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        strip.addWidget(self.tabs, 0, Qt.AlignBottom)
        strip.addStretch(1)
        column.addLayout(strip)

        rule = QFrame()
        rule.setObjectName("subTabsRule")
        rule.setFixedHeight(1)
        column.addWidget(rule)

        self.stack = QStackedWidget()
        self.stack.setObjectName("subPages")
        column.addWidget(self.stack, 1)
        self.tabs.currentChanged.connect(self.stack.setCurrentIndex)

        # 큰 파일·용량 변화는 상세 스캔 탭의 쪽을 그대로 쓴다 - 예전에는 같은 표를 여기
        # 따로 그려서, 한쪽을 고칠 때마다 다른 쪽도 따로 고쳐야 했다 (요약 띠·막대·추세
        # 칸은 한쪽에만 있었다).
        self.large_page = scan_pages.LargeFilesPage(compact=True)
        self.growth_page = scan_pages.GrowthPage(compact=True)
        for page, tab_key in ((self.large_page, TAB_KEYS[TAB_LARGE]),
                              (self.growth_page, TAB_KEYS[TAB_GROWTH])):
            page.retranslate()
            self.stack.addWidget(page)
            self.tabs.addTab(i18n.t(tab_key))
        self.large_table = self.large_page.table
        self.growth_table = self.growth_page.table
        self.health_table = self._table(HEALTH_COLUMN_KEYS, TAB_KEYS[TAB_HEALTH])
        self.health_table.setItemDelegate(widgets.CellDelegate(self.health_table))
        # 사람별 - 상세 스캔 탭의 쪽을 그대로.
        self.owners_page = scan_pages.OwnersPage(compact=True)
        self.owners_page.retranslate()
        self.stack.addWidget(self.owners_page)
        self.tabs.addTab(i18n.t("scan.tab.owners"))
        # 큰 폴더 - 바로 든 파일이 많은 폴더 (상세 스캔 탭의 쪽을 그대로).
        self.dirs_page = scan_pages.LargeDirsPage(compact=True)
        self.dirs_page.retranslate()
        self.stack.addWidget(self.dirs_page)
        self.tabs.addTab(i18n.t("scan.tab.dirs"))
        # run 폴더 - 과제 run 마다 합계와 지난 스캔 대비 (상세 스캔 탭의 쪽을 그대로).
        self.runs_page = scan_pages.RunsPage(compact=True)
        self.runs_page.retranslate()
        self.stack.addWidget(self.runs_page)
        self.tabs.addTab(i18n.t("scan.tab.runs"))
        return column

    def _table(self, column_keys, tab_key: str) -> QTableWidget:
        page = QWidget()
        page.setObjectName("subPage")
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 10, 0, 0)

        table = widgets.read_only_table(headers=[i18n.t(key) for key in column_keys])
        box.addWidget(table, 1)

        self.stack.addWidget(page)
        self.tabs.addTab(i18n.t(tab_key))
        return table

    # -- 채우기 ----------------------------------------------------------
    def _show_account_name(self) -> None:
        account = config_module.find_account(self._get_config(), self._account_id)
        name = account.name if account else self._account_id
        self.name_label.setText(name)
        self.setWindowTitle(i18n.t("detail.title", account=name))
        if account:
            self.path_label.setText(account.path)

    def _on_failed(self, message: str) -> None:
        self.status_label.setText(i18n.t("detail.failed", error=message))

    def _on_loaded(self, detail) -> None:
        if detail is None:
            self.status_label.setText(i18n.t("detail.gone"))
            return
        self._detail = detail
        self._show_header(detail)
        self._show_now(detail)
        self._show_forecast(detail)
        self._show_scan(detail)
        self._show_health(detail)
        self._show_trend(detail)
        self._fill_large(detail)
        self._fill_growth(detail)
        scan = detail.scan
        self.owners_page.show_owners(
            list(getattr(scan, "owners", None) or []) if scan is not None else [],
            detail.name, detail.measured_kb,
        )
        self.dirs_page.show_dirs(
            list(getattr(scan, "large_dirs", None) or []) if scan is not None else [],
            detail.name, detail.path, detail.measured_kb,
            measured_at=getattr(scan, "current_scan_at", None),
        )
        self.runs_page.cold_days = self._get_config().settings.detail_scan_cold_days
        self.runs_page.show_runs(
            [(detail.name, detail.path, getattr(scan, "runs", None) or {}, detail.measured_kb,
              getattr(scan, "current_scan_at", None))]
            if scan is not None else [],
            detail.name,
        )
        self._fill_health_table(detail)

    def _show_header(self, detail) -> None:
        self.name_label.setText(detail.name)
        parts = [i18n.t(f"account.kind.{detail.kind}")]
        if detail.backup_name:
            parts.append(i18n.t("detail.backup_link", account=detail.backup_name))
        parts.append(detail.path)
        self.path_label.setText("  ·  ".join(parts))

        # 등급 배지는 값이 올 때 만든다 (만들어 두고 바꾸면 폭이 어긋난다).
        widgets.clear_layout(self.badge_holder)
        pct = detail.sample.byte_pct if detail.sample else None
        self.badge_holder.addWidget(widgets.badge_cell(detail.tier, pct))

        if detail.failures:
            names = ", ".join(
                i18n.t(f"detail.part.{part}") for part in detail.failures
            )
            self.status_label.setText(i18n.t("detail.partial_failure", parts=names))
        else:
            self.status_label.setText("")
            self.status_label.setVisible(False)

    def _fact(self, key: str, text: str) -> None:
        self._fact_rows[key][1].setText(text)

    def _show_now(self, detail) -> None:
        sample = detail.sample
        dash = i18n.t("common.none")
        if sample is None:
            self.usage_label.setText(dash)
            self.usage_label.setStyleSheet("")
            for key in self._fact_rows:
                self._fact(key, dash)
            self.sample_error.setText(i18n.t("detail.no_sample"))
            self.sample_error.setVisible(True)
            return

        self.usage_label.setText(
            f"{sample.byte_pct:.1f}%" if sample.byte_pct is not None else dash
        )
        self.usage_label.setStyleSheet(f"color: {theme.tier_text(detail.tier)};")
        old = self.usage_bar
        self.usage_bar = widgets.UsageBar(sample.byte_pct, detail.tier)
        self.usage_bar.setFixedHeight(18)
        # 숫자 바로 밑, 있던 자리에 끼운다.
        self._now_box.insertWidget(self._now_box.indexOf(old), self.usage_bar)
        old.setParent(None)
        old.deleteLater()

        self._fact("capacity", formatting.format_size_pair(sample.used_kb, sample.total_kb))
        self._fact("free", formatting.format_kb(sample.avail_kb))
        self._fact(
            "inode",
            f"{sample.inode_pct:.1f}%" if sample.inode_pct is not None else dash,
        )
        self._fact(
            "quota",
            # 한도 없이 사용량만 오는 구성도 있다 - 그때 '-' 로 두면 값을
            # 받고도 버리는 셈이다. 홈 표에 있던 것과 같은 함수로 그린다.
            quota.format_usage(sample),
        )
        self._fact("collected", formatting.local_minute_text(sample.collected_at))
        if sample.ok:
            self.sample_error.setVisible(False)
        else:
            self.sample_error.setText(
                i18n.t("detail.error", message=sample.error_message or "")
            )
            self.sample_error.setVisible(True)

    def _show_forecast(self, detail) -> None:
        self.forecast_label.setText(formatting.format_forecast_cell(detail.forecast))
        if detail.forecast is not None:
            window_hours = getattr(detail.forecast, "window_hours", 0) or 0
            try:
                self.forecast_label.setToolTip(
                    formatting.format_forecast_tooltip(detail.forecast, window_hours)
                )
            except Exception:  # pragma: no cover - 툴팁이 창을 죽이면 안 된다
                logger.exception("예측 툴팁을 만들지 못했습니다")

    def _show_scan(self, detail) -> None:
        scan = detail.scan
        if scan is None or scan.last_completed_generation is None:
            self.scan_value.setText(i18n.t("common.none"))
            self.scan_delta.setVisible(False)
            self.scan_label.setText(i18n.t("detail.scan_never"))
            self.scan_trouble.setVisible(False)
            return
        when = formatting.scan_label(scan.current_scan_at, scan.last_completed_generation)
        self.scan_value.setText(formatting.format_kb(detail.measured_kb))
        parts = [i18n.t("detail.scan_when", when=when)]
        delta = detail.measured_delta_kb
        if delta is not None:
            self.scan_delta.setText(formatting.format_kb_delta(delta))
            self.scan_delta.set_kind(
                "change_up" if delta > 0 else "change_down" if delta < 0 else "soft"
            )
            self.scan_delta.setToolTip(
                i18n.t("detail.scan_delta", delta=formatting.format_kb_delta(delta))
            )
        self.scan_delta.setVisible(delta is not None)
        self.scan_label.setText("  ·  ".join(parts))

        # 못 잰 곳이 있으면 숫자를 그대로 믿으면 안 된다.
        troubles = []
        tips = []
        if scan.failed_count:
            troubles.append(i18n.t("scan.acct.note_failed", count=scan.failed_count))
        if scan.partial_paths:
            # 몇 곳인지와 가장 많은 사유는 글로, 어디를 왜 못 읽었나는 툴팁으로.
            parts = scan_pages.partial_parts(scan)
            troubles.append(scan_pages.partial_text("scan.acct.note_partial", parts))
            tips.append(partial_read.tooltip(parts, detail.path))
        self.scan_trouble.setText("  ·  ".join(troubles))
        self.scan_trouble.setToolTip("\n\n".join(tips))
        self.scan_trouble.setVisible(bool(troubles))

    def _show_health(self, detail) -> None:
        if not detail.health:
            self.health_label.setText(i18n.t("detail.health_none"))
            return
        if not detail.has_backup_link:
            self.health_label.setText(i18n.t("detail.health_no_link"))
            return
        parts = [
            i18n.t(
                "detail.health_line",
                done=len(detail.backed_up), risky=len(detail.at_risk),
            )
        ]
        unseen = sum(1 for item in detail.health if item.status == "unseen")
        if unseen:
            parts.append(i18n.t("detail.health_unseen", count=unseen))
        if detail.reclaimable_kb:
            parts.append(
                i18n.t(
                    "detail.reclaimable",
                    size=formatting.format_kb(detail.reclaimable_kb),
                )
            )
        if detail.health_older:
            parts.append(i18n.t("guide.chip.older"))
        self.health_label.setToolTip(i18n.t("guide.chip.older_tip") if detail.health_older else "")
        self.health_label.setText("\n".join(parts))

    def _show_trend(self, detail) -> None:
        series = detail.series
        self.chart.set_series(series, detail.tier)
        if series is None or series.empty:
            self.trend_summary.setText(i18n.t("trend.no_data_in_range"))
            return
        parts = [
            i18n.t(
                "trend.summary",
                now=f"{series.last:.1f}", low=f"{series.low:.1f}",
                high=f"{series.high:.1f}",
            )
        ]
        if series.change is not None:
            parts.append(i18n.t("trend.change", delta=f"{series.change:+.1f}"))
        if series.gaps:
            parts.append(i18n.t("trend.gaps", count=series.gaps))
        self.trend_summary.setText("  ·  ".join(parts))

    # -- 표 --------------------------------------------------------------
    def _path_item(self, path: str) -> QTableWidgetItem:
        """계정 기준으로 줄인 경로 칸. 줄였으면 전체는 툴팁에 둔다."""

        root = self._detail.path if self._detail else ""
        item = QTableWidgetItem(formatting.relative_path(path, root))
        if item.text() != path:
            item.setToolTip(path)
        item.setData(widgets.CellDelegate.PATH_ROLE, True)   # 폴더 조각 단위로 줄임
        return item

    @staticmethod
    def _empty_row(table: QTableWidget, text: str) -> None:
        table.setRowCount(1)
        item = QTableWidgetItem(text)
        item.setForeground(QColor(theme.TEXT_MUTED))
        table.setItem(0, 0, item)
        for column in range(1, table.columnCount()):
            table.setItem(0, column, QTableWidgetItem(""))

    def _fill_large(self, detail) -> None:
        self.large_page.show_files(
            detail.large_files, detail.name, detail.path, detail.measured_kb,
            limit=account_detail.ROWS_SHOWN,
            measured_at=getattr(detail.scan, "current_scan_at", None),
        )

    def _fill_growth(self, detail) -> None:
        """상세 스캔 탭의 용량 변화 쪽에 이 계정의 스캔 상태 하나를 넘긴다."""

        account = SimpleNamespace(account_id=detail.account_id, name=detail.name, path=detail.path)
        snapshot = SimpleNamespace(accounts=[detail.scan]) if detail.scan is not None else None
        self.growth_page.show_account(snapshot, account)

    def _fill_health_table(self, detail) -> None:
        table = self.health_table
        table.setRowCount(0)
        rows = detail.health[: account_detail.ROWS_SHOWN]
        if not rows:
            self._empty_row(table, i18n.t("detail.health_none"))
            return
        table.setRowCount(len(rows))
        dash = i18n.t("common.none")
        for index, item in enumerate(rows):
            label = QTableWidgetItem(item.label)
            label.setToolTip(item.run_path)
            table.setItem(index, 0, label)
            word = i18n.t(f"health.status.{item.status}")
            status = QTableWidgetItem(word)
            status.setData(widgets.CellDelegate.CHIP_ROLE, (word, HEALTH_CHIPS.get(item.status, "soft")))
            status.setToolTip(health_tip(item))
            if item.risky:
                status.setForeground(QColor(theme.tier_text(tiers.WARN)))
            table.setItem(index, 1, status)
            table.setItem(
                index, 2,
                widgets.NumericItem(
                    formatting.format_kb(item.run_size_kb), item.run_size_kb
                ),
            )
            # 정리 가능은 **백업이 확인된 것만** 센다. 확인 안 된 것을 더하면
            # "이만큼 비울 수 있다"가 실제보다 커진다.
            table.setItem(
                index, 3,
                widgets.NumericItem(
                    formatting.format_kb(item.reclaimable_kb)
                    if item.reclaimable_kb else dash,
                    item.reclaimable_kb,
                ),
            )

    def use_as_page(self) -> None:
        """큰 창 안의 쪽으로 (`MainWindow._push_page`) - 이름은 화면 머리가 말하고, 닫기 대신
        화면 머리의 '뒤로'. 폴더 펼쳐 보기 · 추세를 열어도 이 쪽은 남는다 (뒤로 오면 그대로)."""

        self.as_page = True
        self.close_btn.setVisible(False)
        self.name_label.setVisible(False)

    # -- 동작 ------------------------------------------------------------
    def _open_tree(self) -> None:
        self.open_requested.emit(OPEN_TREE, self._account_id)
        if not self.as_page:
            self.accept()

    def _open_trend(self) -> None:
        self.open_requested.emit(OPEN_TREND, self._account_id)
        if not self.as_page:
            self.accept()

    def _go_to_scan(self) -> None:
        self.open_scan_requested.emit(self._account_id)
        self.accept()


def health_tip(item) -> str:
    """백업 판정 칸의 툴팁 - 어디서 찾았나, 얼마나 덮나, 무엇이 안 갔나, 왜 모르나."""

    lines = [i18n.t(f"health.tip.{item.status}")]
    if item.mirror_path:
        lines.append(i18n.t("health.tip.found", path=item.mirror_path))
    if item.coverage is not None and item.status in ("backed_up", "partial"):
        lines.append(i18n.t("health.tip.coverage", pct=int(item.coverage * 100),
                            mirror=formatting.format_kb(item.mirror_size_kb or 0),
                            mine=formatting.format_kb(item.backup_size_kb or 0)))
    if item.missing_items:
        shown = ", ".join(item.missing_items[:6])
        if len(item.missing_items) > 6:
            shown += i18n.t("guide.more", count=len(item.missing_items) - 6)
        lines.append(i18n.t("health.tip.missing_items", items=shown))
    if item.coarse:
        lines.append(i18n.t("health.tip.coarse"))
    return "\n".join(lines)
