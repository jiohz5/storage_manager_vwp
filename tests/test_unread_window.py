"""못 읽은 곳 · 뺀 곳이 창 어디에서 보이고 어떻게 이어지나 (2026-12-29).

사용자 "어디를 못 읽었는지도 좀 잘 보여 줘. 다 돌았는데 제외한 dir 이 뭔지 좀". 그때까지 이 목록은 요약의 작은 알약을 눌러야
뜨는 창 하나였다. 여기서는 진짜 밤 스캔을 한 번 돌리고 그 결과로 옆 메뉴 · 요약 · 현황 · 목록을 본다.
"""

from __future__ import annotations

import os
import time
import unittest
from datetime import datetime
from pathlib import Path

from smvwp import nightly_scan, scan_digest, scan_status, unread
from tests.test_gui_smoke import _app, _GuiCase
from tests.test_left_out import closed

NIGHT = datetime(2026, 12, 29, 22, 5)


class WindowTests(_GuiCase):
    def setUp(self):
        super().setUp()
        from smvwp.gui.main_window import MainWindow

        self.proj, self.bak = self.config.accounts
        root = Path(self.proj.path)
        for name in ("run/ok", "run/.cache", "secret", ".snapshot"):
            (root / name).mkdir(parents=True)
        (root / "run" / "ok" / "f.dat").write_bytes(b"x" * 4096)
        (root / "loose.tar").write_bytes(b"x" * 4096)
        with closed("secret", ".cache"):
            nightly_scan.run_nightly_scan(self.data_dir, self.config, clock=lambda: NIGHT)
        self.window = MainWindow(self.data_dir, self.config)
        self.addCleanup(self.window.close)
        self.tab = self.window._scan_tab
        self.tab._on_scan_status_ready(scan_status.get_status_snapshot(self.data_dir, self.config))
        self.tab.select_account(self.proj.account_id)

    def item(self):
        from smvwp.gui.page_parts import TAB_UNREAD

        return self.window.sidebar.scan_items[TAB_UNREAD]

    def go(self, tab):
        """옆 메뉴로 - 창이 떠 있고 그 쪽이 보여야 목록을 읽는다."""

        self.window.show()
        self.window.sidebar.scan_items[tab].click()

    def shown(self, seconds=5.0):
        """목록이 온 뒤의 자리들 (계정 안 경로) - 작업 스레드가 읽는다."""

        page = self.tab.unread_page
        until = time.monotonic() + seconds
        while page._listing is None and time.monotonic() < until:
            _app().processEvents()
            time.sleep(0.01)
        self.assertIsNotNone(page._listing, "목록이 오지 않았다")
        return [os.path.relpath(page.paths.path_at(row), self.proj.path).replace(os.sep, "/")
                for row in range(page.table.rowCount())]

    def test_the_side_menu_counts_what_the_chosen_account_is_missing(self):
        self.assertEqual(self.item().badge(), ("1", "tier_warn"), "참고 · 일부러 뺀 곳은 세지 않는다")
        self.assertIn("proj", self.item().toolTip())
        self.tab.select_account(self.bak.account_id)
        self.assertIsNone(self.item().badge())
        self.assertEqual(self.item().toolTip(), "")

    def test_the_page_lists_the_night_that_just_ran(self):
        from smvwp.gui.page_parts import TAB_UNREAD

        self.go(TAB_UNREAD)
        self.assertEqual(self.shown(), ["secret", ".", ".snapshot", "run/.cache"])
        page = self.tab.unread_page
        self.assertEqual(page.band.value.text(), "못 읽은 곳 1")
        self.assertTrue(page.note.isHidden(), page.note.text())
        self.assertIn(str(Path(self.proj.path) / "secret"), self.tab._paths_to_recheck(), "새로고침이 아직 있나 본다")
        self.tab.select_account(self.bak.account_id)
        self.assertEqual(page.listed(self.bak), [])
        self.assertTrue(page.body.isHidden())

    def test_the_summary_leads_to_each_list(self):
        from smvwp.gui.page_parts import TAB_SUMMARY, TAB_UNREAD

        self.go(TAB_SUMMARY)
        summary = self.tab.summary_page
        self.assertEqual((summary.unread_button.text(), summary.skipped_button.text()), ("못 읽은 곳 1", "뺀 곳 2"))
        summary.skipped_button.click()
        self.assertEqual(self.tab.current_page(), TAB_UNREAD)
        self.assertEqual(self.shown(), [".", ".snapshot"])
        self.go(TAB_SUMMARY)
        summary.unread_button.click()
        self.assertEqual(self.shown(), ["secret"])

    def test_the_finding_leads_here(self):
        from smvwp.gui.page_parts import FINDING_TABS, TAB_UNREAD

        self.assertEqual({FINDING_TABS[kind] for kind in (scan_digest.FINDING_FAILED, scan_digest.FINDING_PARTIAL)},
                         {TAB_UNREAD}, "용량 변화 쪽에는 어디인지가 없다")

    def test_the_overview_says_it_for_every_account_and_leads_here(self):
        from smvwp.gui.overview_page import COL_ACCOUNT, COL_UNREAD
        from smvwp.gui.overview_widgets import Chip
        from smvwp.gui.page_parts import TAB_OVERVIEW, TAB_UNREAD

        self.tab.select_account(self.bak.account_id)
        self.tab.show_page(TAB_OVERVIEW)
        table = self.tab.overview_page.table
        rows = {self.tab.overview_page._account_at(row): row for row in range(table.rowCount())}
        cell = table.cellWidget(rows[self.proj.account_id], COL_UNREAD)
        self.assertEqual(cell.findChild(Chip).text(), "1곳")
        self.assertIsNone(table.cellWidget(rows[self.bak.account_id], COL_UNREAD), "한 번도 재지 않은 계정")
        table.cellClicked.emit(rows[self.bak.account_id], COL_UNREAD)
        table.cellClicked.emit(rows[self.proj.account_id], COL_ACCOUNT)
        self.assertEqual(self.tab.current_page(), TAB_OVERVIEW, "다른 칸은 그대로")
        table.cellClicked.emit(rows[self.proj.account_id], COL_UNREAD)
        self.assertEqual(self.tab.current_page(), TAB_UNREAD)
        self.assertEqual(self.tab._selected_account().account_id, self.proj.account_id)

    def test_the_other_pages_say_the_same_number(self):
        """'계정별' 은 '일부만 읽음 N곳', '용량 변화' 는 '덜 센 경로 N개' - 폴더 수라 이 쪽의 수와 달랐다."""

        from smvwp.gui.accounts_page import SCAN_ACCT_NOTE
        from smvwp.gui.page_parts import TAB_ACCOUNTS, TAB_GROWTH, TAB_OVERVIEW, TAB_UNREAD

        self.tab.show_page(TAB_ACCOUNTS)
        table = self.tab.accounts_page.table
        self.assertEqual(table.item(0, SCAN_ACCT_NOTE).text(), "못 읽은 곳 1 · 권한 없음")
        table.cellClicked.emit(0, SCAN_ACCT_NOTE)
        self.assertEqual(self.tab.current_page(), TAB_UNREAD)
        self.tab.show_page(TAB_GROWTH)
        self.assertIn("못 읽은 곳 1 · 권한 없음", self.tab.growth_page.band.chip_texts())
        self.tab.show_page(TAB_OVERVIEW)

    def test_the_counts_agree_everywhere(self):
        """옆 메뉴 · 요약 · 현황은 상태가 센 수, 이 쪽은 읽은 목록 - 갈리면 어느 쪽도 못 믿는다."""

        entry = next(entry for entry in self.tab._scan_snapshot.accounts if entry.account_id == self.proj.account_id)
        tally = unread.tally(entry, self.proj.path)
        counts = unread.load(self.data_dir, self.proj).counts()
        self.assertEqual({name: counts[name] for name in vars(tally)}, vars(tally))


if __name__ == "__main__":
    unittest.main()
