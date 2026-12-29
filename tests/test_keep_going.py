"""스캔이 멈추지 않고 잘 도나 - 고장을 하나씩 넣어 본다 (2026-12-26).

2026-12-26 사용자 "전반적인 로직 점검 다시 해 봐, 중요한 건 멈추지 않고 잘 도는 거야". 고장 넣기로 열한 가지 가운데
열 가지에서 스캔이 서거나 헛돌았다 - 가장 큰 것은 바퀴를 막 끝낸 계정이 옛 세대 정리의 DB 잠김 하나로 처음부터 다시
재던 것. 여기 있는 것은 모두 진짜 `run_nightly_scan` 이거나 그것이 부르는 그 함수다."""

from __future__ import annotations

import concurrent.futures
import contextlib
import errno
import io
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import call, patch

import smvwp_cli
from smvwp import config as config_module
from smvwp import (detail_scan, nightly_scan, path_check, paths, raw_names, scan_lock, scan_store, sqlite_db,
                   walker)
from smvwp.scan_store import run_accounts

NIGHT = datetime(2026, 12, 22, 23, 0)      # 화요일 밤
NEXT_NIGHT = datetime(2026, 12, 23, 23, 0)
LOCKED = "database is locked"
DEATH_WAITS = nightly_scan.DEATH_WAITS          # 시험이 바꿔 끼우기 전의 값


