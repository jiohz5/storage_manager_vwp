"""이름 검색 빠르기 재기 (`search_bench`, `smvwp_cli.py search-bench`) - 2026-12-17.

사용자: "이미 모든 파일을 훑어 놨다는 가정하에 특정 파일 이름 규칙으로 찾는 것이 오래 걸리는 일일지
아니면 색인을 해 둬야 하는 행위일지". 여기서 못박는 것:

- 모아 둔 이름 목록(`names/<계정>.gz`)만 읽는다 - 크기 순회 · 스토리지는 건드리지 않는다.
- 지금 검색 길(`search_index._search_file`)을 그대로 재고, 표본 크기에서 멈춘다 (`max_raw`).
- 무늬(`*_final*.gds`)는 이름에만 맞춰 본다.
- 판정 문턱: 끝까지 10초 안 = 색인 필요 없음, 60초 안(또는 나눠서 10초 안) = 견딤, 넘으면 색인.
- 바깥 grep 이 도중에 죽으면 빠르기로 치지 않는다 (윈도우 Git Bash 에서 실제로 그랬다).
- 코드 `SM Q…` 를 `fb` 가 풀어 말한다.
"""

import contextlib
import gzip
import io
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import feedback, search_bench, search_index


def _make(data_dir: Path, account_id: str, paths) -> None:
    collector = search_index.Collector(data_dir, account_id, 1)
    chunk = collector.chunk(1)
    chunk.write([search_index.line(path.rstrip("/"), path.endswith("/")) for path in paths])
    chunk.finish()
    root = data_dir / f"root_{account_id}"
    root.mkdir()
    search_index.merge(data_dir, account_id, 1, str(root), "t")


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)


class SampleStopsTests(_Case):
    def test_the_search_path_stops_after_the_sample(self):
        _make(self.data_dir, "a", [f"/p/a/run_{i:05d}/out_{i:05d}.gds" for i in range(4000)])
        path = search_index.list_path(self.data_dir, "a")
        terms = search_index.terms_of("out_03999")
        whole = search_index.Found()
        search_index._search_file(path, "a", terms, False, whole, 500, lambda: False)
        self.assertEqual([hit.name for hit in whole.hits], ["out_03999.gds"])
        with patch.object(search_index, "SEARCH_BLOCK", 1024):
            part = search_index.Found()
            search_index._search_file(path, "a", terms, False, part, 500, lambda: False, max_raw=4096)
        self.assertEqual(part.hits, [])      # 앞 4KB 만 보고 끝냈다 - 마지막 줄까지 안 갔다


class PatternTests(_Case):
    def test_a_pattern_matches_the_name_only_ignoring_case(self):
        first, rule = search_bench.pattern_matcher("*_FINAL*.gds")
        self.assertEqual(first, b"_final")
        self.assertTrue(rule.match("cpu_final_v2.gds"))
        self.assertFalse(rule.match("cpu_final_v2.gds.bak"))
        _make(self.data_dir, "a", ["/p/a/x_final/", "/p/a/x_final/top.gds", "/p/a/y/top_Final_2.GDS",
                                   "/p/a/y/top_final.oas"])
        path = search_index.list_path(self.data_dir, "a")
        rate = search_bench._pattern(path, 1 << 20, 5, pattern="*_final*.gds")
        self.assertEqual(rate.hits, 1)       # 폴더 이름의 _final 은 아니다 - 이름에만


class UniqueNamesTests(_Case):
    def test_repeated_names_in_run_folders_count_once(self):
        paths = [f"/p/a/run_{i:03d}/" for i in range(100)]
        paths += [f"/p/a/run_{i:03d}/timing.rpt" for i in range(100)]
        _make(self.data_dir, "a", paths)
        names, seen = search_bench.unique_names(search_index.list_path(self.data_dir, "a"))
        self.assertEqual(seen, search_index.manifest(self.data_dir, "a")["lines"])
        self.assertEqual(names, seen - 99)        # timing.rpt 백 줄이 한 이름
        bench = search_bench.Bench(unique=(5, 1000))
        self.assertEqual(search_bench.unique_share(bench), 0.5)
        self.assertIn("U 서로 다른 이름: 줄의 0.5%", "\n".join(search_bench.decode_code("SM Q1217.1 U0.5")))


class GrepTests(unittest.TestCase):
    def test_a_crashed_grep_is_not_a_speed(self):
        crashed = lambda *a, **k: types.SimpleNamespace(returncode=134, stdout=b"")
        rate = search_bench._grep(Path("x.gz"), 100, run=crashed, which=lambda tool: "/bin/" + tool)
        self.assertTrue(rate.error)
        self.assertIsNone(rate.lines_per_s)
        none_found = lambda *a, **k: types.SimpleNamespace(returncode=1, stdout=b"0\n")
        rate = search_bench._grep(Path("x.gz"), 100, run=none_found, which=lambda tool: "/bin/" + tool)
        self.assertEqual(rate.error, "")
        self.assertEqual(rate.lines, 100)

    def test_no_tools_no_grep(self):
        rate = search_bench._grep(Path("x.gz"), 100, run=None, which=lambda tool: None)
        self.assertIn("없음", rate.error)


