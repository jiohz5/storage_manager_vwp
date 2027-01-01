"""새로고침 - '최근 수집' 은 화면에 있는 값의 나이, 큰 파일·큰 폴더·run 은 아직 있나 다시 본다.

둘 다 사용자가 실기에서 짚은 것이다.

- 새로고침을 눌러 df 를 지금 읽었는데 '최근 수집' 칸은 '14분 전' 이었다. 칸의 나이를 창을 열 때
  한 번 판정한 수집 신선도(`_freshness`)에서 가져왔기 때문이다 - 그 뒤로 판정을 다시 하지 않아
  나이가 창을 연 순간에 굳었고, 방금 읽은 df 값도 그 나이를 달고 나왔다.
- 큰 파일을 지웠는데 목록은 다음 스캔(밤)까지 그대로였다. 있나 없나는 stat 한 번이면 안다.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import i18n, path_check

from tests.test_gui_smoke import _GuiCase, _app

GB = 1024 * 1024


class _PathCase(unittest.TestCase):
    def setUp(self):
        i18n.set_language("ko")
        path_check.forget_all()
        self.addCleanup(path_check.forget_all)
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def touch(self, name: str) -> str:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return str(path)

    def removed(self, name: str) -> str:
        """있었다가 지운 자리 - 사람이 지운 큰 파일처럼."""

        path = self.touch(name)
        os.remove(path)
        return path


class RecheckTests(_PathCase):
    def test_a_removed_path_is_gone_and_a_present_one_is_not(self):
        here, away = self.touch("here.bin"), self.removed("away.bin")
        result = path_check.recheck([here, away])
        self.assertEqual(result.checked, 2)
        self.assertEqual(result.gone, [away])
        self.assertTrue(path_check.is_gone(away))
        self.assertFalse(path_check.is_gone(here))
        self.assertEqual(result.looks[here].state, path_check.PRESENT)
        self.assertIsNotNone(result.looks[here].mtime)

    def test_a_path_it_could_not_look_at_is_not_called_gone(self):
        """권한·NFS 오류는 '없다' 가 아니다 - 없어졌다고 말하면 사람이 잘못 안다."""

        def refuse(_path):
            raise PermissionError("denied")

        result = path_check.recheck(["/somewhere/locked.bin"], stat=refuse)
        self.assertEqual(result.gone, [])
        self.assertEqual(result.unknown, 1)
        self.assertFalse(path_check.is_gone("/somewhere/locked.bin"))

    def test_a_path_that_came_back_is_no_longer_gone(self):
        away = self.removed("away.bin")
        path_check.recheck([away])
        self.assertTrue(path_check.is_gone(away))
        Path(away).write_bytes(b"again")
        path_check.recheck([away])
        self.assertFalse(path_check.is_gone(away))

    def test_a_scan_newer_than_the_check_wins(self):
        """다음 스캔이 그 자리를 다시 쟀으면 스캔 결과가 맞다 - 확인은 그보다 옛것이다."""

        checked = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
        path_check.record(gone=["/a/big.bin"], when=checked.timestamp())
        before = (checked - timedelta(hours=7)).isoformat()
        after = (checked + timedelta(hours=12)).isoformat()
        self.assertTrue(path_check.is_gone("/a/big.bin", measured_at=before))
        self.assertFalse(path_check.is_gone("/a/big.bin", measured_at=after))
        self.assertTrue(path_check.is_gone("/a/big.bin", measured_at="not a time"))

    def test_the_version_moves_only_when_the_answer_changes(self):
        away, here = self.removed("away.bin"), self.touch("here.bin")
        start = path_check.version()
        path_check.recheck([here])
        self.assertEqual(path_check.version(), start, "그대로 있는 것만 봤다")
        path_check.recheck([away])
        moved = path_check.version()
        self.assertGreater(moved, start)
        path_check.recheck([away])
        self.assertEqual(path_check.version(), moved, "이미 없다고 안 것을 또 봤다")


class RemovedRowsTests(_PathCase):
    """지운 줄은 남기되 '없어짐' 으로, 맨 아래로, 합계에서는 빼고."""

    @classmethod
    def setUpClass(cls):
        _app()

    def test_large_files_put_a_removed_file_last_and_out_of_the_total(self):
        from smvwp import large_files
        from smvwp.gui import files_page

        kept, away = self.touch("kept.bin"), self.removed("away.bin")
        path_check.recheck([kept, away])
        page = files_page.LargeFilesPage()
        self.addCleanup(page.close)
        page.retranslate()
        files = large_files.build([(away, 500 * GB, None, True), (kept, 300 * GB, None, True)],
                                  1000 * GB)
        page.show_files(files, "proj", str(self.root), 1000 * GB)
        table = page.table
        last = table.rowCount() - 1
        self.assertIn("kept", table.item(0, files_page.LARGE_PATH).text())
        self.assertIn("away", table.item(last, files_page.LARGE_PATH).text())
        self.assertEqual(table.item(last, files_page.LARGE_SIZE).text(), i18n.t("paths.removed"))
        self.assertEqual(page.band.value.text(), "30.0%", "지운 500GB 는 합계에서 빠진다")
        self.assertIn(i18n.t("paths.chip.removed", count=1, size="500.0 GB"), page.band.chip_texts())

    def test_large_dirs_sink_a_removed_folder(self):
        from smvwp.gui import files_page

        kept, away = self.touch("keep/f"), self.removed("gone/f")
        kept_dir, away_dir = os.path.dirname(kept), os.path.dirname(away)
        os.rmdir(away_dir)
        path_check.recheck([kept_dir, away_dir])
        page = files_page.LargeDirsPage()
        self.addCleanup(page.close)
        page.retranslate()
        page.show_dirs([[away_dir, 800 * GB, 10, None, True], [kept_dir, 200 * GB, 5, None, True]],
                       "proj", str(self.root), 1000 * GB)
        table = page.table
        last = table.rowCount() - 1
        self.assertIn("keep", table.item(0, files_page.DIR_PATH).text())
        self.assertEqual(table.item(last, files_page.DIR_SIZE).text(), i18n.t("paths.removed"))
        self.assertEqual(page.band.value.text(), "20.0%")

    def test_a_run_removed_since_the_scan_is_out_of_the_run_total(self):
        from smvwp.gui import runs_page

        kept = os.path.dirname(self.touch("taskA/00_run_keep/f"))
        away = os.path.dirname(self.removed("taskB/00_run_away/f"))
        os.rmdir(away)
        path_check.recheck([kept, away])
        page = runs_page.RunsPage()
        self.addCleanup(page.close)
        page.retranslate()
        rows = [{"path": away, "kb": 700 * GB, "prev": 700 * GB, "note": "", "files": 9, "newest": None, "cold": None},
                {"path": kept, "kb": 300 * GB, "prev": 300 * GB, "note": "", "files": 3, "newest": None, "cold": None}]
        runs = {"rows": rows, "count": 2, "kb": 1000 * GB, "compared": True, "new": 0, "gone": 0, "change_kb": 0}
        page.show_runs([("proj", str(self.root), runs, 2000 * GB)], "proj")
        table = page.table
        sizes = [table.item(row, runs_page.RUN_SIZE).text() for row in range(table.rowCount())]
        self.assertEqual(sizes[-1], i18n.t("paths.removed"))
        self.assertEqual(page.band.value.text(), "300.0 GB")


class TimeCellTests(_GuiCase):
    """'최근 수집' 칸은 화면에 있는 그 값이 얼마나 됐나."""

    def setUp(self):
        super().setUp()
        from smvwp.gui.main_window import MainWindow

        self.window = MainWindow(self.data_dir, self.config)
        self.addCleanup(self.window.close)
        self.account = self.config.accounts[0]

    def record(self, at: datetime):
        from smvwp import store

        return store.SampleRecord(
            account_id=self.account.account_id, collected_at=at.isoformat(), ok=True,
            filesystem="nfs4", mount_point="/ifs/x", total_kb=1000, used_kb=500, avail_kb=500,
            byte_pct=50.0, overall_tier="normal")

    def judged(self, latest: datetime, age_seconds: float):
        """창이 예전에 내린 판정 - 그때의 나이가 들어 있다."""

        from smvwp import freshness

        self.window._freshness = {self.account.account_id: freshness.FreshnessStatus(
            account_id=self.account.account_id, status=freshness.STATUS_OK,
            latest_at=latest.isoformat(), age_seconds=age_seconds, hourly=[1.0] * 24)}

    def time_text(self) -> str:
        from smvwp.gui.home_table import COL_TIME
        from smvwp.gui.visuals import CollectStrip

        for row in range(self.window.table.rowCount()):
            if self.window.table.account_at(row) == self.account.account_id:
                strip = self.window.table.cellWidget(row, COL_TIME)
                if isinstance(strip, CollectStrip):
                    return strip.text
                return self.window.table.item(row, COL_TIME).text()
        self.fail("계정 줄이 없다")

    def test_a_df_just_read_says_just_now_not_the_age_of_the_last_saved_sample(self):
        now = datetime.now(timezone.utc)
        stored = now - timedelta(minutes=14)
        self.judged(stored, 14 * 60)
        self.window._render_table({self.account.account_id: self.record(now)})
        self.assertEqual(self.time_text(), i18n.t("freshness.just_now"))

    def test_the_age_is_counted_now_not_when_the_window_judged_it(self):
        """판정은 창을 열 때(그때 1분 전) 했고 지금은 14분이 지났다."""

        now = datetime.now(timezone.utc)
        stored = now - timedelta(minutes=14)
        self.judged(stored, 60)
        self.window._render_table({self.account.account_id: self.record(stored)})
        self.assertEqual(self.time_text(), i18n.t("freshness.minutes_ago", minutes=14))

    def test_each_collection_judges_freshness_again(self):
        from smvwp.scheduler import LiveRecords

        now = datetime.now(timezone.utc)
        with patch.object(self.window._freshness_reader, "start") as start, \
                patch.object(self.window, "_refresh_table_from_store"):
            self.window._on_collection_finished([self.record(now)])
            self.window._on_collection_finished(LiveRecords([self.record(now)]))
        self.assertEqual(start.call_count, 2)


class RefreshRechecksTests(_GuiCase):
    """새로고침을 누르면 지금 고른 계정의 큰 파일·큰 폴더·run 경로를 다시 본다."""

    def setUp(self):
        super().setUp()
        path_check.forget_all()
        self.addCleanup(path_check.forget_all)
        from smvwp.gui.main_window import MainWindow

        self.window = MainWindow(self.data_dir, self.config)
        self.addCleanup(self.window.close)

    def test_refresh_asks_the_scan_tab_to_recheck(self):
        with patch.object(self.window._scan_tab, "recheck_paths") as recheck, \
                patch.object(self.window._scheduler, "trigger_now", return_value=True):
            self.window._trigger_now()
        recheck.assert_called_once()

    def test_a_view_only_refresh_rechecks_too(self):
        from smvwp.gui.main_window import MainWindow

        window = MainWindow(self.data_dir, self.config, view_only=True)
        self.addCleanup(window.close)
        with patch.object(window._scan_tab, "recheck_paths") as recheck, \
                patch.object(window._scheduler, "trigger_now", return_value=True), \
                patch.object(window, "_refresh_table_from_store"):
            window._trigger_now()
        recheck.assert_called_once()

    def test_the_paths_are_the_chosen_accounts_files_folders_and_runs(self):
        account = self.config.accounts[0]
        tab = self.window._scan_tab
        tab._scan_snapshot = SimpleNamespace(accounts=[SimpleNamespace(
            account_id=account.account_id, account_name=account.name, current_scan_at=None,
            current_measured_kb=100,
            large_files=[("/p/big.bin", 10, None, True)],
            large_dirs=[["/p/dump", 10, 3, None, True]],
            runs={"rows": [{"path": "/p/t/00_run_a", "note": ""},
                           {"path": "/p/t/00_run_old", "note": "gone"}]})])
        with patch.object(tab, "_selected_account", return_value=account):
            paths = tab._paths_to_recheck()
        self.assertEqual(paths, ["/p/big.bin", "/p/dump", "/p/t/00_run_a"],
                         "스캔이 이미 지워졌다고 한 run 은 다시 볼 것이 없다")

    def test_a_finished_recheck_redraws_the_list_and_says_what_it_found(self):
        """작업이 끝나면 주인 칸 기억도 '없음' 이 되고, 큰 파일 쪽이 다시 그려지고, 상태 줄에 한 줄."""

        from smvwp.gui import files_page, page_parts, path_actions

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        away = os.path.join(tmp.name, "away.bin")
        Path(away).write_bytes(b"x")
        os.remove(away)
        account = self.config.accounts[0]
        tab = self.window._scan_tab
        tab._scan_snapshot = SimpleNamespace(accounts=[SimpleNamespace(
            account_id=account.account_id, account_name=account.name, current_scan_at=None,
            current_measured_kb=1000 * GB, large_files=[(away, 500 * GB, None, True)],
            large_dirs=[], runs={})])
        said = []
        tab.paths_rechecked.connect(said.append)
        with patch.object(tab, "_selected_account", return_value=account):
            tab._draw_page(page_parts.TAB_LARGE, force=True)
            tab._recheck._run(tab._paths_to_recheck())
            tab._draw_page(page_parts.TAB_LARGE)
        self.assertEqual(path_actions.OwnerLookup._known.get(away), i18n.t("paths.owner.gone"))
        self.assertEqual(tab.large_page.table.item(0, files_page.LARGE_SIZE).text(),
                         i18n.t("paths.removed"), "새로고침이 찾은 것이 그 쪽에 그려져야 한다")
        self.assertEqual(said, [i18n.t("paths.rechecked", checked=1, gone=1)])


if __name__ == "__main__":
    unittest.main()
