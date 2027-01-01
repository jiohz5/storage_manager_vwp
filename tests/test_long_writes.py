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

    def test_the_code_carries_where_the_lock_was_taken(self):
        """2026-12-07 실기 `[SM W-VPMPR]` - 코드만 와서는 누가 쥐었는지 몰랐다 (글에만 있었다)."""

        from smvwp import feedback

        self.assertEqual(sqlite_db.SITES_KEY, feedback.SITES_KEY)
        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 0.0), \
                self.assertLogs(sqlite_db.logger, logging.WARNING) as logs:
            hold_a_write(self.conn)
        line = next(number for number, text in enumerate(
            open(__file__, encoding="utf-8").read().splitlines(), 1)
            if text.strip() == 'conn.execute("INSERT INTO t VALUES (1)")')
        code = feedback.code_for(logs.records[0])
        self.assertIn("-" + feedback.site_code("tests/test_long_writes.py", line), code)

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


class SavePlaceTests(_DbCase):
    """진단은 잠금을 오래 쥔 자리를 함수 이름으로 모은다 - 무엇을 저장하다 쥐었는지가 그 이름뿐이다 (2027-01-02)."""

    def test_each_kind_of_result_is_named_apart(self):
        saves = {
            "save_tree_entries": lambda conn: scan_store.save_tree_entries(conn, "a", 1, [("/a", 1)], "/a"),
            "save_large_files": lambda conn: scan_store.save_large_files(conn, "a", 1, [(1, "/a/f")]),
            "save_large_dirs": lambda conn: scan_store.save_large_dirs(conn, "a", 1, [(1, "/a", 1)]),
        }
        from smvwp import scan_store

        with scan_store.session(self.data_dir) as conn:
            for name, save in saves.items():
                with self.subTest(name), patch.object(sqlite_db, "LONG_WRITE_SECONDS", 0.0), \
                        self.assertLogs(sqlite_db.logger, logging.WARNING) as logs:
                    save(conn)
                self.assertIn(f"results.{name}:", "\n".join(logs.output))


class ReadSnapshotTests(_DbCase):
    """2026-12-07 실기: `[SM W-1YZG8-19.6] 쓰기 잠금을 오래 쥠: 19.6초 - detail_scan.db -
    scan_status.get_status_snapshot` - 묶은 읽기의 BEGIN 을 쓰기로 셌다. 막는 것은 맞지만
    (DELETE 저널) 쓰기가 아니라 읽기라고 해야 어디를 볼지 안다."""

    def read_for_a_while(self):
        with sqlite_db.read_snapshot(self.conn):
            self.conn.execute("SELECT COUNT(*) FROM t").fetchone()

    def test_a_read_snapshot_is_not_called_a_write(self):
        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 0.0), \
                self.assertLogs(sqlite_db.logger, logging.WARNING) as logs:
            self.read_for_a_while()
        line = "\n".join(logs.output)
        self.assertNotIn(sqlite_db.LONG_WRITE_PREFIX, line)
        self.assertIn(sqlite_db.LONG_READ_PREFIX, line)
        self.assertIn("read_for_a_while", line)

    def test_a_long_read_code_carries_its_place_too(self):
        from smvwp import feedback

        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 0.0), \
                self.assertLogs(sqlite_db.logger, logging.WARNING) as logs:
            self.read_for_a_while()
        line = next(number for number, text in enumerate(
            open(__file__, encoding="utf-8").read().splitlines(), 1)
            if text.strip() == "with sqlite_db.read_snapshot(self.conn):")
        code = feedback.code_for(logs.records[0])
        self.assertIn("-" + feedback.site_code("tests/test_long_writes.py", line), code)

    def test_a_short_snapshot_stays_quiet(self):
        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 3600.0), \
                patch.object(sqlite_db.logger, "warning") as warned:
            self.read_for_a_while()
        warned.assert_not_called()

    def test_a_write_after_a_snapshot_is_still_timed(self):
        self.read_for_a_while()
        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 0.0), \
                self.assertLogs(sqlite_db.logger, logging.WARNING) as logs:
            hold_a_write(self.conn)
        self.assertIn(sqlite_db.LONG_WRITE_PREFIX, "\n".join(logs.output))


class PausedTests(unittest.TestCase):
    """묶은 읽기 안의 긴 셈은 잠금을 놓고 한다 - DELETE 저널(NFS)에서 남의 commit 이 기다리지 않게."""

    def setUp(self):
        from smvwp import paths

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        data_dir = Path(tmp.name)
        mode = patch.object(paths, "journal_mode_for", return_value="DELETE")
        mode.start()
        self.addCleanup(mode.stop)
        self.reader = sqlite_db.connect(data_dir / "t.db", data_dir, _initialize)
        self.addCleanup(self.reader.close)
        self.writer = sqlite_db.connect(data_dir / "t.db", data_dir, _initialize)
        self.addCleanup(self.writer.close)
        self.writer.execute("PRAGMA busy_timeout = 100")
        self.assertEqual(self.reader.execute("PRAGMA journal_mode").fetchone()[0].lower(), "delete")

    def write_one(self):
        self.writer.execute("INSERT INTO t VALUES (9)")
        self.writer.commit()

    def test_a_held_snapshot_blocks_a_commit(self):
        """시험이 보는 것이 맞나 - 쥔 읽기 잠금은 남의 commit 을 막는다."""

        import sqlite3

        with sqlite_db.read_snapshot(self.reader):
            self.reader.execute("SELECT COUNT(*) FROM t").fetchone()
            with self.assertRaises(sqlite3.OperationalError):
                self.write_one()
        self.writer.rollback()

    def test_paused_lets_another_connection_commit(self):
        with sqlite_db.read_snapshot(self.reader):
            self.reader.execute("SELECT COUNT(*) FROM t").fetchone()
            with sqlite_db.paused(self.reader):
                self.write_one()
                self.assertFalse(self.reader.in_transaction)
            self.assertTrue(self.reader.in_transaction, "끝나면 다시 묶는다")
            count = self.reader.execute("SELECT COUNT(*) FROM t").fetchone()[0]
        self.assertEqual(count, 1)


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

    def test_diagnose_counts_long_read_snapshots_as_reads(self):
        from smvwp import field_check

        prefix = sqlite_db.LONG_READ_PREFIX
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "gui-host1.log"
            log.write_text(
                f"2026-12-07 11:32:40 WARNING smvwp.sqlite_db: {prefix}39.6초 - detail_scan.db - "
                "scan_status.get_status_snapshot:406 (smvwp-scan-status)\n", encoding="utf-8")
            report = field_check.Report()
            lines = []
            field_check._long_writes(report, [log], lines)
        text = "\n".join(lines)
        self.assertIn("읽기 · detail_scan.db - scan_status.get_status_snapshot:406", text)
        summary = "\n".join(report.summary)
        self.assertIn("! 읽기 잠금 40초", summary)
        held, longest, site = report.codes["K"]
        self.assertEqual((held, longest), (1, 39.6))
        self.assertNotEqual(site, "x", "자리 코드가 풀린다 (`fb` 로 scan_status.py:406)")

    def test_nothing_to_say_is_one_line(self):
        from smvwp import field_check

        report = field_check.Report()
        lines = []
        field_check._long_writes(report, [], lines)
        self.assertTrue(any("0" in line for line in lines))
        self.assertEqual(report.summary, [])


if __name__ == "__main__":
    unittest.main()
