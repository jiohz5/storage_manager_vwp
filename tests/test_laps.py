"""한 바퀴(세대)의 줄을 읽는 길 (`scan_store.laps`) - 남의 쓰기를 오래 세우지 않고, 답은 다 읽은 것과 같다.

2026-12-29 실기 리포트: 스캔 DB 가 잠겨 기다린 177번 가운데 117번은 누가 붙잡았는지도 몰랐다. NFS 의 저널(DELETE)에서는
SELECT 하나가 끝날 때까지 남의 commit 이 기다린다 - 수백만 줄 바퀴를 문장 하나로 읽으면 그동안 스캔이 못 넣는다."""

from __future__ import annotations

import random
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import reports, scan_store, sqlite_db
from smvwp.scan_store import changes, laps, task_runs

GB = 1024 * 1024


class _Store(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name) / "data"
        patcher = patch.object(sqlite_db.paths, "journal_mode_for", return_value="DELETE")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.conn = scan_store.connect(self.data_dir)
        self.addCleanup(self.conn.close)

    def save(self, generation, rows, account="a1"):
        """`{경로: KB 또는 (KB, 깊이)}` 그대로."""

        self.conn.executemany(
            "INSERT INTO baseline_results (account_id, generation, path, size_kb, depth, completed_at) "
            "VALUES (?, ?, ?, ?, ?, '2026-12-28T00:00:00+00:00')",
            [(account, generation, path, *(row if isinstance(row, tuple) else (row, 1)))
             for path, row in rows.items()])
        self.conn.commit()


class ReadingTests(_Store):
    ROWS = {"/a": 9, "/a/x": 5, "/a/x-1": 6, "/a/x.old": 7, "/a/x/1": 1, "/a/x/2/3": 2, "/a/x0": 8, "/b": 3}

    def paths(self, **options):
        return [row["path"] for row in laps.every(self.conn, "a1", 2, "path, size_kb", **options)]

    def test_every_row_comes_in_path_order_whatever_the_page(self):
        self.save(2, self.ROWS)
        self.save(1, {"/a/old": 1})
        self.save(2, {"/other": 1}, account="b1")
        for size in (1, 2, 3, 8, 1000):
            with self.subTest(size), patch.object(laps, "PAGE_ROWS", size):
                self.assertEqual(self.paths(), sorted(self.ROWS))
                self.assertEqual(self.paths(under="/a/x"), ["/a/x/1", "/a/x/2/3"])
        self.assertEqual(list(laps.every(self.conn, "a1", 3, "path")), [])

    def test_others_can_write_between_pages(self):
        self.save(2, self.ROWS)
        other = sqlite3.connect(str(scan_store.db_path(self.data_dir)), isolation_level=None, timeout=0)
        self.addCleanup(other.close)
        with patch.object(laps, "PAGE_ROWS", 3):
            for number, _row in enumerate(laps.every(self.conn, "a1", 2, "path")):
                other.execute("INSERT INTO scan_meta VALUES (?, '1')", (f"k{number}",))
        self.assertEqual(other.execute("SELECT COUNT(*) FROM scan_meta WHERE key LIKE 'k%'").fetchone()[0], 8)

    def test_only_the_big_ones_at_every_depth(self):
        self.save(2, {"/a": (90, 0), "/a/b": (50, 1), "/a/c": (10, 1), "/a/b/d": (49, 2), "/a/b/e": (50, 7),
                      "/old": (70, None), "/old2": (3, None)})
        self.save(1, {"/a/z": (99, 1)})
        with patch.object(laps, "PATHS_AT_ONCE", 2):
            found = {row["path"]: row["size_kb"] for row in laps.big(self.conn, "a1", 2, 50, "path, size_kb")}
        self.assertEqual(found, {"/a": 90, "/a/b": 50, "/a/b/e": 50, "/old": 70})

    def test_known_paths(self):
        self.save(2, {f"/a/{n}": n for n in range(30)})
        with patch.object(laps, "PATHS_AT_ONCE", 7):
            found = laps.at(self.conn, "a1", 2, [f"/a/{n}" for n in range(20, 40)], "path, size_kb")
        self.assertEqual({path: row["size_kb"] for path, row in found.items()}, {f"/a/{n}": n for n in range(20, 30)})


def lap(chance: random.Random, tree) -> dict:
    """한 나무를 한 바퀴가 적은 모양으로 - 크기가 바뀌고, 몇 곳은 지워지고, 새로 생기고, 나눠 쟀다(자기 줄이 없다)."""

    rows, split = {}, chance.choice(tree)
    gone = [path for path in tree if chance.random() < 0.06]
    deepest = chance.choice((3, 4, 5))
    for path in tree:
        depth = path.count("/") - 2
        if path == split or depth > deepest or any(path == top or path.startswith(top + "/") for top in gone):
            continue
        rows[path] = (chance.choice((0, 300, GB - 1, GB, 2 * GB, 7 * GB)) + chance.randrange(3), depth)
    return rows


