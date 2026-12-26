"""스캔이 남기는 것과 잠금 · 완료 판정의 빈틈 - 2026-12-13 외부 검토서(b84c5b8 기준)에서 코드로 확인한 것.

① 잰 것을 넣는 쓰기 트랜잭션 안에서 주인 이름(NIS/LDAP)과 끊긴 폴더의 바로 아래 목록(NFS)을 물었다 -
   그동안 스캔 DB 쓰기 잠금을 쥐어 다른 볼륨 프로세스 · 수집기 · 창이 기다렸다.
② 잠금 파일을 잠깐 못 읽거나(NFS) 남이 막 만들어 아직 비어 있으면 '죽은 잠금' 으로 보고 지워 살아 있는
   잠금을 가져갔다.
③ 폴더를 다시 잴 때 폴더 줄만 지웠다 - 큰 파일 · 큰 폴더 · 검증 파일에는 지워진 · 이름이 바뀐 것이 남았다.
④ 체크포인트 작업자가 여럿일 때 연결 열기 · 체크포인트 집기에서 난 오류는 스레드만 조용히 끝냈고, 다
   그렇게 죽으면 대기가 남았는데도 세대가 '완료' 로 남고 옛 세대가 지워졌다.
"""

import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import detail_scan, nightly_scan, scan_lock, scan_store, verify_files
from tests import support
from tests.test_scan_load import _ScanHarness

GB = 1024 * 1024


class _StoreCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.data_dir.mkdir()


class SaveOutsideTheWriteLockTests(_StoreCase):
    def test_owner_names_and_the_folder_list_are_asked_before_the_write_begins(self):
        top = "/acct/a"
        made = support.cut({top + "/x": 10 * GB}, large=[(5 * GB, top + "/x/big")])
        made.owners = {1001: (10 * GB, 4)}
        asked = []

        with scan_store.session(self.data_dir) as conn:
            def name(uid):
                asked.append(("name", conn.in_transaction))
                return "alice"

            def listing(path, *args, **kwargs):
                asked.append(("list", conn.in_transaction))
                return [top + "/x", top + "/y"]

            scan_store.seed_checkpoints(conn, "a1", scan_store.BASELINE, 1, [top])
            checkpoint = scan_store.next_pending(conn, "a1", scan_store.BASELINE, 1)
            with patch("smvwp.detail_scan.measure_tree", return_value=made), \
                    patch("smvwp.detail_scan.owner_name", side_effect=name), \
                    patch("smvwp.detail_scan.list_immediate_subdirs", side_effect=listing), \
                    patch("smvwp.detail_scan.os.path.lexists", return_value=True):
                status = detail_scan.process_one_checkpoint(conn, checkpoint, 60, generation=1)
            self.assertEqual(status, scan_store.STATUS_SPLIT)
            self.assertEqual(sorted(asked), [("list", False), ("name", False)])
            left = scan_store.next_pending(conn, "a1", scan_store.BASELINE, 1)
            self.assertEqual(left["path"], top + "/y")
            owners = {row["uid"]: row["name"] for row in scan_store.owner_totals(conn, "a1", 1)}
        self.assertEqual(owners, {1001: "alice"})

    def test_a_locked_save_retries_without_asking_the_network_again(self):
        top = "/acct/a"
        made = support.cut({top + "/x": 10 * GB})
        made.owners = {1001: (10 * GB, 4)}
        asked = []
        real = scan_store.mark_split
        tries = {"n": 0}

        def locked_once(*args, **kwargs):
            tries["n"] += 1
            if tries["n"] == 1:
                raise sqlite3.OperationalError("database is locked")
            return real(*args, **kwargs)

        with scan_store.session(self.data_dir) as conn:
            scan_store.seed_checkpoints(conn, "a1", scan_store.BASELINE, 1, [top])
            checkpoint = scan_store.next_pending(conn, "a1", scan_store.BASELINE, 1)
            with patch("smvwp.detail_scan.measure_tree", return_value=made), \
                    patch("smvwp.detail_scan.owner_name", side_effect=lambda uid: asked.append(uid) or "a"), \
                    patch("smvwp.detail_scan.list_immediate_subdirs",
                          side_effect=lambda path, *a, **k: asked.append(path) or [top + "/y"]), \
                    patch("smvwp.detail_scan.scan_store.mark_split", side_effect=locked_once), \
                    patch("smvwp.detail_scan._sleep", lambda seconds: None), \
                    patch("smvwp.detail_scan.os.path.lexists", return_value=True):
                status = detail_scan.process_one_checkpoint(conn, checkpoint, 60, generation=1)
        self.assertEqual(status, scan_store.STATUS_SPLIT)
        self.assertEqual(tries["n"], 2)
        self.assertEqual(asked, [1001, top])        # 한 번씩만


