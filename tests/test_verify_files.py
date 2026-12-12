"""검증별 - DRC · LVS 같은 검증의 로그와 결과 파일을 이름으로 모은다 (2026-12-13, 사용자 결정).

사용자: "drc*log 라던지 그 동일 dir 에 있는 *sum 에서 summary 파일을 모아서 볼 수 있고, lvs*log
의 lvs 로그면 결과 파일은 *.lvs 결과 파일일 거고" - "DRC/LVS 는 검증별이라는 사이드바 메뉴에서
제공하자". 그리고 "검증 결과까지 들어가게 되면 내부를 여는 단계까지 가야 되니 더 로드가 걸리지
않나" - 그래서 스캔은 순회가 이미 읽은 이름 · 크기 · 시각만 쓰고 **파일을 열지 않는다**. 결과
파일은 화면에서 사람이 누를 때 그 하나의 끝부분만 읽는다.
"""

import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import nightly_scan, scan_store, verify_files, walker
from tests import support

GB = 1024 * 1024


def default_matcher():
    return verify_files.Matcher(verify_files.rules_from(verify_files.DEFAULT_RULES))


class MatcherTests(unittest.TestCase):
    def test_results_count_only_beside_a_log_of_the_same_check(self):
        matcher = default_matcher()
        seen = [("drc_top.log", 4096, 10.0), ("top.sum", 2048, 11.0), ("notes.txt", 1, 1.0)]
        hits = matcher.pick("/p/run1/drc", [item for item in seen if matcher.wanted(item[0])])
        self.assertEqual({(Path(h.path).name, h.kind, h.role) for h in hits},
                         {("drc_top.log", "DRC", "log"), ("top.sum", "DRC", "result")})
        # 로그 없는 폴더의 *sum 은 검증과 상관없다.
        self.assertEqual(matcher.pick("/p/misc", [("checksum", 10, 1.0)]), [])

    def test_names_match_without_case(self):
        matcher = default_matcher()
        self.assertTrue(matcher.wanted("DRC_Calibre.LOG"))
        self.assertTrue(matcher.wanted("chip.LVS"))
        self.assertFalse(matcher.wanted("layout.gds"))

    def test_no_rules_means_nothing_is_looked_at(self):
        self.assertIsNone(verify_files.matcher_for(SimpleNamespace(verify_rules=[])))
        self.assertFalse(verify_files.Matcher([]).wanted("drc.log"))

    def test_rules_from_the_config_file(self):
        rules = config_module.verify_rule_list([{"kind": "ERC", "log": "erc*.log"}])
        self.assertEqual(rules, [{"kind": "ERC", "log": "erc*.log", "result": ""}])
        with self.assertRaises(config_module.ConfigError):
            config_module.verify_rule_list([{"kind": "ERC"}])
        with self.assertRaises(config_module.ConfigError):
            config_module.verify_rule_list("drc*log")
        self.assertEqual([rule["kind"] for rule in config_module.Settings().verify_rules], ["DRC", "LVS"])


class WalkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "acct"
        drc = self.root / "proj" / "LAYOUT" / "01_run_1201" / "drc"
        lvs = self.root / "proj" / "LAYOUT" / "01_run_1201" / "lvs"
        misc = self.root / "misc"
        for folder in (drc, lvs, misc):
            folder.mkdir(parents=True)
        (drc / "drc_run.log").write_bytes(b"x" * 5000)
        (drc / "top.sum").write_text("TOTAL DRC Results Generated: 3\n")
        (lvs / "lvs_run.log").write_text("log\n")
        (lvs / "top.lvs").write_text("CORRECT\n")
        (misc / "checksum").write_text("no log here\n")

    def test_the_walk_collects_logs_and_results_without_opening_them(self):
        opened = []
        real_open = open

        def spy(path, *args, **kwargs):
            opened.append(str(path))
            return real_open(path, *args, **kwargs)

        with patch("builtins.open", side_effect=spy):
            outcome = walker.walk_tree(str(self.root), max_depth=3, workers=2, verify=default_matcher())
        found = {(Path(h.path).name, h.kind, h.role) for h in outcome.verify_files}
        self.assertEqual(found, {("drc_run.log", "DRC", "log"), ("top.sum", "DRC", "result"),
                                 ("lvs_run.log", "LVS", "log"), ("top.lvs", "LVS", "result")})
        self.assertEqual([p for p in opened if str(self.root) in p], [], "스캔은 파일을 열지 않는다")
        log = next(h for h in outcome.verify_files if h.path.endswith("drc_run.log"))
        self.assertEqual(log.size_kb, 4)

    def test_without_rules_nothing_is_collected(self):
        outcome = walker.walk_tree(str(self.root), max_depth=3, workers=2)
        self.assertEqual(outcome.verify_files, [])

    def test_the_list_keeps_the_newest_when_it_is_too_long(self):
        drc = self.root / "proj" / "LAYOUT" / "01_run_1201" / "drc"
        os.utime(drc / "drc_run.log", (time.time(), time.time() - 3600))
        with patch.object(verify_files, "KEPT_PER_WALK", 1):
            outcome = walker.walk_tree(str(self.root), max_depth=3, workers=2, verify=default_matcher())
        self.assertEqual(len(outcome.verify_files), 1)
        self.assertNotEqual(Path(outcome.verify_files[0].path).name, "drc_run.log", "더 오래된 것이 빠진다")


class StoreAndSnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.config = config_module.load_config(self.data_dir)
        self.config.accounts = [config_module.Account(name="proj", path="/acct", account_id="a1")]

    def pass_(self, generation, hits):
        made = support.whole({"/acct/a": 900 * GB})
        made.verify_files = hits
        with scan_store.session(self.data_dir) as conn:
            support.scan_pass(conn, "a1", generation, ["/acct/a"], {"/acct/a": made})

    def test_the_snapshot_carries_the_checks_of_the_last_finished_pass(self):
        self.pass_(1, [verify_files.Hit("/acct/a/run/drc/old.log", "DRC", "log", 1, 100.0)])
        self.pass_(2, [verify_files.Hit("/acct/a/run/drc/drc.log", "DRC", "log", 7, 300.0),
                       verify_files.Hit("/acct/a/run/drc/top.sum", "DRC", "result", 1, 301.0)])
        snapshot = nightly_scan.get_status_snapshot(self.data_dir, self.config)
        self.assertEqual(snapshot.accounts[0].verify, [
            ["/acct/a/run/drc/top.sum", "DRC", "result", 1, 301.0],
            ["/acct/a/run/drc/drc.log", "DRC", "log", 7, 300.0],
        ])

    def test_they_go_with_the_generation(self):
        for generation in (1, 2, 3):
            self.pass_(generation, [verify_files.Hit(f"/acct/a/drc{generation}.log", "DRC", "log", 1, 1.0)])
        with scan_store.session(self.data_dir) as conn:
            scan_store.prune_old_generations(conn, "a1", keep_last=2)
            left = conn.execute("SELECT DISTINCT generation FROM baseline_verify_files").fetchall()
        self.assertEqual(sorted(row[0] for row in left), [2, 3])


class GroupAndTailTests(unittest.TestCase):
    def test_one_row_per_folder_and_check_newest_first(self):
        runs = verify_files.group([
            ("a1", "/p/r1/drc/drc.log", "DRC", "log", 10, 100.0),
            ("a1", "/p/r1/drc/top.sum", "DRC", "result", 1, 101.0),
            ("a1", "/p/r2/lvs/lvs.log", "LVS", "log", 5, 500.0),
        ])
        self.assertEqual([(run.kind, run.folder) for run in runs], [("LVS", "/p/r2/lvs"), ("DRC", "/p/r1/drc")])
        self.assertEqual(runs[1].results[0][0], "/p/r1/drc/top.sum")
        self.assertEqual(runs[1].latest, 101.0)

    def test_reading_a_result_takes_only_its_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.sum"
            path.write_bytes("".join(f"line {index}\n" for index in range(20000)).encode())
            text, cut = verify_files.read_tail(str(path), limit=1000)
            self.assertTrue(cut)
            self.assertTrue(text.endswith("line 19999\n"))
            self.assertTrue(text.startswith("line "), "잘린 첫 줄은 버린다")
            small = Path(tmp) / "small.lvs"
            small.write_bytes(b"CORRECT\n")
            self.assertEqual(verify_files.read_tail(str(small)), ("CORRECT\n", False))


class NightPassTests(unittest.TestCase):
    """밤 스캔(순회 엔진)이 규칙을 넘겨 실제로 모으는가."""

    def test_the_nightly_walk_gets_the_rules(self):
        seen = []
        real = nightly_scan.detail_scan.process_one_checkpoint

        def spy(*args, **kwargs):
            seen.append(kwargs.get("verify"))
            return real(*args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            account_dir = root / "acct" / "run" / "drc"
            account_dir.mkdir(parents=True)
            (account_dir / "drc.log").write_text("x")
            data_dir = root / "data"
            config = config_module.load_config(data_dir)
            config.settings.scan_engine = config_module.SCAN_ENGINE_PYTHON
            config_module.add_account(config, "acct", str(root / "acct"), data_dir=data_dir)
            with patch.object(nightly_scan.detail_scan, "process_one_checkpoint", side_effect=spy):
                nightly_scan.run_nightly_scan(
                    data_dir, config, bypass_window=True,
                    clock=lambda: datetime(2026, 8, 24, 23, 0),
                    top_level_lister=lambda path: [os.path.join(path, name) for name in os.listdir(path)],
                    baseline_warmup_seconds=0.0)
            self.assertTrue(seen and all(isinstance(m, verify_files.Matcher) for m in seen))
            snapshot = nightly_scan.get_status_snapshot(data_dir, config)
            self.assertEqual([Path(row[0]).name for row in snapshot.accounts[0].verify], ["drc.log"])


if __name__ == "__main__":
    unittest.main()
