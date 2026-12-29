"""스캔 DB 를 얼마나 읽나 - 폴더 하나를 다루는 값이 그 바퀴에 쌓인 줄을 따라 늘지 않는다.

2026-12-29 실기 리포트 "잰 결과 저장 (scan) 이 붙잡아 129번 막힘 - 가장 길게 48초". 폴더 하나를 저장하기 전에 그
아래의 옛 줄을 지우는 문장이 `path = ? OR (path > ? AND path < ?)` 였다 - SQLite 는 이 꼴에서 경로 범위를 못 써, 폴더를
하나 저장할 때마다 그 계정이 이번 바퀴에 남긴 줄을 **모두** 읽었다. 쓰기 잠금을 쥔 채로 (12-08 부터).

읽은 페이지 수는 캐시를 타서, SQLite 가 밟은 단계 수(`support.VmSteps`)로 센다."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import scan_store
from smvwp.scan_store import changes, results
from tests import support

FOLDERS = 8


def fill(conn, deep: int) -> None:
    """두 바퀴 - 바퀴마다 폴더 여덟, 폴더마다 깊은 줄 `deep` 개. 스냅샷 폴더 하나와 못 잰 폴더 하나."""

    for generation in (1, 2):
        tops = [f"/acct/p{n}" for n in range(FOLDERS)] + ["/acct/.snapshots"]
        for top in tops:
            entries = [(f"{top}/d{i % 7}/x{i:05d}", 10 + i) for i in range(deep if top[6] == "p" else 5)]
            entries += [(f"{top}/d{i}", 1000) for i in range(7)] + [(top, 9000 + generation)]
            scan_store.save_tree_entries(conn, "a1", generation, entries, top)
        scan_store.seed_checkpoints(conn, "a1", scan_store.BASELINE, generation, ["/acct/p1/d3"])
        conn.execute("UPDATE scan_checkpoints SET status = 'error' WHERE generation = ?", (generation,))
        conn.commit()


class CostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.laps = {}
        for name, deep in (("small", 20), ("large", 3000)):
            conn = cls.laps[name] = scan_store.connect(Path(cls.tmp.name) / name)
            cls.addClassCleanup(conn.close)
            fill(conn, deep)

    def cost(self, conn, call) -> int:
        try:
            with support.VmSteps(conn) as steps:
                call(conn)
        finally:
            conn.rollback()
        return steps.count

    def same_cost(self, call, grows: float = 2.0) -> None:
        small, large = (self.cost(self.laps[name], call) for name in ("small", "large"))
        self.assertLess(large, small * grows + 500, "바퀴에 쌓인 줄을 다 읽는다")

    def test_clearing_a_folder_before_saving_it(self):
        self.same_cost(lambda conn: scan_store.drop_rows_under(conn, "a1", 2, "/acct/new"))

    def test_dropping_a_snapshot_folder(self):
        self.same_cost(lambda conn: self.assertEqual(
            scan_store.drop_snapshot_rows(conn, "a1", "/acct")["dirs"], [".snapshots"]))

    def test_what_a_finished_lap_leaves(self):
        """바퀴를 끝낼 때 · 요약을 남길 때 - 재는 단위(맨 위 줄)만 본다."""

        for name, call in {
            "폴더 이력": lambda conn: results.record_folder_history(conn, "a1", 2, "/acct", "2026-12-29T00:00:00+00:00"),
            "계정 증감 (못 잰 폴더가 있을 때)": lambda conn: scan_store.comparable_change(conn, "a1", 2, 1),
            "끝낸 때": lambda conn: scan_store.generation_completed_at(conn, "a1", 2),
            "앞 바퀴를 끝낸 때": lambda conn: changes._since(conn, "a1", "2020", 1),
        }.items():
            with self.subTest(name):
                self.same_cost(call)


class PruneOrderTests(unittest.TestCase):
    def test_an_old_lap_is_removed_in_path_order(self):
        """크기 차례로 고르면 줄마다 다른 페이지다 - 한 조각이 읽고 쓰는 페이지가 몇 배가 된다."""

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, \
                scan_store.session(Path(tmp)) as conn:
            scan_store.save_tree_entries(conn, "a1", 1, [(f"/acct/x/{i:02d}", 100 - i) for i in range(40)]
                                         + [("/acct/x", 5000)], "/acct/x")
            with patch.object(results, "PRUNE_ROWS_FIRST", 10), \
                    patch.object(results, "_sleep", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    results._delete_in_pieces(conn, "baseline_results", "a1", 1)
            left = [row["path"] for row in scan_store.tree_entries(conn, "a1", 1)]
        self.assertEqual(left, [f"/acct/x/{i:02d}" for i in range(9, 40)])


if __name__ == "__main__":
    unittest.main()
