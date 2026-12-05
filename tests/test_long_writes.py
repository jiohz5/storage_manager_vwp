"""쓰기 잠금을 오래 쥔 자리를 로그에 남긴다 - 누가 스캔 DB 를 잠그나.

실기에서 수집기가 '스캔 DB 가 잠겨 있어 이번 서버 부하 표본은 건너뜁니다' 를 되풀이했다 - 누가
쓰기 잠금을 30초(`CONNECT_TIMEOUT_SECONDS`) 넘게 쥐는지 몰랐다 (낮 스캔이 정시에 시작하며? 밤
8볼륨이 한꺼번에?). SQLite 의 쓰기는 첫 INSERT·UPDATE 에서 잠금을 잡고 commit 까지 놓지 않는다 -
그 사이가 남의 쓰기를 막는 시간이다. 연결이 그 시간을 재어 `LONG_WRITE_SECONDS` 를 넘으면 어디서
(모듈.함수:줄) · 몇 초 · 어느 스레드인지 남기고, `diagnose` 가 자리별로 모아 보인다.
"""

from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import sqlite_db


def _initialize(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS t (x INTEGER)")


class _DbCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data_dir = Path(self.tmp.name)
        self.conn = sqlite_db.connect(self.data_dir / "t.db", self.data_dir, _initialize)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()


def hold_a_write(conn):
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()


class LongWriteTests(_DbCase):
    def test_a_long_write_names_where_it_began(self):
        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 0.0), \
                self.assertLogs(sqlite_db.logger, logging.WARNING) as logs:
            hold_a_write(self.conn)
        line = "\n".join(logs.output)
        self.assertIn(sqlite_db.LONG_WRITE_PREFIX, line)
        self.assertIn("hold_a_write", line)
        self.assertIn("t.db", line)

    def test_short_writes_stay_quiet(self):
        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 3600.0), \
                patch.object(sqlite_db.logger, "warning") as warned:
            hold_a_write(self.conn)
        warned.assert_not_called()

    def test_reads_are_not_timed(self):
        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 0.0), \
                patch.object(sqlite_db.logger, "warning") as warned:
            self.conn.execute("SELECT COUNT(*) FROM t").fetchone()
            self.conn.commit()
        warned.assert_not_called()

    def test_a_with_block_counts_too(self):
        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 0.0), \
                self.assertLogs(sqlite_db.logger, logging.WARNING):
            with self.conn:
                self.conn.execute("INSERT INTO t VALUES (2)")

    def test_closing_mid_write_counts_too(self):
        conn = sqlite_db.connect(self.data_dir / "t.db", self.data_dir, _initialize)
        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 0.0), \
                self.assertLogs(sqlite_db.logger, logging.WARNING):
            conn.execute("INSERT INTO t VALUES (3)")
            conn.close()

    def test_the_scan_db_uses_the_timed_connection(self):
        from smvwp import scan_store

        with scan_store.session(self.data_dir) as conn:
            self.assertIsInstance(conn, sqlite_db.TimedConnection)


class DiagnoseTests(unittest.TestCase):
    def test_diagnose_adds_up_long_writes_by_place(self):
        from smvwp import field_check

        prefix = sqlite_db.LONG_WRITE_PREFIX
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "nightly-host1.log"
            log.write_text("\n".join([
                f"2026-12-05 06:00:01 WARNING smvwp.sqlite_db: {prefix}12.0초 - scan.db - "
                "scan_store.runs.save_runs:88 (scan-vol-1)",
                f"2026-12-05 06:00:41 WARNING smvwp.sqlite_db: {prefix}41.5초 - scan.db - "
                "scan_store.runs.save_runs:88 (scan-vol-2)",
                f"2026-12-05 07:00:01 WARNING smvwp.sqlite_db: {prefix}11.0초 - samples.db - "
                "store.insert_sample:40 (MainThread)",
                "2026-12-05 07:00:02 INFO smvwp.cycle: 수집 끝",
            ]) + "\n", encoding="utf-8")
            report = field_check.Report()
            lines = []
            field_check._long_writes(report, [log], lines)
        text = "\n".join(lines)
        self.assertIn("3", text)
        self.assertIn("2번 합 54초 (가장 긴 것 41.5초) - scan.db - scan_store.runs.save_runs:88", text)
        summary = "\n".join(report.summary)
        self.assertIn("scan_store.runs.save_runs", summary, "30초 넘게 쥔 자리는 맨 위 요약에도")

    def test_nothing_to_say_is_one_line(self):
        from smvwp import field_check

        report = field_check.Report()
        lines = []
        field_check._long_writes(report, [], lines)
        self.assertTrue(any("0" in line for line in lines))
        self.assertEqual(report.summary, [])


if __name__ == "__main__":
    unittest.main()
