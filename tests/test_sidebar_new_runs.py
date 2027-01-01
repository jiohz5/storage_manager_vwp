"""옆 메뉴 'run 폴더' 옆의 '새 N' 알약 (시안 v2 옆 메뉴).

run 폴더 쪽 띠에는 '새 run 3' 알약이 있지만 그 쪽을 열어야 보였다. 지난 스캔 뒤 새로 생긴 과제
run 이 있으면 옆 메뉴에서 바로 보이게 - 홈 옆 손볼 계정 수와 같은 자리, 늘어남 색(청록) 알약.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from smvwp import i18n
from tests.test_gui_smoke import _GuiCase, _app


class NewRunCountTests(unittest.TestCase):
    def test_counts_only_the_chosen_account(self):
        from smvwp.scan_headline import new_run_count

        snapshot = SimpleNamespace(accounts=[
            SimpleNamespace(account_id="a", runs={"new": 2}), SimpleNamespace(account_id="b", runs=None),
            SimpleNamespace(account_id="c", runs={"new": 1, "gone": 4}),
        ])
        self.assertEqual([new_run_count(snapshot, name) for name in "abcx"], [2, 0, 1, 0])
        self.assertEqual(new_run_count(None, "a"), 0)


class SidebarPillTests(_GuiCase):
    def setUp(self):
        super().setUp()
        _app()
        i18n.set_language("ko")
        from smvwp.gui.main_window import MainWindow

        self.window = MainWindow(self.data_dir, self.config)

    def tearDown(self):
        self.window.close()
        super().tearDown()

    def snapshot(self, new):
        from smvwp.nightly_scan import AccountScanSnapshot, StatusSnapshot

        return StatusSnapshot(
            is_running=False, window_description="22:00~06:00", latest_run=None,
            accounts=[AccountScanSnapshot(
                account_id=account.account_id, account_name=account.name, last_completed_generation=2,
                top_paths=[], growth=[], pending_baseline_count=0,
                runs={"new": new, "count": 5, "rows": []},
            ) for account in self.config.accounts],
        )

    def runs_item(self):
        from smvwp.gui.page_parts import TAB_RUNS

        return self.window.sidebar.scan_items[TAB_RUNS]

    def test_new_runs_show_as_a_pill_on_the_run_folders_item(self):
        self.window._scan_tab._on_scan_status_ready(self.snapshot(new=2))
        badge = self.runs_item().badge()
        self.assertIsNotNone(badge, "새 run 이 있는데 옆 메뉴에 알약이 없다")
        text, kind = badge
        self.assertEqual(text, i18n.t("shell.badge.new", count=2), "쪽이 보여 주는 계정의 것만")
        self.assertEqual(kind, "change_up")
        self.assertIn("2", self.runs_item().toolTip())

    def test_the_pill_follows_the_chosen_account(self):
        snapshot, tab = self.snapshot(new=2), self.window._scan_tab
        snapshot.accounts[1].runs["new"] = 5
        tab._on_scan_status_ready(snapshot)
        tab.select_account(snapshot.accounts[1].account_id)
        self.assertEqual(self.runs_item().badge()[0], i18n.t("shell.badge.new", count=5))

    def test_no_pill_without_new_runs(self):
        self.window._scan_tab._on_scan_status_ready(self.snapshot(new=2))
        self.window._scan_tab._on_scan_status_ready(self.snapshot(new=0))
        self.assertIsNone(self.runs_item().badge())

    def test_other_items_stay_plain(self):
        from smvwp.gui.page_parts import TAB_RUNS

        self.window._scan_tab._on_scan_status_ready(self.snapshot(new=2))
        for index, item in enumerate(self.window.sidebar.scan_items):
            if index != TAB_RUNS:
                with self.subTest(index=index):
                    self.assertIsNone(item.badge())


if __name__ == "__main__":
    unittest.main()
