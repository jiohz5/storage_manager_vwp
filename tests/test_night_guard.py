"""밤 판정과 갈래 차례 - 동시에 도는 수를 갈래들이 지킨다 (`loadwatch.VolumeGate`).

사용자 결정 (2026-12-07): 밤 판정은 '우리가 남에게 주는 영향만' (NFS 왕복 · 남 대기 · 메모리 - 밤의
남 CPU 는 남의 배치라 빼고). 허용 수를 정하는 쪽은 2026-12-16 부터 부하 안전장치 (`loadguard` -
`tests/test_loadguard.py`). 예전의 `NightGovernor`(1분 판정 3분이면 낮춤) 시험은 거기로 옮겼다."""

import concurrent.futures
import threading
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import loadwatch, nightly_scan
from tests.test_daytime_scan import sample
from tests import test_scan_load
from tests.test_scan_load import _ScanHarness

BUSY_RTT = loadwatch.Verdict(loadwatch.LEVEL_BUSY, ["NFS 왕복 31.0ms (문턱 20ms)"])
BUSY_MEMORY = loadwatch.Verdict(loadwatch.LEVEL_BUSY, ["메모리 93%"])
WATCH = loadwatch.Verdict(loadwatch.LEVEL_WATCH, ["NFS 왕복 12.0ms"])
OK = loadwatch.Verdict(loadwatch.LEVEL_OK, [])


class NightJudgeTests(unittest.TestCase):
    settings = config_module.Settings()

    def test_at_night_others_cpu_is_not_ours_to_answer_for(self):
        busy_others = sample(others=95.0)
        self.assertEqual(loadwatch.judge(busy_others, self.settings).level, loadwatch.LEVEL_BUSY)
        self.assertEqual(loadwatch.judge(busy_others, self.settings, night=True).level,
                         loadwatch.LEVEL_OK)
        for loud in (sample(rtt=25.0), sample(blocked=5), sample(memory=95.0)):
            self.assertEqual(loadwatch.judge(loud, self.settings, night=True).level,
                             loadwatch.LEVEL_BUSY)

    def test_the_minute_line_still_shows_others_cpu_and_says_when_it_is_lowered(self):
        lines = []
        watch = loadwatch.Watch(self.settings, emit=lines.append, mode="밤", night=True,
                                note=lambda: "허용 4/8")
        watch(sample(others=95.0))
        self.assertIn("남 CPU 95%", lines[0])
        self.assertIn("판정 여유", lines[0])
        self.assertTrue(lines[0].endswith(" | 허용 4/8"), lines[0])