class LockNotTakenWhileUnreadableTests(_StoreCase):
    def test_a_lock_still_being_written_is_not_taken(self):
        """O_EXCL 로 만든 뒤 내용을 쓰기 전 - 읽으면 빈 파일이다."""

        path = scan_lock.lock_file(self.data_dir)
        path.write_text("", encoding="utf-8")
        with self.assertRaises(scan_lock.LockBusyError) as raised:
            scan_lock.acquire_lock(self.data_dir, "cron")
        self.assertIn("읽지 못했습니다", str(raised.exception))
        self.assertTrue(path.exists())
        self.assertEqual(path.read_text(encoding="utf-8"), "")

    def test_a_live_lock_read_badly_for_a_moment_is_not_taken(self):
        with patch.object(scan_lock, "_pid_alive", return_value=True):
            run_id = scan_lock.acquire_lock(self.data_dir, "cron")
        with patch.object(scan_lock, "read_lock", return_value=None):
            with self.assertRaises(scan_lock.LockBusyError):
                scan_lock.acquire_lock(self.data_dir, "daytime")
        with patch.object(scan_lock, "_pid_alive", return_value=True):
            self.assertEqual(scan_lock.read_lock(self.data_dir).run_id, run_id)

    def test_a_broken_lock_left_long_ago_is_taken_back(self):
        path = scan_lock.lock_file(self.data_dir)
        path.write_text("{반쯤", encoding="utf-8")
        long_ago = time.time() - scan_lock.FOREIGN_STALE_SECONDS - 60
        os.utime(str(path), (long_ago, long_ago))
        run_id = scan_lock.acquire_lock(self.data_dir, "cron")
        self.assertEqual(scan_lock.read_lock(self.data_dir).run_id, run_id)

    def test_a_dead_holder_is_still_taken_back_at_once(self):
        with patch.object(scan_lock, "_pid_alive", return_value=True):
            scan_lock.acquire_lock(self.data_dir, "cron")
        with patch.object(scan_lock, "_pid_alive", return_value=False):
            run_id = scan_lock.acquire_lock(self.data_dir, "terminal")
        self.assertEqual(scan_lock.read_lock(self.data_dir).run_id, run_id)


