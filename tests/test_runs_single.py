"""run 폴더별 - 늘 위에서 고른 계정 하나 (2026-12-17 사용자 "항상 모든 것은 선택한 계정 내에서 보여 줘야지,
계정 상관없이 모두 합친 값은 원하던 바가 아냐 - 계정 선택 기반한 내용을 보여 줄 것").

예전(2026-12-08)에는 처음 열면 '어느 계정의 run 을 볼까요?' 를 묻고, '모든 계정' 을 켜면 계정 전부의 run 을
한 표에 그렸다. 둘 다 없앴다 - 쪽을 열면 화면 머리의 계정 고르기가 고른 계정을 바로 그린다.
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
    test_the_guide_follows_the_chosen_account_only = None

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

    def test_opening_draws_the_chosen_account_without_asking(self):
        self.tab.scan_account_combo.setCurrentIndex(self.tab.scan_account_combo.findData("a1"))
        page = self.open_runs()
        self.assertFalse(hasattr(page, "all_check"), "'모든 계정' 은 없다")
        self.assertFalse(hasattr(page, "pick_combo"), "'어느 계정의 run 을 볼까요?' 는 없다")
        self.assertTrue(page.table.isVisibleTo(page))
        self.assertEqual(page.table.rowCount(), 1)

    def test_choosing_another_account_above_redraws_only_that_account(self):
        page = self.open_runs()
        self.tab.scan_account_combo.setCurrentIndex(self.tab.scan_account_combo.findData("b1"))
        self.tab._on_scan_account_chosen()
        self.assertEqual(page.table.rowCount(), 0, "백업 계정은 run 이 없다")
        self.tab.scan_account_combo.setCurrentIndex(self.tab.scan_account_combo.findData("a1"))
        self.tab._on_scan_account_chosen()
        self.assertEqual(page.table.rowCount(), 1)

    def test_the_redraw_check_holds_only_the_shown_accounts_runs(self):
        """예전에는 그릴지 볼 때마다 계정 전부의 `repr(entry.runs)` 를 만들었다."""

        from smvwp.gui.scan_pages import TAB_RUNS

        self.tab.scan_account_combo.setCurrentIndex(self.tab.scan_account_combo.findData("a1"))
        self.open_runs()
        shown = self.tab._page_input(TAB_RUNS)[2]
        self.assertEqual(shown[0], "a1")
        self.assertIsInstance(shown[3], dict)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
