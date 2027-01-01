"""과제 run 폴더마다 그 아래 합계와 지난 스캔 대비 - "어느 run 이 크고 어디서 늘었나".

## 왜

큰 파일 표는 파일 하나가 커야, 큰 폴더 표는 바로 든 파일이 많아야 잡혔다. 작업 계정에게
정리를 부탁하는 단위인 run 폴더(`*_run_*`)의 합은 트리를 펼쳐 하나씩 봐야 했고, 지난 스캔
대비 어느 run 에서 늘었는지는 볼 길이 없었다. run 이 나오는 깊이는 계정마다 다르다.
"""

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import i18n, nightly_scan, scan_status, scan_store, scan_view, walker
from smvwp.scan_store import task_runs
from tests.support import said

GB = 1024 * 1024
NEWEST = 1_780_000_000


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.config = config_module.load_config(self.data_dir)
        self.config.accounts = [config_module.Account(name="proj", path="/acct", account_id="a1")]

    def save(self, generation, sizes, failed=()):
        """`{경로: KB}` 를 한 바퀴의 결과로 - 계정 바로 아래 폴더마다 체크포인트 하나."""

        entries = list(sizes.items())
        details = {path: {"files": 7, "newest": NEWEST, "cold_kb": size // 2, "own_kb": 0}
                   for path, size in sizes.items()}
        with scan_store.session(self.data_dir) as conn:
            for top in sorted(path for path in sizes if path.count("/") == 2):
                under = [e for e in entries if e[0] == top or e[0].startswith(top + "/")]
                scan_store.save_tree_entries(conn, "a1", generation, under, top, details=details)
            for path in failed:
                conn.execute(
                    "INSERT INTO scan_checkpoints (account_id, kind, generation, path, depth, "
                    "status, error_message) VALUES ('a1', 'baseline', ?, ?, 0, 'error', 'denied')",
                    (generation, path),
                )
            scan_store.mark_generation_completed(conn, "a1", generation)

    def runs(self, generation=2, previous=1, root="/acct"):
        with scan_store.session(self.data_dir) as conn:
            return scan_store.run_folders(conn, "a1", generation, previous, root)


FIRST = {
    "/acct/taskA": 1000 * GB,
    "/acct/taskA/00_run_a": 600 * GB,
    "/acct/taskA/00_run_a/LAYOUT": 500 * GB,
    "/acct/taskA/00_run_a/LAYOUT/01_run_inner": 400 * GB,   # run 안의 run - 따로 안 센다
    "/acct/taskA/01_run_b": 300 * GB,
    "/acct/grp": 200 * GB,
    "/acct/grp/t1": 200 * GB,
    "/acct/grp/t1/x": 200 * GB,
    "/acct/grp/t1/x/y": 200 * GB,
    "/acct/grp/t1/x/y/02_run_deep": 200 * GB,               # 깊이 다섯
    "/acct/old": 300 * GB,
    "/acct/old/09_run_old": 300 * GB,                       # 다음 바퀴 전에 통째로 지운다
    "/acct/blind": 100 * GB,                                # 기록은 있지만 안을 안 열었다
    "/acct/locked": 50 * GB,
    "/acct/locked/07_run_l": 50 * GB,                       # 다음 바퀴에는 못 잰다
}

SECOND = {
    "/acct/taskA": 1300 * GB,
    "/acct/taskA/00_run_a": 1000 * GB,
    "/acct/taskA/00_run_a/LAYOUT": 900 * GB,
    "/acct/taskA/00_run_a/LAYOUT/01_run_inner": 800 * GB,
    "/acct/taskA/01_run_b": 300 * GB,
    "/acct/grp": 250 * GB,
    "/acct/grp/t1": 250 * GB,
    "/acct/grp/t1/x": 250 * GB,
    "/acct/grp/t1/x/y": 250 * GB,
    "/acct/grp/t1/x/y/02_run_deep": 250 * GB,
    "/acct/newtask": 400 * GB,
    "/acct/newtask/00_run_n": 400 * GB,
    "/acct/blind": 150 * GB,
    "/acct/blind/05_run_x": 120 * GB,
}


class RunFoldersTests(_Case):
    def setUp(self):
        super().setUp()
        self.save(1, FIRST)
        self.save(2, SECOND, failed=["/acct/locked"])

    def by_name(self, found):
        return {Path(row["path"]).name: row for row in found["rows"]}

    def test_each_task_run_at_any_depth_and_not_runs_inside_runs(self):
        found = self.runs()
        self.assertEqual(found["count"], 5)
        rows = self.by_name(found)
        self.assertEqual(set(rows), {"00_run_a", "01_run_b", "02_run_deep", "00_run_n",
                                     "05_run_x", "09_run_old"})
        self.assertNotIn("01_run_inner", rows, "run 안의 run 은 같은 바이트를 두 번 센다")
        self.assertEqual(rows["02_run_deep"]["kb"], 250 * GB)
        self.assertEqual((rows["00_run_a"]["files"], rows["00_run_a"]["newest"],
                          rows["00_run_a"]["cold"]), (7, NEWEST, 500 * GB))

    def test_change_since_the_last_scan(self):
        rows = self.by_name(self.runs())
        self.assertEqual((rows["00_run_a"]["prev"], rows["00_run_a"]["note"]),
                         (600 * GB, scan_store.RUN_NOTE_COMPARED))
        self.assertEqual(scan_store.run_change(rows["00_run_a"]), 400 * GB)
        self.assertEqual(scan_store.run_change(rows["01_run_b"]), 0)
        self.assertEqual(scan_store.run_change(rows["02_run_deep"]), 50 * GB)

    def test_new_only_where_the_last_scan_looked(self):
        rows = self.by_name(self.runs())
        self.assertEqual(rows["00_run_n"]["note"], scan_store.RUN_NOTE_NEW)
        self.assertEqual(scan_store.run_change(rows["00_run_n"]), 400 * GB)
        # 지난 바퀴는 blind 를 재기만 하고 안을 남기지 않았다 - 새것인지 모른다.
        self.assertEqual(rows["05_run_x"]["note"], scan_store.RUN_NOTE_UNKNOWN)
        self.assertIsNone(scan_store.run_change(rows["05_run_x"]))

    def test_deleted_only_where_this_scan_looked(self):
        found = self.runs()
        rows = self.by_name(found)
        gone = rows["09_run_old"]
        self.assertEqual((gone["note"], gone["kb"], gone["prev"]),
                         (scan_store.RUN_NOTE_GONE, 0, 300 * GB))
        self.assertEqual(found["gone"], 1)
        # 못 잰 체크포인트 아래는 '지워짐' 이라고 하지 않는다 - 헛걸음을 시킨다.
        self.assertNotIn("07_run_l", rows)

    def test_totals(self):
        found = self.runs()
        self.assertEqual(found["kb"], (1000 + 300 + 250 + 400 + 120) * GB)
        self.assertTrue(found["compared"])
        self.assertEqual(found["new"], 1)
        self.assertEqual(found["change_kb"], (400 + 0 + 50 + 400 - 300) * GB)

    def test_biggest_first(self):
        names = [Path(row["path"]).name for row in self.runs()["rows"]]
        self.assertEqual(names[:3], ["00_run_a", "00_run_n", "01_run_b"])
        self.assertEqual(names[-1], "09_run_old")

    def test_the_list_keeps_the_biggest_and_the_most_changed(self):
        with patch.object(task_runs, "BY_SIZE", 2), patch.object(task_runs, "BY_CHANGE", 1):
            found = self.runs()
        self.assertEqual([Path(row["path"]).name for row in found["rows"]],
                         ["00_run_a", "00_run_n", "09_run_old"])
        self.assertEqual(found["count"], 5, "센 수는 자르기 전 것")

    def test_a_first_scan_compares_nothing(self):
        found = self.runs(generation=1, previous=None)
        self.assertFalse(found["compared"])
        self.assertEqual({row["note"] for row in found["rows"]}, {scan_store.RUN_NOTE_UNKNOWN})
        self.assertEqual((found["new"], found["gone"], found["change_kb"]), (0, 0, 0))

    def test_no_generation_means_nothing(self):
        self.assertEqual(self.runs(generation=None, previous=None)["rows"], [])


class TaskRunNameTests(unittest.TestCase):
    def test_a_run_in_the_account_path_itself_does_not_count(self):
        self.assertTrue(task_runs.is_task_run("/p_run_x/acct/t/00_run_1", "/p_run_x/acct"))
        self.assertFalse(task_runs.is_task_run("/p_run_x/acct/t/sub", "/p_run_x/acct"))
        self.assertFalse(task_runs.is_task_run("/acct/t/00_run_1/a_run_b", "/acct"))
        # `_` 는 LIKE 의 한 글자 - 'xrunx' 가 걸리면 안 된다.
        self.assertFalse(task_runs.is_task_run("/acct/t/xrunx", "/acct"))


class WalkedRunsTests(unittest.TestCase):
    """순회가 실제로 남긴 줄로 - 깊이 제한(3) 아래의 run 도 합계가 맞다."""

    def test_a_deep_run_gets_its_whole_total(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            account = Path(tmp) / "acct"
            run = account / "task" / "g" / "h" / "i" / "00_run_deep"
            (run / "LAYOUT" / "01_run_inner").mkdir(parents=True)
            for index in range(5):
                (run / "LAYOUT" / f"f{index}.dat").write_bytes(b"x" * 50000)
            (run / "LAYOUT" / "01_run_inner" / "g.dat").write_bytes(b"x" * 50000)
            outcome = walker.walk_tree(str(account / "task"), max_depth=3, workers=2)

            def posix(path):   # 실기(리눅스)의 경로 모양으로 - 개발 PC 는 역슬래시다
                return path.replace("\\", "/")

            entries = [(posix(path), kb) for path, kb in outcome.entries]
            details = {posix(path): facts for path, facts in outcome.details.items()}
            with scan_store.session(Path(tmp) / "data") as conn:
                scan_store.save_tree_entries(conn, "a1", 1, entries, posix(str(account / "task")),
                                             details=details)
                found = scan_store.run_folders(conn, "a1", 1, None, posix(str(account)))
        self.assertEqual([Path(row["path"]).name for row in found["rows"]], ["00_run_deep"])
        row = found["rows"][0]
        self.assertGreaterEqual(row["kb"], 6 * 50000 // 1024)
        self.assertEqual(row["files"], 6)


class SummaryTests(_Case):
    """야간 스캔이 남기는 요약에 실려 스캔 탭·결과 파일까지 간다."""

    def setUp(self):
        super().setUp()
        self.save(1, FIRST)
        self.save(2, SECOND, failed=["/acct/locked"])
        nightly_scan.save_summaries(self.data_dir, self.config)

    def test_the_snapshot_carries_the_runs(self):
        entry = nightly_scan.get_status_snapshot(self.data_dir, self.config).accounts[0]
        self.assertEqual(entry.runs["count"], 5)
        self.assertEqual(entry.runs["rows"][0]["path"], "/acct/taskA/00_run_a")

    def test_the_view_file_gives_them_back(self):
        from_db = scan_status.get_status_snapshot(self.data_dir, self.config)
        scan_view.write(self.data_dir, self.config, from_db)
        from_file = scan_view.read(self.data_dir, self.config)
        self.assertEqual(from_file.accounts[0].runs, from_db.accounts[0].runs)

    def test_an_older_summary_is_made_again(self):
        """판을 올렸다 - 예전 요약(run 없음)은 쓰지 않고 다시 남긴다."""

        self.assertGreaterEqual(scan_status.SUMMARY_FORMAT, 8)   # 9: 덜 센 경로의 사유
        self.assertEqual(scan_status.outdated_summaries(self.data_dir, self.config), 0)

    def _as_format(self, summary_format):
        with scan_store.session(self.data_dir) as conn:
            key = conn.execute("SELECT input_key FROM scan_summaries").fetchone()[0]
            old = [summary_format] + json.loads(key)[1:]
            conn.execute("UPDATE scan_summaries SET input_key = ?",
                         (json.dumps(old),))
            conn.commit()

    def test_a_summary_one_format_back_still_shows_the_runs(self):
        """2026-12-07 실기: 형식을 9 로 올린 판에서 'run 폴더별' 이 비고 홈이 늦게 떴다 - 창이
        옛 요약을 버리고 run 없이 스스로 다시 셌다. 칸만 보탠 옛 형식은 그대로 읽는다."""

        self._as_format(8)
        entry = nightly_scan.get_status_snapshot(self.data_dir, self.config).accounts[0]
        self.assertEqual(entry.runs["count"], 5)
        self.assertEqual(entry.partial_details, [], "옛 형식에 없는 칸은 빈 셈")
        self.assertEqual(scan_status.outdated_summaries(self.data_dir, self.config), 1,
                         "다음 밤 스캔 · prepare 는 새 형식으로 다시 남긴다")

    def test_a_summary_far_back_is_not_trusted(self):
        self._as_format(7)
        entry = nightly_scan.get_status_snapshot(self.data_dir, self.config).accounts[0]
        self.assertFalse(entry.runs and entry.runs.get("count"))

    def test_counting_without_a_summary_lets_others_write_meanwhile(self):
        """요약이 없어 결과 표를 직접 셀 때는 읽기 묶음을 풀어 둔다 - 그동안 수집기 · 사용 기록이
        쓸 수 있게 (2026-12-07 실기: 19.6초 묶은 읽기에 사용 기록 · 부하 표본이 밀렸다)."""

        seen = []
        original = scan_status._settled_parts

        def counting(conn, *args, **kwargs):
            seen.append(conn.in_transaction)
            return original(conn, *args, **kwargs)

        with patch.object(scan_status, "_stored_summary", return_value=None), \
                patch.object(scan_status, "_settled_parts", side_effect=counting):
            nightly_scan.get_status_snapshot(self.data_dir, self.config)
        self.assertEqual(seen, [False])


class WhileOthersRunTests(_Case):
    """다 잰 계정의 요약은 그 자리에서 남긴다. 실행이 끝날 때 한꺼번에 남기면, 프로젝트 뒤에 백업이 이어 도는 밤
    (2026-12-29 부터 평일도)에는 23시에 다 잰 프로젝트의 run · 오래된 폴더가 아침까지 - 주말이면 월요일까지 - 비었다."""

    def setUp(self):
        super().setUp()
        self.save(1, FIRST)
        self.save(2, SECOND)

    def shown(self, **options):
        entry = nightly_scan.get_status_snapshot(self.data_dir, self.config, **options).accounts[0]
        return entry.runs.get("count", 0)

    def test_a_finished_account_shows_its_runs_at_once(self):
        """세는 동안 쓰기 잠금을 쥐고 있지 않는다 - 다른 계정이 저장하는 중이다."""

        held, real = [], scan_status._settled_parts

        def counting(conn, *args, **kwargs):
            held.append(conn.in_transaction)
            return real(conn, *args, **kwargs)

        with scan_store.session(self.data_dir) as conn, \
                patch.object(scan_status, "_settled_parts", side_effect=counting):
            nightly_scan.finish_generation(conn, self.data_dir, self.config.accounts[0], 2, self.config.settings,
                                           datetime.now(timezone.utc))
        self.assertEqual(held, [False])
        self.assertEqual(self.shown(), 5)

    def test_a_summary_that_cannot_be_left_does_not_undo_the_pass(self):
        with scan_store.session(self.data_dir) as conn, \
                patch.object(scan_status, "_settled_parts", side_effect=sqlite3.OperationalError("database is locked")):
            nightly_scan.finish_generation(conn, self.data_dir, self.config.accounts[0], 2, self.config.settings,
                                           datetime.now(timezone.utc))
            self.assertFalse(conn.in_transaction)
        nightly_scan.save_summaries(self.data_dir, self.config)      # 실행이 끝날 때 한 번 더
        self.assertEqual(self.shown(), 5)

    def test_what_a_screen_counted_itself_gives_way_to_the_stored_one(self):
        """스스로 센 것에는 run 이 없다. 그것을 기억해 두고 세대가 바뀔 때까지 쓰면 남긴 요약이 영영 안 보인다."""

        cache = {}
        self.assertEqual(self.shown(cache=cache), 0)
        with patch.object(scan_status, "_settled_parts", side_effect=AssertionError("또 셌다")):
            self.assertEqual(self.shown(cache=cache), 0)
        nightly_scan.save_summaries(self.data_dir, self.config)
        self.assertEqual(self.shown(cache=cache), 5)


class PageTests(_Case):
    """상세 스캔 탭과 계정 상세 창의 'run 폴더'."""

    @classmethod
    def setUpClass(cls):
        from tests.test_gui_smoke import _app

        _app()

    def setUp(self):
        super().setUp()
        i18n.set_language("ko")
        self.save(1, FIRST)
        self.save(2, SECOND, failed=["/acct/locked"])
        nightly_scan.save_summaries(self.data_dir, self.config)
        self.snapshot = nightly_scan.get_status_snapshot(self.data_dir, self.config)
        from smvwp.gui.scan_pages import RunsPage

        self.page = RunsPage()
        self.page.retranslate()
        self.addCleanup(self.page.close)

    def cells(self, column):
        table = self.page.table
        return [table.item(row, column).text() for row in range(table.rowCount())]

    def test_one_line_per_run_with_its_total_and_change(self):
        from smvwp.gui import scan_pages

        self.page.show_account(self.snapshot, self.config.accounts[0], self.config.accounts)
        names = self.cells(scan_pages.RUN_NAME)
        self.assertEqual(len(names), 6)
        self.assertEqual(names[0], "taskA / 00_run_a")
        self.assertIn("grp … y / 02_run_deep", names)
        self.assertTrue(self.page.table.isColumnHidden(scan_pages.RUN_ACCOUNT))
        changes = dict(zip(names, self.cells(scan_pages.RUN_CHANGE)))
        self.assertEqual(changes["newtask / 00_run_n"], "새로 만들어짐")
        sizes = dict(zip(names, self.cells(scan_pages.RUN_SIZE)))
        self.assertEqual(sizes["old / 09_run_old"], "지워짐")

    def test_the_band_counts_new_grown_and_deleted(self):
        self.page.show_account(self.snapshot, self.config.accounts[0], self.config.accounts)
        band = self.page.band
        self.assertTrue(band.isVisibleTo(self.page))
        self.assertIn("5", band.caption.text())
        chips = [band.chips.itemAt(i).widget().text() for i in range(band.chips.count())
                 if band.chips.itemAt(i).widget() is not None]
        self.assertIn("새로 만들어진 run 폴더 1", chips)
        self.assertIn("지워진 run 폴더 1", chips)

    def test_there_is_no_all_accounts_table(self):
        """2026-12-17 "항상 모든 것은 선택한 계정 내에서" - 계정 칸은 늘 숨고, 고른 계정의 run 만."""

        from smvwp.gui import scan_pages

        other = config_module.Account(name="other", path="/acct", account_id="a1")
        self.page.show_account(self.snapshot, self.config.accounts[0], [self.config.accounts[0], other])
        self.assertFalse(hasattr(self.page, "all_check"))
        self.assertTrue(self.page.table.isColumnHidden(scan_pages.RUN_ACCOUNT))
        self.assertEqual(self.page.table.rowCount(), 6)

    def test_the_list_can_be_handed_over(self):
        self.page.show_account(self.snapshot, self.config.accounts[0], self.config.accounts)
        text = self.page.paths.report_text()
        self.assertIn("/acct/taskA/00_run_a", text)
        self.assertIn("run 폴더 5개", text.splitlines()[0])

    def test_nothing_known_says_how_it_gets_filled(self):
        self.page.show_runs([], "proj")
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertIn("prepare", said(self.page))
        self.assertFalse(self.page.band.isVisibleTo(self.page))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
