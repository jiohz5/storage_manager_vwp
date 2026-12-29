"""스캔 상태를 읽는 쪽이 스캔 DB 를 오래 쥐지 않는다 (2026-12-29 실기 `W-C4FPQ-CKPFT` · `W-A3AZA-RWCV5`).

NFS 위 DELETE 저널에서는 읽기 잠금을 쥔 동안 남의 commit 이 다 기다린다. 두 곳이 오래 쥐었다:

- 판을 올린 뒤 옛 요약에 없는 칸(뺀 곳의 수 · 한 바퀴 시간)을 채우는 읽기를 묶음 **안에서** 했다.
- 홈(창 · 15분 수집)은 상세 스캔 결과 파일이 멀쩡해도 늘 DB 에서 읽었다 - 스캔이 도는 밤에도.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import dashboard, scan_status, scan_store, scan_view, sqlite_db
from tests import support

GB = 1024 * 1024


class _Case(unittest.TestCase):
    ACCOUNTS = 1

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.config = config_module.load_config(self.data_dir)
        self.config.accounts = [
            config_module.Account(name=f"p{index}", path=f"/p{index}", account_id=f"a{index}")
            for index in range(self.ACCOUNTS)]
        with scan_store.session(self.data_dir) as conn:
            for account in self.config.accounts:
                top = f"{account.path}/task"
                support.scan_pass(conn, account.account_id, 1, [top], {top: support.whole({top: 5 * GB})})

    def forget(self, *names):
        """남긴 요약에서 그 칸을 뺀다 - 그 칸이 없던 판이 남긴 것처럼."""

        scan_status.save_summaries(self.data_dir, self.config)
        with scan_store.session(self.data_dir) as conn:
            for account_id, payload in conn.execute("SELECT account_id, payload FROM scan_summaries").fetchall():
                parts = json.loads(payload)
                for name in names:
                    del parts[name]
                conn.execute("UPDATE scan_summaries SET payload = ? WHERE account_id = ?",
                             (json.dumps(parts), account_id))
            conn.commit()


class FillingOldSummariesTests(_Case):
    def held_while(self, name, *missing):
        """`scan_status.<name>` 이 불릴 때마다 읽기 묶음을 쥐고 있었나."""

        self.forget(*missing)
        held, real = [], getattr(scan_status, name)

        def spy(conn, *args, **kwargs):
            held.append(conn.in_transaction)
            return real(conn, *args, **kwargs)

        with patch.object(scan_status, name, side_effect=spy):
            snapshot = scan_status.get_status_snapshot(self.data_dir, self.config)
        return held, snapshot

    def test_the_read_lock_is_let_go_while_missing_parts_are_filled(self):
        for name, missing in (("_left_facts", ("left_out",)),
                              ("_pass_facts", ("pass_seconds", "pass_rough", "pass_stretches"))):
            with self.subTest(part=name):
                held, snapshot = self.held_while(name, *missing)
                self.assertEqual(held, [False], "채우는 동안 읽기 잠금을 쥐고 있었다")
                self.assertEqual(snapshot.accounts[0].current_measured_kb, 5 * GB)

    def test_a_summary_with_everything_keeps_one_read(self):
        scan_status.save_summaries(self.data_dir, self.config)
        with patch.object(sqlite_db, "paused", side_effect=AssertionError("묶음을 풀었다")):
            scan_status.get_status_snapshot(self.data_dir, self.config)

    def test_the_last_lap_is_read_without_holding_the_lock(self):
        """하다 만 바퀴의 남은 시간을 내려고 지난 바퀴의 폴더 줄을 다 읽는다 - 기억이 없는 수집은 15분마다."""

        with scan_store.session(self.data_dir) as conn:
            scan_store.seed_checkpoints(conn, "a0", scan_store.BASELINE, 2, ["/p0/task", "/p0/more"])
            conn.commit()
        held, snapshot = self.held_while("_last_pass", "left_out")
        self.assertEqual(held, [False])
        self.assertEqual(snapshot.accounts[0].pending_baseline_count, 2)


class BreathTests(_Case):
    ACCOUNTS = 4

    def snapshots(self, seconds_per_account):
        """계정 하나를 읽는 데 그만큼 걸리는 저장소에서 읽기 묶음을 몇 번 잡았나."""

        scan_status.save_summaries(self.data_dir, self.config)
        now = [100.0]
        begun, real = [], sqlite_db._snapshot_begin

        def begin(conn):
            begun.append(now[0])
            return real(conn)

        with patch.object(sqlite_db, "_clock", side_effect=lambda: now[0]), \
                patch.object(sqlite_db, "_snapshot_begin", side_effect=begin):
            snapshot = scan_status.get_status_snapshot(
                self.data_dir, self.config,
                on_account=lambda _index, _total: now.__setitem__(0, now[0] + seconds_per_account))
        self.assertEqual(len(snapshot.accounts), self.ACCOUNTS)
        return len(begun)

    def test_a_quick_status_is_still_one_read(self):
        self.assertEqual(self.snapshots(0.01), 1)

    def test_a_slow_status_lets_others_commit_between_accounts(self):
        self.assertGreaterEqual(self.snapshots(5.0), self.ACCOUNTS)

    def test_another_connection_can_commit_during_a_breath(self):
        with patch("smvwp.paths.journal_mode_for", return_value="DELETE"), \
                tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            def schema(conn):
                conn.execute("CREATE TABLE IF NOT EXISTS t (x)")
                conn.commit()

            reader = sqlite_db.connect(Path(tmp) / "t.db", Path(tmp), schema)
            writer = sqlite_db.connect(Path(tmp) / "t.db", Path(tmp), schema)
            self.addCleanup(reader.close)
            self.addCleanup(writer.close)
            real = sqlite_db._snapshot_end

            def end(conn):
                real(conn)
                writer.execute("INSERT INTO t VALUES (1)")
                writer.commit()

            with sqlite_db.read_snapshot(reader):
                with patch.object(sqlite_db, "_snapshot_end", side_effect=end):
                    sqlite_db.breathe(reader, after=0.0)
                self.assertTrue(reader.in_transaction, "숨을 쉬고 다시 묶는다")
                self.assertEqual(reader.execute("SELECT COUNT(*) FROM t").fetchone()[0], 1)

    def test_a_breath_outside_a_snapshot_does_nothing(self):
        with scan_store.session(self.data_dir) as conn:
            sqlite_db.breathe(conn, after=0.0)
            self.assertFalse(conn.in_transaction)
            self.assertIsInstance(conn, sqlite3.Connection)


class HomeReadsTheFileTests(_Case):
    def plan(self):
        with patch("smvwp.health.check_all", return_value=None):
            return dashboard._read_plan(self.data_dir, self.config, {})

    def test_the_home_uses_the_scan_result_file(self):
        from_db = self.plan()
        scan_view.write(self.data_dir, self.config)
        with patch("smvwp.scan_status.get_status_snapshot", side_effect=AssertionError("DB")), \
                patch("smvwp.nightly_scan.get_status_snapshot", side_effect=AssertionError("DB")), \
                patch("smvwp.dashboard.logger.exception") as failed:
            from_file = self.plan()
        failed.assert_not_called()
        self.assertEqual([(item.kind, item.account_id) for item in from_file.actions],
                         [(item.kind, item.account_id) for item in from_db.actions])
        self.assertEqual(from_file.accounts_without_scan, from_db.accounts_without_scan)

    def test_without_a_good_file_it_still_reads_the_database(self):
        with patch("smvwp.scan_status.get_status_snapshot", wraps=scan_status.get_status_snapshot) as reads:
            self.plan()
        self.assertEqual(reads.call_count, 1)


if __name__ == "__main__":
    unittest.main()