class VerdictTests(unittest.TestCase):
    def bench(self, lines, speed, biggest=None):
        bench = search_bench.Bench()
        if biggest is None:
            biggest = lines
        rest = lines - biggest
        bench.lists = [search_bench.ListInfo("big", Path("big.gz"), biggest, 1)]
        while rest > 0:         # 나머지는 가장 큰 것보다 크지 않은 계정들로
            part = min(rest, biggest)
            bench.lists.append(search_bench.ListInfo(f"r{len(bench.lists)}", Path("r.gz"), part, 1))
            rest -= part
        bench.search = search_bench.Rate(1, 1.0, speed)
        return bench

    def test_thresholds(self):
        self.assertEqual(self.bench(20_000_000, 2_500_000).verdict(), search_bench.VERDICT_FAST)     # 8초
        self.assertEqual(self.bench(100_000_000, 2_500_000).verdict(), search_bench.VERDICT_SPLIT)   # 40초
        # 한 코어 400초지만 계정이 고르게 나뉘어 8개로 나누면 50초 - 그래도 1분 안이 아니다 -> 색인
        self.assertEqual(self.bench(1_000_000_000, 2_500_000, biggest=50_000_000).verdict(),
                         search_bench.VERDICT_INDEX)
        # 한 코어 80초, 나누면 10초 = 가장 큰 계정 10초 -> 나눠 돌리면 견딤
        self.assertEqual(self.bench(200_000_000, 2_500_000, biggest=25_000_000).verdict(),
                         search_bench.VERDICT_SPLIT)
        self.assertEqual(search_bench.Bench().verdict(), search_bench.VERDICT_NONE)

    def test_the_full_run_wins_over_the_estimate(self):
        bench = self.bench(20_000_000, 2_500_000)
        bench.full = search_bench.Rate(0, 300.0, 20_000_000)
        self.assertEqual(bench.verdict(), search_bench.VERDICT_INDEX)


class AllAccountsTests(_Case):
    """이름 목록은 켠 계정만 - 크기 순회가 센 파일 수로 '모든 계정을 다 훑어 뒀다면' 을 어림한다."""

    def test_file_counts_come_from_the_size_walk_read_only(self):
        from smvwp import scan_store

        with scan_store.session(self.data_dir) as conn:
            rows = [("a", 1, 100, 10), ("a", 1, 101, 5), ("a", 2, 100, 3),      # 2세대는 아직 도는 중
                    ("big", 4, 100, 9_000_000), ("big", 4, 102, 1_000_000)]
            conn.executemany("INSERT INTO baseline_owners (account_id, generation, uid, name, size_kb, file_count) "
                             "VALUES (?, ?, ?, NULL, 1, ?)", rows)
            conn.commit()
        before = (self.data_dir / "detail_scan.db").stat().st_mtime_ns
        self.assertEqual(search_bench.files_per_account(self.data_dir), {"a": 15, "big": 10_000_000})
        self.assertEqual((self.data_dir / "detail_scan.db").stat().st_mtime_ns, before)
        self.assertEqual(search_bench.files_per_account(self.data_dir / "nowhere"), {})

    def test_the_verdict_is_for_all_accounts(self):
        bench = search_bench.Bench()
        bench.lists = [search_bench.ListInfo("a", Path("a.gz"), 1_000_000, 1)]
        bench.search = search_bench.Rate(1, 1.0, 2_500_000)
        self.assertEqual(bench.verdict(), search_bench.VERDICT_FAST)          # 켠 계정만이면 0.4초
        bench.all_files = {"a": 900_000, **{f"b{i}": 20_000_000 for i in range(10)}}
        self.assertEqual(bench.all_lines(), 201_000_000)                       # a 는 이름 목록의 줄
        self.assertAlmostEqual(bench.all_seconds(), 80.4)
        self.assertAlmostEqual(bench.all_split_seconds(), 10.05)
        self.assertEqual(bench.verdict(), search_bench.VERDICT_INDEX)          # 1분 넘고 나눠도 10초 넘음
        code = search_bench.code_line(bench, version_code="1217.1")
        self.assertIn(" A20100-11-80.4-10.1 ", code)
        said = "\n".join(search_bench.decode_code(code))
        self.assertIn("모든 계정을 다 훑어 뒀다면: 계정 11개 · 20100만 파일 · 한 코어 80.4초", said)


