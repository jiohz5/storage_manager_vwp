"""상세 스캔 현황 표가 쓰는 집계 - 측정량 (걸린 시간 · 남은 시간은 `test_pass_time`)."""

import tempfile
import unittest
from pathlib import Path

from smvwp import scan_store


class MeasuredTotalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = scan_store.connect(Path(self.tmp.name) / "data")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _save(self, root, entries):
        scan_store.save_tree_entries(self.conn, "acct", 1, entries, root)

    def test_none_before_anything_is_measured(self):
        """0으로 주면 '0바이트를 찾았다'로 읽힌다 - '모른다'와는 다르다."""

        self.assertIsNone(scan_store.measured_total_kb(self.conn, "acct", 1))

    def test_sums_checkpoint_roots_only(self):
        """부모와 자식을 다 더하면 같은 바이트를 두 번 센다.

        `du -k`는 서브트리 전체를 주므로 `/a`(100)와 그 안의 `/a/b`(80)가 함께
        들어온다. 전부 더하면 180이 되는데 실제로 쓰는 용량은 100이다."""

        self._save("/acct/a", [("/acct/a", 100), ("/acct/a/b", 80)])
        self._save("/acct/c", [("/acct/c", 50)])
        self.assertEqual(scan_store.measured_total_kb(self.conn, "acct", 1), 150)

    def test_generation_scoped(self):
        self._save("/acct/a", [("/acct/a", 100)])
        scan_store.save_tree_entries(self.conn, "acct", 2, [("/acct/a", 999)], "/acct/a")
        self.assertEqual(scan_store.measured_total_kb(self.conn, "acct", 1), 100)
        self.assertEqual(scan_store.measured_total_kb(self.conn, "acct", 2), 999)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