class VolumeGateTests(unittest.TestCase):
    def setUp(self):
        self.throttle = nightly_scan._Throttle(4)
        self.throttle.set_allowed(2)

    def gate(self, lane, turn, sleep=None, stop=lambda: False, deadline=lambda: False):
        gate = self.throttle.gate(f"계정 {turn}", stop, deadline, lane, turn)
        gate._sleep = sleep or (lambda s: self.fail("기다리면 안 된다"))
        return gate

    def working(self, *gates):
        return [gate.permit() > 0 for gate in gates]

    def test_the_most_urgent_accounts_keep_working_when_lanes_are_cut(self):
        """예전에는 먼저 잡는 갈래가 임자라, 1갈래로 낮추면 어느 계정이 이어 도는지가 우연이었다."""

        third, first, second = self.gate(0, 3), self.gate(1, 1), self.gate(2, 2)
        self.assertEqual(self.working(third, first, second), [False, True, True])
        self.throttle.set_allowed(1)
        self.assertEqual(self.working(third, first, second), [False, True, False])
        self.throttle.set_allowed(3)
        self.assertEqual(self.working(third, first, second), [True, True, True])
        self.assertEqual((first.pauses, second.pauses, third.pauses), (0, 1, 1))

    def test_a_finished_lane_hands_its_turn_to_the_next(self):
        first, second, third = self.gate(0, 1), self.gate(1, 2), self.gate(2, 3)
        naps = []
        third._sleep = lambda s: (naps.append(s), first.release())
        third.wait()
        self.assertEqual(len(naps), 1, "먼저 끝난 갈래가 내놓은 차례를 이어 쓴다")
        self.assertEqual(self.working(second, third), [True, True])
        self.assertEqual(self.throttle.busy(), 2)

    def test_a_dead_lane_does_not_keep_its_turn(self):
        """차례를 쥔 갈래의 프로세스가 죽으면 내놓지 못한다 - 부모가 비운다. 예전에는 '일하는 수' 가 줄지 않아 새로
        띄운 갈래가 아침까지 차례를 못 받았다."""

        self.throttle.set_allowed(1)
        self.gate(0, 1)
        waiting = self.gate(1, 2)
        self.assertEqual(waiting.permit(), 0)
        self.throttle.clear(0)
        self.assertGreater(waiting.permit(), 0)

    def test_a_stop_or_the_deadline_ends_the_wait(self):
        self.throttle.set_allowed(0)
        self.gate(0, 1, stop=lambda: True).wait()
        self.gate(1, 2, deadline=lambda: True).wait()

    def test_the_walker_threads_of_one_lane_share_one_turn(self):
        self.throttle.set_allowed(1)
        gate = self.gate(0, 1)
        threads = [threading.Thread(target=gate.wait) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        self.assertEqual(self.throttle.busy(), 1)
        gate.release()
        gate.release()
        self.assertEqual(self.throttle.busy(), 0)

    def test_processes_share_the_same_numbers(self):
        shared = nightly_scan._Throttle(4, processes=True)
        shared.set_allowed(2)
        allowed, turns, _threads = shared.shared()
        turns[1] = 7
        self.assertEqual((allowed.value, list(turns), shared.busy()), (2, [0, 7, 0, 0], 1))


def _patch_poll(case):
    for target, name in ((loadwatch.VolumeGate, "POLL_SECONDS"), (nightly_scan, "LANE_POLL_SECONDS")):
        patcher = patch.object(target, name, 0.01)
        patcher.start()
        case.addCleanup(patcher.stop)


class NightRunTests(_ScanHarness, unittest.TestCase):
    """세 볼륨, 스레드로 (`scan_in_processes` 끔) - 밤 실행이 허용 수를 지킨다."""

    def setUp(self):
        super().setUp()
        self.config.settings.scan_in_processes = False
        _patch_poll(self)

    def test_a_lowered_night_runs_one_volume_at_a_time_and_still_finishes(self):
        real_throttle = nightly_scan._Throttle

        def lowered(top, processes=False, **kwargs):
            throttle = real_throttle(top, processes, **kwargs)
            throttle.set_allowed(1)
            return throttle

        busy = {"now": 0, "most": 0}
        lock = threading.Lock()
        real = nightly_scan._process_account

        def spy(*args, **kwargs):
            with lock:
                busy["now"] += 1
                busy["most"] = max(busy["most"], busy["now"])
            try:
                time.sleep(0.05)
                return real(*args, **kwargs)
            finally:
                with lock:
                    busy["now"] -= 1

        with patch.object(nightly_scan, "_Throttle", side_effect=lowered), \
                patch.object(nightly_scan, "_process_account", side_effect=spy):
            summary = self._run(parallel_accounts=3)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(len(summary.accounts), 3)
        self.assertEqual(busy["most"], 1, "허용 1 이면 한 볼륨씩")

class _FakePool:
    """프로세스 풀 흉내 - 받은 `initializer` 를 부르고 그 자리에서 돌린다."""

    seen = {}

    def __init__(self, max_workers=None, mp_context=None, initializer=None, initargs=()):
        _FakePool.seen = {"initializer": initializer, "initargs": initargs}
        self._init = initializer
        self._args = initargs

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def submit(self, fn, job):
        if self._init is not None:
            self._init(*self._args)
        future = concurrent.futures.Future()
        future.set_result(fn(job))
        return future

    def shutdown(self, wait=True, cancel_futures=False):
        pass


class ChildProcessTests(unittest.TestCase):
    """갈래가 자식 프로세스로 돌 때 - 허용 수는 풀을 만들 때 넘긴 공유 값으로 본다."""

    # 계정 둘 (볼륨 따로), 파이썬 엔진. 이름으로 들여오면 pytest 가 그 시험들을 여기서 또 돈다.
    setUp = test_scan_load.ProcessScanTests.setUp

    def tearDown(self):
        nightly_scan._CHILD_THROTTLE = None

    def run_children(self, allowed, deadline_at=None):
        throttle = nightly_scan._Throttle(2)
        throttle.set_allowed(allowed)
        outcomes = []
        _patch_poll(self)
        # 같은 프로세스에서 돌리니 '부모가 살아 있나' 는 늘 그렇다고, 잠금은 이 실행 것이라고.
        with patch.object(concurrent.futures, "ProcessPoolExecutor", _FakePool), \
                patch.object(nightly_scan, "_child_logging"), \
                patch.object(nightly_scan.os, "getppid", side_effect=nightly_scan.os.getpid), \
                patch.object(nightly_scan.scan_lock, "read_lock",
                             return_value=type("L", (), {"run_id": "r1"})()):
            status = nightly_scan._run_accounts_in_processes(
                self.data_dir, list(self.config.accounts), self.config.settings, "r1",
                deadline_at, lambda: False, outcomes,
                nightly_scan._ActiveCounter(), 2, throttle=throttle)
        return status, outcomes, throttle

    def test_the_children_get_the_shared_numbers(self):
        _status, outcomes, throttle = self.run_children(allowed=2)
        self.assertIs(_FakePool.seen["initializer"], nightly_scan._child_init)
        self.assertEqual(len(outcomes), 2)
        self.assertEqual(throttle.busy(), 0, "끝난 갈래는 차례를 내놓는다")

    def test_a_full_rest_holds_the_children_until_the_deadline(self):
        _status, outcomes, throttle = self.run_children(
            allowed=0, deadline_at=datetime.now() + timedelta(seconds=0.3))
        self.assertEqual(outcomes, [], "모두 쉼 - 아무 계정도 시작하지 않는다")
        self.assertEqual(throttle.busy(), 0)


if __name__ == "__main__":
    unittest.main()
