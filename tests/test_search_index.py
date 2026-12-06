"""이름 목록 (`search_index`) - 크기 순회가 남기고, 바퀴 끝에 잇고, 덩어리에서 찾는다.

2026-12-06 사용자 결정 '크기 순회에서 이름 목록': 예전처럼 따로 한 번 더 훑지 않고, NFS 위
SQLite 에 쓰지도 않는다. 여기서 못박는 것:

- 순회가 본 이름이 실제 폴더와 **정확히** 같다 (빠뜨림·중복 없음) - 체크포인트가 시간 초과로
  끊겨 하위 폴더를 다시 재도 마찬가지.
- 바퀴가 끝나야 목록이 바뀌고, 켠 바퀴 도중이면 '일부' 다.
- 파일 내용은 들어가지 않는다.
- 찾기: 이름 / 경로 전체, 띄어 쓴 낱말 모두, 영문 대소문자 무시, 상한, 멈춤.
"""

import gzip
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from smvwp import admin_auth
from smvwp import config as config_module
from smvwp import detail_scan, nightly_scan, scan_store, search_index, walker


def _tree(root: Path) -> None:
    """체크포인트 하나(big) 아래 깊이가 다른 가지 넷과 루트에 든 파일."""

    for branch, depth in (("c0", 1), ("c1", 3), ("c2", 2), ("c3", 1)):
        folder = root / "big" / branch
        for level in range(depth):
            folder = folder / f"deep{level}"
        folder.mkdir(parents=True)
        (folder / f"{branch}.dat").write_text("SECRET_CONTENT", encoding="utf-8")
        (root / "big" / branch / "top.log").write_text("x", encoding="utf-8")
    (root / "big" / "readme.txt").write_text("x", encoding="utf-8")
    (root / "small").mkdir()
    (root / "small" / "a.v").write_text("x", encoding="utf-8")
    (root / "root_file.cfg").write_text("x", encoding="utf-8")
    # 스냅샷 사본은 크기에서도 이름에서도 뺀다 (어느 깊이든 - 크기 순회와 같은 규칙).
    (root / "big" / "c0" / ".snapshot").mkdir()
    (root / "big" / "c0" / ".snapshot" / "old.dat").write_text("x", encoding="utf-8")


def _expected(root: Path) -> set:
    found = set()
    for folder, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if name not in detail_scan.SNAPSHOT_DIR_NAMES]
        for name in dirs:
            found.add(search_index.slashed(os.path.join(folder, name)) + "/")
        for name in files:
            found.add(search_index.slashed(os.path.join(folder, name)))
    return found


def _listed(data_dir: Path, account_id: str) -> list:
    with gzip.open(search_index.list_path(data_dir, account_id), "rb") as source:
        return [raw.rstrip(b"\n") for raw in source]


def _as_set(raw_lines) -> set:
    found = set()
    for raw in raw_lines:
        path, is_dir = search_index.decode(raw)
        found.add(path + ("/" if is_dir else ""))
    return found


class LineTests(unittest.TestCase):
    def test_folders_end_with_a_slash_and_come_back(self):
        self.assertEqual(search_index.line("/a/b", True), "/a/b/\n")
        self.assertEqual(search_index.decode(b"/a/b/"), ("/a/b", True))
        self.assertEqual(search_index.decode(b"/a/b.txt"), ("/a/b.txt", False))

    def test_a_newline_in_a_name_does_not_split_the_line(self):
        written = search_index.line("/a/we\nird", False)
        self.assertEqual(written.count("\n"), 1)
        self.assertEqual(search_index.decode(written.rstrip("\n").encode()), ("/a/we\nird", False))

    def test_names_that_are_not_utf8_survive(self):
        raw = b"/a/caf\xe9.txt"   # latin-1 이름 - UTF-8 이 아니다
        text = raw.decode("utf-8", "surrogateescape")
        written = search_index.line(text, False).rstrip("\n").encode("utf-8", "surrogateescape")
        self.assertEqual(written, raw)
        self.assertEqual(search_index.decode(written)[0], text)


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data_dir = self.root / "data"
        self.account_path = self.root / "acct"
        self.account_path.mkdir()
        _tree(self.account_path)


