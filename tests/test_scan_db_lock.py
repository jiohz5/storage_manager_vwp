"""스캔 DB 가 잠겨도 잰 것을 버리고 계정을 멈추지 않는다.

2026-12-08 실기 코드 (판 V1208.3):

- `E-05M73-DXHK6-QNKAN-OE` 세 번 - '체크포인트 처리 실패', 체크포인트를 끝냈다고 적는 commit
  (`mark_done`) 이 `database is locked` 로 끝났다. 작업자는 그 계정을 그 밤 거기서 멈췄고, 몇 분씩
  잰 것도 버렸다. 볼륨 프로세스 여럿이 같은 NFS 위 DB 에 쓰는 밤에 남이 쓰기 잠금을 30초 넘게 쥐면
  나는 일이다 (`W-E1X23-P0RTF` - 잰 것 넣기가 10초 넘게 쥠).
- `W-E1X23-P9V9X` - '지금 이 경로' (표시 전용) 한 칸을 고치느라 쓰기 잠금을 10초 넘게 쥠. 볼륨이
  여럿이면 그 칸은 마지막 하나만 남아 뜻도 없다.
- `W-SJ5BH-…-OE` 둘 - 사용 기록이 잠겨 못 남김. 손쓸 일이 아니다.
"""

import sqlite3
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import detail_scan, nightly_scan, scan_now, scan_store, usage_log
from tests import support


def _locked():
    return sqlite3.OperationalError("database is locked")


class _Scan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.data_dir = root / "data"
        self.account_path = root / "acct"
        self.account_path.mkdir(parents=True)
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_DU
        self.config.settings.checkpoint_workers = 2
        self.account = config_module.add_account(self.config, "big_account", str(self.account_path),
                                                 data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)
        self.top_dirs = [f"{self.account_path}/dir{n}" for n in range(1, 5)]
        self.slept = []
        sleeper = patch.object(detail_scan, "_sleep", side_effect=self.slept.append)
        sleeper.start()
        self.addCleanup(sleeper.stop)

    def _du(self, command, **kwargs):
        if command[-1] == "true" or "find" in command:
            return support.completed(command)
        return support.completed(command, stdout=f"100\t{command[-1]}\n")

    def run_scan(self):
        with patch("smvwp.detail_scan.subprocess.run", side_effect=self._du):
            return nightly_scan.run_nightly_scan(
                self.data_dir, self.config, triggered_by="cron", bypass_window=True,
                clock=lambda: datetime(2026, 8, 24, 23, 0),
                top_level_lister=lambda path: list(self.top_dirs),
                baseline_warmup_seconds=0.0)

    def statuses(self):
        with scan_store.session(self.data_dir) as conn:
            return sorted(row["status"] for row in conn.execute("SELECT status FROM scan_checkpoints"))


class SaveRetryTests(_Scan):
    def test_a_locked_save_is_tried_again_and_the_account_goes_on(self):
        """잠김 한 번에 그 계정이 그 밤 멈췄다 - 이제 쉬었다 다시 넣고 계속 간다."""

        real = scan_store.mark_done
        failures = [_locked()]

        def flaky(*args, **kwargs):
            if failures:
                raise failures.pop()
            return real(*args, **kwargs)

        with patch.object(scan_store, "mark_done", side_effect=flaky):
            summary = self.run_scan()
        # 실행 전체는 예전에도 'completed' 였다 - 멈춘 것은 그 계정이다.
        outcome = [item for item in summary.accounts if item.account_id == self.account.account_id][0]
        self.assertEqual(outcome.baseline_status, "done")
        self.assertEqual(set(self.statuses()), {scan_store.STATUS_DONE})
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(self.slept, [detail_scan.SAVE_RETRY_WAITS[0]])

    def test_a_retried_save_does_not_count_twice(self):
        """넣는 것은 한 트랜잭션이라 되돌린 뒤 다시 해도 두 번 더해지지 않는다 (사람별 합계는 더하는 값)."""

        outcome = detail_scan.DuTreeOutcome(
            entries=[("/p/x", 100)], root_size_kb=100, completed=True, owners={1000: (100, 7)})
        real = scan_store.mark_done
        failures = [_locked()]

        def flaky(*args, **kwargs):
            if failures:
                raise failures.pop()
            return real(*args, **kwargs)

        with scan_store.session(self.data_dir) as conn:
            scan_store.seed_checkpoints(conn, "a1", scan_store.BASELINE, 1, ["/p/x"])
            checkpoint = scan_store.next_pending(conn, "a1", scan_store.BASELINE, 1)
            with patch.object(detail_scan, "measure_tree", return_value=outcome),                     patch.object(scan_store, "mark_done", side_effect=flaky):
                status = detail_scan.process_one_checkpoint(conn, checkpoint, 60, generation=1)
            totals = scan_store.owner_totals(conn, "a1", 1)
        self.assertEqual(status, scan_store.STATUS_DONE)
        self.assertEqual([(item["size_kb"], item["file_count"]) for item in totals], [(100, 7)])
        self.assertEqual(len(self.slept), 1)

    def test_it_gives_up_after_the_last_wait(self):
        with patch.object(scan_store, "mark_done", side_effect=_locked()):
            with self.assertRaises(sqlite3.OperationalError):
                with scan_store.session(self.data_dir) as conn:
                    detail_scan._write_retrying(conn, "/p/x",
                                                lambda: scan_store.mark_done(conn, 1, size_kb=0))
        self.assertEqual(self.slept, list(detail_scan.SAVE_RETRY_WAITS))

    def test_other_errors_are_not_retried(self):
        def broken():
            raise sqlite3.OperationalError("no such table: x")

        with scan_store.session(self.data_dir) as conn:
            with self.assertRaises(sqlite3.OperationalError):
                detail_scan._write_retrying(conn, "/p/x", broken)
        self.assertEqual(self.slept, [])

    def test_a_retry_leaves_nothing_half_written(self):
        """잠김 전에 넣은 줄은 되돌린다 - 다음 commit 에 함께 실리지 않게."""

        with scan_store.session(self.data_dir) as conn:
            calls = []

            def write():
                calls.append(1)
                conn.execute("CREATE TABLE IF NOT EXISTS probe (n INTEGER)")
                conn.commit()
                conn.execute("INSERT INTO probe VALUES (?)", (len(calls),))
                if len(calls) == 1:
                    raise _locked()
                conn.commit()
                return "ok"

            self.assertEqual(detail_scan._write_retrying(conn, "/p/x", write), "ok")
            rows = [row[0] for row in conn.execute("SELECT n FROM probe")]
        self.assertEqual(rows, [2])


