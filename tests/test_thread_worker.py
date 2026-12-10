"""작업 스레드 바탕(`scheduler.ThreadWorker`)과 그 위의 워커들.

## 왜 이 파일이 있나

같은 모양의 "잠금 + 도는 중 표시 + daemon 스레드 + 신호" 가 아홉 군데에 복사돼
있었다. 복사본마다 조금씩 달랐고, 그 차이가 두 번 사고가 됐다:

- 새 창을 만들 때마다 `emit_safely` 를 잊어 창을 닫으면 터졌다.
- 대시보드 워커는 도는 중에 들어온 요청을 **버렸다.** 창을 열면 대시보드
  읽기와 첫 수집이 함께 시작되는데, 수집이 먼저 끝나면 그 뒤의 새로고침이
  버려져 표가 다음 수집(15분)까지 옛 값으로 남았다.

한 곳으로 모으고, 그 한 곳을 여기서 지킨다.
"""

import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from smvwp.qt.QtCore import QObject as QtCore   # PyQt5 또는 PySide6 - 있는지만
except ImportError:  # pragma: no cover - 화면 라이브러리 없는 환경
    QtCore = None
HAVE_QT = QtCore is not None


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class ThreadWorkerTests(unittest.TestCase):
    def worker(self, work, coalesce=False):
        from smvwp.scheduler import ThreadWorker

        class Worker(ThreadWorker):
            COALESCE = coalesce

            def _work(self, *args):
                return work(*args)

        made = Worker()
        results = []
        made.finished.connect(results.append)
        made.failed.connect(lambda message: results.append(("failed", message)))
        return made, results

    def test_a_result_comes_back(self):
        worker, results = self.worker(lambda value: value * 2)
        worker._run(21)
        self.assertEqual(results, [42])

    def test_an_exception_becomes_a_failed_signal_not_a_dead_thread(self):
        def boom():
            raise RuntimeError("nope")

        worker, results = self.worker(boom)
        worker._run()
        self.assertEqual(results, [("failed", "nope")])

    def test_it_does_not_run_twice_at_once(self):
        gate = threading.Event()
        calls = []

        def slow():
            calls.append(1)
            gate.wait(5)

        worker, _ = self.worker(slow)
        self.assertTrue(worker.start())
        self.assertFalse(worker.start(), "도는 중에 또 시작하면 안 된다")
        gate.set()
        self.assertTrue(wait_until(lambda: not worker.is_running()))
        self.assertEqual(len(calls), 1)

    def test_a_request_during_a_run_is_kept_when_asked(self):
        """버리면 안 되는 워커가 있다 - 요청이 드문 쪽이다."""

        gate = threading.Event()
        calls = []

        def slow(tag):
            calls.append(tag)
            if tag == "first":
                gate.wait(5)

        worker, _ = self.worker(slow, coalesce=True)
        worker.start("first")
        worker.start("second")
        worker.start("third")   # 마지막 요청만 남는다
        gate.set()
        self.assertTrue(wait_until(lambda: not worker.is_running()))
        self.assertEqual(calls, ["first", "third"])

    def test_it_is_free_again_by_the_time_the_result_arrives(self):
        """결과를 받은 쪽이 곧바로 다시 요청하면 받아 줘야 한다.

        예전 워커 몇은 신호를 먼저 쏘고 표시를 나중에 풀어서, 받은 쪽의 재요청이
        "아직 도는 중" 으로 버려질 수 있었다."""

        from smvwp.scheduler import ThreadWorker

        seen = []

        class Worker(ThreadWorker):
            def _work(self):
                return 1

        worker = Worker()
        worker.finished.connect(lambda _value: seen.append(worker.is_running()))
        worker._run()
        self.assertEqual(seen, [False])

    def test_a_deleted_receiver_does_not_raise_from_the_thread(self):
        """창을 닫으면 C++ 쪽이 먼저 사라진다. 그때 쏘는 신호가 터지면 안 된다."""

        from smvwp.scheduler import ThreadWorker

        class Worker(ThreadWorker):
            def _work(self):
                return 1

        worker = Worker()
        with patch("smvwp.scheduler.emit_safely") as emit:
            worker._run()
        emit.assert_called_once()


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class DashboardRefreshTests(unittest.TestCase):
    """창을 열면 대시보드 읽기와 첫 수집이 함께 시작된다.

    수집이 먼저 끝나면 그 뒤의 새로고침이 "이미 읽는 중" 으로 버려져, 방금
    수집한 값이 다음 수집(15분)까지 표에 안 나왔다. `새로고침` 버튼이 안 먹는
    것처럼 보이는 원인이기도 했다."""

    def test_a_refresh_asked_during_a_read_is_not_lost(self):
        from smvwp.scheduler import DashboardWorker

        gate = threading.Event()
        calls = []

        def read(data_dir, config, on_step=None, cache=None):
            calls.append(len(calls))
            if len(calls) == 1:
                gate.wait(5)
            return object()

        with patch("smvwp.dashboard.read_dashboard", side_effect=read):
            worker = DashboardWorker(Path("."), get_config=lambda: None)
            worker.refresh_async()          # 창을 열 때
            worker.refresh_async()          # 첫 수집이 끝났을 때
            gate.set()
            self.assertTrue(wait_until(lambda: not worker.is_running()))
        self.assertEqual(len(calls), 2, "수집 뒤의 새로고침이 버려졌다")


    def test_every_read_gets_the_same_memory(self):
        """스캔이 남긴 것은 세대가 바뀔 때만 다시 읽는다 - 그러려면 읽을 때마다 같은
        기억(`cache`)을 넘겨야 한다."""

        from smvwp.scheduler import DashboardWorker

        caches = []

        def read(data_dir, config, on_step=None, cache=None):
            caches.append(cache)
            return object()

        with patch("smvwp.dashboard.read_dashboard", side_effect=read):
            worker = DashboardWorker(Path("."), get_config=lambda: None)
            worker._run()
            worker._run()
        self.assertIsInstance(caches[0], dict)
        self.assertIs(caches[0], caches[1])


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class CollectorDefersToOthersTests(unittest.TestCase):
    """창의 정기 수집은 cron 이 방금 수집했으면 건너뛴다.

    창의 수집 타이머는 cron 이 없을 때의 대비인데, cron 이 있어도 창을 열자마자
    한 번, 그 뒤 15분마다 돌았다 - 15분에 두 번 수집해 표본과 99% 즉시 알림이 두
    배가 되고, 두 수집이 겹치면 알림 상태를 서로 덮어썼다."""

    def setUp(self):
        import tempfile

        from smvwp import config as config_module

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        self.config = config_module.load_config(self.data_dir)

    def sample_from_cron(self, minutes_ago):
        from datetime import datetime, timedelta, timezone

        from smvwp import store

        at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        with store.session(self.data_dir) as conn:
            store.insert_sample(conn, store.SampleRecord(
                account_id="a1", collected_at=at.isoformat(), ok=True,
            ))

    def collects(self, manual, live=False):
        from smvwp.scheduler import CollectorWorker

        worker = CollectorWorker(self.data_dir, lambda: self.config)
        with patch("smvwp.scheduler.run_collection_cycle", return_value=[]) as cycle, \
                patch("smvwp.scheduler.collector.collect_all", return_value=[]) as df:
            result = worker._work(manual, live)
        self.df_asked = df.called
        return cycle.called, result

    def test_skips_saving_when_cron_just_collected_but_still_asks_df(self):
        """남이 방금 수집했어도 창은 지금 값을 보인다 - 남기지만 않는다."""

        self.sample_from_cron(minutes_ago=5)
        called, result = self.collects(manual=False)
        self.assertFalse(called)
        self.assertTrue(self.df_asked, "df 는 언제나 묻는다")
        self.assertTrue(getattr(result, "live", False))

    def test_a_live_refresh_only_asks_df(self):
        """보기 전용 창의 새로고침 - 쓸 수 없으니 df 만, 저장·알림 없이."""

        called, result = self.collects(manual=True, live=True)
        self.assertFalse(called)
        self.assertTrue(self.df_asked)
        self.assertTrue(result.live)

    def test_it_tells_what_it_saw_when_it_skips(self):
        """창이 홈을 다시 읽을지 가르는 데 쓴다 - 그 표본을 홈이 이미 보여 주면 안 읽는다."""

        from smvwp import store
        from smvwp.scheduler import CollectorWorker

        self.sample_from_cron(minutes_ago=5)
        worker = CollectorWorker(self.data_dir, lambda: self.config)
        with patch("smvwp.scheduler.run_collection_cycle", return_value=[]), \
                patch("smvwp.scheduler.collector.collect_all", return_value=[]):
            self.assertTrue(worker._work(False).live)
        with store.session(self.data_dir) as conn:
            self.assertEqual(worker.newest_elsewhere, store.newest_collected_at(conn))

    def test_collects_when_nobody_has_for_a_while(self):
        """cron 이 멈췄으면 창이 이어받는다 - 대비로서의 몫."""

        self.sample_from_cron(minutes_ago=20)
        self.assertTrue(self.collects(manual=False)[0])

    def test_the_button_always_collects(self):
        self.sample_from_cron(minutes_ago=1)
        self.assertTrue(self.collects(manual=True)[0])

    def test_its_own_last_collection_does_not_count(self):
        """cron 없이 창만 쓸 때 자기 수집 때문에 다음 수집을 건너뛰면 안 된다."""

        from datetime import datetime, timedelta, timezone

        from smvwp import store
        from smvwp.scheduler import CollectorWorker

        worker = CollectorWorker(self.data_dir, lambda: self.config)
        mine = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        record = store.SampleRecord(account_id="a1", collected_at=mine, ok=True)

        def cycle(data_dir, config, **_kwargs):
            with store.session(data_dir) as conn:
                store.insert_sample(conn, record)
            return [record]

        with patch("smvwp.scheduler.run_collection_cycle", side_effect=cycle) as first:
            worker._work(False)
        with patch("smvwp.scheduler.run_collection_cycle", return_value=[]) as second:
            worker._work(False)
        self.assertTrue(first.called)
        self.assertTrue(second.called)


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class BusyDatabaseTests(unittest.TestCase):
    """읽기 전용 작업자는 DB 가 잠깐 잠겼으면 지난 결과를 그대로 쓴다.

    실기(NFS)에서 창을 연 직후 수집·대시보드·스캔 상태가 한꺼번에 스캔 DB 에 붙어
    "database is locked" 가 traceback 과 함께 찍히고 화면에 오류가 떴다. 다음
    차례에 다시 읽으면 되는 일이다."""

    def test_status_keeps_the_last_snapshot_when_the_db_is_busy(self):
        import sqlite3

        from smvwp.scheduler import ScanStatusWorker

        worker = ScanStatusWorker(Path("."), lambda: None)
        answers = iter(["snapshot-1", sqlite3.OperationalError("database is locked")])

        def snapshot(*args, **kwargs):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with patch("smvwp.scan_status.get_status_snapshot", side_effect=snapshot):
            self.assertEqual(worker._compute(()), ("finished", "snapshot-1"))
            with self.assertLogs("smvwp.scheduler", level="WARNING") as logs:
                self.assertEqual(worker._compute(()), ("finished", "snapshot-1"))
        self.assertNotIn("Traceback", " / ".join(logs.output))

    def test_other_errors_still_fail(self):
        from smvwp.scheduler import ScanStatusWorker

        worker = ScanStatusWorker(Path("."), lambda: None)
        with patch("smvwp.scan_status.get_status_snapshot", side_effect=ValueError("x")):
            with self.assertLogs("smvwp.scheduler", level="ERROR"):
                self.assertEqual(worker._compute(()), ("failed", "x"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
