"""홈의 배치 - 창이 좁아도 값이 잘리거나 옆으로 밀리지 않는다 (2027-01 화면 점검).

부품마다 창 없이 따로 띄워 잰다 (`home_table` · `home_tiles` · `home_cards`).
"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

try:
    from smvwp.qt import QtWidgets
except ImportError:  # pragma: no cover
    QtWidgets = None

from smvwp import analytics, home_summary, i18n, priority, store, tiers

HAVE_QT = QtWidgets is not None
GB = 1024 * 1024
TB = 1024 * GB


def _app():
    from tests.test_gui_smoke import _app as shared

    return shared()


def account(name, mount=None):
    return SimpleNamespace(account_id=name, name=name, path=f"{mount or '/user/' + name}/{name}", kind="project")


def sample(name, pct, tier, mount=None, total=40 * TB):
    return store.SampleRecord(
        account_id=name, collected_at=datetime.now(timezone.utc).isoformat(), ok=True,
        filesystem=f"nas:{mount or name}", mount_point=mount or f"/user/{name}", total_kb=total,
        used_kb=int(total * pct / 100), avail_kb=1, byte_pct=pct, byte_tier=tier, overall_tier=tier)


def forecast(name, short, long, imminent=None):
    def days(value):
        return analytics.Prediction(ok=value is not None, hours_to_full=None if value is None else value * 24,
                                    reason="" if value is not None else "not_growing")

    return analytics.CapacityForecast(account_id=name, imminent=days(imminent), short_trend=days(short),
                                      long_trend=days(long))


SETTINGS = SimpleNamespace(freshness_window_hours=24, full_prediction_window_hours=3, full_warn_hours=48,
                           full_critical_hours=24)


def home(overview=None):
    """계정 다섯 - 둘은 한 스토리지를 나눠 쓴다."""

    accounts = [account("isp_core"), account("soc_alpha", "/user/vol1"), account("soc_beta", "/user/vol1"),
                account("modem_x"), account("ddr_phy")]
    samples = {
        "isp_core": sample("isp_core", 96.3, tiers.ALERT),
        "soc_alpha": sample("soc_alpha", 90.8, tiers.WARN, "/user/vol1", 64 * TB),
        "soc_beta": sample("soc_beta", 90.8, tiers.WARN, "/user/vol1", 64 * TB),
        "modem_x": sample("modem_x", 87.7, tiers.NORMAL, total=80 * TB),
        "ddr_phy": sample("ddr_phy", 42.6, tiers.NORMAL, total=12 * TB),
    }
    forecasts = {"isp_core": forecast("isp_core", 32, 92), "soc_alpha": forecast("soc_alpha", 59, 74),
                 "soc_beta": forecast("soc_beta", 59, 74), "modem_x": forecast("modem_x", 68, 62),
                 "ddr_phy": forecast("ddr_phy", None, 400)}
    hourly = [1.0] * 24
    fresh = {item.account_id: SimpleNamespace(
        status="ok", latest_at=samples[item.account_id].collected_at, hourly=hourly, coverage_pct=100.0,
        needs_attention=False, age_seconds=10) for item in accounts}
    config = SimpleNamespace(accounts=accounts, settings=SETTINGS)
    return home_summary.Home(config, samples, forecasts, {}, fresh, overview)


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class AccountTableTests(unittest.TestCase):
    def setUp(self):
        from smvwp.gui.home_table import AccountList

        _app()
        chip = patch("smvwp.scan_overview.home_chip", return_value=("하는 중 950/1000", "doing", "오늘 밤 · 3번째"))
        chip.start()
        self.addCleanup(chip.stop)
        self.list = AccountList()
        self.addCleanup(self.list.deleteLater)
        self.list.retranslate()
        names = ("isp_core", "soc_alpha", "soc_beta", "modem_x", "ddr_phy")
        overview = SimpleNamespace(accounts=[SimpleNamespace(
            account_id=name, measured_kb=5 * TB, done_dirs=950, total_dirs=1000, estimated_total=False)
            for name in names])
        self.list.show_home(home(overview))

    def at(self, width):
        self.list.resize(width, 600)
        self.list.show()
        for _ in range(4):
            _app().processEvents()
        return self.list.table

    def shown(self, table):
        return [column for column in range(table.columnCount()) if not table.isColumnHidden(column)]

    def test_nothing_slides_sideways_from_wide_to_narrow(self):
        """1600 창의 표는 877px 이었고 그때 이미 옆으로 밀려 '최근 수집' 이 창 밖에 있었다."""

        for width in (1116, 1000, 877, 760, 645):   # 창 1840 · 1700 · 1600 · 1440 · 1280
            table = self.at(width)
            used = sum(table.columnWidth(column) for column in self.shown(table))
            self.assertLessEqual(used, table.viewport().width(), f"{width}px 에서 옆으로 밀린다")
            self.assertFalse(table.horizontalScrollBar().isVisible(), width)

    def test_a_wide_table_keeps_every_column(self):
        table = self.at(1116)
        self.assertEqual(len(self.shown(table)), table.columnCount())

    def test_what_folds_first_is_what_can_wait(self):
        """이름 · 사용량 · 사용률 · FULL 예상 · 상세 스캔은 끝까지 남는다."""

        from smvwp.gui import home_table as made

        table = self.at(645)
        kept = self.shown(table)
        for column in (made.COL_NAME, made.COL_SIZE, made.COL_BYTE, made.COL_FORECAST, made.COL_SCAN):
            self.assertIn(column, kept)
        self.assertNotIn(made.COL_KIND, kept)
        # 넓히면 되돌아온다
        self.assertEqual(len(self.shown(self.at(1116))), table.columnCount())

    def test_the_values_are_whole_at_every_width(self):
        """FULL 예상이 '약 32일 / 약 …' 두 줄이 되고 상세 스캔 알약이 눌리던 것."""

        from smvwp.gui import home_table as made
        from smvwp.gui.overview_widgets import Chip

        for width in (1116, 877, 645):
            table = self.at(width)
            for column in (made.COL_SIZE, made.COL_FORECAST):
                self.assertGreaterEqual(table.columnWidth(column), table.sizeHintForColumn(column), (width, column))
            for row in range(table.rowCount()):
                if table.account_at(row):   # 스토리지 줄의 긴 이름은 줄여도 된다 (툴팁에 전체)
                    need = table.sizeHintForIndex(table.model().index(row, made.COL_NAME)).width()
                    self.assertGreaterEqual(table.columnWidth(made.COL_NAME), need, (width, row))
            self.assertFalse(table.wordWrap(), "값은 늘 한 줄이다")
            for row in range(table.rowCount()):
                cell = table.cellWidget(row, made.COL_SCAN)
                for chip in cell.findChildren(Chip) if cell is not None else ():
                    self.assertGreaterEqual(chip.width(), chip.sizeHint().width(), width)

    def test_a_storage_row_that_is_about_to_fill_is_coloured_too(self):
        """여럿이 나눠 쓰는 스토리지의 줄은 임박해도 보통 색이었다 - 계정 줄만 칠했다."""

        from smvwp.gui import home_table as made
        from smvwp.gui import theme

        data = home()
        for name in ("soc_alpha", "soc_beta"):
            data.forecasts[name] = forecast(name, 3, 4, imminent=0.2)
        self.list.show_home(data)
        table = self.list.table
        row = next(row for row in range(table.rowCount()) if table.account_at(row) is None)
        self.assertEqual(table.item(row, made.COL_FORECAST).foreground().color().name().lower(),
                         theme.tier_text(tiers.EMERGENCY).lower())


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class TileTests(unittest.TestCase):
    def setUp(self):
        from smvwp.gui.home_tiles import HomeTiles

        _app()
        self.tiles = HomeTiles()
        self.addCleanup(self.tiles.deleteLater)
        self.tiles.retranslate()
        data = home()
        summary = home_summary.summarize(data.config.accounts, data.samples)
        self.tiles.show_usage(summary, 5, data.forecasts["isp_core"])

    def at(self, width):
        self.tiles.resize(width, 140)
        self.tiles.show()
        for _ in range(4):
            _app().processEvents()
        return self.tiles.tiles

    def test_four_equal_tiles_and_nothing_cut(self):
        """1280 창에서 '96.3%' 가 '96.' 으로, 알약이 글자 중간에서 잘렸다."""

        from smvwp.gui.overview_widgets import Chip

        for width in (1516, 1292, 972, 920):
            tiles = self.at(width)
            widths = [tile.width() for tile in tiles.values()]
            self.assertLessEqual(max(widths) - min(widths), 1, (width, widths))
            for key, tile in tiles.items():
                for label in [tile.value] + [chip for chip in tile.findChildren(Chip) if chip.isVisible()]:
                    self.assertGreaterEqual(label.width(), label.sizeHint().width(), (width, key, label.text()))

    def test_the_gauge_gives_way_first(self):
        self.at(1516)
        self.assertTrue(self.tiles.gauge.isVisible())
        self.at(972)
        self.assertFalse(self.tiles.gauge.isVisible())
        self.at(1516)
        self.assertTrue(self.tiles.gauge.isVisible())

    def test_a_grade_nobody_has_gets_no_pill(self):
        """'긴급 0' 이 가장 붉은 알약으로 서 있었다 - 없는 것이 가장 먼저 보였다."""

        from smvwp.gui.overview_widgets import Chip

        texts = [chip.text() for chip in self.tiles.tiles["attention"].findChildren(Chip) if chip.text()]
        self.assertEqual(texts, [f"{tiers.label(tiers.ALERT)} 1", f"{tiers.label(tiers.WARN)} 2"])

    def test_the_fullest_says_who_and_when_on_two_lines(self):
        tile = self.at(972)["fullest"]
        self.assertEqual(tile.detail.text(), "isp_core")
        self.assertIn("32", tile.more.text())
        self.assertTrue(tile.more.isVisible())


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class PriorityCardTests(unittest.TestCase):
    def setUp(self):
        from smvwp.gui.home_cards import PriorityCard

        _app()
        self.addCleanup(i18n.set_language, "ko")
        i18n.set_language("ko")
        self.card = PriorityCard()
        self.addCleanup(self.card.deleteLater)
        plan = priority.Plan()
        plan.actions = [
            priority.Action(kind=priority.ACT_FULL, level=priority.LEVEL_CRITICAL, account="isp_core",
                            account_id="isp_core", pct=96.3, reclaimable_kb=853 * GB),
            priority.Action(kind=priority.ACT_NO_BACKUP, level=priority.LEVEL_HIGH, account="soc_alpha",
                            account_id="soc_alpha", size_kb=158 * GB, count=2)]
        self.card.show_plan(plan)

    def lines(self):
        return [self.card.list.item(row).text() for row in range(self.card.list.count())]

    def test_the_rows_follow_the_language(self):
        """말을 바꾸면 제목만 바뀌고 할 일 줄은 다음 수집(15분)까지 옛 말로 남았다."""

        before = self.lines()
        i18n.set_language("en")
        self.card.retranslate()
        self.assertEqual(len(self.lines()), len(before))
        for old, new in zip(before, self.lines()):
            self.assertNotEqual(old, new)

    def test_the_rows_follow_the_theme(self):
        from smvwp.gui import theme

        self.addCleanup(theme.use, theme.mode())
        for name in ("dark", "light"):
            theme.use(name)
            self.card.restyle()
            self.assertEqual(self.card.list.item(0).foreground().color().name().lower(),
                             theme.tier_text(tiers.EMERGENCY).lower(), name)

    def test_the_head_is_one_line_of_pills(self):
        """'할 일 10건 · 지금 조치 0건 · 정리하면 853.1 GB 빕니다' 가 두 줄(영어는 세 줄)로 접혔다."""

        self.card.resize(400, 400)
        self.card.show()
        _app().processEvents()
        self.assertEqual(self.card.count_chip.text(), i18n.t("priority.chip.count", count=2))
        self.assertEqual(self.card.critical_chip.text(), i18n.t("priority.chip.critical", count=1))
        self.assertTrue(self.card.critical_chip.isVisible())
        self.assertIn("853", self.card.freeable.text())
        for widget in (self.card.title, self.card.count_chip, self.card.critical_chip, self.card.freeable):
            self.assertGreaterEqual(widget.width(), widget.sizeHint().width(), widget.text())
            self.assertLess(widget.geometry().bottom(), 50)

    def test_nothing_urgent_says_no_zero(self):
        plan = priority.Plan()
        plan.actions = [priority.Action(kind=priority.ACT_NO_BACKUP, level=priority.LEVEL_HIGH, account="a",
                                        account_id="a", size_kb=GB, count=1)]
        self.card.show_plan(plan)
        self.card.show()
        _app().processEvents()
        self.assertFalse(self.card.critical_chip.isVisible())
        self.assertFalse(self.card.freeable.isVisible())


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class ChipTests(unittest.TestCase):
    """알약의 색은 그릴 때 테마에서 꺼낸다 - 화면마다 손으로 다시 입혀 주지 않아도 (2027-01)."""

    def setUp(self):
        from smvwp.gui import theme

        _app()
        self.theme = theme
        self.addCleanup(theme.use, theme.mode())

    def colour(self, chip):
        chip.resize(chip.sizeHint())
        return chip.grab().toImage().pixelColor(chip.width() // 2, 2).name()

    def test_a_chip_made_in_the_light_is_dark_in_the_dark(self):
        from smvwp.gui.overview_widgets import Chip

        self.theme.use(self.theme.LIGHT)
        chips = [Chip("알약", kind) for kind in ("soft", "doing", "tier_warn", "unit_tb")]
        for mode in (self.theme.LIGHT, self.theme.DARK):
            self.theme.use(mode)
            for chip in chips:
                self.addCleanup(chip.deleteLater)
                self.assertEqual(self.colour(chip), self.theme.CHIPS[chip.kind][0].lower(), (mode, chip.kind))

    def test_a_chip_with_little_room_ends_in_dots_not_in_half_a_letter(self):
        from smvwp.gui.overview_widgets import Chip

        chip = Chip("백업이 확인되지 않음", "stale")
        self.addCleanup(chip.deleteLater)
        whole = chip.sizeHint()
        drawn = []
        with patch("smvwp.gui.overview_widgets.QPainter") as painter:
            painter.return_value.drawText.side_effect = lambda *args: drawn.append(args[-1])
            for width in (whole.width(), whole.width() - 30):
                chip.resize(width, whole.height())
                chip.paintEvent(None)
        self.assertEqual(drawn[0], chip.text())
        self.assertTrue(drawn[1].endswith("…"), drawn[1])


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class NoAccountTests(unittest.TestCase):
    """계정이 하나도 없는 창 - '상세 스캔 100% · 이번 바퀴를 다 돌았습니다' 와 빈 표 열셋이었다."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from smvwp import config as config_module, nightly_scan
        from smvwp.gui.main_window import MainWindow
        from tests.support import drop_new_windows, top_level_windows
        from tests.test_gui_smoke import _BACKGROUND

        _app()
        self.addCleanup(drop_new_windows, top_level_windows())
        for target in _BACKGROUND:
            patcher = patch(target, lambda *args, **kwargs: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.config = config_module.load_config(self.data_dir)
        self.window = MainWindow(self.data_dir, self.config)
        self.addCleanup(self.window.close)
        self.window._on_dashboard_ready(SimpleNamespace(samples={}, forecasts={}, trends={}, plan=priority.Plan(),
                                                        newest=None, forecast_failed=False))
        self.window._scan_tab.refresh()
        self.window._scan_tab._on_scan_status_ready(nightly_scan.get_status_snapshot(self.data_dir, self.config))
        self.window.show()
        _app().processEvents()

    def test_home_says_what_to_do_instead_of_an_empty_table(self):
        places = self.window.account_list
        self.assertFalse(places.table.isVisible())
        self.assertTrue(places.empty.isVisible())
        self.assertEqual(places.empty.button.text(), i18n.t("home.empty.button"))
        # 단추는 계정 창을 연다 (시험에서는 띄우지 않고 열려던 것만 본다)
        with patch("smvwp.gui.dialogs.run", return_value=0) as run:
            places.empty.button.click()
        self.assertEqual(type(run.call_args[0][0]).__name__, "AccountDialog")

    def test_nothing_scanned_is_not_a_finished_pass(self):
        self.assertNotIn("100", self.window.home_tiles.tiles["scan"].value.text())
        self.assertEqual(self.window.home_tiles.tiles["scan"].detail.text(), i18n.t("home.tile.scan_nothing"))
        card = self.window.sidebar.status_card
        self.assertEqual((card.clock.text(), card.caption.text()), ("", i18n.t("shell.status.nothing")))
        self.assertNotIn("-", self.window._counts_text)

    def test_every_scan_page_is_one_note(self):
        self.window.tabs.setCurrentWidget(self.window._scan_page)
        _app().processEvents()
        tab = self.window._scan_tab
        for index in range(12):
            tab.show_page(index)
            _app().processEvents()
            self.assertTrue(tab.no_accounts.isVisible(), index)
            self.assertFalse(tab.pages_card.isVisible(), index)
            self.assertFalse(tab.status_card.isVisible(), index)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
