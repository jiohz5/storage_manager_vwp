"""안전 중지가 걷는 중인 폴더에 닿는다 - 2026-12-10 사용자 "셋업크론이 15분까지 보통 계속 기다리게 하네".

중지 요청(`scan_lock.request_stop`)은 체크포인트(폴더) **사이**에서만 들었고, 폴더 하나는
`detail_task_timeout_seconds`(15분)까지 걷는다. setup_cron 은 멈추기를 최대 15분 기다리므로 늘 그만큼
기다렸다. 이제 순회가 몇 초마다(`walker.STOP_CHECK_SECONDS`) 묻고, 멈추면 끝난 하위 폴더는 남기고
나머지는 다음 실행이 잇는다 (시간 초과와 같은 길). 끝난 것이 하나도 없으면 오류가 아니라 대기로 둔다.
"""

import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import detail_scan, nightly_scan, scan_lock, scan_store, walker


def make_file(path: Path, size: int = 100) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def make_tree(root: Path, tops: int = 6, subs: int = 4) -> None:
    for top in range(tops):
        for sub in range(subs):
            make_file(root / f"t{top}" / f"s{sub}" / "f.bin")


def stop_after(calls: int):
    """`calls` 번째 물음까지는 '아니' - 그다음부터 '멈춰'."""

    asked = {"n": 0}

    def should_stop() -> bool:
        asked["n"] += 1
        return asked["n"] > calls

    should_stop.asked = asked
    return should_stop


class WalkerAsksTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "acct"
        make_tree(self.root)

    def test_a_stop_asked_mid_walk_ends_it_and_keeps_the_finished_folders(self):
        with patch.object(walker, "STOP_CHECK_SECONDS", 0.0):
            outcome = walker.walk_tree(str(self.root), timeout_seconds=900, max_depth=1, workers=1,
                                       should_stop=stop_after(12))
        self.assertFalse(outcome.completed)
        self.assertTrue(outcome.timed_out, "끝난 것만 내는 시간 초과와 같은 길")
        self.assertTrue(outcome.stopped)
        # 깊이 우선이라 최상위 폴더 둘(저마다 자신 + 하위 넷)은 끝났다
        self.assertGreaterEqual(len(outcome.entries), 2)
        self.assertLess(outcome.dir_count, 1 + 6 * 5)

    def test_a_short_walk_does_not_ask_at_all(self):
        """몇 초 안에 끝나는 폴더는 묻지 않는다 - NFS 위 중지 파일을 폴더마다 읽지 않게."""

        asked = []
        outcome = walker.walk_tree(str(self.root), max_depth=1, workers=2,
                                   should_stop=lambda: asked.append(1) or False)
        self.assertTrue(outcome.completed)
        self.assertFalse(outcome.stopped)
        self.assertEqual(asked, [])

    def test_many_workers_still_stop(self):
        with patch.object(walker, "STOP_CHECK_SECONDS", 0.0):
            outcome = walker.walk_tree(str(self.root), timeout_seconds=900, max_depth=1, workers=4,
                                       should_stop=stop_after(0))
        self.assertTrue(outcome.stopped)
        self.assertFalse(outcome.completed)

    def test_a_failing_question_does_not_end_the_walk(self):
        def broken() -> bool:
            raise OSError("NFS 위 중지 파일을 못 읽음")

        with patch.object(walker, "STOP_CHECK_SECONDS", 0.0):
            outcome = walker.walk_tree(str(self.root), max_depth=1, workers=2, should_stop=broken)
        self.assertTrue(outcome.completed)
        self.assertFalse(outcome.stopped)


class CheckpointStopTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.conn = scan_store.connect(self.base / "data")
        self.addCleanup(self.conn.close)

    def _checkpoint(self, path: Path):
        scan_store.seed_checkpoints(self.conn, "acct-1", scan_store.BASELINE, 1, [str(path)])
        return scan_store.next_pending(self.conn, "acct-1", scan_store.BASELINE, 1)

    def _rows(self):
        return {row["path"]: (row["status"], row["error_message"]) for row in self.conn.execute(
            "SELECT path, status, error_message FROM scan_checkpoints")}

    def test_a_stopped_folder_keeps_what_finished_and_leaves_the_rest_waiting(self):
        root = self.base / "acct"
        make_tree(root)
        checkpoint = self._checkpoint(root)
        with patch.object(walker, "STOP_CHECK_SECONDS", 0.0):
            status = detail_scan.process_one_checkpoint(
                self.conn, checkpoint, 900, max_depth=1, generation=1,
                engine=detail_scan.ENGINE_PYTHON, workers=1, stop=stop_after(12))
        self.assertEqual(status, scan_store.STATUS_SPLIT)
        rows = self._rows()
        waiting = sorted(Path(path).name for path, (state, _e) in rows.items() if state == "pending")
        saved = sorted(Path(path).name for (path,) in self.conn.execute(
            "SELECT path FROM baseline_results WHERE account_id = 'acct-1' AND path != ?", (str(root),)))
        self.assertTrue(waiting, "안 끝난 최상위 폴더는 다음 실행이 잇는다")
        self.assertTrue(saved, "끝난 최상위 폴더는 저장된다")
        self.assertEqual(sorted(waiting + saved), [f"t{n}" for n in range(6)])
        self.assertFalse([path for path, (state, _e) in rows.items() if state == "error"])

    def test_a_stopped_folder_with_nothing_finished_stays_waiting_not_error(self):
        leaf = self.base / "flat"
        for index in range(20):
            make_file(leaf / f"f{index}.bin")
        checkpoint = self._checkpoint(leaf)
        with patch.object(walker, "STOP_CHECK_SECONDS", 0.0):
            status = detail_scan.process_one_checkpoint(
                self.conn, checkpoint, 900, max_depth=1, generation=1,
                engine=detail_scan.ENGINE_PYTHON, workers=1, stop=stop_after(0))
        self.assertEqual(status, scan_store.STATUS_PENDING)
        self.assertEqual(self._rows(), {str(leaf): ("pending", None)})


class RawStopTests(unittest.TestCase):
    """걷는 중에 묻는 것은 차례 기다림(게이트) 없이 - 과부하로 차례를 기다리는 게이트를 순회
    스레드가 부르면 걷던 폴더가 멈춰 선다."""

    def test_the_gated_question_hands_its_plain_question_to_the_walk(self):
        waited = []
        gate = type("Gate", (), {"wait": lambda self: waited.append(1), "permit": lambda self: 1,
                                 "paused": lambda self: 0.0})()
        plain = lambda: False  # noqa: E731
        ask = nightly_scan._gated(gate, plain)
        self.assertIs(nightly_scan.raw_stop(ask), plain)
        self.assertIs(nightly_scan.raw_stop(nightly_scan._gated(gate, ask)), plain)
        self.assertIs(nightly_scan.raw_stop(plain), plain)
        nightly_scan.raw_stop(ask)()
        self.assertEqual(waited, [])

    def test_the_walk_gets_the_plain_question(self):
        given = []

        def fake(conn, checkpoint, *args, **kwargs):
            given.append(kwargs.get("stop"))
            scan_store.mark_done(conn, checkpoint["id"], size_kb=1)
            return scan_store.STATUS_DONE

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        data_dir = base / "data"
        account_path = base / "acct"
        (account_path / "a").mkdir(parents=True)
        config = config_module.load_config(data_dir)
        config.settings.nightly_parallel_accounts = 1
        config.settings.checkpoint_workers = 1
        config_module.add_account(config, "p", str(account_path), data_dir=data_dir)
        config_module.save_config(data_dir, config)
        with patch.object(detail_scan, "process_one_checkpoint", side_effect=fake):
            nightly_scan.run_nightly_scan(data_dir, config, bypass_window=True,
                                          clock=lambda: datetime(2026, 7, 31, 23, 0),
                                          top_level_lister=lambda path: [f"{path}/a"])
        self.assertTrue(given)
        self.assertTrue(callable(given[0]), "순회가 물을 것을 받는다")
        self.assertFalse(given[0]())