class RemeasureDropsEverythingUnderTests(_StoreCase):
    def test_large_files_dirs_and_checks_seen_before_a_cut_go_when_the_folder_is_measured_again(self):
        top = "/acct/a"
        first = support.cut({top + "/x": 10 * GB}, large=[(5 * GB, top + "/y/old.bin"),
                                                         (4 * GB, top + "/x/keep.bin")])
        first.largest_dirs = [(5 * GB, top + "/y", 1)]
        first.verify_files = [verify_files.Hit(top + "/y/drc_run.log", "DRC", "log", 10, 1.0)]
        second = support.whole({top + "/y/sub": 3 * GB, top + "/y": 3 * GB},
                               large=[(3 * GB, top + "/y/sub/new.bin")])
        second.largest_dirs = [(3 * GB, top + "/y/sub", 1)]
        second.verify_files = [verify_files.Hit(top + "/y/sub/lvs.log", "LVS", "log", 10, 2.0)]
        with scan_store.session(self.data_dir) as conn:
            support.scan_pass(conn, "a1", 1, [top], {top: first, top + "/y": second},
                              subdirs={top: [top + "/x", top + "/y"]})
            files = sorted(row["path"] for row in scan_store.largest_files(conn, "a1", 1))
            dirs = sorted(row[0] for row in conn.execute(
                "SELECT path FROM baseline_large_dirs WHERE account_id = 'a1' AND generation = 1"))
            checks = sorted(row[0] for row in scan_store.verify_files(conn, "a1", 1))
        self.assertEqual(files, [top + "/x/keep.bin", top + "/y/sub/new.bin"])
        self.assertEqual(dirs, [top + "/y/sub"])
        self.assertEqual(checks, [top + "/y/sub/lvs.log"])

    def test_a_folder_that_is_gone_takes_its_large_files_along(self):
        top = "/acct/a"
        first = support.cut({top + "/x": 10 * GB}, large=[(5 * GB, top + "/y/old.bin")])
        with scan_store.session(self.data_dir) as conn:
            support.scan_pass(conn, "a1", 1, [top], {top: first}, subdirs={top: [top + "/x", top + "/y"]},
                              stop_after=1)
            gone = scan_store.next_pending(conn, "a1", scan_store.BASELINE, 1)
            with patch("smvwp.detail_scan.measure_tree", return_value=detail_scan.DuTreeOutcome()), \
                    patch("smvwp.detail_scan.os.path.lexists", return_value=False):
                detail_scan.process_one_checkpoint(conn, gone, 60, generation=1)
            files = [row["path"] for row in scan_store.largest_files(conn, "a1", 1)]
        self.assertEqual(files, [])

    def test_other_folders_and_other_generations_are_left_alone(self):
        with scan_store.session(self.data_dir) as conn:
            scan_store.save_large_files(conn, "a1", 1, [(1, "/acct/a/y/f"), (1, "/acct/a/yy/f"),
                                                       (1, "/acct/a/x/f")])
            scan_store.save_large_files(conn, "a1", 2, [(1, "/acct/a/y/f")])
            scan_store.save_large_files(conn, "b1", 1, [(1, "/acct/a/y/f")])
            scan_store.drop_rows_under(conn, "a1", 1, "/acct/a/y")
            conn.commit()
            left = sorted((row[0], row[1], row[2]) for row in conn.execute(
                "SELECT account_id, generation, path FROM baseline_large_files"))
        self.assertEqual(left, [("a1", 1, "/acct/a/x/f"), ("a1", 1, "/acct/a/yy/f"),
                                ("a1", 2, "/acct/a/y/f"), ("b1", 1, "/acct/a/y/f")])


class DrainFailureTests(_StoreCase):
    def test_workers_that_die_outside_a_checkpoint_make_the_drain_fail(self):
        account = config_module.Account(name="a", path="/acct", account_id="a1")
        with scan_store.session(self.data_dir) as conn:
            scan_store.seed_checkpoints(conn, "a1", scan_store.BASELINE, 1, ["/acct/x", "/acct/y"])

        def claim(self, conn, account_id, kind, generation):
            raise sqlite3.OperationalError("database is locked")

        with patch.object(nightly_scan._CheckpointDispatcher, "claim", claim):
            drained = nightly_scan._drain_checkpoints(
                self.data_dir, account, scan_store.BASELINE, 1, 2, lambda conn, checkpoint: None,
                lambda: False, lambda: False, None, None)
        self.assertEqual(drained, nightly_scan.DRAIN_FAILED)


