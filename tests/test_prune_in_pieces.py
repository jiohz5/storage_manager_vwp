"""옛 세대 정리는 조각조각 - 스캔 DB 의 쓰기 잠금을 오래 쥐지 않는다 (2026-12-23)."""

from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import scan_store, sqlite_db
from smvwp.scan_store import results


class PruneInPiecesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name)
        self.conn = scan_store.connect(self.data_dir)
        self.addCleanup(self.conn.close)
        for account in ("a1", "a2"):
            for generation in (1, 2, 3, 4):
                self.conn.executemany(
                    "INSERT INTO baseline_results (account_id, generation, path, size_kb, completed_at, depth) "
                    "VALUES (?, ?, ?, 1, 'x', 0)",
                    [(account, generation, f"/p/{i}") for i in range(25)])
                self.conn.executemany(
                    "INSERT INTO baseline_large_files VALUES (?, ?, ?, 1, 'x')",
                    [(account, generation, f"/p/{i}/f") for i in range(12)])
        self.conn.commit()
        for name, value in (("PRUNE_ROWS_FIRST", 10), ("PRUNE_ROWS_MIN", 10), ("PRUNE_ROWS_MAX", 10)):
            patcher = patch.object(results, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def rows(self, table, account="a1"):
        return dict(self.conn.execute(
            f"SELECT generation, COUNT(*) FROM {table} WHERE account_id = ? GROUP BY generation",
            (account,)).fetchall())

    def test_others_can_write_between_pieces(self):
        rests = []

        def rest(_seconds):
            other = sqlite3.connect(str(scan_store.db_path(self.data_dir)), timeout=0)
            try:
                other.execute("INSERT OR REPLACE INTO scan_meta VALUES ('other', '1')")
                other.commit()
            finally:
                other.close()
            rests.append(1)

        with patch.object(results, "_sleep", rest):
            removed = scan_store.prune_old_generations(self.conn, "a1", keep_last=2)
        self.assertEqual(removed, 50)
        self.assertGreaterEqual(len(rests), 6)
        self.assertEqual(self.rows("baseline_results"), {3: 25, 4: 25})
        self.assertEqual(self.rows("baseline_large_files"), {3: 12, 4: 12})
        self.assertEqual(self.rows("baseline_results", "a2"), {1: 25, 2: 25, 3: 25, 4: 25})

    def test_stopping_midway_is_finished_next_time(self):
        calls = []

        def die(_seconds):
            calls.append(1)
            if len(calls) == 3:
                raise KeyboardInterrupt

        with patch.object(results, "_sleep", die), self.assertRaises(KeyboardInterrupt):
            scan_store.prune_old_generations(self.conn, "a1", keep_last=2)
        with patch.object(results, "_sleep", lambda _seconds: None):
            scan_store.prune_old_generations(self.conn, "a1", keep_last=2)
        self.assertEqual(self.rows("baseline_results"), {3: 25, 4: 25})
        self.assertEqual(self.rows("baseline_large_files"), {3: 12, 4: 12})

    def test_a_locked_database_only_postpones_it(self):
        for passing in ("database is locked", "disk I/O error"):
            with patch.object(results, "_delete_in_pieces", side_effect=sqlite3.OperationalError(passing)):
                self.assertEqual(scan_store.prune_old_generations(self.conn, "a1", keep_last=2), 0)
            self.assertFalse(self.conn.in_transaction)
        with patch.object(results, "_delete_in_pieces",
                          side_effect=sqlite3.OperationalError("no such table: baseline_results")), \
                self.assertRaises(sqlite3.OperationalError):
            scan_store.prune_old_generations(self.conn, "a1", keep_last=2)


class FirstStatementIsTimedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.conn = scan_store.connect(Path(temp.name))
        self.addCleanup(self.conn.close)

    def test_a_long_first_statement_counts_as_held(self):
        self.conn.execute("INSERT INTO scan_meta VALUES ('k', '1')")
        self.conn.commit()
        self.conn.create_function("slow", 0, lambda: time.sleep(0.2) or 1)
        with patch.object(sqlite_db, "LONG_WRITE_SECONDS", 0.15), \
                self.assertLogs("smvwp.sqlite_db", "WARNING") as logs:
            self.conn.execute("DELETE FROM scan_meta WHERE slow() = 1")
            self.conn.commit()
        self.assertIn(sqlite_db.LONG_WRITE_PREFIX, logs.output[0])
        self.assertIn("test_prune_in_pieces", logs.output[0])

    def test_reads_take_no_lock(self):
        self.conn.execute("SELECT * FROM scan_meta").fetchall()
        self.assertFalse(self.conn.in_transaction)


if __name__ == "__main__":
    unittest.main()
