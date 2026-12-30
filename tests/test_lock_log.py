"""DB 잠김 - 누가 붙잡았나 · 그 실행 안에서 다시 · 무엇을 했나 (2026-12-23)."""

from __future__ import annotations

import _thread
import itertools
import signal
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import detail_scan, error_report, lock_log, nightly_scan, scan_store, sqlite_db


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


class WhoReallyHeldItTests(_Data):
    """2026-12-29 실기 리포트: 잠김 129번에 '화면 읽기 30초' 는 기다리기만 한 쪽이었고, '붙잡은 쪽을 못 찾은 것' 이 117번.

    NFS 의 저널(DELETE)로 - 읽는 동안은 커밋이, 커밋하는 동안은 읽기가 기다린다."""

    # 줄 하나를 내기까지 한참 도는 읽기 · 줄을 길게 내는 읽기
    COUNTING = ("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 200000) "
                "SELECT COUNT(*) FROM n, scan_meta")
    LISTING = ("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 100000) "
               "SELECT i FROM n, scan_meta")

    def setUp(self):
        super().setUp()
        for target, name, value in ((sqlite_db.paths, "journal_mode_for", lambda _path: "DELETE"),
                                    (lock_log, "HOLD_SECONDS", 0.02), (sqlite_db, "CONNECT_TIMEOUT_SECONDS", 0.4)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        with scan_store.session(self.data_dir) as conn:
            conn.execute("INSERT INTO scan_meta VALUES ('k', '1')")
            conn.commit()
        lock_log.path_for(self.data_dir).unlink(missing_ok=True)      # 첫 연결이 표를 만든 것
        self.other = sqlite3.connect(str(scan_store.db_path(self.data_dir)), isolation_level=None,
                                     check_same_thread=False)
        self.addCleanup(self.other.close)

    def holds(self):
        return [event for event in lock_log.read(self.data_dir) if event["kind"] == lock_log.HOLD]

    def test_one_that_only_waited_is_not_a_holder(self):
        with scan_store.session(self.data_dir) as conn:
            self.other.execute("BEGIN EXCLUSIVE")
            for read in (lambda: self.grouped(conn), lambda: conn.execute("SELECT * FROM scan_meta").fetchall()):
                with self.assertRaises(sqlite3.OperationalError):
                    read()
            self.assertFalse(conn.in_transaction)
            self.assertEqual(self.holds(), [])
            # 기다렸다 읽은 것도 - 읽는 데 든 시간만 센다
            timer = threading.Timer(0.15, lambda: self.other.execute("ROLLBACK"))
            timer.start()
            self.assertEqual(len(conn.execute("SELECT * FROM scan_meta").fetchall()), 1)
            timer.join()
        self.assertEqual(self.holds(), [])

    def grouped(self, conn):
        with sqlite_db.read_snapshot(conn):
            return conn.execute("SELECT * FROM scan_meta").fetchall()

    def test_a_long_read_that_is_not_grouped_is_noted_too(self):
        """시계는 시험이 쥔다 - 볼 때마다 0.01초. SQLite 는 명령 10만 개마다 한 번 보므로 어느 장비에서나 앞의 셋은 길고
        끝의 한 줄은 짧다. 진짜 시계로는 빠른 CI 장비가 20만 줄을 0.02초 안에 세어 떨어졌다 (2026-12-30)."""

        def count(conn):
            return conn.execute(self.COUNTING).fetchone()

        def listed(conn):
            return conn.execute(self.LISTING).fetchall()

        def one_by_one(conn):
            for _row in conn.execute(self.LISTING):
                pass

        clock = itertools.count(0.0, 0.01).__next__
        with patch.object(sqlite_db, "_clock", clock), scan_store.session(self.data_dir) as conn:
            for read in (count, listed, one_by_one):
                read(conn)
                hold, = self.holds()
                lock_log.path_for(self.data_dir).unlink()
                self.assertEqual(hold["mode"], "read")
                self.assertIn(read.__name__, hold["where"])
            conn.execute("SELECT * FROM scan_meta").fetchall()
        self.assertEqual(self.holds(), [], "짧은 읽기는 안 남긴다")

    def test_an_interrupt_in_the_middle_of_a_read_stays_an_interrupt(self):
        """읽는 도중의 Ctrl+C 가 '못 읽음(interrupted)' 으로 바뀌면 그 계정만 실패로 적고 다음으로 넘어간다."""

        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        with scan_store.session(self.data_dir) as conn:
            timer = threading.Timer(0.05, _thread.interrupt_main)
            timer.start()
            with self.assertRaises(KeyboardInterrupt):
                conn.execute("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 3000000) "
                             "SELECT COUNT(*) FROM n").fetchone()
            timer.join()

    def test_a_commit_that_waited_for_a_reader_says_so(self):
        self.other.execute("BEGIN")
        self.other.execute("SELECT * FROM scan_meta").fetchall()
        with scan_store.session(self.data_dir) as conn:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("INSERT INTO scan_meta VALUES ('k2', '1')")
                conn.commit()
        hold, = self.holds()
        self.assertEqual(hold["mode"], "write")
        self.assertGreater(hold["commit"], 0.3)
        self.assertGreaterEqual(hold["seconds"], hold["commit"])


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
            detail_scan.clock_add("a", note="checkpoint|E-1 OperationalError: database is locked")
            return nightly_scan.DRAIN_FAILED, 1

        with scan_store.session(self.data_dir) as conn, patch.object(nightly_scan, "_process_baseline", baseline):
            outcome = nightly_scan._process_account_safely(
                conn, self.data_dir, self.accounts[0], config_module.Settings(), datetime.now,
                lambda: False, lambda: False, lambda _p: [], None, None)
        self.assertTrue(outcome.busy)


def _raised(message: str, kind=sqlite3.OperationalError) -> BaseException:
    try:
        raise kind(message)
    except kind as exc:
        return exc


class LongPathTests(_Data):
    """밤 기록의 까닭은 300자까지다. 경로가 길면 뒤의 오류 글이 잘려 나가, 잠겨서 못 끝낸 계정이 그 밤에 다시 재는
    줄에서 빠지고 오류 보고도 '예상하지 못한 오류' 였다 (2026-12-25)."""

    LONG = "/vol/cae/proj_a/" + "/".join(f"run_{number:02d}_front_bumper_doe" for number in range(16))

    def test_the_path_gives_way_and_the_error_stays(self):
        journal = scan_store.run_accounts
        self.assertGreater(len(self.LONG), journal.NOTE_CHARS)
        note = nightly_scan._note(journal.NOTE_CHECKPOINT, _raised("database is locked"), self.LONG)
        code, detail = journal.split_note(note)
        parts = error_report.parse_note(detail)
        self.assertLessEqual(len(note), journal.NOTE_CHARS)
        self.assertEqual((code, parts["error_type"], parts["text"]),
                         (journal.NOTE_CHECKPOINT, "OperationalError", "database is locked"))
        self.assertTrue(parts["where"].startswith("…"))
        self.assertTrue(self.LONG.endswith(parts["where"][1:]), "남는 것은 끝쪽 - 어느 폴더인지가 거기 있다")
        self.assertGreater(len(parts["where"]), 60)

    def test_a_path_that_fits_is_left_alone(self):
        note = nightly_scan._note("checkpoint", _raised("database is locked"), "/proj_a/run_01")
        self.assertTrue(note.endswith(" /proj_a/run_01 OperationalError: database is locked"))
        self.assertTrue(nightly_scan._note("error", _raised("database is locked")).endswith("database is locked"))

    def test_an_error_text_longer_than_the_note_still_fits(self):
        note = nightly_scan._note("checkpoint", _raised("x" * 900, OSError), self.LONG)
        self.assertEqual(len(note), scan_store.run_accounts.NOTE_CHARS)
        self.assertIn(" … OSError: xxx", note)

    def test_a_locked_account_with_a_long_path_is_measured_again_the_same_night(self):
        """진짜 스캔 하나 - 두 계정의 같은 폴더가 똑같이 잠긴다. 짧은 쪽만 그 밤에 다시 재지던 것."""

        roots = {"short": self.data_dir / "s", "long": self.data_dir / ("run_" + "x" * 146)}
        data = self.data_dir / "data"
        data.mkdir()
        config = config_module.load_config(data)
        for name, root in roots.items():
            for folder in ("one", "stuck"):
                (root / folder).mkdir(parents=True)
                (root / folder / "f.bin").write_bytes(b"x" * 1000)
            config_module.add_account(config, name, str(root), data_dir=data)
        config.settings.nightly_parallel_accounts = 1
        write, tries = detail_scan._write_retrying, {}

        def locked(conn, path, action, account_id=None):
            if str(path).endswith("stuck"):
                tries[account_id] = tries.get(account_id, 0) + 1
                if tries[account_id] <= nightly_scan.BUSY_PUT_BACKS + 1:      # 미룸까지 다 쓰고 그 계정이 '오류' 로
                    raise sqlite3.OperationalError("database is locked")
            return write(conn, path, action, account_id)

        with patch.object(detail_scan, "_write_retrying", locked), patch.object(nightly_scan, "_sleep"), \
                patch.object(nightly_scan, "LOCK_ROUND_WAITS", (0.0, 0.0)), self.assertLogs("smvwp", "WARNING"):
            summary = nightly_scan.run_nightly_scan(
                data, config, triggered_by="manual", bypass_window=True,
                clock=lambda: datetime(2026, 12, 23, 23, 0), baseline_warmup_seconds=0)
        self.assertEqual({outcome.account_name: outcome.baseline_status for outcome in summary.accounts},
                         {"short": "done", "long": "done"})
        kinds = [event["kind"] for event in lock_log.read(data)]
        self.assertEqual((kinds.count(lock_log.RECOVERED), kinds.count(lock_log.LEFT)), (2, 0))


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

    def test_a_commit_held_up_by_a_reader_is_not_blamed_on_the_writer_alone(self):
        self.event(lock_log.HOLD, 95, pid=7, seconds=31, commit=30, where="scan_store.results.delete_under:9")
        self.event(lock_log.WAIT, 100, seconds=30, op="save")
        text = error_report.report_text([error_report.lock_item(self.data_dir)])
        self.assertIn("그중 30초는 커밋", text)
        self.event(lock_log.HOLD, 95, pid=8, seconds=20, commit=1, where="scan_store.results._delete_in_pieces:9")
        self.assertEqual(error_report.report_text([error_report.lock_item(self.data_dir)]).count("커밋이"), 1)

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
