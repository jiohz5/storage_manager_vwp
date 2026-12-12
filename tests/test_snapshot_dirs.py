"""계정 바로 아래 `.snapshot*` 는 재지 않는다 - 그리고 예전에 잰 기록은 걷어낸다.

## 왜

2026-12-08 실기: "run 폴더별 용량이 전체 용량보다 더 크게 나온다". 예전 규칙은 이름이 꼭
`.snapshot` 인 폴더만 뺐다. 스토리지에 따라 `.snapshots` (GPFS fileset 루트, snapper) 나
`.snapshot_daily` 처럼 붙여 쓰기도 해서, 계정 바로 아래의 그것이 체크포인트로 깔리고 통째로
재졌다. 사본 안의 run 폴더가 'run 폴더별' 에 따로 잡혀 run 합계가 계정 전체(df)보다 커졌다.

사용자 규칙: 용량을 잴 때는 항상 계정 바로 아래 `.snapshot*` 를 뺀다.
"""

import fnmatch
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import smvwp_cli
from smvwp import config as config_module
from smvwp import detail_scan, nightly_scan, probe, scan_store, snapshots, walker
from smvwp.scan_store import task_runs

GB = 1024 * 1024
NEWEST = 1_780_000_000

SNAPSHOT_NAMES = (".snapshot", ".snapshots", ".snapshot_daily", ".SNAPSHOT", ".Snapshots.hourly",
                  ".zfs", ".ckpt")
REAL_NAMES = ("snapshot", "snapshots", "my.snapshot", "data", ".snap", ".snapsho", "_snapshot", "")


def make_file(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def posix(path: str) -> str:
    return path.replace("\\", "/")


class NameRuleTests(unittest.TestCase):
    def test_names_that_start_with_snapshot_are_snapshots(self):
        for name in SNAPSHOT_NAMES:
            with self.subTest(name=name):
                self.assertTrue(snapshots.is_snapshot_dir(name))
                self.assertTrue(detail_scan.is_snapshot_dir(name), "예전 이름도 같은 규칙")

    def test_other_names_are_not(self):
        for name in REAL_NAMES:
            with self.subTest(name=name):
                self.assertFalse(snapshots.is_snapshot_dir(name))

    def test_a_path_inside_a_snapshot(self):
        self.assertTrue(snapshots.in_snapshot("/acct/.snapshots/daily/taskA/00_run_a"))
        self.assertTrue(snapshots.in_snapshot("C:\\acct\\.snapshot_daily\\x"))
        self.assertFalse(snapshots.in_snapshot("/acct/taskA/00_run_a"))


class DuCommandTests(unittest.TestCase):
    """`du --exclude` 는 이름 조각마다 glob 으로 맞춘다 - 그 맞춤을 그대로 흉내 낸다."""

    def _excluded(self, command, name):
        patterns = [arg[len("--exclude="):] for arg in command if arg.startswith("--exclude=")]
        return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)

    def test_every_snapshot_name_is_excluded_from_both_du_commands(self):
        for command in (detail_scan.du_tree_command("/acct/a", max_depth=3),
                        probe.du_command("/acct/a")):
            for name in SNAPSHOT_NAMES:
                with self.subTest(command=command[1], name=name):
                    self.assertTrue(self._excluded(command, name))
            for name in REAL_NAMES:
                if name:
                    with self.subTest(command=command[1], name=name):
                        self.assertFalse(self._excluded(command, name))
            self.assertEqual(command[-2:], ["--", "/acct/a"])