class World(unittest.TestCase):
    """진짜 폴더 몇 개와 계정 몇 개 - 하나씩 (직렬) 돈다."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.nightly_parallel_accounts = 1
        self.config.settings.weekend_parallel_accounts = 1
        self.config.settings.night_load_guard = False
        self.config.settings.checkpoint_workers = 2
        # 기다림은 다 건너뛴다 - 무엇을 하는지만 본다
        for target in ("smvwp.nightly_scan._sleep", "smvwp.detail_scan._sleep", "smvwp.sqlite_db._sleep"):
            patcher = patch(target, lambda _seconds: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def accounts(self, count: int, folders: int = 3):
        for number in range(count):
            root = self.root / f"proj{number}"
            for folder in range(folders):
                (root / f"f{folder}").mkdir(parents=True)
                (root / f"f{folder}" / "a.bin").write_bytes(b"x" * 20_000)
            config_module.add_account(self.config, f"proj{number}", str(root), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)
        return self.config.accounts

    def scan(self, moment: datetime = NIGHT, **kwargs):
        kwargs.setdefault("triggered_by", "cron")
        return nightly_scan.run_nightly_scan(self.data_dir, self.config, clock=lambda: moment,
                                             baseline_warmup_seconds=0, **kwargs)

    def finished(self, account) -> int:
        with scan_store.session(self.data_dir) as conn:
            return scan_store.get_account_state(conn, account.account_id).last_completed_generation or 0

    def folders(self, account, generation: int = 1) -> dict:
        """`{폴더 이름: 상태}`."""

        with scan_store.session(self.data_dir) as conn:
            return {os.path.basename(row["path"]): row["status"] for row in conn.execute(
                "SELECT path, status FROM scan_checkpoints WHERE account_id = ? AND generation = ?",
                (account.account_id, generation))}

    def last_run(self):
        with scan_store.session(self.data_dir) as conn:
            return scan_store.latest_run(conn)

    def journal(self) -> dict:
        with scan_store.session(self.data_dir) as conn:
            run = scan_store.latest_run(conn)
            return {row["account_name"]: (row["status"], row["note"] or "")
                    for row in run_accounts.rows(conn, run["run_id"])}


def raising(times: int, real, error: Exception, wanted=lambda *args: True):
    """`real` 처럼 하되 (고른 부름의) 처음 `times` 번은 `error`."""

    left = [times]

    def call(*args, **kwargs):
        if left[0] > 0 and wanted(*args):
            left[0] -= 1
            raise error
        return real(*args, **kwargs)

    return call


class HeldLockTests(World):
    """커밋이 'database is locked' 로 실패하면 SQLite 는 트랜잭션을 연 채 잠금을 쥐고 있다 - 되돌리기 전에는 남이
    쓰지도 **읽지도** 못한다. 갈래와 실행의 연결은 밤새 열려 있어, 덤으로 남기는 기록 하나를 못 쓴 것이 그 밤의 DB 를
    통째로 잠갔다 (2026-12-26 점검)."""

    def setUp(self):
        super().setUp()
        # 데이터 폴더가 NFS 일 때의 저널 - WAL 이면 읽는 쪽이 커밋을 막지 않아 이 일이 안 생긴다
        patcher = patch("smvwp.paths.journal_mode_for", lambda _data_dir: "DELETE")
        patcher.start()
        self.addCleanup(patcher.stop)

    def reader(self):
        """읽다 만 다른 연결 - 그동안 커밋이 안 된다."""

        conn = sqlite3.connect(str(scan_store.db_path(self.data_dir)), timeout=5, check_same_thread=False)
        self.addCleanup(conn.close)
        cursor = conn.execute("SELECT account_id FROM account_scan_state UNION ALL SELECT 'x' UNION ALL SELECT 'y'")
        cursor.fetchone()
        return cursor

    def other_can_write(self) -> bool:
        conn = sqlite3.connect(str(scan_store.db_path(self.data_dir)), timeout=0.2)
        try:
            conn.execute("INSERT OR REPLACE INTO scan_meta (key, value) VALUES ('other', '1')")
            conn.commit()
            return conn.execute("SELECT value FROM scan_meta WHERE key = 'other'").fetchone()[0] == "1"
        except sqlite3.OperationalError:
            return False
        finally:
            conn.close()

    def test_a_commit_that_did_not_go_through_lets_go_at_once(self):
        with patch.object(sqlite_db, "CONNECT_TIMEOUT_SECONDS", 0.2), \
                scan_store.session(self.data_dir) as conn:
            reading = self.reader()
            with self.assertRaises(sqlite3.OperationalError):
                scan_store.set_meta(conn, "mine", "1")
            reading.close()
            self.assertFalse(conn.in_transaction)
            self.assertTrue(self.other_can_write(), "못 쓴 연결이 잠금을 쥔 채 남았다")

    def blocked(self, real):
        """`real` 을 읽다 만 연결이 있는 동안 - 커밋이 안 된다. 그 연결은 곧 읽기를 끝낸다."""

        def call(conn, *args, **kwargs):
            reading = self.reader()
            try:
                return real(conn, *args, **kwargs)
            finally:
                reading.close()

        return call

    def test_a_night_note_that_failed_does_not_lock_the_db_for_the_account(self):
        """계정을 시작했다는 줄을 못 썼다 - 여러 밤에 걸친 계정(이미 깔려 있다)이면 그 연결은 그 계정이 끝날 때까지
        아무것도 커밋하지 않는다. 폴더를 재는 일꾼은 제 연결로 쓰므로 몇 분을 헛기다렸다."""

        account = self.accounts(1)[0]
        with scan_store.session(self.data_dir) as conn:      # 지난밤에 깔아 둔 바퀴
            scan_store.get_account_state(conn, account.account_id)
            scan_store.seed_checkpoints(conn, account.account_id, scan_store.BASELINE, 1,
                                        [str(self.root / "proj0" / f"f{number}") for number in range(3)])
        waited = []
        with patch.object(sqlite_db, "CONNECT_TIMEOUT_SECONDS", 0.2), patch.object(sqlite_db, "_sleep", waited.append), \
                patch.object(nightly_scan, "_sleep", waited.append), \
                patch.object(run_accounts, "started", self.blocked(run_accounts.started)):
            summary = self.scan()
        self.assertEqual((summary.accounts[0].baseline_status, self.finished(account)), ("done", 1))
        self.assertEqual(waited, [])

    def test_a_plan_that_failed_does_not_lock_the_db_for_the_night(self):
        """차례를 깔다 커밋이 막혔다 - 실행의 연결은 갈래들이 도는 밤 내내 열려 있기만 한다. 예전에는 그 밤의 모든
        계정이 'database is locked' 로 끝났고, 붙잡은 쪽은 기록에도 없었다."""

        accounts = self.accounts(2, 2)
        self.config.settings.nightly_parallel_accounts = 2
        self.config.settings.night_volume_accounts = 2
        with patch.object(sqlite_db, "CONNECT_TIMEOUT_SECONDS", 0.2), \
                patch.object(run_accounts, "plan", self.blocked(run_accounts.plan)):
            summary = self.scan()
        self.assertEqual(summary.parallel_accounts, 2)
        self.assertEqual({outcome.account_name: outcome.baseline_status for outcome in summary.accounts},
                         {"proj0": "done", "proj1": "done"})
        self.assertEqual([self.finished(account) for account in accounts], [1, 1])

    def test_no_note_that_failed_half_way_leaves_the_transaction_open(self):
        accounts = self.accounts(1, 1)
        full = sqlite3.OperationalError("database or disk is full")

        def half(conn, *_args, **_kwargs):
            conn.execute("INSERT OR REPLACE INTO scan_meta (key, value) VALUES ('half', '1')")
            raise full

        outcome = nightly_scan.AccountOutcome(accounts[0].account_id, "proj0", "done", 1)
        running = {accounts[0].account_id: run_accounts.RUNNING}
        for name, work in (
                ("started", lambda conn: nightly_scan._journal_start(conn, "r", accounts[0])),
                ("ended", lambda conn: nightly_scan._journal_end(conn, "r", accounts[0], "done", 1, None)),
                ("index_done", lambda conn: nightly_scan._journal_index(conn, "r", accounts[0], 1.0)),
                ("set_note", lambda conn: nightly_scan._journal_note(conn, "r", [accounts[0].account_id], "x")),
                ("set_note", lambda conn: nightly_scan._close_journal(conn, "r")),
                ("ended", lambda conn: nightly_scan._reconcile_journal(conn, "r", [outcome]))):
            with self.subTest(note=name), scan_store.session(self.data_dir) as conn, \
                    patch.object(run_accounts, "statuses", lambda *_args: running), \
                    patch.object(run_accounts, name, half):
                work(conn)
                self.assertFalse(conn.in_transaction)

    def test_nothing_after_a_finished_pass_leaves_the_transaction_open(self):
        account = self.accounts(1, 1)[0]
        full = sqlite3.OperationalError("database or disk is full")

        def half(conn, *_args, **_kwargs):
            conn.execute("INSERT OR REPLACE INTO scan_meta (key, value) VALUES ('half', '1')")
            raise full

        for target, name in ((scan_store, "set_scan_usage"), (scan_store, "record_folder_history"),
                             (scan_store.changes, "record"), (scan_store, "prune_old_generations")):
            with self.subTest(step=name), scan_store.session(self.data_dir) as conn, patch.object(target, name, half):
                nightly_scan.finish_generation(conn, self.data_dir, account, 1, self.config.settings, NIGHT)
                self.assertFalse(conn.in_transaction)
                self.assertEqual(self.finished(account), 1)


class MeasuredOnceTests(World):
    """다 잰 계정은 뒷일이 실패해도 다시 재지 않는다."""

    def measured(self, **patches):
        """`(세대, 폴더)` - 잰 차례대로."""

        order, real = [], detail_scan.process_one_checkpoint

        def one(conn, checkpoint, *args, **kwargs):
            order.append((checkpoint["generation"], os.path.basename(checkpoint["path"])))
            return real(conn, checkpoint, *args, **kwargs)

        with patch.object(detail_scan, "process_one_checkpoint", one):
            summary = self.scan()
        return order, summary

    def test_a_lock_while_old_passes_are_cleared_does_not_measure_the_account_again(self):
        """2026-12-26 - 바퀴를 끝냈다고 적은 **뒤** 옛 세대를 지우다 DB 가 잠기면, 그 예외가 '스캔 DB 가 잠겨 이어서
        잽니다' 로 가서 다음 세대를 처음부터 끝까지 한 번 더 쟀다."""

        account = self.accounts(1)[0]
        real = scan_store.prune_old_generations
        with patch.object(scan_store, "prune_old_generations",
                          raising(1, real, sqlite3.OperationalError(LOCKED))):
            order, summary = self.measured()
        self.assertEqual(order, [(1, "f0"), (1, "f1"), (1, "f2")])
        self.assertEqual((summary.accounts[0].baseline_status, self.finished(account)), ("done", 1))

    def test_clearing_that_never_works_is_left_to_the_next_pass(self):
        account = self.accounts(1)[0]
        with patch.object(scan_store, "prune_old_generations", side_effect=sqlite3.OperationalError(LOCKED)):
            order, summary = self.measured()
        self.assertEqual(len(order), 3)
        self.assertEqual((summary.accounts[0].baseline_status, self.finished(account)), ("done", 1))

    def test_the_clearing_itself_gives_way_to_a_lock(self):
        """옛 '활동 스캔' 찌꺼기를 지우는 첫 문장도 잠김을 밖으로 내지 않는다."""

        self.accounts(1)
        with scan_store.session(self.data_dir):
            pass
        holder = sqlite3.connect(str(scan_store.db_path(self.data_dir)), timeout=1, check_same_thread=False)
        self.addCleanup(holder.close)
        with patch.object(sqlite_db, "CONNECT_TIMEOUT_SECONDS", 0.1), \
                scan_store.session(self.data_dir) as conn:
            conn.execute("INSERT INTO scan_checkpoints (account_id, kind, generation, path, depth, status) "
                         "VALUES ('a', 'activity', 1, '/x', 0, 'pending')")
            conn.commit()
            holder.execute("BEGIN IMMEDIATE")
            self.assertEqual(scan_store.prune_old_generations(conn, "a", 2), 0)
            holder.rollback()
            scan_store.prune_old_generations(conn, "a", 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM scan_checkpoints").fetchone()[0], 0)


class LockedAtTheEdgesTests(World):
    """시작할 때 · 끝낼 때 DB 가 잠겨 있어도 밤을 잃지 않는다."""

    def test_a_lock_while_the_order_is_decided_is_waited_out(self):
        """차례 정하기 · 이미 끝낸 계정 빼기 · 실행 줄 적기 - 어느 하나가 잠겨도 예전에는 실행째 끝났다."""

        self.accounts(2, 1)
        for name in ("account_states", "get_account_state", "start_run", "record_parallelism"):
            real, asked = getattr(scan_store, name), set()

            def locked_once_for_each_caller(*args, **kwargs):
                """묻는 자리마다 한 번씩 잠긴다 - 처음 하나만 잠그면 뒤의 자리는 보지 못한다."""

                caller = sys._getframe(1).f_code.co_name
                if caller not in asked:
                    asked.add(caller)
                    raise sqlite3.OperationalError(LOCKED)
                return real(*args, **kwargs)

            with self.subTest(step=name), patch.object(scan_store, name, locked_once_for_each_caller):
                summary = self.scan(NIGHT)
                self.assertTrue(asked)
                self.assertEqual((summary.started, summary.status), (True, "completed"), sorted(asked))
                self.assertEqual(self.last_run()["status"], "completed")

    def test_a_real_lock_at_the_start_is_waited_out(self):
        accounts = self.accounts(2, 1)
        with scan_store.session(self.data_dir):
            pass
        holder = sqlite3.connect(str(scan_store.db_path(self.data_dir)), timeout=5, check_same_thread=False)
        self.addCleanup(holder.close)
        holder.execute("BEGIN EXCLUSIVE")
        waited = []

        def sleep(seconds):       # 첫 기다림에서 잠금이 풀린다
            waited.append(seconds)
            holder.rollback()

        with patch.object(sqlite_db, "CONNECT_TIMEOUT_SECONDS", 0.2), patch.object(sqlite_db, "_sleep", sleep):
            summary = self.scan()
        self.assertTrue(waited)
        self.assertEqual(summary.status, "completed")
        self.assertEqual([self.finished(account) for account in accounts], [1, 1])

    def test_a_lock_while_the_run_is_closed_is_waited_out(self):
        self.accounts(1, 1)
        locked = sqlite3.OperationalError(LOCKED)
        for name in ("set_current_target", "finish_run"):
            with self.subTest(step=name), \
                    patch.object(scan_store, name, raising(1, getattr(scan_store, name), locked)):
                summary = self.scan(bypass_window=True)
                run = self.last_run()
                self.assertEqual((summary.status, run["status"], bool(run["ended_at"])), ("completed", "completed", True))

    def test_a_run_that_cannot_be_closed_still_leaves_what_the_morning_reads(self):
        """실행 줄을 끝내 못 닫아도 요약 · 보고서는 남기고 예외로 끝나지 않는다 - 그 줄은 다음 실행이 닫는다."""

        self.accounts(1, 1)
        made = []
        with patch.object(scan_store, "finish_run", side_effect=sqlite3.OperationalError(LOCKED)), \
                patch.object(nightly_scan, "_save_summaries", lambda *args: made.append("요약")), \
                patch.object(nightly_scan, "_generate_reports", lambda *args: made.append("보고서")):
            summary = self.scan()
        self.assertEqual((summary.status, made), ("completed", ["요약", "보고서"]))
        self.assertFalse(scan_lock.is_locked(self.data_dir))
        self.scan(NEXT_NIGHT)
        with scan_store.session(self.data_dir) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM scan_runs WHERE ended_at IS NULL").fetchone()[0], 0)

    def test_one_failed_chore_after_the_run_does_not_skip_the_rest(self):
        """급증 알림의 상태 파일 하나를 못 읽어 그 뒤의 요약 · 헬스체크 · 보고서가 다 빠졌다."""

        self.accounts(1, 1)
        made = []
        stale = OSError(errno.ESTALE, "Stale file handle")
        with patch("smvwp.nightly_scan.notifications.load_notify_state", side_effect=stale), \
                patch.object(nightly_scan, "_save_summaries", lambda *args: made.append("요약")), \
                patch.object(nightly_scan, "_save_health", lambda *args: made.append("헬스체크")), \
                patch.object(nightly_scan, "_generate_reports", lambda *args: made.append("보고서")):
            summary = self.scan()
        self.assertEqual((summary.status, made), ("completed", ["요약", "헬스체크", "보고서"]))


class PassingDatabaseErrorTests(World):
    """NFS 위 SQLite 가 삐끗할 때 내는 글은 잠김만이 아니다 - 'disk I/O error' · 'unable to open database file' 도
    잠시 뒤면 된다."""

    def test_which_errors_pass_by_themselves(self):
        for text, passing, locked in (
                (LOCKED, True, True), ("database table is locked", True, True), ("disk I/O error", True, False),
                ("unable to open database file", True, False), ("locking protocol", True, False),
                ("no such table: x", False, False), ("database or disk is full", False, False),
                ("attempt to write a readonly database", False, False)):
            error = sqlite3.OperationalError(text)
            self.assertEqual((sqlite_db.passes(error), sqlite_db.is_busy(error)), (passing, locked), text)
        self.assertFalse(sqlite_db.passes(sqlite3.DatabaseError("database disk image is malformed")))
        self.assertFalse(sqlite_db.passes(OSError(errno.EIO, "disk I/O error")))

    def test_a_folder_that_could_not_be_saved_once_is_saved_again(self):
        account = self.accounts(1)[0]
        for number, text in enumerate(("disk I/O error", "unable to open database file"), 1):
            with self.subTest(text=text), patch.object(detail_scan, "_save_outcome", raising(
                    1, detail_scan._save_outcome, sqlite3.OperationalError(text))):
                summary = self.scan(datetime(2026, 12, 21 + number, 23, 0))
            self.assertEqual((summary.accounts[0].baseline_status, self.finished(account)), ("done", number))

    def test_opening_the_scan_db_is_tried_again(self):
        self.accounts(1, 1)
        real = sqlite_db.connect
        with patch.object(sqlite_db, "connect", raising(
                1, real, sqlite3.OperationalError("unable to open database file"),
                lambda path, *_args: Path(path).name == scan_store.db_path(self.data_dir).name)), \
                scan_store.patient_session(self.data_dir) as conn:
            self.assertIsNotNone(conn.execute("SELECT 1").fetchone())

    def test_an_account_stopped_by_one_is_measured_again_in_the_same_run(self):
        """잠김처럼 다른 계정을 다 돈 뒤 이 실행 안에서 다시 (`AccountOutcome.busy`)."""

        accounts = self.accounts(2, 1)
        first = accounts[0].account_id
        real = nightly_scan._process_baseline
        with patch.object(nightly_scan, "ACCOUNT_RETRY_WAITS", ()), patch.object(
                nightly_scan, "_process_baseline", raising(
                    1, real, sqlite3.OperationalError("disk I/O error"),
                    lambda conn, data_dir, account, *_args: account.account_id == first)):
            summary = self.scan()
        self.assertEqual({outcome.account_name: outcome.baseline_status for outcome in summary.accounts},
                         {"proj0": "done", "proj1": "done"})


class OneBadFolderTests(World):
    """폴더 하나의 일은 그 폴더에서 끝난다 - 나머지를 재고, 까닭을 적고, 바퀴를 끝낸다."""

    def break_folders(self, error, *names, times: int = 10 ** 6):
        real = detail_scan._save_outcome
        return patch.object(detail_scan, "_save_outcome", raising(
            times, real, error, lambda conn, checkpoint, *_args: os.path.basename(checkpoint["path"]) in names))

    def test_the_rest_is_measured_and_the_pass_ends(self):
        """예전에는 그 폴더에서 계정이 섰다 - 줄의 앞자리라 밤마다 같은 자리에서 서고, 바퀴는 영영 안 끝났다."""

        for workers, engine in ((1, config_module.SCAN_ENGINE_PYTHON), (3, config_module.SCAN_ENGINE_DU)):
            with self.subTest(workers=workers):
                if engine == config_module.SCAN_ENGINE_DU and os.name == "nt":
                    self.skipTest("du 없음")
                self.config.settings.scan_engine = engine
                self.config.settings.checkpoint_workers = workers
                account = self.config.accounts[0] if self.config.accounts else self.accounts(1, 5)[0]
                generation = self.finished(account) + 1
                with self.break_folders(OverflowError("Python int too large to convert to SQLite INTEGER"), "f1"):
                    summary = self.scan(datetime(2026, 12, 20 + generation, 23, 0))
                self.assertEqual((summary.accounts[0].baseline_status, self.finished(account)), ("done", generation))
                self.assertEqual(self.folders(account, generation),
                                 {"f0": "done", "f1": "error", "f2": "done", "f3": "done", "f4": "done"})

    def test_why_it_was_left_out_is_kept_with_the_folder(self):
        account = self.accounts(1, 5)[0]
        with self.break_folders(OverflowError("Python int too large to convert to SQLite INTEGER"), "f1"):
            self.scan()
        with scan_store.session(self.data_dir) as conn:
            path, why = scan_store.failed_paths(conn, account.account_id, 1)[0]
        self.assertTrue(path.endswith("f1"))
        self.assertIn("OverflowError", why)
        self.assertIn("E-", why)          # 되짚을 코드

    def test_an_error_that_does_not_come_back_costs_nothing(self):
        account = self.accounts(1, 4)[0]
        with self.break_folders(ValueError("이번 한 번"), "f0", times=1):
            self.scan()
        self.assertEqual(self.finished(account), 1)
        self.assertEqual(set(self.folders(account).values()), {"done"})

    def test_when_nearly_every_folder_fails_the_pass_is_not_closed(self):
        """폴더가 아니라 우리가 고장난 것이다 - 못 잰 것뿐인 바퀴를 끝냈다고 하면 지난 바퀴의 값이 지워진다."""

        account = self.accounts(1, 4)[0]
        with self.break_folders(ValueError("모두"), "f0", "f1", "f2", "f3"):
            summary = self.scan()
        self.assertEqual((summary.accounts[0].baseline_status, self.finished(account)), ("error", 0))
        self.assertNotIn("error", self.folders(account).values())
        self.scan(NEXT_NIGHT)          # 고치고 나면 그대로 잇는다
        self.assertEqual(self.finished(account), 1)

    def test_a_full_disk_leaves_the_folders_waiting(self):
        """우리 쪽 디스크가 찼다 - 몇 폴더 해 보고 그 계정은 놓는다. 못 잰 것으로 적지 않는다."""

        account = self.accounts(1, 9)[0]
        tried = []

        def save(conn, checkpoint, *_args, **_kwargs):
            tried.append(checkpoint["path"])
            raise sqlite3.OperationalError("database or disk is full")

        with patch.object(detail_scan, "_save_outcome", save):
            summary = self.scan()
        self.assertEqual((summary.accounts[0].baseline_status, self.finished(account)), ("error", 0))
        self.assertEqual(set(self.folders(account).values()), {"pending"})
        self.assertLess(len(tried), 9, "안 되는 줄 알면서 계정을 다 걷지 않는다")

    def test_running_out_of_memory_on_one_folder_does_not_stop_the_others(self):
        account = self.accounts(1, 5)[0]
        with self.break_folders(MemoryError(), "f0"):
            summary = self.scan()
        self.assertEqual(summary.accounts[0].baseline_status, "error")
        self.assertEqual(self.folders(account), {"f0": "pending", "f1": "done", "f2": "done", "f3": "done", "f4": "done"})

    def test_a_folder_that_keeps_failing_is_tried_last_on_later_nights(self):
        """맨 앞에 있던 탈난 폴더 때문에 밤마다 같은 자리에서 서지 않는다 - 다음 밤에는 다른 것부터."""

        account = self.accounts(1, 5)[0]
        with self.break_folders(MemoryError(), "f0"):
            self.scan()
        with scan_store.session(self.data_dir) as conn:
            scan_store.insert_children(conn, {"account_id": account.account_id, "kind": scan_store.BASELINE,
                                              "generation": 1, "id": None, "depth": -1},
                                       [str(self.root / "proj0" / "f1")])
        order = []
        real = detail_scan._save_outcome

        def save(conn, checkpoint, *args, **kwargs):
            order.append(os.path.basename(checkpoint["path"]))
            return real(conn, checkpoint, *args, **kwargs)

        with patch.object(detail_scan, "_save_outcome", save):
            self.scan(NEXT_NIGHT)
        self.assertEqual((order, self.finished(account)), (["f1", "f0"], 1))

    def test_a_folder_that_fails_night_after_night_is_left_out_in_the_end(self):
        """메모리가 모자라 못 재는 폴더 하나 - 세 밤째면 빼고 바퀴를 끝낸다 (영영 안 끝나는 것보다 낫다)."""

        account = self.accounts(1, 4)[0]
        with self.break_folders(MemoryError(), "f0"):
            ends = [self.scan(datetime(2026, 12, day, 23, 0)).accounts[0].baseline_status for day in (21, 22, 23)]
        self.assertEqual((ends, self.finished(account)), (["error", "error", "done"], 1))
        self.assertEqual(self.folders(account)["f0"], "error")

    def test_only_the_part_that_fails_is_lost(self):
        """탈난 폴더가 크면 바로 아래 폴더로 쪼개 탈난 곳만 뺀다 (시간 초과와 같은 길)."""

        account = self.accounts(1, 3)[0]
        for name in ("a", "b", "c"):
            (self.root / "proj0" / "f1" / name / "deep").mkdir(parents=True)
            (self.root / "proj0" / "f1" / name / "x.bin").write_bytes(b"x" * 20_000)
        real = detail_scan._save_outcome

        def save(conn, checkpoint, outcome, *args, **kwargs):
            if any(os.path.basename(path) == "b" for path, _size in outcome.entries):
                raise OverflowError("Python int too large to convert to SQLite INTEGER")
            return real(conn, checkpoint, outcome, *args, **kwargs)

        with patch.object(detail_scan, "_save_outcome", save):
            summary = self.scan()
        self.assertEqual((summary.accounts[0].baseline_status, self.finished(account)), ("done", 1))
        self.assertEqual(self.folders(account), {"f0": "done", "f1": "split", "f2": "done", "a": "done", "b": "split",
                                                 "c": "done", "deep": "done"})

    def test_the_night_note_says_which_folder_was_left_out(self):
        self.accounts(1, 4)
        with self.break_folders(OverflowError("너무 큰 수"), "f2"):
            self.scan()
        status, note = self.journal()["proj0"]
        self.assertEqual((status, note.split("|")[0]), ("done", run_accounts.NOTE_CHECKPOINT))
        self.assertIn("f2", note)
        self.assertIn("OverflowError", note)

    def test_a_name_list_that_cannot_be_written_does_not_stop_the_sizes(self):
        """이름 목록은 덤이다 - 디스크가 차 그 조각을 못 닫고 못 지워도 크기는 잰다."""

        account = self.accounts(1)[0]
        account.search_indexing = True
        config_module.save_config(self.data_dir, self.config)
        full = OSError(errno.ENOSPC, "No space left on device")
        with patch("smvwp.search_index.Chunk.finish", side_effect=full), \
                patch("smvwp.search_index.Chunk.discard", side_effect=full):
            summary = self.scan()
        self.assertEqual((summary.accounts[0].baseline_status, self.finished(account)), ("done", 1))


# 한글 윈도 · 옛 EUC-KR 터미널에서 만든 이름 - '한글' 의 CP949 바이트 (UTF-8 이 아니다)
OLD_KOREAN = b"\xc7\xd1\xb1\xdb".decode("utf-8", "surrogateescape")


class OddNameTests(World):
    """UTF-8 이 아닌 이름 (`raw_names`) - 예전에는 그런 폴더 하나에서 계정이 섰고 세 밤을 돌려도 바퀴가 안 끝났다."""

    def account(self):
        account = self.accounts(1)[0]
        for folder in (OLD_KOREAN, f"f1/{OLD_KOREAN}/안쪽", f"f2/run_{OLD_KOREAN}"):
            (self.root / "proj0" / folder).mkdir(parents=True)
            (self.root / "proj0" / folder / f"{OLD_KOREAN}.bin").write_bytes(b"x" * 3_000_000)
        return account

    def test_the_account_is_measured_every_night(self):
        account = self.account()
        account.search_indexing = True
        for generation, day in enumerate((21, 22, 23), 1):
            summary = self.scan(datetime(2026, 12, day, 23, 0))
            self.assertEqual((summary.accounts[0].baseline_status, self.finished(account)), ("done", generation))
            self.assertEqual(set(self.folders(account, generation).values()), {"done"})
        with scan_store.session(self.data_dir) as conn:
            sizes = [row["size_kb"] for row in conn.execute(
                "SELECT size_kb FROM baseline_results WHERE account_id = ? AND generation = 3 AND path LIKE ?",
                (account.account_id, "%" + OLD_KOREAN))]
        self.assertEqual(len(sizes), 3)
        self.assertTrue(all(size > 2_000 for size in sizes), sizes)

    def test_what_the_window_reads_can_be_found_on_the_disk(self):
        """화면은 DB 의 이름으로 '아직 있나' 를 본다 - 되돌리지 않으면 있는 파일에 '없어짐' 줄이 그어진다."""

        account = self.account()
        with patch("smvwp.walker._MIN_BLOCKS", 1):
            self.scan()
        with scan_store.session(self.data_dir) as conn:
            files = [row["path"] for row in conn.execute(
                "SELECT path FROM baseline_large_files WHERE account_id = ?", (account.account_id,))]
        odd = [path for path in files if path.endswith(raw_names.stored(OLD_KOREAN) + ".bin")]
        self.assertEqual(len(odd), 3, files)
        self.assertEqual([path_check.look(path).state for path in odd], [path_check.PRESENT] * 3)
        for path in odd:
            path.encode("utf-8")        # 화면 · 보고서 · JSON 에 그대로 쓸 수 있다

    def test_there_and_back(self):
        odd = f"/user/{OLD_KOREAN}/정상"
        self.assertEqual(raw_names.real(raw_names.stored(odd)), odd)
        for plain in ("/user/project", "/user/한글/폴더"):
            self.assertIs(raw_names.stored(plain), plain)
            self.assertIs(raw_names.real(plain), plain)
        raw_names.stored("짝 없는 \ud800").encode("utf-8")

    def test_a_real_name_with_such_a_letter_is_left_alone(self):
        """진짜로 사용자 정의 영역의 글자를 쓴 이름 (아이콘 글꼴) - 있는 폴더가 없는 것이 되지 않는다."""

        folder = self.root / "icon_\uef90"
        folder.mkdir()
        self.assertEqual(raw_names.real(str(folder)), str(folder))


class Item:
    """계정 흉내 - 갈래가 보는 것만."""

    def __init__(self, name: str):
        self.account_id = self.name = name
        self.path = f"/{name}/x"


class LaneTests(unittest.TestCase):
    """갈래들 (`_run_lanes`) - 무엇이 어떻게 돌아오든 계정을 잃지 않고, 시간창이 끝나면 끝난다."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name)
        self.started = []
        for name, value in (("LANE_POLL_SECONDS", 0.01), ("DEATH_WAITS", (0.0, 0.0, 0.0))):
            patcher = patch.object(nightly_scan, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def outcome(self, name: str, status: str = "done", **kwargs):
        return nightly_scan.AccountOutcome(name, name, status, 1, **kwargs)

    def run_lanes(self, names: str, answers: dict, lanes: int = 2, stop=lambda: False, deadline=lambda: False, **kwargs):
        """`answers[이름]` 은 잴 때마다 하나씩 - 결과, 예외, 또는 "답 없음" (끝내 안 돌아옴)."""

        outcomes = []

        def launch(_lane, _turn, item):
            self.started.append(item.name)
            left = answers.get(item.name)
            answer = left.pop(0) if left else self.outcome(item.name)
            if isinstance(answer, tuple):       # 띄우지도 못했다
                raise answer[0]
            future = concurrent.futures.Future()
            future.set_running_or_notify_cancel()
            if isinstance(answer, Exception):
                future.set_exception(answer)
            elif answer != "답 없음":
                future.set_result(answer)
            return future

        status = nightly_scan._run_lanes(self.data_dir, [Item(name) for name in names.split()], lanes, 3, launch,
                                         stop, deadline, outcomes, **kwargs)
        return status, {outcome.account_name: outcome.baseline_status for outcome in outcomes}

    def test_an_account_that_came_back_without_being_told_to_stop_is_measured_again(self):
        """자식이 잠금 파일을 읽다 한 번 삐끗하면 스스로 물러난다 - 예전에는 그 계정이 그 밤에서 빠졌다."""

        for answer in (None, self.outcome("a", nightly_scan.DRAIN_INTERRUPTED)):
            with self.subTest(answer=answer):
                self.started = []
                status, ends = self.run_lanes("a b", {"a": [answer]})
                self.assertEqual((status, ends), (nightly_scan.STATUS_COMPLETED, {"a": "done", "b": "done"}))
                self.assertEqual(self.started, ["a", "b", "a"])

    def test_an_account_that_failed_gets_a_second_chance_after_the_others(self):
        status, ends = self.run_lanes("a b c", {"a": [self.outcome("a", "error")]}, lanes=1)
        self.assertEqual((status, ends), (nightly_scan.STATUS_COMPLETED, {"a": "done", "b": "done", "c": "done"}))
        self.assertEqual(self.started, ["a", "b", "c", "a"])

    def test_an_account_that_fails_again_is_let_go_with_one_result(self):
        failed = self.outcome("a", "error")
        status, ends = self.run_lanes("a b", {"a": [failed, failed]}, lanes=1)
        self.assertEqual((status, ends), (nightly_scan.STATUS_COMPLETED, {"a": "error", "b": "done"}))
        self.assertEqual(self.started, ["a", "b", "a"])

    def test_a_failed_account_keeps_its_result_when_the_window_closes_first(self):
        over = []

        def closing():
            return len(self.started) >= 1 and bool(over)

        failed = self.outcome("a", "error")
        real = nightly_scan.lane_queue.LaneQueue.put_back

        def put_back(queue, *args, **kwargs):
            over.append(1)
            return real(queue, *args, **kwargs)

        with patch.object(nightly_scan.lane_queue.LaneQueue, "put_back", put_back):
            status, ends = self.run_lanes("a", {"a": [failed]}, deadline=closing)
        self.assertEqual((status, ends), (nightly_scan.STATUS_COMPLETED, {"a": "error"}))

    def test_a_short_shortage_does_not_cost_the_night(self):
        """메모리가 모자라 프로세스를 못 띄우는 몇 분 - 예전에는 두 번 못 띄우면 그 계정을 놓아, 계정 백 개도 1분이면
        '차례 전에 끝남' 이 됐다."""

        short = (OSError(errno.ENOMEM, "Cannot allocate memory"),)
        status, ends = self.run_lanes("a b", {"a": [short, short, short], "b": [short, short]})
        self.assertEqual((status, ends), (nightly_scan.STATUS_COMPLETED, {"a": "done", "b": "done"}))

    def test_waits_grow_between_the_tries(self):
        self.assertEqual(DEATH_WAITS, (0.0, 600.0, 1800.0))

    def test_when_no_lane_ever_starts_the_run_says_so(self):
        """앱 폴더를 갈아 끼우는 중 · 메모리 부족이 오래 감 - 아무것도 못 하고 '끝남' 이 아니라 오류로 끝나야 다시
        띄울 줄 안다 (`revive`)."""

        short = (OSError(errno.ENOMEM, "Cannot allocate memory"),)
        with self.assertRaises(RuntimeError) as caught:
            self.run_lanes("a b", {"a": [short] * 9, "b": [short] * 9})
        self.assertIn("Cannot allocate memory", str(caught.exception))

    def test_long_waits_are_handed_over_when_another_share_is_waiting(self):
        """안 보이는 경로 하나를 15분 · 45분 뒤에 다시 보느라 갈래가 다 놀던 것 - 뒤 몫(백업)이 있으면 넘기고 끝낸다.
        못 끝낸 계정은 그 맨 앞에서 다시 잰다 (2026-12-29 사용자 "장비를 놀게 할 필요 없으니")."""

        unseen = self.outcome("a", nightly_scan.BASELINE_UNAVAILABLE)
        busy = self.outcome("b", "error", busy=True)
        with patch.object(nightly_scan, "LOCK_ROUND_WAITS", (60.0, 300.0)), \
                patch.object(nightly_scan.lock_log, "write") as noted:
            began = time.monotonic()
            _status, ends = self.run_lanes("a b c", {"a": [unseen] * 9, "b": [busy] * 9}, unseen_waits=(0.0, 900.0),
                                           hand_over=True)
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(sorted(self.started), ["a", "a", "b", "c"], "기다릴 것이 없는 '한 번 더' 는 여기서")
        self.assertEqual(ends, {"a": "unavailable", "b": "error", "c": "done"})
        noted.assert_not_called()       # 아직 놓은 것이 아니다 - '빠진 채 남음' 으로 적지 않는다

    def test_no_lane_started_is_left_to_the_next_share(self):
        short = (OSError(errno.ENOMEM, "Cannot allocate memory"),)
        with patch.object(nightly_scan, "DEATH_WAITS", (0.0, 600.0)):
            self.assertEqual(self.run_lanes("a", {"a": [short] * 9}, hand_over=True), (nightly_scan.STATUS_PAUSED, {}))

    def test_a_lane_that_never_answers_does_not_hold_the_run_past_the_window(self):
        """파일서버 하나가 답이 없어 갈래가 안 돌아온다. 예전에는 시간창이 끝나도 끝없이 기다렸고, 잠금도 쥔 채라 다음
        밤도 그다음 밤도 시작하지 못했다."""

        for grace, kwargs in (("LANE_GRACE_SECONDS", {"deadline": lambda: "b" in self.started}),
                              ("STOP_GRACE_SECONDS", {"stop": lambda: "b" in self.started})):
            with self.subTest(grace=grace):
                self.started = []
                let_go = []
                box = {}
                with patch.object(nightly_scan, "LANE_GRACE_SECONDS", 60.0, create=True), \
                        patch.object(nightly_scan, "STOP_GRACE_SECONDS", 60.0, create=True), \
                        patch.object(nightly_scan, grace, 0.2, create=True):
                    thread = threading.Thread(daemon=True, target=lambda: box.update(zip(
                        ("status", "ends"), self.run_lanes("a b", {"a": ["답 없음"]}, abandon=lambda lane, account:
                                                           let_go.append((lane, account.name)), **kwargs))))
                    thread.start()
                    thread.join(10)
                    self.assertFalse(thread.is_alive(), "아직 기다린다")
                self.assertEqual(box["ends"], {"a": nightly_scan.DRAIN_INTERRUPTED, "b": "done"})
                self.assertEqual(let_go, [(0, "a")])
                self.assertIn(box["status"], (nightly_scan.STATUS_PAUSED, nightly_scan.STATUS_STOPPED))

    def test_a_slow_lane_is_waited_for_when_nothing_is_closing(self):
        """밤 한가운데 오래 걸리는 계정은 그냥 기다린다 - 놓는 것은 시간창이 끝난 뒤뿐이다."""

        answer = concurrent.futures.Future()
        answer.set_running_or_notify_cancel()
        threading.Timer(0.5, lambda: answer.set_result(self.outcome("a"))).start()
        outcomes = []
        with patch.object(nightly_scan, "LANE_GRACE_SECONDS", 0.05, create=True), \
                patch.object(nightly_scan, "STOP_GRACE_SECONDS", 0.05, create=True):
            status = nightly_scan._run_lanes(self.data_dir, [Item("a")], 1, 1, lambda *_args: answer, lambda: False,
                                             lambda: False, outcomes)
        self.assertEqual((status, outcomes[0].baseline_status), (nightly_scan.STATUS_COMPLETED, "done"))


class SerialTests(World):
    """하나씩 돌 때도 같은 약속."""

    def test_an_account_that_failed_gets_a_second_chance_after_the_others(self):
        accounts = self.accounts(3, 1)
        first = accounts[0].account_id
        order = []
        real = nightly_scan._process_baseline

        def measure(conn, data_dir, account, *args):
            order.append(account.name)
            if order.count("proj0") == 1 and account.account_id == first:
                raise ValueError("이번 한 번")
            return real(conn, data_dir, account, *args)

        with patch.object(nightly_scan, "_process_baseline", measure):
            summary = self.scan()
        self.assertEqual(order, ["proj0", "proj1", "proj2", "proj0"])
        self.assertEqual({outcome.account_name: outcome.baseline_status for outcome in summary.accounts},
                         {"proj0": "done", "proj1": "done", "proj2": "done"})
        self.assertEqual(self.journal()["proj0"], ("done", ""))

    def test_a_broken_connection_does_not_take_the_accounts_behind_it(self):
        """NFS 핸들이 끊긴 연결은 다시는 안 된다 - 계정마다 새로 연다 (갈래로 돌 때처럼)."""

        self.accounts(3, 1)
        real = nightly_scan._process_baseline

        def measure(conn, data_dir, account, *args):
            if account.name == "proj0":
                conn.close()
            return real(conn, data_dir, account, *args)

        with patch.object(nightly_scan, "_process_baseline", measure):
            summary = self.scan()
        ends = {outcome.account_name: outcome.baseline_status for outcome in summary.accounts}
        self.assertEqual((ends["proj1"], ends["proj2"]), ("done", "done"))


def plain_nights():
    """잇달아 쓸 평일 밤들 - 공휴일도 주말도 아닌 (주말은 한 구간이라 한 번 끝낸 계정을 다시 안 잰다)."""

    for week in range(4):
        for day in range(4):
            yield datetime(2026, 11, 2 + 7 * week + day, 23, 0)


class ExtrasTests(World):
    """덤 - 부하 기록 · 진행 판 · 안전장치 재기 · 끝난 뒤의 요약들. 하나가 고장 나도 계정은 잰다."""

    THREAD = RuntimeError("can't start new thread")
    BROKEN = OSError(errno.EIO, "Input/output error")

    def test_nothing_on_the_side_keeps_an_account_from_being_measured(self):
        """예전에는 이 가운데 하나만 예외를 내도 계정을 하나도 못 재고 그 밤이 끝났다."""

        self.config.settings.night_load_guard = True
        account = self.accounts(1, 1)[0]
        cases = (
            ("smvwp.scan_now.Board.begin", self.THREAD), ("smvwp.scan_now.Board.end", self.BROKEN),
            ("smvwp.nightly_scan._new_recorder", self.BROKEN), ("smvwp.loadstat.Recorder.baseline", self.BROKEN),
            ("smvwp.loadstat.Recorder.start", self.THREAD), ("smvwp.loadstat.Recorder.stop", self.BROKEN),
            ("smvwp.nightly_scan._new_guard_meter", self.BROKEN), ("smvwp.loadguard.GuardLoop.baseline", self.BROKEN),
            ("smvwp.loadguard.GuardLoop.start", self.THREAD), ("smvwp.loadguard.GuardLoop.stop", self.BROKEN),
            ("smvwp.loadguard.LoadGuard.close", self.BROKEN), ("smvwp.nightly_scan._ViewKeeper.start", self.THREAD),
            ("smvwp.nightly_scan._LockKeeper.start", self.THREAD),
        )
        for generation, (moment, (target, error)) in enumerate(zip(plain_nights(), cases), 1):
            with self.subTest(target=target), patch(target, side_effect=error):
                summary = self.scan(moment)
                self.assertEqual((summary.status, self.finished(account)), ("completed", generation))
                run = self.last_run()
                self.assertEqual((run["status"], run["end_note"]), ("completed", None))
                self.assertFalse(scan_lock.lock_file(self.data_dir).exists(), "잠금을 풀었다")

    def test_one_broken_part_after_the_scan_does_not_cost_the_others(self):
        """요약 하나를 못 쓴 것으로 보고서까지 안 나오지 않는다."""

        self.accounts(1, 1)
        parts = ("_notify_growth", "_prune_orphan_search_indexes", "_save_summaries", "_advance_pass", "_save_health",
                 "_generate_reports")
        for moment, broken in zip(plain_nights(), parts):
            with self.subTest(broken=broken), contextlib.ExitStack() as stack:
                done = []
                for name in parts:
                    effect = self.BROKEN if name == broken else (lambda *_args, name=name: done.append(name))
                    stack.enter_context(patch.object(nightly_scan, name, side_effect=effect))
                summary = self.scan(moment)
                self.assertEqual(summary.status, "completed")
                self.assertEqual(done, [name for name in parts if name != broken])


class LockFileTests(World):
    """잠금 · 멈춤 파일 - NFS 가 한 번 삐끗한 것으로 밤이 끝나지 않는다."""

    STALE = OSError(errno.ESTALE, "Stale file handle")

    def one_bad_read(self, name: str, times: int = 1, skip: int = 0):
        """`name` 파일을 볼 때 `times` 번 삐끗한다 (`skip` 번은 멀쩡히)."""

        left = [skip, times]

        def fails(path) -> bool:
            if Path(path).name != name:
                return False
            if left[0] > 0:
                left[0] -= 1
                return False
            left[1] -= 1
            return left[1] >= 0

        real_read, real_stat = Path.read_text, os.stat
        stack = contextlib.ExitStack()

        def read(path, *args, **kwargs):
            if fails(path):
                raise self.STALE
            return real_read(path, *args, **kwargs)

        def stated(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and fails(path):
                raise self.STALE
            return real_stat(path, *args, **kwargs)

        stack.enter_context(patch.object(Path, "read_text", read))
        stack.enter_context(patch("os.stat", stated))
        stack.enter_context(patch.object(Path, "stat", lambda path, **kwargs: stated(path, **kwargs)))
        stack.enter_context(patch.object(Path, "exists", lambda path: self.exists(stated, path)))
        return stack

    @staticmethod
    def exists(stated, path) -> bool:
        """`Path.exists` 처럼 - 없음(ENOENT)만 '없다' 이고 나머지 오류는 그대로 난다."""

        try:
            stated(path)
        except FileNotFoundError:
            return False
        return True

    def test_a_stop_file_that_cannot_be_read_is_not_a_stop(self):
        scan_lock.request_stop(self.data_dir, "r1")
        with self.one_bad_read("nightly_scan_stop.json"):
            self.assertFalse(scan_lock.is_stop_requested(self.data_dir, "r1"))
            self.assertTrue(scan_lock.is_stop_requested(self.data_dir, "r1"), "다음에 물으면 듣는다")
        for odd in ("[]", "null", "{", '"글"'):
            scan_lock.stop_request_file(self.data_dir).write_text(odd, encoding="utf-8")
            with self.subTest(odd=odd):
                self.assertFalse(scan_lock.is_stop_requested(self.data_dir, "r1"))

    def test_the_run_goes_on_over_a_stop_file_it_cannot_read(self):
        self.accounts(2, 2)
        for times in (1, 40):
            with self.subTest(times=times), self.one_bad_read("nightly_scan_stop.json", times=times):
                summary = self.scan(NIGHT if times == 1 else NEXT_NIGHT)
                self.assertEqual([outcome.baseline_status for outcome in summary.accounts], ["done", "done"])

    def test_a_lock_that_cannot_be_read_at_once_is_not_no_lock(self):
        run_id = scan_lock.acquire_lock(self.data_dir, "cron")
        with self.one_bad_read("nightly_scan.lock"):
            scan_lock.read_lock(self.data_dir)              # 예외를 내지 않는다
        self.assertEqual(scan_lock.read_lock(self.data_dir).run_id, run_id)
        with self.one_bad_read("nightly_scan.lock", times=99):
            self.assertFalse(scan_lock.is_gone(self.data_dir), "못 읽은 것이지 없어진 것이 아니다")
        self.assertFalse(scan_lock.is_gone(self.data_dir))
        scan_lock.release_lock(self.data_dir, run_id)
        self.assertTrue(scan_lock.is_gone(self.data_dir))

    def test_the_end_of_the_run_survives_a_lock_that_cannot_be_removed(self):
        """잠금을 못 지운 것으로 요약 · 보고서를 잃지 않는다 - 프로세스가 끝나면 낡은 잠금이 된다."""

        self.accounts(1, 1)
        done = []
        real = Path.unlink

        def unlink(path, *args, **kwargs):
            if path.name == "nightly_scan.lock":
                raise self.STALE
            return real(path, *args, **kwargs)

        with patch.object(Path, "unlink", unlink), \
                patch.object(nightly_scan, "_generate_reports", lambda *_args: done.append(1)):
            summary = self.scan()
        self.assertEqual((summary.status, done), ("completed", [1]))

    def test_a_reused_process_number_does_not_keep_the_lock_forever(self):
        """장비가 꺼졌다 켜진 뒤 - 남은 잠금의 번호를 다른 프로그램이 쓰고 있다. 예전에는 그 프로그램이 끝날 때까지
        밤마다 '이미 실행 중' 이었다."""

        account = self.accounts(1, 1)[0]
        scan_lock.acquire_lock(self.data_dir, "cron")
        lock = scan_lock.lock_file(self.data_dir)
        with patch.object(scan_lock, "_pid_alive", return_value=True):
            self.assertTrue(scan_lock.is_locked(self.data_dir), "방금 갱신됐다 - 살아 있다")
            with self.assertRaises(scan_lock.LockBusyError):
                scan_lock.acquire_lock(self.data_dir, "cron")
            old = time.time() - 40 * 60
            os.utime(lock, (old, old))
            self.assertFalse(scan_lock.is_locked(self.data_dir))
            summary = self.scan()
        self.assertEqual((summary.started, self.finished(account)), (True, 1))

    def test_a_file_server_whose_clock_is_behind_is_not_a_dead_lock(self):
        """잠금 파일의 시각은 파일서버가 적는다 - 그 시계가 한 시간 늦어도 살아 있는 잠금을 가져가지 않는다."""

        scan_lock.acquire_lock(self.data_dir, "cron")
        behind = 3600.0
        real = time.time
        with patch.object(scan_lock, "_pid_alive", return_value=True), \
                patch.object(scan_lock.time, "time", lambda: real() + behind):
            self.assertTrue(scan_lock.is_locked(self.data_dir))

    def test_a_lock_that_could_not_be_written_is_not_left_behind(self):
        """디스크가 꽉 찬 순간 - 빈 잠금 파일이 남으면 10분 동안 아무도 시작하지 못한다."""

        with patch("json.dump", side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                self.assertRaises(OSError):
            scan_lock.acquire_lock(self.data_dir, "cron")
        self.assertFalse(scan_lock.lock_file(self.data_dir).exists())
        scan_lock.acquire_lock(self.data_dir, "cron")

    def test_a_short_trouble_when_the_night_begins_is_waited_out(self):
        """22시 정각에 파일서버가 삐끗하면 - 예전에는 예외로 그 밤이 통째로 없었다."""

        account = self.accounts(1, 1)[0]
        real = scan_lock.acquire_lock
        with patch.object(scan_lock, "acquire_lock", raising(3, real, self.STALE)):
            summary = self.scan(lock_wait_seconds=5, lock_poll_seconds=0.01)
        self.assertEqual((summary.started, self.finished(account)), (True, 1))
        with patch.object(scan_lock, "acquire_lock", side_effect=self.STALE), self.assertRaises(OSError):
            self.scan(NEXT_NIGHT, lock_wait_seconds=0.05, lock_poll_seconds=0.01)

    def test_a_lane_that_cannot_read_the_lock_once_carries_on(self):
        """자식 갈래가 잠금을 읽다 한 번 삐끗한 것은 잃은 것이 아니다."""

        account = self.accounts(1, 4)[0]
        run_id = scan_lock.acquire_lock(self.data_dir, "cron")
        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, run_id, "cron")
        job = nightly_scan._LaneJob(data_dir=str(self.data_dir), account=account, settings=self.config.settings,
                                    run_id=run_id, deadline_at=None, parent_pid=os.getppid())
        real, calls = scan_lock.read_lock, []

        def read_lock(folder):
            calls.append(1)
            return None if len(calls) == 4 else real(folder)

        with patch.object(scan_lock, "read_lock", read_lock), patch.object(nightly_scan, "_child_logging"), \
                patch.object(nightly_scan, "CHILD_LOCK_CHECK_SECONDS", 0.0):
            outcome = nightly_scan._run_lane_job(job)
        self.assertEqual(outcome.baseline_status, "done")
        self.assertGreater(len(calls), 4)
        with patch.object(nightly_scan, "_child_logging"), patch.object(nightly_scan, "CHILD_LOCK_CHECK_SECONDS", 0.0):
            scan_lock.release_lock(self.data_dir, run_id)
            self.assertIsNone(nightly_scan._run_lane_job(job), "정말 없어졌으면 멈춘다")


class WalkTests(World):
    """걷기 (`walker`) - 이상한 폴더 하나로 위 폴더를 잃지 않고, 답 없는 폴더 하나에 붙들리지 않는다."""

    def setUp(self):
        super().setUp()
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_PYTHON
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        for name, value in (("STUCK_SECONDS", 0.3), ("WATCH_SECONDS", 0.05), ("STOP_CHECK_SECONDS", 0.05)):
            patcher = patch.object(walker, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def dead(self, *names):
        """그 이름의 폴더를 읽으려 하면 답이 없다 - 끊긴 파일서버의 마운트처럼."""

        real = os.scandir

        def scandir(path="."):
            if os.path.basename(str(path)) in names:
                self.gate.wait(60)
            return real(path)

        return patch.object(os, "scandir", scandir)

    def within(self, seconds: float, call):
        box = {}
        thread = threading.Thread(daemon=True, target=lambda: box.update(result=call()))
        thread.start()
        thread.join(seconds)
        self.assertFalse(thread.is_alive(), f"{seconds}초가 지나도 안 돌아온다")
        return box["result"]

    def row(self, account, name: str, generation: int = 1):
        with scan_store.session(self.data_dir) as conn:
            for row in conn.execute("SELECT * FROM scan_checkpoints WHERE account_id = ? AND generation = ?",
                                    (account.account_id, generation)):
                if os.path.basename(row["path"]) == name:
                    return dict(row)

    def test_one_odd_folder_does_not_lose_the_folder_above(self):
        """예상 못한 오류가 걷던 스레드를 죽여, 그 위 폴더가 통째로 '알 수 없는 오류' 였다."""

        account = self.accounts(1, 3)[0]
        for name in ("odd", "good"):
            (self.root / "proj0" / "f1" / name).mkdir()
        (self.root / "proj0" / "f1" / "good" / "b.bin").write_bytes(b"x" * 900_000)
        real = walker.ParallelWalker._scan_one

        def scan_one(walk, node, index=0):
            if node.path.endswith("odd"):
                raise ValueError("이상한 것")
            return real(walk, node, index)

        for generation, (moment, threads) in enumerate(zip(plain_nights(), (1, 4)), 1):
            self.config.settings.checkpoint_workers = threads
            with self.subTest(threads=threads), patch.object(walker.ParallelWalker, "_scan_one", scan_one):
                self.scan(moment)
                self.assertEqual(self.finished(account), generation)
                row = self.row(account, "f1", generation)
                self.assertEqual(row["status"], "done")
                self.assertGreater(row["size_kb"], 800)
                self.assertIn("odd", row["error_message"] or "", "어느 폴더를 못 읽었는지")

    def test_the_side_lists_do_not_cost_a_folder(self):
        """폴더 기억 · 검증 규칙 · 이름 목록이 이상해도 그 폴더는 읽는다."""

        folder = self.root / "side"
        (folder / "a").mkdir(parents=True)
        (folder / "a" / "x.log").write_bytes(b"x" * 9000)

        class Broken:
            def __getattr__(self, name):
                def fail(*_args, **_kwargs):
                    raise ValueError(name)
                return fail

            def __bool__(self):
                return True

        class Verify(Broken):
            def wanted(self, _name):
                return True

        for part in ({"memo": Broken()}, {"names": Broken()}, {"verify": Verify()}):
            with self.subTest(part=list(part)[0]):
                outcome = walker.walk_tree(str(folder), workers=2, **part)
                self.assertTrue(outcome.completed)
                self.assertEqual((outcome.file_count, outcome.unreadable), (1, 0))

    def test_running_out_of_memory_is_not_the_folders_fault(self):
        """메모리가 모자란 것은 그 폴더를 '못 읽음' 으로 적을 일이 아니다 - 그 체크포인트를 나중에 다시."""

        (self.root / "m" / "a").mkdir(parents=True)
        with patch.object(walker.ParallelWalker, "_scan_one", side_effect=MemoryError()), \
                self.assertRaises(MemoryError):
            self.within(20, lambda: self.catch(lambda: walker.walk_tree(str(self.root / "m"), workers=3)))
            raise self.caught

    def catch(self, call):
        try:
            return call()
        except BaseException as exc:
            self.caught = exc

    def test_fewer_threads_than_asked_still_walk(self):
        """스레드를 못 띄우면(`ulimit -u`) 띄운 만큼으로 - 하나도 못 띄우면 이 스레드가 걷는다."""

        folder = self.root / "few"
        for name in "abc":
            (folder / name).mkdir(parents=True)
            (folder / name / "x.bin").write_bytes(b"x" * 9000)
        real = threading.Thread.start
        for allowed in (0, 1, 3):
            left = [allowed]

            def start(thread):
                if thread.name.startswith("smvwp-walk"):
                    if left[0] <= 0:
                        raise RuntimeError("can't start new thread")
                    left[0] -= 1
                return real(thread)

            with self.subTest(allowed=allowed), patch.object(threading.Thread, "start", start):
                outcome = walker.walk_tree(str(folder), workers=8)
                self.assertTrue(outcome.completed)
                self.assertEqual(outcome.file_count, 3)

    def test_a_folder_that_never_answers_is_left_out_and_the_pass_ends(self):
        """예전에는 폴더 예산(15분)이 지나도 돌아오지 않았다 - 그 계정은 밤마다 같은 자리에서 밤을 다 썼다."""

        self.config.settings.detail_task_timeout_seconds = 1
        account = self.accounts(1, 4)[0]
        for threads, generation, moment in ((1, 1, NIGHT), (4, 2, NEXT_NIGHT)):
            self.config.settings.checkpoint_workers = threads
            with self.subTest(threads=threads), self.dead("f1"), \
                    patch.object(detail_scan, "LISTING_SECONDS", 0.3, create=True):
                self.within(30, lambda: self.scan(moment))
                self.assertEqual(self.finished(account), generation)
                self.assertEqual(self.folders(account, generation),
                                 {"f0": "done", "f1": "error", "f2": "done", "f3": "done"})
                self.assertIn("답", self.row(account, "f1", generation)["error_message"])

    def test_only_the_dead_part_of_a_folder_is_lost(self):
        self.config.settings.detail_task_timeout_seconds = 1
        account = self.accounts(1, 2)[0]
        for name in ("a", "b", "dead"):
            (self.root / "proj0" / "f1" / name).mkdir()
            (self.root / "proj0" / "f1" / name / "x.bin").write_bytes(b"x" * 9000)
        with self.dead("dead"), patch.object(detail_scan, "LISTING_SECONDS", 0.3, create=True):
            self.within(30, self.scan)
        self.assertEqual(self.finished(account), 1)
        self.assertEqual(self.folders(account), {"f0": "done", "f1": "split", "dead": "error"})
        with scan_store.session(self.data_dir) as conn:
            sizes = {os.path.basename(row["path"]) for row in conn.execute(
                "SELECT path FROM baseline_results WHERE account_id = ?", (account.account_id,))}
        self.assertLessEqual({"f0", "a", "b"}, sizes)

    def test_a_walk_that_hangs_still_hears_the_stop(self):
        folder = self.root / "hang"
        for name in ("f1", "f2"):
            (folder / name).mkdir(parents=True)
        with self.dead("f1"):
            outcome = self.within(20, lambda: walker.walk_tree(str(folder), workers=2, timeout_seconds=900,
                                                               should_stop=lambda: True))
        self.assertTrue(outcome.stopped)
        self.assertFalse(outcome.completed)

    def test_an_answer_that_comes_too_late_changes_nothing(self):
        folder = self.root / "late"
        (folder / "f1").mkdir(parents=True)
        (folder / "f1" / "x.bin").write_bytes(b"x" * 9000)
        written = []

        class Names:
            def write(self, lines):
                written.append(lines)

        walk = walker.ParallelWalker(str(folder), workers=2, timeout_seconds=0.2, names=Names())
        with self.dead("f1"):
            outcome = self.within(20, walk.run)
            before = (len(walk._kept), walk._root_node.blocks, len(written))
            self.gate.set()
            for thread in threading.enumerate():
                if thread.name.startswith("smvwp-walk"):
                    thread.join(10)
        self.assertEqual((len(walk._kept), walk._root_node.blocks, len(written)), before)
        self.assertFalse(outcome.completed)
        self.assertTrue(outcome.stuck)

    def test_a_big_folder_being_read_is_not_a_dead_one(self):
        """파일 수십만인 폴더 하나를 읽느라 예산이 지난 것은 답이 없는 것이 아니다 - 읽던 폴더는 마저 읽는다."""

        folder = self.root / "big"
        folder.mkdir()
        for number in range(1100):
            (folder / f"{number}.txt").touch()
        real = os.scandir

        class Slow:
            def __init__(self, path):
                self.inner = real(path)

            def __enter__(self):
                self.inner.__enter__()
                return self

            def __exit__(self, *exc):
                return self.inner.__exit__(*exc)

            def __iter__(self):
                for count, entry in enumerate(self.inner, 1):
                    if count % 100 == 0:
                        time.sleep(0.15)         # 다 읽는 데 1.6초 - 예산 0.1초 + 붙들림 1초보다 길다
                    yield entry

        with patch.object(os, "scandir", Slow), patch.object(walker, "STUCK_SECONDS", 1.0):
            outcome = self.within(30, lambda: walker.walk_tree(str(folder), workers=2, timeout_seconds=0.1))
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.file_count, 1100)


class SilentVolumeTests(World):
    """볼륨 하나가 답이 없다 (hard 마운트의 끊긴 파일서버) - 나머지 계정은 평소처럼 돈다."""

    def setUp(self):
        super().setUp()
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        self.addCleanup(paths.forget_silent) if hasattr(paths, "forget_silent") else None
        for target, name, value in ((paths, "RESOLVE_SECONDS", 0.2), (paths, "RESOLVE_TOTAL_SECONDS", 0.5),
                                    (paths, "RESOLVE_QUICK_SECONDS", 0.05), (paths, "FOLLOWS_LINKS", True),
                                    (nightly_scan, "ACCOUNT_ANSWER_SECONDS", 0.3),
                                    (nightly_scan, "LANE_POLL_SECONDS", 0.05)):
            patcher = patch.object(target, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.config.settings.scan_in_processes = False      # 갈래가 여럿일 때도 이 프로세스 안에서 (바꿔 끼운 것이 듣게)

    @contextlib.contextmanager
    def silent(self, *names):
        """경로에 그 이름이 든 것은 무엇을 물어도 답이 없다."""

        def hangs(real):
            def call(path=".", *args, **kwargs):
                if any(name in str(path) for name in names):
                    self.gate.wait(60)
                return real(path, *args, **kwargs)
            return call

        with patch.object(os.path, "realpath", hangs(os.path.realpath)), \
                patch.object(os, "scandir", hangs(os.scandir)), \
                patch.object(Path, "resolve", hangs(Path.resolve)):
            yield

    def within(self, seconds: float, call):
        box = {}
        thread = threading.Thread(daemon=True, target=lambda: box.update(result=call()))
        thread.start()
        thread.join(seconds)
        self.assertFalse(thread.is_alive(), f"{seconds}초가 지나도 안 돌아온다")
        return box["result"]

    def test_the_other_accounts_run(self):
        """예전에는 시작할 때 볼륨을 나누느라 그 경로를 묻다 부모가 멎어, 아무 계정도 시작하지 못했다."""

        accounts = self.accounts(3, 1)
        mounts = [("srv:/v", "/x", "nfs")]
        with self.silent("proj1"), patch.object(paths, "_mount_entries", lambda source=None: mounts):
            summary = self.within(30, self.scan)
        self.assertEqual([self.finished(account) for account in accounts], [1, 0, 1])
        ends = {outcome.account_name: outcome.baseline_status for outcome in summary.accounts}
        self.assertEqual(ends, {"proj0": "done", "proj1": "unavailable", "proj2": "done"})
        with scan_store.session(self.data_dir) as conn:
            state = scan_store.get_account_state(conn, accounts[1].account_id)
        self.assertIn("답하지 않", state.unavailable_detail)

    def test_a_long_list_is_not_a_silent_one(self):
        """계정 바로 아래에 파일이 수십만 개면 목록을 다 읽는 데 몇 분이 걸린다 - 답은 하고 있다."""

        account = self.accounts(1, 2)[0]

        def slow(path):
            time.sleep(3 * nightly_scan.ACCOUNT_ANSWER_SECONDS)
            return detail_scan.list_immediate_subdirs(path)

        summary = self.within(30, lambda: self.scan(top_level_lister=slow))
        self.assertEqual([outcome.baseline_status for outcome in summary.accounts], ["done"])
        self.assertEqual(self.finished(account), 1)

    def test_the_command_does_not_wait_for_a_lane_it_left_behind(self):
        """놓고 온 갈래가 있으면 파이썬은 끝날 때 그것을 끝없이 기다린다 - 기록을 닫았으니 바로 나간다."""

        for stuck in (True, False):
            with self.subTest(stuck=stuck):
                outcome = nightly_scan.AccountOutcome("a", "proj0", "interrupted", None, stuck=stuck)
                summary = nightly_scan.RunSummary(started=True, status="paused", accounts=[outcome])
                with patch.object(nightly_scan, "run_nightly_scan", return_value=summary), \
                        patch.object(smvwp_cli, "scan_logging", lambda: None), patch("os._exit") as leave, \
                        patch("logging.shutdown"), contextlib.redirect_stdout(io.StringIO()):
                    code = smvwp_cli.main(["scan", "--data-dir", str(self.data_dir)])
                self.assertEqual(code, 0)
                self.assertEqual(leave.mock_calls, [call(0)] if stuck else [])

    def test_the_settings_can_be_read(self):
        """설정은 창 · 수집 · 스캔이 모두 읽는다 - 여기서 멎으면 창도 안 열리고 15분마다 수집이 하나씩 쌓인다."""

        self.accounts(3, 1)
        with self.silent("proj1"):
            config = self.within(20, lambda: config_module.load_config(self.data_dir))
        self.assertEqual(len(config.accounts), 3)

    def test_the_read_only_rule_still_holds_by_name(self):
        """답을 못 들었다고 '계정 안에는 쓰지 않는다' 를 건너뛰지 않는다 - 글자로라도 본다."""

        outer = self.root.resolve() / "proj9"
        inner = outer / "data"
        inner.mkdir(parents=True)
        real = Path.resolve
        for data_dir, account in ((inner, outer), (outer, inner)):
            def resolve(path, *args, account=account, **kwargs):
                if str(path) == str(account):
                    self.gate.wait(60)
                return real(path, *args, **kwargs)

            with self.subTest(data_dir=data_dir.name), patch.object(Path, "resolve", resolve), \
                    self.assertRaises(paths.DataDirError):
                paths.assert_not_inside_monitored_paths(data_dir, [str(account)])

    def test_many_silent_accounts_cost_little(self):
        """그 볼륨에 계정이 백 개라도 - 답 없는 것에 모두 쓰는 시간에 한도가 있고, 한동안 다시 묻지 않는다."""

        many = [f"/dead{number}/proj" for number in range(40)]
        mounts = [("srv:/v", "/x", "nfs")]
        with self.silent("dead"), patch.object(paths, "_mount_entries", lambda source=None: mounts):
            began = time.monotonic()
            keys = [paths.volume_key(Path(path)) for path in many]
            first = time.monotonic() - began
            began = time.monotonic()
            again = [paths.volume_key(Path(path)) for path in many]
            second = time.monotonic() - began
        self.assertEqual(keys, again)
        self.assertEqual(len(set(keys)), 40, "모르면 저마다 다른 볼륨으로 본다")
        self.assertLess(first, 10)
        self.assertLess(second, 0.5)

    def test_accounts_behind_one_dead_mount_are_asked_once(self):
        asked = []
        mounts = [("filer:/vol/dead", "/user/dead", "nfs"), ("/dev/sda", "/", "xfs")]

        def realpath(path, *_args, **_kwargs):
            asked.append(str(path).replace("\\", "/"))
            self.gate.wait(60)

        with patch.object(os.path, "realpath", realpath), \
                patch.object(paths, "_mount_entries", lambda source=None: mounts):
            keys = {paths.volume_key(Path(f"/user/dead/proj{number}")) for number in range(20)}
        self.assertEqual((keys, len(asked)), ({"filer:/vol/dead"}, 1))

    def test_the_data_folder_is_never_guessed(self):
        """데이터 폴더가 NFS 인지는 끝까지 묻는다 - 성급히 '로컬' 이라 하면 WAL 로 열어 DB 가 깨진다."""

        mounts = [("filer:/vol/data", "/nfs", "nfs4"), ("/dev/sda", "/", "xfs")]

        def realpath(_path, *_args, **_kwargs):
            time.sleep(0.6)             # RESOLVE_SECONDS 보다 오래
            return "/nfs/smvwp"

        with patch.object(os.path, "realpath", realpath), \
                patch.object(paths, "_mount_entries", lambda source=None: mounts):
            self.assertEqual(paths.journal_mode_for(Path("/home/me/data")), "DELETE")

    def test_an_account_that_was_not_there_gets_a_second_look(self):
        """22시에 automount 가 늦었거나 파일서버가 넘어가던 계정 - 다른 계정을 다 돈 뒤 한 번 더 본다."""

        accounts = self.accounts(2, 1)
        looked = []
        real = nightly_scan._default_top_level_lister

        def lister(path):
            looked.append(os.path.basename(path))
            return [] if looked == ["proj0"] else real(path)

        real_scandir = os.scandir

        def scandir(path="."):
            if os.path.basename(str(path)) == "proj0" and looked == ["proj0"]:
                raise FileNotFoundError(errno.ENOENT, "No such file or directory")
            return real_scandir(path)

        with patch.object(os, "scandir", scandir):
            summary = self.scan(top_level_lister=lister)
        self.assertEqual(looked, ["proj0", "proj1", "proj0"])
        self.assertEqual([self.finished(account) for account in accounts], [1, 1])
        self.assertEqual(len(summary.accounts), 2)

    def looks_at_a_missing_account(self, trigger: str) -> int:
        accounts = self.accounts(2, 1)
        shutil.rmtree(accounts[1].path)
        looked = []

        def lister(path):
            looked.append(os.path.basename(path))
            return nightly_scan._default_top_level_lister(path)

        summary = self.scan(parallel_accounts=2, top_level_lister=lister, triggered_by=trigger)
        self.assertEqual(sorted((o.account_name, o.baseline_status) for o in summary.accounts),
                         [("proj0", "done"), ("proj1", "unavailable")])
        return looked.count("proj1")

    def test_a_missing_account_is_looked_at_more_through_the_night(self):
        """15분 뒤 · 45분 뒤에도 본다 - 파일서버가 늦게 돌아온다."""

        self.assertEqual(self.looks_at_a_missing_account("cron"), 4)

    def test_but_a_person_does_not_wait_for_it(self):
        self.assertEqual(self.looks_at_a_missing_account("gui"), 2)

    def test_a_volume_that_goes_silent_midway_is_taken_up_again(self):
        """재던 도중 파일서버가 멎었다가 돌아왔다. 그 계정에 갈래를 밤새 묶어 두지 않고, 돌아온 뒤 같은 밤에 마저 잰다."""

        accounts = self.accounts(2, 8)
        silent = threading.Event()
        real, asked = os.scandir, []

        def scandir(path="."):
            if "proj0" in str(path):
                asked.append(str(path))
                if len(asked) == 6:            # 맨 위 목록과 폴더 몇을 읽은 뒤
                    silent.set()
                if silent.is_set():
                    self.gate.wait(60)
            return real(path)

        def comes_back(*_args):
            silent.clear()
            self.gate.set()

        with patch.object(os, "scandir", scandir), patch.object(walker, "STUCK_SECONDS", 0.3), \
                patch.object(walker, "WATCH_SECONDS", 0.05), patch.object(detail_scan, "LISTING_SECONDS", 0.2), \
                patch.object(nightly_scan, "UNSEEN_WAITS", (0.0, 3.0)):
            timer = threading.Timer(6.0, comes_back)
            timer.daemon = True
            timer.start()
            self.addCleanup(timer.cancel)
            summary = self.within(50, lambda: self.scan(parallel_accounts=2))
        self.assertEqual([self.finished(account) for account in accounts], [1, 1])
        self.assertEqual({outcome.baseline_status for outcome in summary.accounts}, {"done"})


if __name__ == "__main__":
    unittest.main()