class ScanStopsMidFolderTests(unittest.TestCase):
    """밤 스캔 하나가 큰 폴더를 걷는 중에 안전 중지를 받으면 그 폴더를 다 걷지 않고 멈춘다."""

    def test_the_stop_reaches_the_folder_being_walked(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        data_dir = base / "data"
        account_path = base / "acct"
        for sub in range(60):
            make_file(account_path / "big" / f"s{sub:02d}" / "f.bin")
        config = config_module.load_config(data_dir)
        config.settings.nightly_parallel_accounts = 1
        config.settings.checkpoint_workers = 1
        config.settings.scan_in_processes = False
        config_module.add_account(config, "p", str(account_path), data_dir=data_dir)
        config_module.save_config(data_dir, config)

        reads = {"n": 0, "at_stop": None}
        original = walker.ParallelWalker._scan_one
        lock = threading.Lock()

        def counting(made, node, *rest):
            with lock:
                reads["n"] += 1
                if reads["n"] == 10 and reads["at_stop"] is None:
                    info = scan_lock.read_lock(data_dir)
                    scan_lock.request_stop(data_dir, info.run_id)
                    reads["at_stop"] = reads["n"]
            return original(made, node, *rest)

        with patch.object(walker.ParallelWalker, "_scan_one", counting), \
                patch.object(walker, "STOP_CHECK_SECONDS", 0.0):
            summary = nightly_scan.run_nightly_scan(
                data_dir, config, bypass_window=True, clock=lambda: datetime(2026, 7, 31, 23, 0),
                top_level_lister=lambda path: [f"{path}/big"])
        self.assertEqual(summary.status, nightly_scan.STATUS_STOPPED)
        self.assertEqual(reads["at_stop"], 10)
        # 옛 코드는 'big' 의 61 개를 다 걷고 나서야 멈췄다
        self.assertLess(reads["n"], 20, reads)
        self.assertFalse(scan_lock.is_locked(data_dir))
        with scan_store.session(data_dir) as conn:
            waiting = conn.execute("SELECT COUNT(*) FROM scan_checkpoints WHERE status = 'pending'").fetchone()[0]
        self.assertGreater(waiting, 0, "남은 하위 폴더는 다음 실행이 잇는다")


class StopInsideABigFolderTests(unittest.TestCase):
    """2026-12-14 실기 T1214.1 - 부하 시험의 7갈래 · 32스레드 단계가 모두 '끊김(x)'. 멈춤은 폴더 사이에서만
    들어, 파일이 많은 폴더 하나를 읽던 스레드는 그 폴더를 다 읽고서야 나왔다 (단계 끝 뒤 30초를 넘김).
    이제 멈춤이 서면 읽던 폴더도 `STOP_ENTRY_MASK` 항목마다 보고 버린다 - 끝나지 않은 폴더라 세지 않는다."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "acct"
        big = self.root / "big"
        big.mkdir(parents=True)
        for index in range(1500):
            (big / f"f{index:05d}").write_bytes(b"")

    def test_a_stop_leaves_the_big_folder_it_was_reading(self):
        walk = walker.ParallelWalker(str(self.root), max_depth=1, workers=1)
        real = walker.os.scandir
        read = []

        class Reading:
            """큰 폴더를 읽는 도중(300째)에 밖에서 멈춘다 - 부하 시험의 단계 끝."""

            def __init__(self, path):
                self.path = path
                self.entries = real(path)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.entries.close()

            def __iter__(self):
                for entry in self.entries:
                    if self.path.endswith("big"):
                        read.append(entry.name)
                        if len(read) == 300:
                            walk.stop()
                    yield entry

        with patch.object(walker.os, "scandir", Reading):
            outcome = walk.run()
        self.assertLess(len(read), 1500, "옛 코드는 큰 폴더를 끝까지 읽고서야 나왔다")
        self.assertFalse(outcome.completed)
        self.assertTrue(outcome.stopped)
        self.assertNotIn(str(self.root / "big"), dict(outcome.entries), "버린 폴더는 결과에 들지 않는다")
        self.assertEqual(walk.seen()[0], 0, "버린 폴더의 파일은 세지 않는다")

    def test_without_a_stop_the_big_folder_is_read_whole(self):
        outcome = walker.ParallelWalker(str(self.root), max_depth=1, workers=1).run()
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.file_count, 1500)


if __name__ == "__main__":
    unittest.main()