class WalkerNamesTests(_Case):
    def test_the_size_walk_lists_every_name_once_and_no_content(self):
        collector = search_index.Collector(self.data_dir, "acct-1", 1)
        for number, top in enumerate(("big", "small"), start=1):
            chunk = collector.chunk(number)
            outcome = detail_scan.measure_tree(
                str(self.account_path / top), 60, engine=detail_scan.ENGINE_PYTHON, workers=3,
                names=chunk)
            self.assertTrue(outcome.completed)
            chunk.finish()
        head = search_index.merge(self.data_dir, "acct-1", 1, str(self.account_path), "2026-12-06T00:00:00+00:00",
                                  exclude_names=detail_scan.SNAPSHOT_DIR_NAMES)
        lines = _listed(self.data_dir, "acct-1")
        self.assertEqual(len(lines), len(set(lines)), "두 번 적힌 이름")
        self.assertEqual(_as_set(lines), _expected(self.account_path))
        self.assertEqual(head["lines"], len(lines))
        self.assertFalse(head["partial"])
        with gzip.open(search_index.list_path(self.data_dir, "acct-1"), "rb") as source:
            self.assertNotIn(b"SECRET_CONTENT", source.read())
        self.assertNotIn(".snapshot", "".join(_as_set(lines)))

    def test_without_a_list_the_walk_is_unchanged(self):
        outcome = walker.walk_tree(str(self.account_path / "big"), workers=2)
        self.assertTrue(outcome.completed)
        self.assertFalse(search_index.names_dir(self.data_dir).exists())


class TimedOutCheckpointTests(_Case):
    """끊긴 체크포인트 - 끝나지 못한 하위 폴더는 새 체크포인트로 다시 잰다. 그 안의 이름을
    남기면 두 번 적히고, 루트 자리 목록을 버리면 빠진다."""

    def scan_all(self, stop_after: int) -> list:
        data_dir = self.root / f"data{stop_after}"
        account_id = "acct-1"
        collector = search_index.Collector(data_dir, account_id, 1)
        tops = [str(self.account_path / "big"), str(self.account_path / "small")]
        calls = {"n": 0}
        real = walker.ParallelWalker._expired

        def expire_once(walk):
            # 첫 체크포인트(big)만 디렉터리 `stop_after` 개를 읽은 뒤 끊는다.
            if walk.root.endswith("big"):
                calls["n"] += 1
                return calls["n"] > stop_after
            return real(walk)

        with scan_store.session(data_dir) as conn:
            scan_store.seed_checkpoints(conn, account_id, scan_store.BASELINE, 1, tops)
            statuses = []
            with patch.object(walker.ParallelWalker, "_expired", expire_once):
                while True:
                    checkpoint = scan_store.next_pending(conn, account_id, scan_store.BASELINE, 1)
                    if checkpoint is None:
                        break
                    statuses.append(detail_scan.process_one_checkpoint(
                        conn, checkpoint, 600, max_depth=3, generation=1,
                        engine=detail_scan.ENGINE_PYTHON, workers=1, names=collector))
        search_index.merge(data_dir, account_id, 1, str(self.account_path), "2026-12-06T00:00:00+00:00",
                           exclude_names=detail_scan.SNAPSHOT_DIR_NAMES)
        return statuses, _listed(data_dir, account_id)

    def test_split_checkpoints_list_every_name_exactly_once(self):
        expected = _expected(self.account_path)
        for stop_after in range(1, 9):
            with self.subTest(stop_after=stop_after):
                statuses, lines = self.scan_all(stop_after)
                self.assertIn(scan_store.STATUS_SPLIT, statuses)   # 정말 끊겼다
                self.assertEqual(len(lines), len(set(lines)), "두 번 적힌 이름")
                self.assertEqual(_as_set(lines), expected)

    def test_keep_rule(self):
        keep = search_index.keep_after_timeout("/acct/big", ["/acct/big/c3", "/acct/big/c3/d"])
        self.assertTrue(keep(b"/acct/big/readme.txt\n"))       # 루트 자리에서 읽은 것
        self.assertTrue(keep(b"/acct/big/c0/\n"))              # 하위 폴더 이름 자체도
        self.assertTrue(keep(b"/acct/big/c3/d/x.dat\n"))       # 끝난 가지 안
        self.assertFalse(keep(b"/acct/big/c0/top.log\n"))      # 다시 잴 가지 안
        self.assertFalse(keep(b"/acct/big/c0/deep0/\n"))
        self.assertFalse(keep(b"/elsewhere/x\n"))


