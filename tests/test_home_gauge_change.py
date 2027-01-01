"""홈 시안 v2 나머지 - 가장 찬 곳 반원 계기판, '지난 스캔 대비' 타일, 표 '모두 / 손볼 것'.

- 가장 찬 곳 타일은 큰 숫자와 가는 막대뿐이라 90·95·98 문턱까지 얼마나 남았는지 안 보였다.
  반원 계기판에 등급 색 눈금을 둔다.
- 넷째 타일 '한 바퀴 끝 예상' 은 옆 메뉴 스캔 칸·상세 스캔 현황과 같은 말이었다. 시안대로
  '지난 스캔 대비' (두 바퀴를 다 잰 곳끼리 견준 합, 늘어난 곳 / 줄어든 곳, 가장 많이 변한 곳).
- 계정이 많으면 급한 몇 줄이 정상 줄 사이에 묻힌다 - 표 머리에 '모두 N / 손볼 것 M'.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from smvwp import i18n, store, tiers
from tests.test_gui_smoke import _GuiCase, _app


def sample(account, pct, ok=True):
    return store.SampleRecord(
        account_id=account.account_id, collected_at=datetime.now(timezone.utc).isoformat(),
        ok=ok, total_kb=1000, used_kb=int(pct * 10), avail_kb=1000 - int(pct * 10),
        byte_pct=pct if ok else None, overall_tier=tiers.classify(pct) if ok else tiers.UNKNOWN,
    )


class ArcGaugeTests(_GuiCase):
    def test_the_arc_takes_the_tier_colour_from_warning_and_home_blue_below(self):
        from smvwp.gui import shell, theme

        gauge = shell.ArcGauge()
        gauge.set_value(96.0, tiers.ALERT)
        self.assertEqual(gauge.value(), 96.0)
        self.assertEqual(gauge.fill_color(), theme.tier_color(tiers.ALERT))
        gauge.set_value(86.8, tiers.NORMAL)
        self.assertEqual(gauge.fill_color(), shell.hue(shell.HOME)[0])
        gauge.set_value(140.0, tiers.FULL)
        self.assertEqual(gauge.value(), 100.0)

    def test_the_marks_sit_on_the_thresholds_and_cross_the_arc(self):
        """눈금은 90·95·98 자리에서 호의 안쪽부터 바깥쪽까지 가로지른다 (호만 보고도 읽힌다)."""

        import math

        from smvwp.gui import shell

        gauge = shell.ArcGauge()
        self.assertEqual(gauge.angle(0), 180.0)
        self.assertEqual(gauge.angle(100), 0.0)
        self.assertAlmostEqual(gauge.angle(90), 18.0)
        cx, cy = gauge.center()
        for pct in (tiers.WARN_THRESHOLD, tiers.ALERT_THRESHOLD, tiers.EMERGENCY_THRESHOLD):
            line = gauge.tick_line(pct)
            near = math.hypot(line.x1() - cx, line.y1() - cy)
            far = math.hypot(line.x2() - cx, line.y2() - cy)
            self.assertLess(near, gauge.RADIUS - gauge.STROKE / 2)
            self.assertGreater(far, gauge.RADIUS + gauge.STROKE / 2)
            # 끝이 위젯 밖으로 안 나간다.
            for x, y in ((line.x1(), line.y1()), (line.x2(), line.y2())):
                self.assertTrue(0 <= x <= gauge.width() and 0 <= y <= gauge.height(), (pct, x, y))

    def test_the_tooltip_names_the_marks_and_it_paints_in_both_themes(self):
        from smvwp.gui import shell, theme

        app = _app()

        def back_to_light():
            theme.use(theme.LIGHT)
            theme.restyle(app)

        self.addCleanup(back_to_light)
        gauge = shell.ArcGauge()
        gauge.set_value(None, tiers.UNKNOWN)
        for pct in ("90%", "95%", "98%"):
            self.assertIn(pct, gauge.toolTip())
        for mode in (theme.DARK, theme.LIGHT):
            theme.use(mode)
            for value in (None, 0.0, 50.0, 97.0, 100.0):
                gauge.set_value(value, tiers.classify(value) if value is not None else tiers.UNKNOWN)
                self.assertFalse(gauge.grab().isNull())


class HomeCase(_GuiCase):
    def setUp(self):
        super().setUp()
        i18n.set_language("ko")
        from smvwp.gui.main_window import MainWindow

        self.window = MainWindow(self.data_dir, self.config)
        self.addCleanup(self.window.close)
        self.proj, self.bak = self.config.accounts

    def account_rows(self):
        table = self.window.table
        return [self.window.table.account_at(row) for row in range(table.rowCount())
                if self.window.table.account_at(row)]


class FullestGaugeTileTests(HomeCase):
    def test_the_fullest_tile_shows_the_gauge_instead_of_a_bar(self):
        tile = self.window.home_tiles.tiles["fullest"]
        gauge = self.window.home_tiles.gauge
        self.assertIs(gauge.parentWidget(), tile)
        self.assertIsNone(tile.icon_tile)
        self.assertFalse(tile.bar.isVisibleTo(tile))
        self.window._render_table({self.proj.account_id: sample(self.proj, 96.0),
                                   self.bak.account_id: sample(self.bak, 40.0)})
        self.assertEqual(gauge.value(), 96.0)
        self.assertEqual(tile.value.text(), "96.0%")
        self.assertIn(tiers.label(tiers.ALERT), gauge.toolTip())


def coverage(name, change_kb, account_id=None):
    return SimpleNamespace(account_id=account_id or name, name=name, change_kb=change_kb)


class ChangeTileTests(HomeCase):
    TB = 1024 ** 3   # KB

    @staticmethod
    def amount(tile) -> str:
        """큰 숫자와 그 옆 단위 알약 - 표와 같은 색 (2026-12-18 사용자 "표현에서 항상 단위별 컬러 알약")."""

        return f"{tile.value.text()} {tile.unit.text()}"

    def test_the_fourth_tile_is_since_the_last_scan_in_teal(self):
        tile = self.window.home_tiles.tiles["change"]
        self.assertNotIn("finish", self.window.home_tiles.tiles)
        self.assertEqual(tile.caption.text(), i18n.t("home.tile.change"))
        self.assertEqual(tile.property("hue"), "change")
        self.assertIsNotNone(tile.icon_tile)

    def test_no_sum_across_accounts_only_the_account_that_changed_most_and_counts(self):
        """계정을 가로지르는 합은 내지 않는다 (2026-12-21 사용자 "등록한 계정이 여러 파트 것일 수 있어
        통계 내는 과정이 필요 없다") - 가장 많이 변한 계정 하나와 늘어난 · 줄어든 계정 수."""

        from smvwp import formatting

        tile = self.window.home_tiles.tiles["change"]
        self.window.home_tiles.show_change(SimpleNamespace(accounts=[
            coverage("pd_top", 5 * self.TB), coverage("eda_pnr", 3 * self.TB),
            coverage("cae_lib", -1 * self.TB), coverage("new_one", None),
        ]))
        self.assertEqual(self.amount(tile), formatting.format_kb_delta(5 * self.TB))
        self.assertEqual(tile.unit.kind, "unit_tb")
        self.assertEqual(tile.value.property("change"), "up")
        self.assertEqual(tile.side.text(), "pd_top")
        segments = tile.bar.segments()
        self.assertEqual([segment[0] for segment in segments], [2, 1], "늘어난 · 줄어든 계정 수")
        self.assertEqual(tile.detail.text(), i18n.t("home.tile.change_counts", count=3, grew=2, shrank=1))
        words = " ".join([self.amount(tile), tile.side.text(), tile.detail.text()]
                         + [segment[4] for segment in segments])
        for total in (7, 8):
            self.assertNotIn(formatting.format_kb_delta(total * self.TB), words, "계정들을 더한 합")

    def test_a_shrinking_account_leads_in_slate(self):
        tile = self.window.home_tiles.tiles["change"]
        self.window.home_tiles.show_change(SimpleNamespace(accounts=[
            coverage("a", 1 * self.TB), coverage("b", -4 * self.TB)]))
        self.assertEqual(tile.value.property("change"), "down")
        self.assertTrue(tile.value.text().startswith("-"), tile.value.text())
        self.assertEqual(tile.side.text(), "b")

    def test_nothing_to_compare_yet_says_so(self):
        tile = self.window.home_tiles.tiles["change"]
        self.window.home_tiles.show_change(SimpleNamespace(accounts=[coverage("a", None)]))
        self.assertEqual(tile.value.text(), i18n.t("common.none"))
        self.assertEqual(tile.value.property("change"), "")
        self.assertEqual(tile.detail.text(), i18n.t("home.changes.empty"))
        self.assertEqual(tile.bar.segments(), [])
        self.window.home_tiles.show_change(SimpleNamespace(accounts=[coverage("a", 0), coverage("b", 0)]))
        self.assertEqual(tile.detail.text(), i18n.t("home.tile.change_flat"))

    def test_clicking_it_opens_detail_scan_size_changes(self):
        from smvwp.gui.scan_pages import TAB_GROWTH

        self.window.home_tiles.tiles["change"].clicked.emit()
        self.assertIs(self.window.tabs.currentWidget(), self.window._scan_page)
        self.assertEqual(self.window._scan_tab.detail_stack.currentIndex(), TAB_GROWTH)


class TableViewTests(HomeCase):
    def render(self, proj_pct=96.0, bak_pct=40.0, bak_ok=True):
        # 창은 받은 표본을 `_latest_samples` 에 두고 그린다 (고르기를 바꾸면 그것으로 다시 그림).
        self.window._latest_samples = {
            self.proj.account_id: sample(self.proj, proj_pct),
            self.bak.account_id: sample(self.bak, bak_pct, ok=bak_ok),
        }
        self.window._render_table(self.window._latest_samples)

    def test_the_choice_counts_all_and_to_look_at(self):
        self.render()
        view = self.window.account_list.view
        self.assertEqual(view.buttons["all"].text(), i18n.t("home.view.all", count=2))
        self.assertEqual(view.buttons["attention"].text(), i18n.t("home.view.attention", count=1))
        self.assertEqual(view.current(), "all")
        self.assertEqual(sorted(self.account_rows()), sorted([self.proj.account_id, self.bak.account_id]))

    def test_to_look_at_keeps_only_warning_or_worse_and_says_it_is_filtered(self):
        self.render()
        self.window.account_list.view.buttons["attention"].click()
        self.assertEqual(self.account_rows(), [self.proj.account_id])
        self.assertEqual(self.window.account_list.hint.text(), i18n.t("dashboard.list_filtered", shown=1, total=2))
        self.window.account_list.view.buttons["all"].click()
        self.assertEqual(len(self.account_rows()), 2)

    def test_the_count_and_the_rows_match_the_attention_tile(self):
        """수집 실패는 '손볼 계정' 타일에 세지 않는다 - 표 '손볼 것' 도 같은 기준."""

        self.render(bak_pct=99.0, bak_ok=False)
        self.assertEqual(self.window.home_tiles.tiles["attention"].value.text(), "1")
        self.window.account_list.set_view("attention")
        self.assertEqual(self.account_rows(), [self.proj.account_id])

    def test_the_attention_tile_switches_the_table(self):
        self.render()
        self.window.home_tiles.tiles["attention"].clicked.emit()
        self.assertEqual(self.window.account_list.view.current(), "attention")
        self.assertEqual(self.account_rows(), [self.proj.account_id])

    def test_nothing_to_look_at_says_all_normal(self):
        self.render(proj_pct=40.0, bak_pct=41.0)
        self.window.account_list.set_view("attention")
        self.assertEqual(self.account_rows(), [])
        self.assertEqual(self.window.account_list.hint.text(), i18n.t("home.view.none"))

    def test_search_and_view_work_together(self):
        self.render(proj_pct=96.0, bak_pct=97.0)
        self.window.account_list.set_view("attention")
        self.window.account_list.set_filter("bak")
        self.assertEqual(self.account_rows(), [self.bak.account_id])

    def test_english(self):
        self.window._change_language("en")
        self.addCleanup(i18n.set_language, "ko")
        self.render()
        self.assertEqual(self.window.account_list.view.buttons["all"].text(), "All 2")
        self.assertEqual(self.window.account_list.view.buttons["attention"].text(), "To look at 1")
        self.assertEqual(self.window.home_tiles.tiles["change"].caption.text(), "Since the last scan")



class TrendCellTests(_GuiCase):
    """홈 표 '추세' 칸 - 표를 다시 그린 뒤(15분 수집, '손볼 것' 고르기) 그 칸만 창 바탕색 띠가
    되었다. 추세선 위젯이 전역 `QWidget {background}` 를 칠했다 (사용률 막대는 투명이라 멀쩡)."""

    def test_the_trend_cell_keeps_the_row_colour_after_the_table_is_drawn_again(self):
        import time

        from smvwp.qt.QtCore import Qt

        from smvwp import config as config_module
        from smvwp.gui import main_window as mw
        from smvwp.gui.home_table import COL_TREND
        from smvwp.gui import theme

        app = _app()
        theme.use(theme.LIGHT)
        theme.restyle(app)
        root = self.data_dir.parent
        rows = [("cae_sim", 96.0, 50), ("pd_top", 92.4, 100), ("eda_pnr", 91.0, 100), ("cae_tmp", 82.3, 30),
                ("cae_lib", 78.8, 40), ("pd_blk", 75.3, 80)]
        for name, _pct, _cap in rows:
            (root / name).mkdir()
            config_module.add_account(self.config, name, str(root / name), data_dir=self.data_dir)
        window = mw.MainWindow(self.data_dir, self.config)
        self.addCleanup(window.close)
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.resize(1600, 900)
        window.show()
        tb = 1024 ** 3
        now = datetime.now(timezone.utc).isoformat()
        samples = {}
        for account, (name, pct, cap) in zip(self.config.accounts[2:], rows):
            samples[account.account_id] = store.SampleRecord(
                account_id=account.account_id, collected_at=now, ok=True, filesystem="nfs4",
                mount_point="/vol/" + name.split("_")[0], total_kb=cap * tb, used_kb=int(cap * tb * pct / 100),
                avail_kb=int(cap * tb * (100 - pct) / 100), byte_pct=pct, overall_tier=tiers.classify(pct))
        window._latest_samples = samples
        window._render_table(samples)
        window._render_table(samples)
        end = time.monotonic() + 0.8
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.02)
        table = window.table
        image = table.viewport().grab().toImage()
        for row in range(3):
            rect = table.visualRect(table.model().index(row, COL_TREND))
            widget = table.cellWidget(row, COL_TREND)
            y = rect.center().y()
            inside = image.pixelColor(widget.geometry().left() + 6, y).name()
            beside = image.pixelColor(rect.left() + 2, y).name()
            self.assertEqual(inside, beside, f"row {row}: trend cell {inside}, row colour {beside}")


if __name__ == "__main__":
    unittest.main()