class CurrentTargetTests(_Scan):
    def test_a_locked_current_path_does_not_stop_the_scan(self):
        """'지금 이 경로' 는 표시 전용이다 - 못 적어도 스캔은 간다."""

        self.config.settings.checkpoint_workers = 1
        real = scan_store.set_current_target

        def flaky(conn, run_id, account_id, kind, path):
            if path:
                raise _locked()
            return real(conn, run_id, account_id, kind, path)

        with patch.object(scan_store, "set_current_target", side_effect=flaky):
            summary = self.run_scan()
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(set(self.statuses()), {scan_store.STATUS_DONE})

    def test_with_several_lanes_the_shared_cell_is_left_alone(self):
        """볼륨이 여럿이면 같은 칸을 갈래마다 고쳐 써 마지막 하나만 남는다 - 쓰기 잠금만 더 잡는다."""

        board = scan_now.Board()
        self.addCleanup(board.end)
        with patch.object(scan_now, "BOARD", board):
            self.assertTrue(nightly_scan._one_lane())        # 판이 없다 - 예전대로
            board.begin(self.data_dir, "r", volumes=1)
            self.assertTrue(nightly_scan._one_lane())
            board.update(volumes=3)
            self.assertFalse(nightly_scan._one_lane())
            board.begin(self.data_dir, "r", role=scan_now.ROLE_GROUP, group="vol_a")
            self.assertFalse(nightly_scan._one_lane())

    def test_other_errors_are_said_but_do_not_stop_it_either(self):
        """표시 전용 칸이다 - 무슨 까닭으로 못 적든 계정을 세우지 않는다. 잠김이 아니면 로그에는 남긴다."""

        with scan_store.session(self.data_dir) as conn:
            with patch.object(scan_store, "set_current_target",
                              side_effect=sqlite3.OperationalError("no such table: scan_runs")), \
                    self.assertLogs("smvwp.nightly_scan", "WARNING"):
                nightly_scan._show_target(conn, "r", "a1", "baseline", "/p/x")
            self.assertFalse(conn.in_transaction)


class UsageLogBusyTests(unittest.TestCase):
    def test_a_locked_usage_log_is_not_a_warning(self):
        """사용 기록은 부가 정보 - 잠겨서 못 남긴 것은 손쓸 일이 아니다 (W-SJ5BH)."""

        with patch.object(usage_log, "_insert", side_effect=_locked()), \
                patch.object(usage_log, "RETRY_SECONDS", 0.0), \
                patch.object(time, "sleep"):
            with self.assertLogs("smvwp.usage_log", level="INFO") as logs:
                usage_log._write([(Path("/d"), "t", "u", "h", "a", "")])
        self.assertTrue(logs.records)
        self.assertTrue(all(record.levelname == "INFO" for record in logs.records))

    def test_other_failures_still_warn(self):
        with patch.object(usage_log, "_insert", side_effect=sqlite3.OperationalError("disk I/O error")):
            with self.assertLogs("smvwp.usage_log", level="WARNING") as logs:
                usage_log._write([(Path("/d"), "t", "u", "h", "a", "")])
        self.assertEqual(logs.records[0].levelname, "WARNING")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
