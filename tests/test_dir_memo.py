"""백업 계정의 폴더 기억 - 시각이 그대로인 폴더는 다시 읽지 않는다 (2026-12-13, 사용자 결정).

사용자: "한 번 스캐닝을 마치고 나면 새롭게 백업된 데이터들만 새로이 스캐닝하면 되지 않을까" -
"백업은 새로이 쓰기만 해, 덮지 않고. 원래 있던 것의 변형이 사실 없을 확률이 매우 높은 거지".
폴더에 무엇이 생기거나 지워지면 그 폴더의 시각이 바뀐다 - 그런 폴더만 다시 읽고, 나머지는 지난번
읽은 것을 쓴다. 결과는 다 읽은 것과 같아야 한다.
"""

import json
import os
import shutil
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import dir_memo, nightly_scan, verify_files, walker

OLD = time.time() - 3 * 86400


class Names:
    """이름 목록 조각 흉내 - 넘겨받은 줄을 모은다."""

    def __init__(self):
        self.lines = []

    def write(self, lines):
        self.lines.extend(lines)


class WalkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "bak" / "2026"
        self.deep = self.root / "teamA" / "chip1" / "drc"
        self.deep.mkdir(parents=True)
        (self.root / "teamB" / "chip2").mkdir(parents=True)
        (self.deep / "drc_run.log").write_bytes(b"x" * 9000)
        (self.deep / "top.sum").write_bytes(b"y" * 100)
        (self.root / "teamA" / "chip1" / "big.gds").write_bytes(b"z" * 300_000)
        (self.root / "teamB" / "chip2" / "a.txt").write_bytes(b"a" * 5000)
        (self.root / "top.txt").write_bytes(b"t" * 10)
        self.age_folders()
        self.store = dir_memo.Store(self.tmp / "data", "a1", 30)

    def age_folders(self):
        for folder, _dirs, _files in os.walk(self.root):
            os.utime(folder, (OLD, OLD))

    def walk(self, memo=None, names=None):
        with patch.object(walker, "_MIN_BLOCKS", 200):
            return walker.walk_tree(
                str(self.root), max_depth=3, workers=2, memo=memo, names=names,
                verify=verify_files.Matcher(verify_files.rules_from(verify_files.DEFAULT_RULES)))

    def remembered_walk(self, names=None):
        """기억을 읽어 걷고 남긴다. `(결과, 기억, 읽은 폴더들)`."""

        memo = self.store.load(str(self.root))
        read = []
        real = os.scandir

        def spy(path):
            read.append(os.path.normpath(str(path)))
            return real(path)

        with patch.object(walker.os, "scandir", side_effect=spy):
            outcome = self.walk(memo, names)
        self.assertTrue(self.store.save(memo))
        return outcome, memo, read

    @staticmethod
    def kept(outcome):
        """폴더마다 `(파일 수, 그 가운데 다시 읽지 않은 것)`, 짧은 이름으로."""

        return {Path(path).name: (extra["files"], extra["kept_files"]) for path, extra in outcome.details.items()}

    @staticmethod
    def same(outcome):
        """잰 것 전부 - 어떻게 알았는지(`kept_files`)만 빼고. 그것은 기억을 쓰면 당연히 다르다."""

        details = {path: {key: value for key, value in extra.items() if key != "kept_files"}
                   for path, extra in outcome.details.items()}
        return (outcome.entries, details, outcome.owners, outcome.root_size_kb,
                outcome.largest_files, outcome.largest_dirs,
                [(h.path, h.kind, h.role, h.size_kb) for h in outcome.verify_files],
                outcome.file_count, outcome.dir_count, outcome.logical_bytes)

    def test_the_second_walk_reads_no_folder_and_gives_the_same_result(self):
        first, memo, read = self.remembered_walk()
        self.assertEqual(memo.reused, 0)
        self.assertEqual(len(read), 6)
        second, memo, read = self.remembered_walk()
        self.assertEqual(read, [], "바뀐 폴더가 없으면 하나도 다시 읽지 않는다")
        self.assertEqual(memo.reused, 6)
        self.assertEqual(self.same(second), self.same(first))
        plain = self.walk()
        self.assertEqual(self.same(second), self.same(plain), "기억 없이 다 읽은 것과 같다")
        self.assertTrue(second.verify_files and second.largest_files)
        # 몇 개를 다시 읽지 않았는지는 폴더마다 남는다 (2026-12-31) - 이것이 없으면 백업의 분당 파일이 지나치게 높다
        self.assertEqual({kept for _files, kept in self.kept(first).values()}, {0})
        self.assertTrue(all(files == kept for files, kept in self.kept(second).values()), self.kept(second))
        self.assertEqual((second.file_count, second.kept_files), (5, 5))
        self.assertEqual({kept for _files, kept in self.kept(plain).values()}, {None}, "기억을 쓰지 않으면 적지 않는다")

    def test_a_new_backup_deep_down_is_found_by_reading_only_its_folder(self):
        self.remembered_walk()
        (self.deep / "drc_run2.log").write_bytes(b"n" * 20000)
        outcome, memo, read = self.remembered_walk()
        self.assertEqual(read, [os.path.normpath(str(self.deep))])
        self.assertEqual(memo.reused, 5)
        self.assertEqual(self.same(outcome), self.same(self.walk()))
        kept = self.kept(outcome)
        self.assertEqual((kept["2026"], kept["teamA"], kept["teamB"]), ((6, 3), (4, 1), (1, 1)),
                         "바뀐 폴더 하나의 파일 셋만 다시 읽었다")
        self.assertIn("drc_run2.log", [Path(h.path).name for h in outcome.verify_files])

    def test_a_new_folder_is_walked_whole(self):
        self.remembered_walk()
        fresh = self.root / "teamB" / "chip3" / "lvs"
        fresh.mkdir(parents=True)
        (fresh / "lvs.log").write_bytes(b"l" * 3000)
        outcome, _memo, read = self.remembered_walk()
        self.assertEqual(sorted(read), sorted(os.path.normpath(str(path)) for path in (
            self.root / "teamB", fresh.parent, fresh)))
        self.assertEqual(self.same(outcome), self.same(self.walk()))

    def test_a_removed_folder_is_forgotten(self):
        self.remembered_walk()
        shutil.rmtree(self.root / "teamA" / "chip1")
        outcome, _memo, _read = self.remembered_walk()
        self.assertEqual(self.same(outcome), self.same(self.walk()))
        with dir_memo.session(self.store.data_dir, "a1") as conn:
            kept = sorted(os.fsdecode(bytes(row[0])) for row in conn.execute("SELECT path FROM dirs"))
        self.assertFalse([path for path in kept if "chip1" in path], kept)
        self.assertEqual(len(kept), 4)

    @unittest.skipIf(os.name == "nt", "윈도우의 scandir stat 은 링크 수를 늘 0 으로 준다")
    def test_a_folder_with_hardlinks_is_always_read(self):
        os.link(self.deep / "top.sum", self.deep / "top_copy.sum")
        os.utime(self.deep, (OLD, OLD))
        self.remembered_walk()
        outcome, _memo, read = self.remembered_walk()
        self.assertEqual(read, [os.path.normpath(str(self.deep))])
        self.assertEqual(self.same(outcome), self.same(self.walk()))

    def test_the_name_list_comes_back_the_same(self):
        first_names = Names()
        self.remembered_walk(first_names)
        again = Names()
        _outcome, memo, read = self.remembered_walk(again)
        self.assertEqual(read, [])
        self.assertEqual(sorted(again.lines), sorted(first_names.lines))
        self.assertTrue(any("drc_run.log" in line for line in again.lines))

    def test_a_memory_without_names_is_read_again_when_names_are_wanted(self):
        self.remembered_walk()
        names = Names()
        _outcome, memo, read = self.remembered_walk(names)
        self.assertEqual(memo.reused, 0)
        self.assertEqual(len(read), 6)

    def test_each_folder_is_read_again_after_a_while(self):
        self.remembered_walk()
        later = time.time() + 61 * 86400
        with patch.object(dir_memo.time, "time", return_value=later):
            _outcome, memo, read = self.remembered_walk()
        self.assertEqual(memo.reused, 0, "두 배(60일)를 넘기면 모두 다시 읽는다")
        sooner = time.time() + 29 * 86400
        with patch.object(dir_memo.time, "time", return_value=sooner):
            _outcome, memo, read = self.remembered_walk()
        self.assertEqual(read, [])