class ChunkTests(_Case):
    def test_measuring_the_same_checkpoint_again_rewrites_its_piece(self):
        """프로세스가 죽은 밤 - 같은 체크포인트를 다음 밤 다시 잰다. 조각이 겹쳐 쌓이면 안 된다."""

        collector = search_index.Collector(self.data_dir, "acct-1", 1)
        for _ in range(2):
            chunk = collector.chunk(7)
            detail_scan.measure_tree(str(self.account_path / "small"), 60,
                                     engine=detail_scan.ENGINE_PYTHON, names=chunk)
            self.assertEqual(chunk.finish(), 1)
        pieces = [path.name for path in collector.folder.iterdir()]
        self.assertEqual(pieces, ["7.gz"])

    def test_an_empty_walk_removes_an_old_piece(self):
        collector = search_index.Collector(self.data_dir, "acct-1", 1)
        chunk = collector.chunk(3)
        chunk.write([search_index.line("/x/old.dat", False)])
        chunk.finish()
        again = collector.chunk(3)
        self.assertEqual(again.finish(), 0)
        self.assertFalse((collector.folder / "3.gz").exists())

    def test_a_piece_is_invisible_until_finished(self):
        collector = search_index.Collector(self.data_dir, "acct-1", 1)
        chunk = collector.chunk(1)
        chunk.write([search_index.line("/x/a.dat", False)])
        self.assertEqual(list(collector.folder.glob("*.gz")), [])
        chunk.discard()
        self.assertEqual(list(collector.folder.iterdir()), [])


class MergeTests(_Case):
    def piece(self, generation: int, number: int, *paths, late=False):
        collector = search_index.Collector(self.data_dir, "acct-1", generation, late=late)
        chunk = collector.chunk(number)
        chunk.write([search_index.line(path, False) for path in paths])
        chunk.finish()

    def test_nothing_collected_means_no_list(self):
        self.assertIsNone(search_index.merge(self.data_dir, "acct-1", 1, str(self.account_path), "t"))
        self.assertIsNone(search_index.manifest(self.data_dir, "acct-1"))

    def test_merge_joins_pieces_adds_the_root_and_drops_old_rounds(self):
        self.piece(1, 1, "/old/x")
        self.piece(2, 1, "/acct/big/a.dat", "/acct/big/b.dat")
        self.piece(2, 2, "/acct/small/c.v")
        self.piece(3, 1, "/acct/next.dat")   # 다음 바퀴 - 이미 모으는 중
        head = search_index.merge(self.data_dir, "acct-1", 2, str(self.account_path), "2026-12-06T01:02:03+00:00")
        root = {search_index.slashed(str(self.account_path / name)) + suffix
                for name, suffix in (("big", "/"), ("small", "/"), ("root_file.cfg", ""))}
        self.assertEqual(_as_set(_listed(self.data_dir, "acct-1")),
                         {"/acct/big/a.dat", "/acct/big/b.dat", "/acct/small/c.v"} | root)
        self.assertEqual(head["lines"], 6)
        self.assertEqual(head["generation"], 2)
        self.assertEqual(search_index.manifest(self.data_dir, "acct-1")["lines"], 6)
        names = sorted(path.name for path in search_index.names_dir(self.data_dir).iterdir())
        self.assertEqual(names, ["acct-1.g3", "acct-1.gz", "acct-1.json"])
        self.assertTrue(search_index.collecting(self.data_dir, "acct-1"))

    def test_turned_on_mid_round_is_partial(self):
        self.piece(1, 5, "/acct/big/a.dat", late=True)
        head = search_index.merge(self.data_dir, "acct-1", 1, str(self.account_path), "t")
        self.assertTrue(head["partial"])
        self.piece(2, 1, "/acct/big/a.dat")
        self.assertFalse(search_index.merge(self.data_dir, "acct-1", 2, str(self.account_path), "t")["partial"])


class SearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        self.make("a", [("/p/a/Results/run_12/out.LOG", False), ("/p/a/Results/run_12", True),
                        ("/p/a/notes/run_3.log", False), ("/p/a/설계/도면_최종.dwg", False)])
        self.make("b", [("/p/b/x/out.log", False)])

    def make(self, account_id, entries):
        collector = search_index.Collector(self.data_dir, account_id, 1)
        chunk = collector.chunk(1)
        chunk.write([search_index.line(path, is_dir) for path, is_dir in entries])
        chunk.finish()
        root = Path(self.data_dir) / f"root_{account_id}"
        root.mkdir()
        search_index.merge(self.data_dir, account_id, 1, str(root), "t")

    def paths(self, *args, **kwargs):
        return sorted(hit.path for hit in search_index.search(self.data_dir, *args, **kwargs).hits)

    def test_name_only_by_default_and_full_path_on_request(self):
        self.assertEqual(self.paths(["a"], "run_12"), ["/p/a/Results/run_12"])
        self.assertEqual(self.paths(["a"], "run_12", whole_path=True),
                         ["/p/a/Results/run_12", "/p/a/Results/run_12/out.LOG"])

    def test_every_word_must_match_and_case_is_ignored(self):
        self.assertEqual(self.paths(["a", "b"], "OUT .log"), ["/p/a/Results/run_12/out.LOG", "/p/b/x/out.log"])
        self.assertEqual(self.paths(["a"], "run log"), ["/p/a/notes/run_3.log"])
        self.assertEqual(self.paths(["a"], "도면 최종"), ["/p/a/설계/도면_최종.dwg"])

    def test_folders_are_marked(self):
        hits = search_index.search(self.data_dir, ["a"], "run_12").hits
        self.assertEqual([(hit.name, hit.is_dir, hit.folder) for hit in hits],
                         [("run_12", True, "/p/a/Results")])

    def test_limit_marks_more(self):
        found = search_index.search(self.data_dir, ["a", "b"], "o", limit=2, whole_path=True)
        self.assertEqual(len(found.hits), 2)
        self.assertTrue(found.truncated)

    def test_accounts_without_a_list_are_named(self):
        found = search_index.search(self.data_dir, ["a", "zz"], "out")
        self.assertEqual(found.missing, ["zz"])
        self.assertEqual(found.searched, ["a"])
        self.assertEqual(found.lines, 4)

    def test_a_match_across_block_edges_is_found(self):
        with patch.object(search_index, "SEARCH_BLOCK", 7):
            self.assertEqual(self.paths(["a"], "도면_최종"), ["/p/a/설계/도면_최종.dwg"])
            self.assertEqual(self.paths(["a", "b"], "out.log"),
                             ["/p/a/Results/run_12/out.LOG", "/p/b/x/out.log"])

    def test_stop_ends_early(self):
        found = search_index.search(self.data_dir, ["a", "b"], "o", should_stop=lambda: True)
        self.assertTrue(found.stopped)
        self.assertEqual(found.searched, ["a"])

    def test_empty_query_finds_nothing(self):
        self.assertEqual(search_index.search(self.data_dir, ["a"], "   ").hits, [])