class SameAnswerTests(_Store):
    def test_the_changes_of_a_lap_need_only_the_rows_that_matter(self):
        """바뀐 곳 견주기 - 두 바퀴를 다 읽어 견준 것(`folder_changes`)과 같은 답이어야 한다."""

        told = 0
        for seed in range(60):
            chance = random.Random(seed)
            tree = sorted({f"/v/acct{''.join('/' + chance.choice('abc') for _ in range(chance.randrange(1, 7)))}"
                           for _ in range(60)})
            before, now = lap(chance, tree), lap(chance, tree)
            account = f"a{seed}"
            self.save(1, before, account)
            self.save(2, now, account)
            bad = [chance.choice(tree)]
            whole = changes.folder_changes(now, before, "/v/acct", bad)
            told += len(whole)
            with patch.object(changes, "_bad", side_effect=[bad, []]):
                _since, rows = changes._pass_rows(self.conn, account, 2, "2026-12-29", "/v/acct", 1, changes.MIN_KB)
            with self.subTest(seed):
                self.assertEqual(sorted(row[1:] for row in rows), sorted(whole))
        self.assertGreater(told, 300)

    def test_cleanup_candidates_did_not_change(self):
        from smvwp import config as config_module

        config = config_module.load_config(self.data_dir)
        config.settings.cleanup_min_size_kb = 100
        folder = self.data_dir.parent / "acct"
        folder.mkdir()
        account = config_module.add_account(config, "p", str(folder), data_dir=self.data_dir)
        one = account.account_id
        self.save(3, {"/s": 100, "/grew": 100, "/small": 99, "/shrank": 200, "/gone": 500, "/back": 100}, one)
        self.save(4, {"/s": 100, "/grew": 101, "/small": 99, "/shrank": 50, "/only": 300, "/later": 400}, one)
        self.save(5, {"/s": 100, "/later": 401, "/back": 100}, one)     # 하다 만 이번 바퀴
        scan_store.mark_generation_completed(self.conn, one, 4)
        found = reports.build_cleanup_candidates(self.data_dir, config)
        self.assertEqual([(item.path, item.size_kb, item.first_seen_generation, item.generations_observed)
                          for item in found], [("/s", 100, 3, 3)])


class NewRunTests(_Store):
    """'새 과제' 는 지난 바퀴가 그 자리를 봤는데 없었을 때만 - 보고서와 run 탭이 같은 규칙."""

    BEFORE = {"/acct/A": 9, "/acct/A/LAYOUT": 9, "/acct/A/LAYOUT/00_run_0811": 9, "/acct/B": 5}

    def new(self, now, before=None, failed=()):
        self.save(1, self.BEFORE if before is None else before)
        self.save(2, now)
        for path in failed:
            self.conn.execute("INSERT INTO scan_checkpoints (account_id, kind, path, depth, generation, status) "
                              "VALUES ('a1', 'baseline', ?, 0, 1, 'error')", (path,))
        self.conn.commit()
        rows, unknown = task_runs.new_runs(self.conn, "a1", 2, 1, "/acct")
        return [row["path"] for row in rows], unknown

    def test_beside_something_the_last_lap_recorded(self):
        self.assertEqual(self.new({**self.BEFORE, "/acct/A/LAYOUT/01_run_0902": 1, "/acct/C/LAYOUT/00_run_0902": 1,
                                   "/acct/A/xrunY": 1}),
                         (["/acct/A/LAYOUT/01_run_0902", "/acct/C/LAYOUT/00_run_0902"], 0))

    def test_inside_a_folder_the_last_lap_did_not_open(self):
        self.assertEqual(self.new({**self.BEFORE, "/acct/B/LAYOUT/00_run_0902": 1}), ([], 1))

    def test_under_a_place_the_last_lap_could_not_read(self):
        """그 폴더는 지난 바퀴에 오류로 끝나 줄이 없다 - 예전 보고서는 그 안의 옛 과제를 새것이라 했다."""

        self.assertEqual(self.new({**self.BEFORE, "/acct/D/00_run_0902": 1}, failed=["/acct/D"]), ([], 1))

    def test_a_run_the_last_lap_measured_in_pieces(self):
        """아주 큰 run 은 나눠 재서 자기 줄이 없다 - 새로 생긴 것도, (거꾸로면) 지워진 것도 아니다."""

        pieces = {**self.BEFORE, "/acct/A/LAYOUT/01_run_0902/SIM": 4, "/acct/A/LAYOUT/01_run_0902/OUT/deep": 5}
        whole = {**self.BEFORE, "/acct/A/LAYOUT/01_run_0902": 10}
        self.assertEqual(self.new(whole, before=pieces), ([], 1))
        self.save(3, pieces)
        found = scan_store.run_folders(self.conn, "a1", 3, 2, "/acct")
        self.assertEqual((found["gone"], found["change_kb"]), (0, 0))

    def test_no_lap_to_compare_with(self):
        self.assertEqual(self.new({"/acct/00_run_0811": 1}, before={}), ([], 0))


if __name__ == "__main__":
    unittest.main()