class ListingTests(unittest.TestCase):
    def test_packing_keeps_names_that_are_not_utf8(self):
        odd = os.fsdecode(b"bad\xffname") if os.name != "nt" else "bad\udcffname"
        listing = dir_memo.Listing(subdirs=[odd], blocks=8, files=1, logical=100, newest=5.0,
                                   days={10: 8}, owners={1000: [8, 1]}, big=[(4, odd)],
                                   verify=[("drc.log", 100, 5.0)], names=[odd])
        self.assertEqual(dir_memo.Listing.unpack(listing.pack()), listing)

    def test_old_files_are_counted_by_day(self):
        listing = dir_memo.Listing(days={0: 10, 1: 20, 2: 40})
        self.assertEqual(listing.cold_blocks(2 * 86400), 30)
        self.assertEqual(listing.cold_blocks(2 * 86400 + 10), 30, "경계의 하루는 안 오래됨")

    def test_the_reread_day_is_spread_between_once_and_twice(self):
        spans = {dir_memo.reread_after(f"/bak/{index}", 30) / 86400 for index in range(200)}
        self.assertTrue(all(30 <= span < 60 for span in spans))
        self.assertGreater(max(spans) - min(spans), 20)


class NightTests(unittest.TestCase):
    """밤 스캔이 백업 계정에만 기억을 쓰고, 두 번째 바퀴는 다시 읽지 않는다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.data_dir = self.tmp / "data"
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_PYTHON
        for name, kind in (("bak", config_module.ACCOUNT_KIND_BACKUP),
                           ("proj", config_module.ACCOUNT_KIND_PROJECT)):
            run = self.tmp / name / "chip" / "01_run_1201"
            run.mkdir(parents=True)
            (run / "out.log").write_bytes(b"x" * 4000)
            for folder, _dirs, _files in os.walk(self.tmp / name):
                os.utime(folder, (OLD, OLD))
            config_module.add_account(self.config, name, str(self.tmp / name), data_dir=self.data_dir,
                                      kind=kind)
        # 밤에 백업이 도는 것은 낮 스캔을 끈 때뿐이고, 백업 계정은 담기는 위치 아래만 잰다 (판 .18.3)
        self.config.settings.daytime_scan = False
        config_module.set_backup_roots(self.config, self.config.accounts[0].account_id,
                                       [str(self.tmp / "bak" / "chip")])

    def night(self, day):
        nightly_scan.run_nightly_scan(
            self.data_dir, self.config, bypass_window=True,
            clock=lambda: datetime(2026, 12, day, 23, 0),
            top_level_lister=lambda path: [os.path.join(path, name) for name in os.listdir(path)],
            baseline_warmup_seconds=0.0)

    def test_the_second_night_reads_the_backup_from_memory(self):
        backup, project = self.config.accounts
        self.night(14)
        self.night(15)
        self.assertEqual(dir_memo.pass_counts(self.data_dir, backup.account_id, 1), (2, 0))
        self.assertEqual(dir_memo.pass_counts(self.data_dir, backup.account_id, 2), (0, 2))
        self.assertFalse(dir_memo.db_path(self.data_dir, project.account_id).exists(),
                         "프로젝트 계정은 기억하지 않는다")

    def test_zero_turns_it_off(self):
        self.config.settings.backup_reread_days = 0
        self.night(14)
        self.assertFalse(dir_memo.memo_dir(self.data_dir).exists())

    def test_a_negative_day_count_is_refused(self):
        path = config_module.config_file(self.data_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"settings": {"backup_reread_days": -1}, "accounts": []}),
                        encoding="utf-8")
        with self.assertRaises(config_module.ConfigError):
            config_module.load_config(self.data_dir)
        self.assertEqual(config_module.Settings().backup_reread_days, 30)


if __name__ == "__main__":
    unittest.main()