class PruneTests(unittest.TestCase):
    def test_only_lists_of_kept_accounts_stay(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            for account_id in ("keep", "gone"):
                chunk = search_index.Collector(data_dir, account_id, 1).chunk(1)
                chunk.write([search_index.line("/x/a", False)])
                chunk.finish()
                root = data_dir / f"r_{account_id}"
                root.mkdir()
                search_index.merge(data_dir, account_id, 1, str(root), "t")
                search_index.Collector(data_dir, account_id, 2)   # 다음 바퀴 모으는 중
            (search_index.names_dir(data_dir) / ".gone.gz.123.tmp").write_bytes(b"")
            self.assertEqual(search_index.prune(data_dir, ["keep"]), 4)
            self.assertEqual(sorted(path.name for path in search_index.names_dir(data_dir).iterdir()),
                             ["keep.g2", "keep.gz", "keep.json"])


class NightlyScanNamesTests(unittest.TestCase):
    """밤 스캔 한 번 - 켠 계정만, 크기 순회 한 번으로."""

    NIGHT = datetime(2026, 8, 24, 23, 0)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.data_dir = root / "data"
        self.account_path = root / "acct"
        self.account_path.mkdir()
        _tree(self.account_path)
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_PYTHON
        self.account = config_module.add_account(
            self.config, "project_a", str(self.account_path), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)

    def run_scan(self):
        return nightly_scan.run_nightly_scan(
            self.data_dir, self.config, bypass_window=True, clock=lambda: self.NIGHT,
            baseline_warmup_seconds=0.0)

    def test_off_by_default(self):
        summary = self.run_scan()
        self.assertEqual(summary.accounts[0].search_status, "skipped")
        self.assertFalse(search_index.list_path(self.data_dir, self.account.account_id).exists())

    def test_on_lists_every_name_from_the_one_size_walk(self):
        self.account.search_indexing = True
        config_module.save_config(self.data_dir, self.config)
        seen = []
        real = os.scandir
        deep = search_index.slashed(str(self.account_path / "big" / "c1" / "deep0"))

        def counting(path=".", *args, **kwargs):
            # 리눅스의 shutil.rmtree 는 os.scandir(파일 기술자 int) 로 연다 - 그것은 건너뛴다.
            if not isinstance(path, int) and search_index.slashed(os.fspath(path)) == deep:
                seen.append(path)
            return real(path, *args, **kwargs)

        with patch("os.scandir", side_effect=counting):
            summary = self.run_scan()
        self.assertEqual(summary.accounts[0].baseline_status, "done")
        self.assertEqual(summary.accounts[0].search_status, "done")
        self.assertEqual(len(seen), 1, "크기 순회 말고 따로 훑었다")
        lines = _listed(self.data_dir, self.account.account_id)
        self.assertEqual(_as_set(lines), _expected(self.account_path))
        self.assertEqual(summary.accounts[0].search_entries, len(lines))
        found = search_index.search(self.data_dir, [self.account.account_id], "c2.dat")
        self.assertEqual([hit.name for hit in found.hits], ["c2.dat"])

    def test_a_failed_merge_does_not_fail_the_scan(self):
        self.account.search_indexing = True
        config_module.save_config(self.data_dir, self.config)
        with patch("smvwp.search_index.merge", side_effect=OSError("디스크 오류")):
            summary = self.run_scan()
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(summary.accounts[0].baseline_status, "done")
        self.assertEqual(summary.accounts[0].search_status, "error")

    def test_lists_of_removed_or_turned_off_accounts_are_pruned(self):
        self.account.search_indexing = True
        config_module.save_config(self.data_dir, self.config)
        self.run_scan()
        stray = search_index.names_dir(self.data_dir) / "removed-account.gz"
        stray.write_bytes(b"")
        self.run_scan()
        self.assertFalse(stray.exists())
        self.assertTrue(search_index.list_path(self.data_dir, self.account.account_id).exists())
        self.account.search_indexing = False
        config_module.save_config(self.data_dir, self.config)
        self.run_scan()
        self.assertFalse(search_index.list_path(self.data_dir, self.account.account_id).exists())


class AdminAuthTests(unittest.TestCase):
    def test_default_pin_works_when_nothing_stored(self):
        self.assertTrue(admin_auth.verify_pin(admin_auth.DEFAULT_PIN, ""))

    def test_wrong_pin_is_rejected(self):
        self.assertFalse(admin_auth.verify_pin("0000", ""))

    def test_hash_round_trip(self):
        stored = admin_auth.hash_pin("4321")
        self.assertTrue(admin_auth.verify_pin("4321", stored))
        self.assertFalse(admin_auth.verify_pin("1234", stored))

    def test_hash_is_salted(self):
        """같은 PIN이라도 저장값이 매번 달라야 한다."""

        self.assertNotEqual(admin_auth.hash_pin("1111"), admin_auth.hash_pin("1111"))

    def test_pin_is_not_stored_in_plaintext(self):
        """저장값은 hex(salt$digest)뿐이어서 PIN 문자가 남을 수 없다.

        예전에는 숫자 PIN("4321")이 저장값에 없는지를 봤는데, 저장값이 97자
        hex라 그 네 글자가 **우연히** 들어갈 확률이 약 0.14%였다. 구현이
        멀쩡해도 가끔 실패하는 테스트여서, hex에 나올 수 없는 문자를 쓰는
        방식으로 바꿨다 - 이제 통과/실패가 구현만으로 결정된다.
        """

        stored = admin_auth.hash_pin("pin-zzzz")
        self.assertNotIn("pin-zzzz", stored)
        self.assertNotIn("zzzz", stored)

        salt_hex, _, digest_hex = stored.partition("$")
        self.assertTrue(salt_hex and digest_hex)
        for part in (salt_hex, digest_hex):
            self.assertRegex(part, r"^[0-9a-f]+$")

    def test_malformed_stored_hash_is_rejected(self):
        self.assertFalse(admin_auth.verify_pin("4321", "garbage-without-separator"))


if __name__ == "__main__":
    unittest.main()