class BusyDoesNotStopTheAccountTests(_StoreCase):
    """스캔 DB 가 잠겨 한 체크포인트를 못 넣었다고 그 계정의 밤을 통째로 멈추지 않는다 (2026-12-21 실기
    `E-DXHK6-NWBJ2-OE` - 프로젝트 계정들이 '오류' 로 그 밤을 잃음). 그 체크포인트는 대기로 두고 맨 뒤에
    다시, 정해 둔 번만. 그리고 작업자가 어디서 죽든 까닭을 밤 기록에 남긴다 ('까닭 모름' 이 없게)."""

    account = config_module.Account(name="a", path="/acct", account_id="a1")

    def seed(self, paths):
        with scan_store.session(self.data_dir) as conn:
            scan_store.seed_checkpoints(conn, "a1", scan_store.BASELINE, 1, paths)

    def drain(self, handle, workers=2):
        detail_scan.begin_clock("a1")
        self.addCleanup(detail_scan.take_clock, "a1")
        return nightly_scan._drain_checkpoints(
            self.data_dir, self.account, scan_store.BASELINE, 1, workers, handle,
            lambda: False, lambda: False, None, None)

    def locked_once(self, workers):
        self.seed(["/acct/x", "/acct/y", "/acct/z"])
        order = []

        def handle(conn, checkpoint):
            path = checkpoint["path"]
            order.append(path)
            if path == "/acct/x" and order.count(path) == 1:
                raise sqlite3.OperationalError("database is locked")
            scan_store.mark_done(conn, checkpoint["id"], size_kb=1)

        drained = self.drain(handle, workers)
        self.assertEqual(drained, nightly_scan.DRAIN_DONE)
        self.assertEqual(order.count("/acct/x"), 2)
        self.assertEqual(order[-1], "/acct/x", "잠겨 못 넣은 것은 맨 뒤에 다시")
        with scan_store.session(self.data_dir) as conn:
            self.assertIsNone(scan_store.next_pending(conn, "a1", scan_store.BASELINE, 1))

    def test_a_locked_save_is_put_back_and_done_at_the_end(self):
        self.locked_once(workers=1)

    def test_a_locked_save_is_put_back_with_several_workers_too(self):
        self.locked_once(workers=2)

    def test_a_lock_that_does_not_go_away_still_stops_it_with_the_reason(self):
        self.seed(["/acct/x"])
        tries = []

        def handle(conn, checkpoint):
            tries.append(checkpoint["path"])
            raise sqlite3.OperationalError("database is locked")

        drained = self.drain(handle, workers=2)
        self.assertEqual(drained, nightly_scan.DRAIN_FAILED)
        self.assertEqual(len(tries), nightly_scan.BUSY_PUT_BACKS + 1)
        clock = detail_scan.take_clock("a1")
        self.assertIn("E-", clock.note)
        self.assertIn("database is locked", clock.note)

    def test_another_error_costs_only_that_folder(self):
        """2026-12-26 까지는 거기서 계정이 섰다 - 다음 밤에도 같은 폴더가 맨 앞이라 바퀴가 영영 끝나지 않았다."""

        self.seed(["/acct/x", "/acct/y"])
        tries = []

        def handle(conn, checkpoint):
            tries.append(checkpoint["path"])
            if checkpoint["path"] == "/acct/x":
                raise ValueError("bad row")
            scan_store.mark_done(conn, checkpoint["id"], size_kb=1)

        self.assertEqual(self.drain(handle, workers=1), nightly_scan.DRAIN_DONE)
        self.assertEqual(tries, ["/acct/x", "/acct/y", "/acct/x"])
        with scan_store.session(self.data_dir) as conn:
            self.assertEqual([path for path, _why in scan_store.failed_paths(conn, "a1", 1)], ["/acct/x"])
        self.assertIn("bad row", detail_scan.take_clock("a1").note)

    def test_when_every_folder_fails_nothing_is_closed(self):
        self.seed(["/acct/x", "/acct/y"])

        def handle(conn, checkpoint):
            raise ValueError("bad row")

        self.assertEqual(self.drain(handle, workers=1), nightly_scan.DRAIN_FAILED)
        with scan_store.session(self.data_dir) as conn:
            self.assertIsNotNone(scan_store.next_pending(conn, "a1", scan_store.BASELINE, 1))

    def test_a_worker_dying_outside_a_checkpoint_leaves_its_reason(self):
        self.seed(["/acct/x", "/acct/y"])

        def claim(self, conn, account_id, kind, generation):
            raise sqlite3.OperationalError("database is locked")

        with patch.object(nightly_scan._CheckpointDispatcher, "claim", claim):
            drained = self.drain(lambda conn, checkpoint: None, workers=2)
        self.assertEqual(drained, nightly_scan.DRAIN_FAILED)
        clock = detail_scan.take_clock("a1")
        self.assertTrue(clock.note, "까닭 모름이 되지 않게")
        self.assertIn("database is locked", clock.note)


class NoFinishWithWorkLeftTests(_ScanHarness, unittest.TestCase):
    def test_a_generation_with_pending_checkpoints_is_not_finished(self):
        with patch.object(nightly_scan, "_drain_checkpoints", return_value=nightly_scan.DRAIN_DONE), \
                patch.object(scan_store, "prune_old_generations") as pruned:
            summary = self._run()
        statuses = {outcome.account_name: outcome.baseline_status for outcome in summary.accounts}
        self.assertEqual(set(statuses.values()), {nightly_scan.DRAIN_FAILED})
        pruned.assert_not_called()
        with scan_store.session(self.data_dir) as conn:
            for account in self.accounts:
                state = scan_store.get_account_state(conn, account.account_id)
                self.assertFalse(state.last_completed_generation)
                self.assertIsNotNone(scan_store.next_pending(conn, account.account_id,
                                                             scan_store.BASELINE, 1))


if __name__ == "__main__":
    unittest.main()
