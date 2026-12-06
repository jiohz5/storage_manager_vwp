"""데이터 폴더 한 장 (`smvwp.data_inventory`).

무엇이, 얼마나, 언제부터 쌓였나. 보기만 하고 아무것도 만들거나 지우지 않는다.
"""

import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import data_inventory, scan_store, store


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.data_dir = root / "data"
        self.config = config_module.load_config(self.data_dir)
        (root / "a").mkdir()
        self.account = config_module.add_account(self.config, "a", str(root / "a"), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)

    def items(self, inventory):
        return {item.key: item for item in inventory.items}


class EmptyFolderTests(_Case):
    def test_a_fresh_folder_is_described_without_creating_anything(self):
        inventory = data_inventory.build(self.data_dir, self.config)
        items = self.items(inventory)
        self.assertEqual(set(items), set(data_inventory.STEPS))
        self.assertFalse(any(item.failed for item in inventory.items))
        self.assertEqual(items["data.item.config"].count, 1)
        # 보기만 한다 - 없던 DB 를 만들지 않는다.
        self.assertFalse(store.db_path(self.data_dir).exists())
        self.assertFalse(scan_store.db_path(self.data_dir).exists())
        self.assertIsNone(inventory.since)


class FilledFolderTests(_Case):
    def setUp(self):
        super().setUp()
        self.first_sample = datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
        with store.session(self.data_dir) as conn:
            for step in range(3):
                store.insert_sample(conn, store.SampleRecord(
                    account_id=self.account.account_id, ok=True,
                    collected_at=(self.first_sample + timedelta(minutes=15 * step)).isoformat(),
                ))
            conn.commit()
        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, "run-1", "cron")
        outbox = self.data_dir / "outbox"
        outbox.mkdir()
        for name in ("a.json", "b.json"):
            (outbox / name).write_text("{}", encoding="utf-8")
        old = time.time() - 40 * 86400
        os.utime(outbox / "a.json", (old, old))

    def test_counts_sizes_and_since(self):
        inventory = data_inventory.build(self.data_dir, self.config)
        items = self.items(inventory)

        samples = items["data.item.samples"]
        self.assertEqual(samples.count, 3)
        self.assertEqual(samples.oldest, self.first_sample.isoformat())
        self.assertGreater(samples.size_bytes, 0)
        self.assertEqual((samples.keep, samples.keep_value),
                         (data_inventory.KEEP_DAYS, self.config.settings.sample_retention_days))

        scan = items["data.item.scan"]
        runs = next(child for child in scan.children if child.key == "data.scan.runs")
        self.assertEqual(runs.count, 1)

        outbox = items["data.item.outbox"]
        self.assertEqual((outbox.count, outbox.count_unit), (2, "files"))
        # 가장 오래된 것은 40일 전의 알림 파일이다.
        self.assertLess(datetime.fromisoformat(inventory.since),
                        datetime.now(timezone.utc) - timedelta(days=39))
        self.assertEqual(inventory.total_bytes,
                         sum(item.size_bytes or 0 for item in inventory.items))

    def test_each_step_is_announced(self):
        steps = []
        data_inventory.build(self.data_dir, self.config,
                             on_step=lambda i, n, key: steps.append((i, n, key)))
        self.assertEqual(steps, [(i + 1, len(data_inventory.STEPS), key)
                                 for i, key in enumerate(data_inventory.STEPS)])

    def test_rows_are_counted_only_up_to_the_cap(self):
        # 스캔 DB 가 5GB 면 표마다 끝까지 세는 것만으로 600MB 를 읽었다. 상한까지만 세고
        # 그 너머는 "넘음" 이라고만 한다 - 지어낸 근삿값은 내지 않는다.
        with patch.object(data_inventory, "COUNT_CAP", 2):
            items = self.items(data_inventory.build(self.data_dir, self.config))
        samples = items["data.item.samples"]
        self.assertEqual((samples.count, samples.count_more), (2, True))
        self.assertEqual(samples.oldest, self.first_sample.isoformat())
        runs = next(child for child in items["data.item.scan"].children
                    if child.key == "data.scan.runs")
        self.assertEqual((runs.count, runs.count_more), (1, False))

        with patch.object(data_inventory, "COUNT_CAP", 3):
            items = self.items(data_inventory.build(self.data_dir, self.config))
        self.assertEqual((items["data.item.samples"].count, items["data.item.samples"].count_more),
                         (3, False))

    def test_one_part_failing_still_shows_the_rest(self):
        with patch.object(data_inventory, "_samples_item", side_effect=OSError("stale handle")):
            inventory = data_inventory.build(self.data_dir, self.config)
        items = self.items(inventory)
        self.assertTrue(items["data.item.samples"].failed)
        self.assertEqual(items["data.item.outbox"].count, 2)


class NameListTests(_Case):
    """이름 목록 (`names/`, 2026-12-06) - 목록이 있는 계정 수와 크기. 예전 검색 DB 가 남아
    있으면 안쪽 줄로 크기만 (열지 않는다 - 이제 쓰지 않는 파일)."""

    def test_lists_and_the_old_db(self):
        from smvwp import search_index

        chunk = search_index.Collector(self.data_dir, self.account.account_id, 1).chunk(1)
        chunk.write([search_index.line("/a/x.dat", False)])
        chunk.finish()
        search_index.merge(self.data_dir, self.account.account_id, 1, self.account.path, "t")
        item = self.items(data_inventory.build(self.data_dir, self.config))["data.item.search"]
        self.assertEqual((item.count, item.count_unit), (1, "accounts"))
        self.assertGreater(item.size_bytes, 0)
        self.assertEqual(item.children, [])

        search_index.legacy_db_path(self.data_dir).write_bytes(b"x" * 4096)
        with patch("sqlite3.connect", side_effect=AssertionError("예전 DB 를 열면 안 된다")):
            item = self.items(data_inventory.build(self.data_dir, self.config))["data.item.search"]
        self.assertEqual([child.key for child in item.children], ["data.item.search_legacy"])
        self.assertEqual(item.children[0].size_bytes, 4096)
        self.assertGreaterEqual(item.size_bytes, 4096)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
