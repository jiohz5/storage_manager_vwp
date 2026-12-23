"""DB 잠김 - 누가 붙잡았나 · 그 실행 안에서 다시 · 무엇을 했나 (2026-12-23)."""

from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import error_report, lock_log, nightly_scan, scan_store, sqlite_db


class _Data(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name)

    def kinds(self):
        return [event["kind"] for event in lock_log.read(self.data_dir)]


class HoldTests(_Data):
    def test_a_long_write_and_a_long_grouped_read_are_noted_with_their_place(self):
        with patch.object(lock_log, "HOLD_SECONDS", 0.05), scan_store.session(self.data_dir) as conn:
            conn.execute("INSERT INTO scan_meta VALUES ('k', '1')")
            time.sleep(0.1)
            conn.commit()
            with sqlite_db.read_snapshot(conn):
                time.sleep(0.1)
        holds = [event for event in lock_log.read(self.data_dir) if event["kind"] == lock_log.HOLD]
        self.assertEqual({event["mode"] for event in holds}, {"write", "read"})
        self.assertTrue(any("test_lock_log" in event["where"] for event in holds))

    def test_short_ones_leave_nothing(self):
        with scan_store.session(self.data_dir) as conn:
            conn.execute("INSERT INTO scan_meta VALUES ('k', '1')")
            conn.commit()
        self.assertEqual(self.kinds(), [])

    def test_a_retried_write_notes_the_wait(self):
        calls = []

        def write():
            calls.append(1)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")

        with scan_store.session(self.data_dir) as conn, patch.object(sqlite_db, "_sleep"):
            sqlite_db.retry_busy(conn, write)
        self.assertEqual(self.kinds(), [lock_log.WAIT])


class SameNightAgainTests(_Data):
    """잠겨 못 끝낸 계정이 다음 밤까지 빠지지 않는다."""

    def setUp(self):
        super().setUp()
        self.accounts = [config_module.Account(name=name, path=f"/{name}", account_id=name) for name in "abc"]
        self.order = []

    def run_lane(self, results, stopped=lambda: False):
        def run_one(account):
            self.order.append(account.name)
            status, busy = results[account.name].pop(0)
            return nightly_scan.AccountOutcome(account.account_id, account.name, status, 1, busy=busy)

        outcomes = [run_one(account) for account in self.accounts]
        with patch.object(nightly_scan, "LOCK_ROUND_WAITS", (0.0, 0.0)), patch.object(nightly_scan, "_sleep"):
            nightly_scan._again_after_lock(self.data_dir, self.accounts, outcomes, run_one, stopped)
        return {outcome.account_name: outcome.baseline_status for outcome in outcomes}

    def test_a_locked_account_is_measured_again_after_the_others(self):
        statuses = self.run_lane({"a": [("error", True), ("done", False)], "b": [("done", False)],
                                  "c": [("done", False)]})
        self.assertEqual(self.order, ["a", "b", "c", "a"])
        self.assertEqual(statuses, {"a": "done", "b": "done", "c": "done"})
        self.assertEqual(self.kinds(), [lock_log.AGAIN, lock_log.RECOVERED])

    def test_it_is_reported_when_it_never_works_and_other_errors_are_not_repeated(self):
        statuses = self.run_lane({"a": [("error", True)] * 3, "b": [("error", False)], "c": [("done", False)]})
        self.assertEqual(self.order, ["a", "b", "c", "a", "a"])
        self.assertEqual(statuses["a"], "error")
        self.assertEqual(self.kinds()[-1], lock_log.LEFT)

    def test_no_more_rounds_after_the_window_closes(self):
        self.run_lane({"a": [("error", True)], "b": [("done", False)], "c": [("done", False)]}, lambda: True)
        self.assertEqual(self.order, ["a", "b", "c"])
        self.assertEqual(self.kinds(), [lock_log.LEFT])

    def test_the_real_account_run_marks_a_lock(self):
        account = self.accounts[0]
        for error, busy in (("database is locked", True), ("disk I/O error", False)):
            with scan_store.session(self.data_dir) as conn, patch.object(nightly_scan, "ACCOUNT_RETRY_WAITS", ()), \
                    patch.object(nightly_scan, "_process_baseline", side_effect=sqlite3.OperationalError(error)):
                outcome = nightly_scan._process_account_safely(
                    conn, self.data_dir, account, config_module.Settings(), datetime.now,
                    lambda: False, lambda: False, lambda _p: [], None, None)
            self.assertEqual((outcome.baseline_status, outcome.busy), ("error", busy))

    def test_skipped_folders_mark_the_account_too(self):
        def baseline(*_args):
            from smvwp import detail_scan

            detail_scan.clock_add("a", note="checkpoint|E-1 OperationalError: database is locked")
            return nightly_scan.DRAIN_FAILED, 1

        with scan_store.session(self.data_dir) as conn, patch.object(nightly_scan, "_process_baseline", baseline):
            outcome = nightly_scan._process_account_safely(
                conn, self.data_dir, self.accounts[0], config_module.Settings(), datetime.now,
                lambda: False, lambda: False, lambda _p: [], None, None)
        self.assertTrue(outcome.busy)


class StoryTests(_Data):
    def event(self, kind, ago, pid=1, **fields):
        at = datetime.now(timezone.utc) - timedelta(seconds=ago)
        with patch.object(lock_log, "datetime", wraps=datetime) as clock, patch("os.getpid", return_value=pid):
            clock.now.return_value = at
            lock_log.write(self.data_dir, kind, **fields)

    def test_nothing_to_say_without_a_wait(self):
        self.assertIsNone(error_report.lock_item(self.data_dir))
        self.event(lock_log.HOLD, 10, seconds=40, where="x")
        self.assertIsNone(error_report.lock_item(self.data_dir))

    def test_it_says_who_held_it_what_was_done_and_who_is_left(self):
        self.event(lock_log.HOLD, 95, pid=7, seconds=80, where="scan_store.results._delete_in_pieces:9")
        self.event(lock_log.WAIT, 100, seconds=30, op="save")
        self.event(lock_log.WAIT, 5000, seconds=30, op="read")
        self.event(lock_log.SKIP, 90, account="proj_a", path="/proj_a/x")
        self.event(lock_log.AGAIN, 88, account="proj_a", seconds=30, round=0)
        self.event(lock_log.AGAIN, 80, account="proj_a", seconds=60, round=1)
        self.event(lock_log.RECOVERED, 70, account="proj_a", account_id="a")
        self.event(lock_log.LEFT, 60, account="proj_b", account_id="b")
        self.event(lock_log.LEFT, 60, account="proj_c", account_id="c")
        with scan_store.session(self.data_dir) as conn:
            scan_store.mark_generation_completed(conn, "c", 1)     # 그 뒤에 끝냄
        item = error_report.lock_item(self.data_dir)
        text = error_report.report_text([item])
        self.assertEqual((item.accounts, item.level), (["proj_b"], "E"))
        for part in ("옛 결과 정리", "_delete_in_pieces:9", "80초", "3번 막힘", "못 찾은 것 1번", "/proj_a/x", "proj_b"):
            self.assertIn(part, text)
        self.assertNotIn("proj_c", text)
        self.assertIs(error_report.ordered([error_report.Item(code="E", last=datetime.now()), item])[0], item)


if __name__ == "__main__":
    unittest.main()
