"""run 폴더별 - 한 계정씩, 고르기 전에는 '어느 계정의 run 을 볼까요?' (2026-12-08 실기).

'모든 계정' 이 기본이라 쪽을 열 때마다 계정 전부의 run 을 한 표에 그려 느렸다. 이제 처음 열면
계정을 고르라 하고, 고르면(여기서든 위 콤보로든) 그 계정부터 그린다.
"""

import unittest

from smvwp import i18n
from tests import test_cleanup_guide

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class RunsSingleAccountTests(test_cleanup_guide.ScanTabGuideTests):
    # 물려받은 시험은 test_cleanup_guide 에서 돈다 - 여기서 또 돌리지 않는다.
    test_the_guide_is_the_second_page_of_the_detail_scan = None
    test_the_guide_shows_the_confirmed_backup_without_any_link = None
    test_run_folders_start_with_one_account_and_open_inside = None

    def setUp(self):
        super().setUp()
        self.tab._sync_scan_account_combo()   # 창에서는 상태를 읽으며 채운다

    def open_runs(self):
        from smvwp.gui.scan_pages import TAB_RUNS

        i18n.set_language("ko")
        self.tab.show_page(TAB_RUNS)
        self.ready()
        self.tab._draw_page(TAB_RUNS, force=True)
        return self.tab.runs_page

    def items(self, page):
        combo = page.pick_combo
        return [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]

    def test_opening_asks_which_account_and_draws_nothing_yet(self):
        page = self.open_runs()
        self.assertFalse(page.all_check.isChecked())
        self.assertTrue(page.picking())
        self.assertFalse(page.table.isVisibleTo(page))
        self.assertEqual(page.table.rowCount(), 0)
        items = self.items(page)
        self.assertEqual(items[0][1], "")
        # run 합계가 큰 계정부터, run 수와 합계까지 - 백업 계정은 run 이 없다.
        self.assertEqual([data for _text, data in items[1:]], ["a1", "b1"])
        self.assertIn("run 1개", items[1][0])
        self.assertIn("run 없음", items[2][0])

    def test_picking_draws_that_account_and_moves_the_selector_above(self):
        self.tab.scan_account_combo.setCurrentIndex(self.tab.scan_account_combo.findData("b1"))
        page = self.open_runs()
        self.assertTrue(page.picking(), "다른 쪽에서 고른 계정으로 바로 그리지 않는다")
        page._on_pick(page.pick_combo.findData("a1"))
        self.assertEqual(self.tab.scan_account_combo.currentData(), "a1")
        self.assertFalse(page.picking())
        self.assertTrue(page.table.isVisibleTo(page))
        self.assertEqual(page.table.rowCount(), 1)

    def test_the_placeholder_is_not_a_pick(self):
        page = self.open_runs()
        page._on_pick(0)
        self.assertTrue(page.picking())

    def test_choosing_above_while_on_runs_is_a_pick(self):
        page = self.open_runs()
        self.tab.scan_account_combo.setCurrentIndex(self.tab.scan_account_combo.findData("a1"))
        self.tab._on_scan_account_chosen()
        self.assertFalse(page.picking())
        self.assertEqual(page.table.rowCount(), 1)

    def test_every_account_draws_without_picking(self):
        page = self.open_runs()
        page.all_check.setChecked(True)
        self.assertFalse(page.picking())
        self.assertEqual(page.table.rowCount(), 1)

    def test_the_redraw_check_holds_only_the_shown_accounts_runs(self):
        """예전에는 그릴지 볼 때마다 계정 전부의 `repr(entry.runs)` 를 만들었다."""

        from smvwp.gui.scan_pages import TAB_RUNS

        page = self.open_runs()
        self.assertEqual(self.tab._page_input(TAB_RUNS)[4], ())
        page._on_pick(page.pick_combo.findData("a1"))
        shown = self.tab._page_input(TAB_RUNS)[4]
        self.assertEqual([item[0] for item in shown], ["a1"])
        self.assertIsInstance(shown[0][3], dict)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
