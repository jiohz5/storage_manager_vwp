"""최근 늘어난 곳 - 하루 · 일주일 · 한 달 사이 크기를 바꾼 폴더 · 큰 파일 (2026-12-16).

사용자 "며칠 새에 늘어난 용량을 추적하고 싶은데, 최근 용량 증가 요인을 1일 · 1주 · 1달 정도로
추려서 큰 파일이건 큰 폴더건 변화를 준 항목을 따로 보게". 결과 표와 큰 목록은 두 바퀴만 남아
바로 앞 바퀴와만 견줄 수 있었다.

- 바퀴를 끝낼 때 앞 바퀴와 견줘 1GB 넘게 바뀐 것을 남긴다 (`scan_store.changes`).
- 기간으로 모으고 '누가 늘렸나' 로 접는다 (`recent_growth`).
- 상세 스캔 '최근 늘어난 곳' 쪽 (`gui.recent_page`).
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import config as config_module, i18n, nightly_scan, recent_growth, scan_store  # noqa: E402
from smvwp.scan_store import changes  # noqa: E402
from tests.support import said  # noqa: E402

GB = 1024 * 1024
ROOT = "/vol/proj"
NOW = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


class FolderChangeTests(unittest.TestCase):
    """두 바퀴의 결과 표 -> 바뀐 폴더 (깊이는 체크포인트 루트에서 0)."""

    def test_grown_new_and_gone_folders(self):
        previous = {f"{ROOT}/sim": (10 * GB, 0), f"{ROOT}/sim/run1": (8 * GB, 1),
                    f"{ROOT}/old": (5 * GB, 0), f"{ROOT}/sim/a/b/c": (1, 3)}
        current = {f"{ROOT}/sim": (40 * GB, 0), f"{ROOT}/sim/run1": (8 * GB, 1),
                   f"{ROOT}/sim/run2": (30 * GB, 1), f"{ROOT}/sim/a/b/c": (1, 3)}
        found = {path: (before, after, note) for path, before, after, note in
                 changes.folder_changes(current, previous, ROOT)}
        self.assertEqual(found[f"{ROOT}/sim"], (10 * GB, 40 * GB, None))
        self.assertEqual(found[f"{ROOT}/sim/run2"], (0, 30 * GB, changes.NOTE_NEW))
        self.assertEqual(found[f"{ROOT}/old"], (5 * GB, 0, changes.NOTE_GONE))
        self.assertNotIn(f"{ROOT}/sim/run1", found)   # 그대로

    def test_no_new_or_gone_below_the_deepest_listed_folder(self):
        # 깊이 3 폴더의 안은 적지 않았다 - 그 아래 '새 폴더' 는 새것인지 모른다.
        previous = {f"{ROOT}/a": (1, 0), f"{ROOT}/a/b/c/d": (2 * GB, 3)}
        current = {f"{ROOT}/a": (1, 0), f"{ROOT}/a/b/c/d": (2 * GB, 3), f"{ROOT}/a/b/c/d/e": (2 * GB, 4)}
        found = [row[0] for row in changes.folder_changes(current, previous, ROOT)]
        self.assertNotIn(f"{ROOT}/a/b/c/d/e", found)

    def test_a_folder_split_this_time_is_not_gone(self):
        # 이번에 시간 초과로 나눠 재서 루트 줄이 없고 자식만 있다.
        previous = {f"{ROOT}/big": (50 * GB, 0), f"{ROOT}/big/x": (20 * GB, 1)}
        current = {f"{ROOT}/big/x": (20 * GB, 0), f"{ROOT}/big/y": (30 * GB, 0)}
        found = [row[0] for row in changes.folder_changes(current, previous, ROOT)]
        self.assertNotIn(f"{ROOT}/big", found)

    def test_an_unmeasured_checkpoint_is_skipped_on_either_side(self):
        previous = {f"{ROOT}/sim": (10 * GB, 0), f"{ROOT}/sim/run": (9 * GB, 1)}
        current = {f"{ROOT}/sim": (1 * GB, 0), f"{ROOT}/sim/run": (1, 1)}
        self.assertEqual(changes.folder_changes(current, previous, ROOT, current_bad=[f"{ROOT}/sim/"]), [])
        self.assertEqual(changes.folder_changes(current, previous, ROOT, previous_bad=[f"{ROOT}/sim"]), [])

    def test_a_path_without_slashes_does_not_hang(self):
        # 윈도 개발 PC 의 시험 경로 (C:\...) - 옛 고리는 부모로 못 올라가 끝없이 돌았다 (2026-12-16)
        import threading

        win = "C:\\home\\a"
        found = []
        walker = threading.Thread(target=lambda: found.extend(changes.folder_changes(
            {f"{win}\\big": (5 * GB, 0), "elsewhere": (3 * GB, 0)},
            {f"{win}\\big": (1 * GB, 0)}, win, current_bad=[f"{win}\\big\\run"])), daemon=True)
        walker.start()
        walker.join(10)
        self.assertFalse(walker.is_alive())
        self.assertIn((f"{win}\\big", 1 * GB, 5 * GB, None), found)

    def test_small_changes_are_not_kept(self):
        previous = {f"{ROOT}/sim": (10 * GB, 0), f"{ROOT}/tiny": (GB - 1, 0)}
        current = {f"{ROOT}/sim": (10 * GB + GB - 1, 0)}
        self.assertEqual(changes.folder_changes(current, previous, ROOT), [])

    def test_listed_files_compare_only_with_a_previous_list(self):
        self.assertEqual(changes.listed_changes({"/f": 5 * GB}, {}), [])
        found = changes.listed_changes({"/f": 5 * GB, "/g": 9 * GB, "/h": 3 * GB},
                                       {"/f": 5 * GB, "/g": 2 * GB, "/x": 7 * GB})
        self.assertEqual(sorted(found), [("/g", 2 * GB, 9 * GB, None), ("/h", None, 3 * GB, changes.NOTE_UNLISTED)])


class _Db(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.data_dir = Path(folder.name) / "data"
        self.data_dir.mkdir()

    def results(self, conn, generation, rows, at):
        conn.executemany(
            "INSERT INTO baseline_results (account_id, generation, path, size_kb, completed_at, depth) "
            "VALUES ('acc', ?, ?, ?, ?, ?)",
            [(generation, path, size, at, depth) for path, size, depth in rows])

    def files(self, conn, generation, rows, at):
        conn.executemany(
            "INSERT INTO baseline_large_files (account_id, generation, path, size_kb, recorded_at) "
            "VALUES ('acc', ?, ?, ?, ?)", [(generation, path, size, at) for path, size in rows])


class RecordTests(_Db):
    def test_a_finished_pass_is_compared_with_the_one_before(self):
        with scan_store.session(self.data_dir) as conn:
            self.results(conn, 1, [(f"{ROOT}/sim", 10 * GB, 0), (f"{ROOT}/doc", 3 * GB, 0)], iso(7))
            self.results(conn, 2, [(f"{ROOT}/sim", 25 * GB, 0), (f"{ROOT}/doc", 3 * GB, 0)], iso(0))
            self.files(conn, 1, [(f"{ROOT}/sim/a.gds", 4 * GB)], iso(7))
            self.files(conn, 2, [(f"{ROOT}/sim/a.gds", 12 * GB), (f"{ROOT}/sim/b.gds", 2 * GB)], iso(0))
            conn.execute("INSERT INTO folder_history (account_id, path, completed_at, size_kb) "
                         "VALUES ('acc', ?, ?, ?)", (f"{ROOT}/sim", iso(7), 10 * GB))
            self.assertEqual(changes.record(conn, "acc", 2, iso(0), ROOT), 3)
            rows = changes.read(conn, iso(30))
        by_path = {row.path: row for row in rows}
        self.assertEqual(by_path[f"{ROOT}/sim"].delta_kb, 15 * GB)
        self.assertEqual(by_path[f"{ROOT}/sim"].since, iso(7))   # 앞 바퀴를 끝낸 때 (폴더 이력)
        self.assertEqual(by_path[f"{ROOT}/sim/a.gds"].kind, changes.KIND_FILE)
        self.assertEqual(by_path[f"{ROOT}/sim/b.gds"].note, changes.NOTE_UNLISTED)
        self.assertEqual([row.path for row in rows if row.kind == changes.KIND_FOLDER], [f"{ROOT}/sim"])

    def test_the_first_pass_has_nothing_to_compare(self):
        with scan_store.session(self.data_dir) as conn:
            self.results(conn, 1, [(f"{ROOT}/sim", 10 * GB, 0)], iso(0))
            self.assertEqual(changes.record(conn, "acc", 1, iso(0), ROOT), 0)

    def test_old_lines_are_pruned_after_40_days(self):
        with scan_store.session(self.data_dir) as conn:
            for days in (41, 39):
                conn.execute("INSERT INTO size_changes (account_id, kind, path, at, before_kb, after_kb) "
                             "VALUES ('acc', 'folder', ?, ?, 0, 1)", (f"/p{days}", iso(days)))
            self.assertEqual(changes.prune(conn, now=NOW), 1)
            self.assertEqual([row.path for row in changes.read(conn, iso(60))], ["/p39"])

    def test_finishing_a_generation_records_before_old_ones_are_pruned(self):
        account = SimpleNamespace(account_id="acc", path=ROOT, name="proj")
        settings = config_module.Settings()
        with scan_store.session(self.data_dir) as conn:
            for generation, size in ((1, 10 * GB), (2, 20 * GB), (3, 45 * GB)):
                self.results(conn, generation, [(f"{ROOT}/sim", size, 0)], iso(10 - generation))
            with patch.object(nightly_scan, "record_scan_usage"):
                nightly_scan.finish_generation(conn, self.data_dir, account, 3, settings, NOW)
            rows = changes.read(conn, iso(30))
        self.assertEqual([(row.path, row.before_kb, row.after_kb) for row in rows],
                         [(f"{ROOT}/sim", 20 * GB, 45 * GB)])


class BackfillTests(_Db):
    """사용자 "기존 데이터로 못 하나, 꼭 하룻밤 지나야 되나" (2026-12-16) - 이 판 전 바퀴도 채운다."""

    account = SimpleNamespace(account_id="acc", path=ROOT, name="proj", enabled=True)

    def history(self, conn, rows):
        conn.executemany("INSERT INTO folder_history (account_id, path, completed_at, size_kb) "
                         "VALUES ('acc', ?, ?, ?)", rows)

    def seed(self, conn):
        # 폴더 이력 - 50 · 20 · 9 · 2일 전 바퀴 (맨 위 폴더만)
        self.history(conn, [
            (f"{ROOT}/sim", iso(50), 1 * GB), (f"{ROOT}/sim", iso(20), 30 * GB),
            (f"{ROOT}/sim", iso(9), 30 * GB + GB // 2), (f"{ROOT}/sim", iso(2), 60 * GB),
            (f"{ROOT}/doc", iso(20), 5 * GB), (f"{ROOT}/doc", iso(9), 1 * GB),
            (f"{ROOT}/lib", iso(2), 9 * GB),   # 한 바퀴에만 - 새것인지 모른다
        ])
        # 결과 표의 두 바퀴 (9 · 2일 전) - 모든 깊이
        self.results(conn, 4, [(f"{ROOT}/sim", 30 * GB + GB // 2, 0), (f"{ROOT}/sim/run1", 1 * GB, 1)], iso(9))
        self.results(conn, 5, [(f"{ROOT}/sim", 60 * GB, 0), (f"{ROOT}/sim/run1", 29 * GB, 1)], iso(2))
        conn.execute("INSERT INTO account_scan_state (account_id, last_completed_generation, "
                     "last_baseline_completed_at) VALUES ('acc', 5, ?)", (iso(2),))
        conn.commit()

    def test_history_pairs_need_both_ends_and_a_gigabyte(self):
        points = {"/a": [(iso(9), 1 * GB), (iso(5), 3 * GB), (iso(1), 3 * GB + 5)],
                  "/b": [(iso(50), 0), (iso(45), 9 * GB)], "/c": [(iso(1), 99 * GB)]}
        self.assertEqual(changes.history_changes(points, iso(40)), [("/a", iso(5), iso(9), 1 * GB, 3 * GB)])

    def test_the_last_two_passes_at_every_depth_and_older_ones_from_the_folder_history(self):
        with scan_store.session(self.data_dir) as conn:
            self.seed(conn)
            added = changes.backfill(conn, [self.account], now=NOW)
            rows = changes.read(conn, iso(60))
            first = changes.first_at(conn)
        found = {(row.path, row.at): row for row in rows}
        self.assertEqual(added, len(rows))
        # 마지막 바퀴는 결과 표로 - 안쪽 run1 까지, 쪽지 없음
        self.assertEqual(found[(f"{ROOT}/sim/run1", iso(2))].delta_kb, 28 * GB)
        self.assertIsNone(found[(f"{ROOT}/sim", iso(2))].note)
        # 그 앞은 폴더 이력으로 맨 위 폴더만 - 40일 안 (50 -> 20일 전 바퀴는 20일 전 끝이라 든다)
        self.assertEqual(found[(f"{ROOT}/sim", iso(20))].note, changes.NOTE_TOP)
        self.assertEqual(found[(f"{ROOT}/sim", iso(20))].since, iso(50))
        self.assertEqual(found[(f"{ROOT}/doc", iso(9))].delta_kb, -4 * GB)
        self.assertNotIn((f"{ROOT}/sim", iso(9)), found, "1GB 넘게 안 바뀐 바퀴")
        self.assertFalse([row for row in rows if row.path == f"{ROOT}/lib"], "한쪽에만 있는 폴더")
        # 언제부터 견줘 봤나 - 가장 이른 줄(20일 전)이 아니라 40일 전
        self.assertEqual(first, iso(40))

    def test_each_account_is_filled_once_and_lines_the_pass_end_left_stay(self):
        with scan_store.session(self.data_dir) as conn:
            self.seed(conn)
            conn.execute("INSERT INTO size_changes (account_id, kind, path, at, since, before_kb, after_kb) "
                         "VALUES ('acc', 'folder', ?, ?, ?, 1, 2)", (f"{ROOT}/sim", iso(2), iso(9)))
            changes.backfill(conn, [self.account], now=NOW)
            self.assertEqual(changes.backfill(conn, [self.account], now=NOW), 0)
            kept = conn.execute("SELECT after_kb FROM size_changes WHERE path = ? AND at = ?",
                                (f"{ROOT}/sim", iso(2))).fetchone()[0]
        self.assertEqual(kept, 2)

    def test_the_view_says_until_when_only_top_folders_are_known(self):
        with scan_store.session(self.data_dir) as conn:
            self.seed(conn)
            changes.backfill(conn, [self.account], now=NOW)
        history = recent_growth.load(self.data_dir, now=NOW)
        recent = recent_growth.view(history, recent_growth.PERIOD_MONTH, NOW)
        self.assertEqual(recent.shallow_until, iso(9))
        self.assertIsNone(recent.collecting_since, "40일 전부터 봤으니 한 달은 다 든다")
        self.assertIsNone(recent_growth.view(history, recent_growth.PERIOD_DAY, NOW).shallow_until)

    def test_a_scan_start_and_the_update_preparation_fill_it(self):
        config = SimpleNamespace(accounts=[self.account], settings=config_module.Settings())
        with scan_store.session(self.data_dir) as conn:
            self.seed(conn)
        with patch.object(config_module, "enabled_accounts", return_value=[self.account]):
            self.assertGreater(nightly_scan.fill_recent(self.data_dir, config), 0)
        source = (Path(__file__).resolve().parent.parent / "smvwp_cli.py").read_text(encoding="utf-8")
        self.assertIn("nightly_scan.fill_recent(data_dir, config)", source)
        import inspect

        self.assertIn("fill_recent(data_dir, config)", inspect.getsource(nightly_scan._ready_the_db))
        self.assertIn("_ready_the_db(data_dir, config)", inspect.getsource(nightly_scan._scan_under_lock))


def change(path, days, before, after, kind=changes.KIND_FOLDER, note=None, account="acc", since_days=None):
    return changes.Change(account, kind, path, iso(days), iso(since_days if since_days is not None else days + 1),
                          before, after, note)


class ViewTests(unittest.TestCase):
    def view(self, period, events, totals=None, first_at=None):
        history = recent_growth.History(changes=events, totals=totals or {},
                                        first_at=first_at or iso(35), loaded_at=NOW)
        return recent_growth.view(history, period, NOW)

    def test_a_place_changed_over_several_passes_joins_first_before_and_last_after(self):
        events = [change(f"{ROOT}/sim", 5, 10 * GB, 20 * GB), change(f"{ROOT}/sim", 2, 20 * GB, 35 * GB)]
        week = self.view(recent_growth.PERIOD_WEEK, events)
        self.assertEqual([(item.before_kb, item.after_kb, item.passes) for item in week.items],
                         [(10 * GB, 35 * GB, 2)])
        self.assertEqual(week.items[0].since, iso(6))
        self.assertEqual(week.items[0].at, iso(2))

    def test_periods_split_by_when_the_pass_finished_with_six_hours_of_slack(self):
        events = [change("/a", 3, 0, 5 * GB), change("/b", 1.2, 0, 4 * GB), change("/c", 20, 0, 3 * GB)]
        day = [item.path for item in self.view(recent_growth.PERIOD_DAY, events).items]
        week = [item.path for item in self.view(recent_growth.PERIOD_WEEK, events).items]
        month = [item.path for item in self.view(recent_growth.PERIOD_MONTH, events).items]
        self.assertEqual(day, ["/b"])          # 29시간 전 - 24 + 6 안
        self.assertEqual(week, ["/a", "/b"])
        self.assertEqual(month, ["/a", "/b", "/c"])

    def test_an_outer_folder_explained_by_one_place_inside_is_folded(self):
        events = [change(f"{ROOT}/sim", 1, 10 * GB, 110 * GB),
                  change(f"{ROOT}/sim/run7", 1, 0, 92 * GB, note=changes.NOTE_NEW),
                  change(f"{ROOT}/doc", 1, 10 * GB, 30 * GB),
                  change(f"{ROOT}/doc/a", 1, 1 * GB, 11 * GB),
                  change(f"{ROOT}/doc/b", 1, 1 * GB, 11 * GB)]
        week = self.view(recent_growth.PERIOD_WEEK, events)
        paths = [item.path for item in week.items]
        self.assertEqual(paths, [f"{ROOT}/sim/run7", f"{ROOT}/doc", f"{ROOT}/doc/a", f"{ROOT}/doc/b"])
        self.assertEqual(week.folded, 1)
        culprit = week.items[0]
        self.assertEqual((culprit.explains, round(culprit.share, 2)), (f"{ROOT}/sim", 0.92))

    def test_a_large_file_can_explain_its_folder(self):
        events = [change(f"{ROOT}/sim", 1, 10 * GB, 70 * GB),
                  change(f"{ROOT}/sim/x/huge.gds", 1, None, 55 * GB, kind=changes.KIND_FILE,
                         note=changes.NOTE_UNLISTED)]
        week = self.view(recent_growth.PERIOD_WEEK, events)
        self.assertEqual([item.path for item in week.items], [f"{ROOT}/sim/x/huge.gds"])

    def test_shrunk_places_come_last(self):
        events = [change("/gone", 1, 9 * GB, 0, note=changes.NOTE_GONE), change("/up", 1, 0, 2 * GB)]
        week = self.view(recent_growth.PERIOD_WEEK, events)
        self.assertEqual([(item.path, item.delta_kb) for item in week.items], [("/up", 2 * GB), ("/gone", -9 * GB)])
        self.assertEqual(week.items[1].note, changes.NOTE_GONE)

    def test_account_totals_compare_with_the_last_pass_before_the_period(self):
        totals = {"acc": [(iso(12), 100 * GB), (iso(9), 110 * GB), (iso(3), 150 * GB), (iso(1), 170 * GB)],
                  "slow": [(iso(20), 50 * GB)],
                  "first": [(iso(2), 80 * GB)]}
        week = self.view(recent_growth.PERIOD_WEEK, [], totals)
        acc = next(entry for entry in week.accounts if entry.account_id == "acc")
        self.assertEqual((acc.before_kb, acc.after_kb, acc.passes, acc.since), (110 * GB, 170 * GB, 2, iso(9)))
        first = next(entry for entry in week.accounts if entry.account_id == "first")
        self.assertIsNone(first.delta_kb)
        self.assertEqual(week.quiet, ["slow"])

    def test_growth_inside_a_folder_that_is_listed_too_is_counted_once(self):
        """폴더 하나(+20 GB)와 그 안의 둘(+10 GB 씩)이 모두 줄로 서면 '늘어난 합' 이 +40 GB 였다 (2027-01-02)."""

        events = [change(f"{ROOT}/doc", 1, 10 * GB, 30 * GB), change(f"{ROOT}/doc/a", 1, 1 * GB, 11 * GB),
                  change(f"{ROOT}/doc/b", 1, 1 * GB, 11 * GB),
                  change(f"{ROOT}/doc/b", 1, 1 * GB, 11 * GB, kind=changes.KIND_DIR),     # 같은 자리의 다른 종류
                  change(f"{ROOT}/doc-2", 1, 0, 3 * GB), change(f"{ROOT}/doc", 1, 0, 7 * GB, account="bk")]
        week = self.view(recent_growth.PERIOD_WEEK, events)
        self.assertEqual(len(week.items), 6)
        counted = recent_growth.outermost(week.items)
        self.assertEqual([(item.account_id, item.path) for item in counted],
                         [("acc", f"{ROOT}/doc"), ("bk", f"{ROOT}/doc"), ("acc", f"{ROOT}/doc-2")])
        self.assertEqual(sum(item.delta_kb for item in counted), 30 * GB)

    def test_the_chosen_accounts_own_folded_count(self):
        """'바깥 폴더 N개 접음' 은 고른 계정의 것만 - 모든 계정의 수였다."""

        events = [change(f"{root}{part}", 1, 0, 90 * GB, account=account, note=changes.NOTE_NEW)
                  for account, root in (("acc", "/a"), ("bk", "/b"), ("bk", "/c")) for part in ("/x", "/x/y")]
        history = recent_growth.History(changes=events, totals={"acc": [], "bk": []}, first_at=iso(35), loaded_at=NOW)
        self.assertEqual(recent_growth.view(history, recent_growth.PERIOD_WEEK, NOW).folded, 3)
        mine = recent_growth.view(history, recent_growth.PERIOD_WEEK, NOW, accounts={"acc"})
        self.assertEqual((mine.folded, [item.path for item in mine.items], mine.quiet), (1, ["/a/x/y"], ["acc"]))

    def test_collecting_started_inside_the_period_is_said(self):
        self.assertEqual(self.view(recent_growth.PERIOD_MONTH, [], first_at=iso(3)).collecting_since, iso(3))
        self.assertIsNone(self.view(recent_growth.PERIOD_DAY, [], first_at=iso(3)).collecting_since)
        history = recent_growth.History(loaded_at=NOW)
        self.assertTrue(recent_growth.view(history, recent_growth.PERIOD_DAY, NOW).never_collected)

    def test_load_reads_a_month_of_lines_and_pass_totals(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            data_dir = Path(folder)
            with scan_store.session(data_dir) as conn:
                conn.execute("INSERT INTO size_changes (account_id, kind, path, at, since, before_kb, after_kb) "
                             "VALUES ('acc', 'folder', '/a', ?, ?, 0, ?)", (iso(2), iso(3), 5 * GB))
                conn.execute("INSERT INTO size_changes (account_id, kind, path, at, since, before_kb, after_kb) "
                             "VALUES ('acc', 'folder', '/old', ?, ?, 0, ?)", (iso(50), iso(51), 5 * GB))
                for path, size in (("/a", 3 * GB), ("/b", 4 * GB)):
                    conn.execute("INSERT INTO folder_history (account_id, path, completed_at, size_kb) "
                                 "VALUES ('acc', ?, ?, ?)", (path, iso(2), size))
                conn.commit()
            history = recent_growth.load(data_dir, NOW)
        self.assertEqual([row.path for row in history.changes], ["/a"])
        self.assertEqual(history.totals, {"acc": [(iso(2), 7 * GB)]})
        self.assertEqual(history.first_at, iso(50))


class WorkerTests(unittest.TestCase):
    def test_the_status_worker_attaches_and_reloads_only_when_a_pass_finished(self):
        from smvwp.scheduler import ScanStatusWorker

        worker = ScanStatusWorker(Path("x"), lambda: None)
        loaded = []

        def load(data_dir):
            loaded.append(data_dir)
            return recent_growth.History()

        snapshot = SimpleNamespace(accounts=[SimpleNamespace(account_id="acc", last_completed_generation=3)],
                                   recent=None)
        with patch.object(recent_growth, "load", side_effect=load):
            worker._attach_recent(snapshot)
            worker._attach_recent(snapshot)
            self.assertEqual(len(loaded), 1)
            self.assertIsInstance(snapshot.recent, recent_growth.History)
            snapshot.accounts[0].last_completed_generation = 4
            worker._attach_recent(snapshot)
        self.assertEqual(len(loaded), 2)


try:
    from smvwp.qt import QtWidgets as _qt_widgets
    HAVE_QT = _qt_widgets is not None
except Exception:  # pragma: no cover - Qt 없는 장비
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class PageTests(unittest.TestCase):
    """쪽은 화면 머리에서 고른 계정 하나의 것이다 (2026-12-17 "항상 모든 것은 선택한 계정 내에서")."""

    def setUp(self):
        from tests.test_loadtest_dialog import _app

        _app()
        i18n.set_language("ko")
        from smvwp.gui.recent_page import RecentPage

        self.page = RecentPage()
        self.project = SimpleNamespace(account_id="acc", name="proj", path=ROOT)
        self.backup = SimpleNamespace(account_id="bk", name="pd_backup", path="/vol/bk")
        events = [
            change(f"{ROOT}/sim", 1, 10 * GB, 110 * GB),
            change(f"{ROOT}/sim/run7", 1, 0, 92 * GB, note=changes.NOTE_NEW),
            change(f"{ROOT}/lib/big.gds", 3, 4 * GB, 24 * GB, kind=changes.KIND_FILE),
            change(f"{ROOT}/old", 2, 30 * GB, 0, note=changes.NOTE_GONE),
            change("/vol/bk/old", 2, 30 * GB, 0, account="bk", note=changes.NOTE_GONE),
        ]
        totals = {"acc": [(iso(9), 100 * GB), (iso(1), 220 * GB)], "bk": [(iso(2), 70 * GB)]}
        self.history = recent_growth.History(changes=events, totals=totals, first_at=iso(30), loaded_at=NOW)
        self.show(self.history, self.project)

    def show(self, history, account):
        with patch("smvwp.gui.path_actions.OwnerLookup.request"):
            self.page.show_history(history, account, now=NOW)

    def texts(self, column):
        return [self.page.table.item(row, column).text() for row in range(self.page.table.rowCount())]

    def empty_text(self):
        """줄이 없을 때 쪽이 하는 말 - 표와 띠는 숨는다."""

        self.assertTrue(self.page.table.isHidden() and self.page.band.isHidden())
        return said(self.page)

    def test_a_week_of_growth_biggest_first_with_the_culprit_not_its_parent(self):
        from smvwp.gui.recent_page import RECENT_CHANGE, RECENT_KIND, RECENT_PATH

        self.assertEqual(self.texts(RECENT_PATH), ["sim/run7", "lib/big.gds"])
        self.assertEqual(self.texts(RECENT_KIND), ["폴더", "큰 파일"])
        self.assertEqual(self.texts(RECENT_CHANGE)[0], "+92.0 GB")
        self.assertIn("sim 변화의 92%", self.page.table.item(0, RECENT_PATH).toolTip())
        self.assertEqual(self.page.caption.text(), "바뀐 곳 2")
        band = self.page.band
        self.assertEqual((band.caption.text(), band.value.text()), ("일주일 사이 늘어난 합", "+112.0 GB"))
        self.assertIn("+120.0 GB", band.sub.text())         # 계정 전체는 100 -> 220 GB
        self.assertEqual(band.chip_texts(), ["바깥 폴더 1개 접음"])

    def test_the_band_counts_each_growth_once(self):
        events = [change(f"{ROOT}/doc", 1, 10 * GB, 30 * GB), change(f"{ROOT}/doc/a", 1, 1 * GB, 11 * GB),
                  change(f"{ROOT}/doc/b", 1, 1 * GB, 11 * GB)]
        self.show(recent_growth.History(changes=events, totals={}, first_at=iso(30), loaded_at=NOW), self.project)
        self.assertEqual(self.page.caption.text(), "바뀐 곳 3")
        self.assertEqual(self.page.band.value.text(), "+20.0 GB")

    def test_the_period_and_kind_buttons_are_not_cut_by_the_shrunk_check_beside_them(self):
        # 실기 '줄어든 것도 왼쪽 단추 위아래가 잘림' - 높이가 고정된 체크 상자가 줄 높이를 묶었다
        from smvwp.qt.QtWidgets import QApplication, QCheckBox, QHBoxLayout, QLineEdit, QWidget

        from smvwp.gui.shell import Segmented

        self.page.resize(1200, 900)
        self.page.show()
        self.addCleanup(self.page.close)
        QApplication.processEvents()
        for segmented in (self.page.period, self.page.kind):
            for button in segmented.buttons.values():
                self.assertGreaterEqual(button.height(), button.sizeHint().height(), button.text())
        # 어느 줄에 서든 - 입력 칸 · 체크 상자 옆 (이름 검색 · 홈 표도 같은 단추 묶음)
        holder = QWidget()
        row = QHBoxLayout(holder)
        segmented = Segmented([("a", "하루"), ("b", "일주일")])
        row.addWidget(QLineEdit())
        row.addWidget(segmented)
        row.addWidget(QCheckBox("줄어든 것도"))
        holder.resize(600, 200)
        holder.show()
        self.addCleanup(holder.close)
        QApplication.processEvents()
        self.assertGreaterEqual(segmented.height(), segmented.sizeHint().height())

    def test_the_period_kind_and_shrunk_switches(self):
        from smvwp.gui.recent_page import RECENT_PATH

        with patch("smvwp.gui.path_actions.OwnerLookup.request"):
            self.page.period.buttons[recent_growth.PERIOD_DAY].click()
            self.assertEqual(self.texts(RECENT_PATH), ["sim/run7"])
            self.assertEqual(self.page.band.caption.text(), "하루 사이 늘어난 합")
            self.page.period.buttons[recent_growth.PERIOD_WEEK].click()
            self.page.kind.buttons["file"].click()
            self.assertEqual(self.texts(RECENT_PATH), ["lib/big.gds"])
            self.page.kind.buttons["all"].click()
            self.page.shrunk_check.setChecked(True)
        self.assertEqual(self.texts(RECENT_PATH)[-1], "old")
        self.assertEqual(self.page.band.value.text(), "+112.0 GB", "줄어든 것을 늘어난 합에서 빼지 않는다")

    def test_the_chosen_account_only(self):
        """2026-12-17 "항상 모든 것은 선택한 계정 내에서 - 계정 상관없이 모두 합친 값은 원하던 바가 아냐"."""

        from smvwp.gui.recent_page import RECENT_PATH

        with patch("smvwp.gui.path_actions.OwnerLookup.request"):
            self.page.shrunk_check.setChecked(True)
        self.show(self.history, self.backup)
        self.assertEqual(self.texts(RECENT_PATH), ["old"])
        self.assertTrue(self.page.list_title().startswith("pd_backup · "))
        self.assertIn("/vol/bk", self.page.list_title())
        self.assertEqual(self.page.band.value.text(), "0")
        with patch("smvwp.gui.path_actions.OwnerLookup.request"):
            self.page.shrunk_check.setChecked(False)
        self.show(self.history, self.project)
        self.assertEqual(self.texts(RECENT_PATH), ["sim/run7", "lib/big.gds"])

    def test_right_click_goes_to_the_accounts_growth_or_large_files(self):
        from smvwp.gui.page_parts import TAB_GROWTH, TAB_LARGE

        chosen = []
        self.page.chosen.connect(lambda account_id, tab: chosen.append((account_id, tab)))
        self.page._open_account(0)
        self.page._open_account(1)
        self.assertEqual(chosen, [("acc", TAB_GROWTH), ("acc", TAB_LARGE)])

    def test_an_empty_page_says_which_of_the_five_reasons_it_is(self):
        """빈 표는 '아직 안 모았다 · 스캔이 없었다 · 견줄 것이 없다 · 정말 그대로다' 가 다 같아 보였다."""

        self.show(recent_growth.History(loaded_at=NOW), self.project)
        self.assertIn("아직 모은 것이 없습니다", self.empty_text())
        self.assertIn("다음 스캔이 시작될 때 지난 기록으로", self.empty_text())
        self.assertEqual(self.page.table.rowCount(), 0)

        def only(totals, events=()):
            return recent_growth.History(changes=list(events), totals={"acc": totals}, first_at=iso(30), loaded_at=NOW)

        self.show(only([(iso(20), 90 * GB), (iso(12), 100 * GB)]), self.project)
        quiet = self.empty_text()
        self.assertIn("끝낸 스캔이 없습니다", quiet)
        self.show(only([(iso(2), 100 * GB)]), self.project)
        first = self.empty_text()
        self.assertEqual(first, i18n.t("recent.first_pass"))
        self.show(only([(iso(9), 100 * GB), (iso(1), 100 * GB)]), self.project)
        same = self.empty_text()
        self.assertIn("100.0 GB", same)
        self.show(only([(iso(9), 100 * GB), (iso(1), 70 * GB)],
                       [change(f"{ROOT}/old", 2, 30 * GB, 0, note=changes.NOTE_GONE)]), self.project)
        hidden = self.empty_text()
        self.assertIn(i18n.t("recent.nothing_shown", count=1), hidden)     # '줄어든 것도' 를 켜면 보인다
        self.show(self.history, None)
        self.assertEqual(self.empty_text(), i18n.t("scan.select_account"))
        self.assertEqual(len({quiet, first, same, hidden}), 4)
        self.show(self.history, self.project)
        self.assertTrue(self.page.empty.isHidden() and not self.page.table.isHidden())

    def test_older_passes_filled_from_the_folder_history_are_said_to_know_top_folders_only(self):
        self.history.changes.append(change(f"{ROOT}/doc", 5, 1 * GB, 9 * GB, note=changes.NOTE_TOP))
        self.show(self.history, self.project)
        self.assertTrue([text for text in self.page.band.chip_texts() if "까지는 맨 위 폴더만" in text],
                        self.page.band.chip_texts())
        from smvwp.gui.recent_page import RECENT_PATH

        self.assertIn("doc", self.texts(RECENT_PATH))

    def test_the_list_to_hand_over_has_one_line_per_row_with_the_full_path(self):
        lines = self.page.paths.report_text().splitlines()
        rows = [line for line in lines[1:] if f"{ROOT}/" in line]
        self.assertEqual(len(rows), 2, lines)
        self.assertIn(f"{ROOT}/sim/run7", rows[0])
        self.assertIn("+92.0 GB", rows[0])
        self.assertTrue(lines[0].startswith("proj · "), lines[0])

    def test_the_scan_tab_has_it_right_after_the_summary(self):
        from smvwp.gui.page_parts import TAB_KEYS, TAB_RECENT, TAB_SUMMARY

        self.assertEqual(TAB_KEYS[TAB_RECENT], "scan.tab.recent")
        self.assertEqual(TAB_RECENT, TAB_SUMMARY + 1)
        self.assertEqual(i18n.t("scan.tab.recent"), "최근 늘어난 곳")


if __name__ == "__main__":
    unittest.main()