class RunTests(_Case):
    def test_it_reads_only_our_lists_and_says_a_code(self):
        _make(self.data_dir, "a", [f"/p/a/blk/run_{i:04d}/top_final.gds" for i in range(3000)])
        _make(self.data_dir, "b", ["/p/b/x.log"])
        said = []
        with patch.object(search_bench, "_grep", return_value=search_bench.Rate(error="gzip · grep 없음")):
            bench = search_bench.run(self.data_dir, sample_mb=1, full=True, say=said.append)
        self.assertEqual([item.account_id for item in bench.lists], ["a", "b"])   # 큰 것부터
        self.assertEqual(bench.total_lines, sum(search_index.manifest(self.data_dir, account)["lines"]
                                                for account in ("a", "b")))
        self.assertEqual(bench.sample.account_id, "a")
        self.assertGreaterEqual(bench.search.lines, 3000)
        self.assertEqual(bench.search.hits, 0)
        self.assertEqual(bench.full.hits, 0)
        code = search_bench.code_line(bench, version_code="1217.1")
        self.assertRegex(code, r"^SM Q1217\.1 L[\d.]+-[\d.]+-2 R[\dx.]+(-[\dx.]+){4} E[\dx.]+-[\dx.]+-[\dx.]+ "
                               r"Ax-0-x-x U[\d.]+ Ja F[\d.]+$")
        text = "\n".join(search_bench.report_lines(bench))
        self.assertIn("판정: 색인 필요 없음", text)
        self.assertIn("gzip · grep 없음", text)

    def test_no_lists_yet(self):
        bench = search_bench.run(self.data_dir)
        self.assertEqual(bench.verdict(), search_bench.VERDICT_NONE)
        self.assertIn("이름 목록이 아직 없다", search_bench.report_lines(bench)[0])
        self.assertIn(" Jx", search_bench.code_line(bench, version_code="1217.1"))

    def test_no_lists_but_file_counts_measures_a_fake_list_in_temp(self):
        made = []
        real = search_bench.write_synthetic

        def spy(path, lines):
            made.append(path)
            return real(path, lines)

        with patch.object(search_bench, "files_per_account", return_value={"a": 3_000_000, "b": 1_000_000}), \
                patch.object(search_bench, "write_synthetic", spy), \
                patch.object(search_bench, "_grep", return_value=search_bench.Rate(error="없음")):
            bench = search_bench.run(self.data_dir, synthetic_lines=5000)
        self.assertTrue(bench.synthetic)
        self.assertEqual(bench.sample.lines, 5000)
        self.assertFalse(made[0].exists())                                  # 임시 폴더째 지웠다
        self.assertNotIn(str(self.data_dir), str(made[0]))                  # 데이터 폴더에 안 쓴다
        self.assertFalse((self.data_dir / "names").exists())
        self.assertEqual(bench.all_lines(), 4_000_000)
        self.assertIn(bench.verdict(), (search_bench.VERDICT_FAST, search_bench.VERDICT_SPLIT))
        code = search_bench.code_line(bench, version_code="1217.1")
        self.assertTrue(code.endswith(" Y"))
        self.assertIn(" A400-2-", code)
        text = "\n".join(search_bench.report_lines(bench))
        self.assertIn("가짜 목록", text)
        self.assertIn("모든 계정을 다 훑어 뒀다면", text)

    def test_the_fake_list_looks_like_our_lists(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "n.gz"
            info = search_bench.write_synthetic(path, 3000)
            with gzip.open(path, "rt", encoding="utf-8") as source:
                lines = source.read().splitlines()
        self.assertEqual(info.lines, 3000)
        self.assertEqual(len(lines), 3000)
        self.assertTrue(all(line.startswith("/proj/soc/user") for line in lines))
        self.assertTrue(any(line.endswith("/") for line in lines))           # 폴더 줄도 있다

    def test_the_cli_prints_the_code(self):
        import smvwp_cli

        _make(self.data_dir, "a", ["/p/a/x.gds"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                patch.object(search_bench, "_grep", return_value=search_bench.Rate(error="없음")):
            code = smvwp_cli.main(["search-bench", "--data-dir", str(self.data_dir), "--sample-mb", "1"])
        self.assertEqual(code, 0)
        self.assertRegex(out.getvalue(), r"\[SM Q\d{4}\.\d+ L")


class DecodeTests(unittest.TestCase):
    def test_fb_says_what_the_code_means(self):
        said = "\n".join(feedback.decode("[SM Q1217.1 L12000-1800-42 R410-280-250-260-1400 E480-60-35 Jc F512]", {}))
        self.assertIn("이름 검색 빠르기", said)
        self.assertIn("계정 42개 · 12000만 줄 · 압축 1800MB", said)
        self.assertIn("지금 검색 초당 250만 줄", said)
        self.assertIn("바깥 grep 초당 1400만 줄", said)
        self.assertIn("한 코어 480초 · 프로세스 8개 60초 · 가장 큰 계정 35초", said)
        self.assertIn("색인을 권함", said)
        self.assertIn("실제로 끝까지: 512초", said)
        self.assertIn("모름", "\n".join(feedback.decode("SM Q1217.1 Rx-x-x-x-x", {})))


if __name__ == "__main__":
    unittest.main()