class WalkTests(unittest.TestCase):
    """순회는 스냅샷 폴더에 들어가지 않는다 - 크기에도, 줄에도, run 에도 안 든다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "acct"
        make_file(self.root / "taskA" / "00_run_a" / "f.bin", 40000)
        make_file(self.root / ".snapshots" / "daily" / "taskA" / "00_run_a" / "f.bin", 400000)
        make_file(self.root / ".snapshot_daily" / "x" / "f.bin", 200000)
        make_file(self.root / "taskA" / ".Snapshot" / "old.bin", 100000)

    def test_measure_tree_with_the_walker(self):
        outcome = detail_scan.measure_tree(str(self.root), 60, max_depth=9,
                                           engine=detail_scan.ENGINE_PYTHON)
        paths = [posix(path) for path, _ in outcome.entries]
        self.assertFalse([path for path in paths if snapshots.in_snapshot(path)], paths)
        sizes = dict((posix(path), kb) for path, kb in outcome.entries)
        self.assertLess(sizes[posix(str(self.root))], 200, "스냅샷 사본 700KB 가 들면 안 된다")

    def test_walk_tree_takes_a_rule(self):
        plain = walker.walk_tree(str(self.root), max_depth=9, workers=1)
        ruled = walker.walk_tree(str(self.root), max_depth=9, workers=1,
                                 exclude=snapshots.is_snapshot_dir)
        self.assertGreater(plain.root_size_kb, ruled.root_size_kb + 600)
        self.assertNotIn("snapshot", " ".join(p for p, _ in ruled.entries).lower())

    def test_checkpoints_are_not_seeded_or_split_into_snapshots(self):
        kept = detail_scan.list_immediate_subdirs(str(self.root))
        self.assertEqual([Path(path).name for path in kept], ["taskA"])
        under = detail_scan.list_immediate_subdirs(str(self.root / "taskA"))
        self.assertEqual([Path(path).name for path in under], ["00_run_a"])


class OldCheckpointTests(unittest.TestCase):
    """예전 규칙으로 깔린 스냅샷 체크포인트는 재지 않고 끝낸다."""

    def test_it_is_done_without_measuring(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            with scan_store.session(Path(tmp)) as conn:
                scan_store.seed_checkpoints(conn, "a1", "baseline", 1, ["/acct/.snapshots"])
                checkpoint = scan_store.next_pending(conn, "a1", "baseline", 1)
                with patch("smvwp.detail_scan.subprocess.run",
                           side_effect=AssertionError("스냅샷을 쟀다")), \
                        patch("smvwp.walker.walk_tree", side_effect=AssertionError("스냅샷을 걸었다")):
                    status = detail_scan.process_one_checkpoint(conn, checkpoint, 60)
                row = conn.execute("SELECT status, size_kb FROM scan_checkpoints").fetchone()
                rows = conn.execute("SELECT COUNT(*) FROM baseline_results").fetchone()[0]
        self.assertEqual(status, scan_store.STATUS_DONE)
        self.assertEqual((row["status"], row["size_kb"], rows), ("done", 0, 0))


# 예전 규칙으로 잰 두 바퀴 - 계정 바로 아래 `.snapshots` 와 `.snapshot_daily` 가 재졌다.
REAL = {
    "/acct/taskA": 1000 * GB,
    "/acct/taskA/00_run_a": 600 * GB,
    "/acct/taskA/01_run_b": 300 * GB,
    "/acct/.snap": 10 * GB,                       # 스냅샷이 아니다 - 남는다
}
SNAPSHOT = {
    "/acct/.snapshots": 3000 * GB,
    "/acct/.snapshots/daily": 3000 * GB,
    "/acct/.snapshots/daily/taskA": 3000 * GB,
    "/acct/.snapshots/daily/taskA/00_run_a": 2000 * GB,
    "/acct/.snapshots/daily/taskA/01_run_b": 1000 * GB,
}
# 시간 초과로 쪼개진 스냅샷 폴더 - 자기 줄이 없고 자식들이 깊이 0 이다.
SPLIT = {
    "/acct/.snapshot_daily/a": 500 * GB,
    "/acct/.snapshot_daily/a/02_run_c": 500 * GB,
    "/acct/.snapshot_daily/b": 200 * GB,
}


class _Recorded(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.config = config_module.load_config(self.data_dir)
        self.config.accounts = [
            config_module.Account(name="proj", path="/acct", account_id="a1"),
            config_module.Account(name="clean", path="/clean", account_id="a2"),
        ]
        with scan_store.session(self.data_dir) as conn:
            for generation in (1, 2):
                self._pass(conn, generation)
            scan_store.save_tree_entries(conn, "a2", 1, [("/clean/t", 5 * GB)], "/clean/t")
            scan_store.mark_generation_completed(conn, "a2", 1)

    def _pass(self, conn, generation):
        tops = {"/acct/taskA": REAL, "/acct/.snap": REAL, "/acct/.snapshots": SNAPSHOT}
        details = {path: {"files": 3, "newest": NEWEST, "cold_kb": 0, "own_kb": 0}
                   for path in {**REAL, **SNAPSHOT, **SPLIT}}
        for top, sizes in tops.items():
            entries = [(path, kb) for path, kb in sizes.items()
                       if path == top or path.startswith(top + "/")]
            scan_store.save_tree_entries(conn, "a1", generation, entries, top, details=details)
        scan_store.save_tree_entries(conn, "a1", generation, list(SPLIT.items()),
                                     "/acct/.snapshot_daily", details=details)
        scan_store.seed_checkpoints(conn, "a1", "baseline", generation,
                                    ["/acct/taskA", "/acct/.snap", "/acct/.snapshots",
                                     "/acct/.snapshot_daily"])
        scan_store.save_large_files(conn, "a1", generation, [
            (90 * GB, "/acct/taskA/00_run_a/big.dat"),
            (900 * GB, "/acct/.snapshots/daily/taskA/00_run_a/big.dat"),
            (400 * GB, "/acct/.snapshot_daily/a/02_run_c/huge.dat"),
        ])
        scan_store.save_large_dirs(conn, "a1", generation, [
            (80 * GB, "/acct/taskA/00_run_a", 10),
            (800 * GB, "/acct/.snapshots/daily/taskA/00_run_a", 10),
        ])
        scan_store.mark_generation_completed(conn, "a1", generation)
        scan_store.record_folder_history(conn, "a1", generation, "/acct",
                                         f"2026-12-0{generation}T00:00:00Z")


class DropRowsTests(_Recorded):
    def drop(self):
        with scan_store.session(self.data_dir) as conn:
            result = scan_store.drop_snapshot_rows(conn, "a1", "/acct/")
            conn.commit()
        return result

    def test_the_run_total_was_bigger_than_the_account(self):
        """실기에서 본 그대로 - 먼저 문제를 재현한다 (이 시험은 걷어내기 전 상태)."""

        with patch.object(task_runs.snapshots, "is_snapshot_dir", return_value=False):
            with scan_store.session(self.data_dir) as conn:
                found = scan_store.run_folders(conn, "a1", 2, 1, "/acct")
        self.assertGreater(found["kb"], REAL["/acct/taskA"] + REAL["/acct/.snap"])

    def test_measured_total_and_runs_lose_the_copies(self):
        result = self.drop()
        self.assertEqual(result["dirs"], [".snapshot_daily", ".snapshots"])
        with scan_store.session(self.data_dir) as conn:
            for generation in (1, 2):
                self.assertEqual(scan_store.measured_total_kb(conn, "a1", generation),
                                 (1000 + 10) * GB)
            found = scan_store.run_folders(conn, "a1", 2, 1, "/acct")
        self.assertEqual(sorted(Path(row["path"]).name for row in found["rows"]),
                         ["00_run_a", "01_run_b"])
        self.assertEqual(found["kb"], (600 + 300) * GB)
        self.assertLessEqual(found["kb"], REAL["/acct/taskA"])

    def test_every_table_in_every_generation(self):
        self.drop()
        with scan_store.session(self.data_dir) as conn:
            for table in ("baseline_results", "baseline_large_files", "baseline_large_dirs",
                          "scan_checkpoints", "folder_history"):
                paths = [row[0] for row in conn.execute(
                    f"SELECT path FROM {table} WHERE account_id = 'a1'")]
                with self.subTest(table=table):
                    self.assertTrue(paths, "다른 줄은 남아야 한다")
                    self.assertFalse([path for path in paths if snapshots.in_snapshot(path)])
            kept = {row[0] for row in conn.execute(
                "SELECT path FROM baseline_results WHERE account_id = 'a1' AND generation = 1")}
            self.assertEqual(kept, set(REAL))
            other = conn.execute(
                "SELECT COUNT(*) FROM baseline_results WHERE account_id = 'a2'").fetchone()[0]
        self.assertEqual(other, 1, "다른 계정은 건드리지 않는다")

    def test_running_it_again_finds_nothing(self):
        self.drop()
        self.assertEqual(self.drop(), {"dirs": [], "rows": 0})

    def test_a_run_inside_a_deeper_snapshot_is_not_a_run(self):
        """더 깊은 자리의 스냅샷은 조상 크기에 들어 있어 걷어낼 수 없다 - run 으로는 안 센다."""

        self.assertFalse(task_runs.is_task_run("/acct/taskA/.snapshots/x/00_run_a", "/acct"))
        self.assertFalse(task_runs.is_task_run("/acct/.snapshot_daily/a/02_run_c"))
        self.assertTrue(task_runs.is_task_run("/acct/taskA/00_run_a", "/acct"))


class DropRecordsTests(_Recorded):
    def setUp(self):
        super().setUp()
        nightly_scan.save_summaries(self.data_dir, self.config)

    def summaries(self):
        with scan_store.session(self.data_dir) as conn:
            return {row[0] for row in conn.execute("SELECT account_id FROM scan_summaries")}

    def test_the_account_summary_goes_with_the_rows(self):
        self.assertEqual(self.summaries(), {"a1", "a2"})
        done = nightly_scan.drop_snapshot_records(self.data_dir, self.config)
        self.assertEqual(set(done), {"proj"})
        self.assertEqual(done["proj"]["dirs"], [".snapshot_daily", ".snapshots"])
        self.assertEqual(self.summaries(), {"a2"}, "부풀린 요약을 창이 다시 읽지 않게")
        self.assertEqual(nightly_scan.drop_snapshot_records(self.data_dir, self.config), {})

    def test_the_stored_health_check_goes_too(self):
        """대조는 백업 쪽 계정의 줄도 읽고 열쇠는 세대라 - 줄을 지워도 옛 대조를 그대로 쓴다."""

        with scan_store.session(self.data_dir) as conn:
            conn.execute("INSERT INTO health_results (account_id, input_key, items, computed_at) "
                         "VALUES ('a2', 'k', '[]', 'now')")
            conn.commit()
        nightly_scan.drop_snapshot_records(self.data_dir, self.config)
        with scan_store.session(self.data_dir) as conn:
            left = conn.execute("SELECT COUNT(*) FROM health_results").fetchone()[0]
        self.assertEqual(left, 0)

    def test_at_scan_start_the_summary_and_health_are_left_again(self):
        with patch("smvwp.health.save_results") as health_saved:
            nightly_scan._drop_snapshot_records(self.data_dir, self.config)
            self.assertEqual(health_saved.call_count, 1)
            self.assertEqual(self.summaries(), {"a1", "a2"})
            entry = nightly_scan.get_status_snapshot(self.data_dir, self.config).accounts[0]
            self.assertEqual(entry.runs["kb"], (600 + 300) * GB)
            nightly_scan._drop_snapshot_records(self.data_dir, self.config)
        self.assertEqual(health_saved.call_count, 1, "걷어낼 것이 없으면 다시 대조하지 않는다")

    def test_the_nightly_scan_drops_them_before_it_orders_accounts(self):
        """깔린 체크포인트까지 걷어낸 뒤에 돈다 - 아니면 이 밤에 스냅샷을 다시 잰다."""

        calls = []
        with patch.object(nightly_scan, "_drop_snapshot_records",
                          side_effect=lambda *args: calls.append("drop")),                 patch.object(nightly_scan, "_fair_ranked",
                             side_effect=lambda *args, **kwargs: calls.append("order") or []):
            nightly_scan.run_nightly_scan(
                self.data_dir, self.config, bypass_window=True,
                clock=lambda: datetime(2026, 12, 8, 23, 0), top_level_lister=lambda path: [],
            )
        self.assertEqual(calls, ["drop", "order"])


class PrepareTests(unittest.TestCase):
    def test_the_line_names_accounts_and_folders(self):
        self.assertEqual(smvwp_cli._snapshot_note({}), "없음")
        note = smvwp_cli._snapshot_note({"proj": {"dirs": [".snapshots"], "rows": 12}})
        self.assertIn("proj(.snapshots) 12줄", note)

    def test_prepare_drops_them(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            config = config_module.load_config(data_dir)
            (root / "proj").mkdir()
            account = config_module.add_account(config, "proj", str(root / "proj"),
                                                data_dir=data_dir)
            config_module.save_config(data_dir, config)
            top = account.path
            with scan_store.session(data_dir) as conn:
                scan_store.save_tree_entries(conn, account.account_id, 1, [
                    (f"{top}/.snapshots", 300), (f"{top}/.snapshots/00_run_a", 300)],
                    f"{top}/.snapshots")
                scan_store.save_tree_entries(conn, account.account_id, 1,
                                             [(f"{top}/t", 100)], f"{top}/t")
                scan_store.mark_generation_completed(conn, account.account_id, 1)
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = smvwp_cli.command_prepare(types.SimpleNamespace(data_dir=str(data_dir)))
            with scan_store.session(data_dir) as conn:
                left = [row[0] for row in conn.execute("SELECT path FROM baseline_results")]
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("스냅샷 기록 걷어내기", out.getvalue())
        self.assertLess(out.getvalue().index("스냅샷 기록 걷어내기"),
                        out.getvalue().index("헬스체크 대조 남기기"),
                        "대조가 사본의 run 을 읽지 않게 먼저 걷어낸다")
        self.assertIn("proj(.snapshots) 2줄", out.getvalue())
        self.assertEqual(left, [f"{top}/t"])


if __name__ == "__main__":
    unittest.main()
