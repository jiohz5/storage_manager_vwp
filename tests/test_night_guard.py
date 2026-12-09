"""밤 안전장치 - 과부하가 이어지면 동시 볼륨을 한 단계씩 낮추고, 여유가 이어지면 되돌린다.

예전에는 밤에 판정을 줄에 찍기만 했다 - 8 볼륨 × 8 스레드가 파일러를 눌러도 아무도 낮추지
않았다. 사용자 결정 (2026-12-07): '한 단계씩 낮추고 되돌림', 밤 판정은 '우리가 남에게 주는
영향만' (NFS 왕복 · 남 대기 · 메모리 - 밤의 남 CPU 는 남의 배치라 빼고)."""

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


class GovernorTests(unittest.TestCase):
    def governor(self, top=8):
        changes = []
        return loadwatch.NightGovernor(top, on_change=changes.append), changes

    def feed(self, governor, verdict, times):
        for _ in range(times):
            governor.observe(verdict)

    def test_three_busy_minutes_step_down_one_level_at_a_time_to_a_full_rest(self):
        governor, changes = self.governor()
        self.feed(governor, BUSY_RTT, 2)
        self.assertEqual(governor.level, 8, "2분은 아직 - 한 번 튄 것으로 낮추지 않는다")
        self.feed(governor, BUSY_RTT, 1)
        self.assertEqual(governor.level, 4)
        self.feed(governor, BUSY_RTT, 9)
        self.assertEqual(changes, [4, 2, 1, 0])
        self.assertEqual(governor.note(), "허용 0/8 (모두 쉼)")
        self.feed(governor, BUSY_RTT, 6)
        self.assertEqual((governor.level, governor.steps_down, governor.lowest), (0, 4, 0))

    def test_memory_drops_straight_to_one(self):
        governor, changes = self.governor()
        governor.observe(BUSY_MEMORY)
        self.assertEqual((governor.level, changes), (1, [1]))
        self.assertEqual(governor.note(), "허용 1/8")

    def test_fifteen_calm_minutes_step_back_up_one_level_at_a_time(self):
        governor, changes = self.governor()
        governor.observe(BUSY_MEMORY)
        self.feed(governor, OK, 14)
        self.assertEqual(governor.level, 1, "14분은 아직")
        self.feed(governor, OK, 1)
        self.assertEqual(governor.level, 2)
        self.feed(governor, OK, 30)
        self.assertEqual(changes, [1, 2, 4, 8])
        self.assertEqual(governor.note(), "", "원래 수치면 줄에 덧붙이지 않는다")
        self.feed(governor, OK, 30)
        self.assertEqual(governor.level, 8, "설정값 위로는 안 올린다")

    def test_watch_holds_the_level_and_starts_both_counts_over(self):
        governor, _changes = self.governor()
        self.feed(governor, BUSY_RTT, 2)
        governor.observe(WATCH)
        self.feed(governor, BUSY_RTT, 2)
        self.assertEqual(governor.level, 8, "이어진 3분이 아니다")
        self.feed(governor, BUSY_RTT, 1)
        self.assertEqual(governor.level, 4)
        self.feed(governor, OK, 10)
        governor.observe(WATCH)
        self.feed(governor, OK, 10)
        self.assertEqual(governor.level, 4, "주의가 끼면 여유 15분을 다시 센다")

    def test_no_verdict_yet_changes_nothing(self):
        governor, changes = self.governor()
        for _ in range(20):
            governor.observe(None)
        self.assertEqual((governor.level, changes), (8, []))

    def test_each_change_leaves_a_line_a_step_down_is_a_warning(self):
        governor, _changes = self.governor(top=2)
        with self.assertLogs("smvwp.loadwatch", "INFO") as logs:
            self.feed(governor, BUSY_RTT, 3)
            self.feed(governor, OK, 15)
        down = [line for line in logs.output if loadwatch.NIGHT_DOWN_PREFIX in line]
        up = [line for line in logs.output if loadwatch.NIGHT_UP_PREFIX in line]
        self.assertEqual(len(down), 1, logs.output)
        self.assertTrue(down[0].startswith("WARNING"), down[0])
        self.assertIn("동시 볼륨 2 -> 1", down[0])
        self.assertIn("NFS 왕복 31.0ms", down[0])
        self.assertEqual(len(up), 1, logs.output)
        self.assertIn("동시 볼륨 1 -> 2", up[0])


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
        self.throttle = nightly_scan._Throttle(2)

    def gate(self, name, sleep=None, stop=lambda: False, deadline=lambda: False):
        return loadwatch.VolumeGate(name, self.throttle.allowed, self.throttle.working,
                                    self.throttle.lock, stop, deadline,
                                    sleep=sleep or (lambda s: self.fail("기다리면 안 된다")))

    def test_turns_up_to_the_allowed_number(self):
        first, second = self.gate("a"), self.gate("b")
        first.wait()
        second.wait()
        self.assertEqual(self.throttle.working.value, 2)
        third = self.gate("c", sleep=lambda s: self.throttle.set_allowed(4))
        third.wait()
        self.assertEqual(self.throttle.working.value, 3)
        self.assertEqual(third.pauses, 1)

    def test_a_lowered_number_takes_the_turn_back_at_the_next_folder(self):
        first, second = self.gate("a"), self.gate("b")
        first.wait()
        second.wait()
        self.throttle.set_allowed(1)
        naps = []
        second._sleep = lambda s: (naps.append(s), first.release())
        second.wait()
        self.assertEqual(len(naps), 1, "먼저 끝난 묶음이 내놓은 차례를 이어 쓴다")
        self.assertEqual(self.throttle.working.value, 1)

    def test_a_stop_or_the_deadline_ends_the_wait(self):
        self.throttle.set_allowed(0)
        self.gate("a", stop=lambda: True).wait()
        self.gate("b", deadline=lambda: True).wait()
        self.assertEqual(self.throttle.working.value, 0)

    def test_the_walker_threads_of_one_volume_share_one_turn(self):
        self.throttle.set_allowed(1)
        gate = self.gate("a")
        threads = [threading.Thread(target=gate.wait) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        self.assertEqual(self.throttle.working.value, 1)
        gate.release()
        gate.release()
        self.assertEqual(self.throttle.working.value, 0, "두 번 내놓아도 하나만")

    def test_processes_share_the_same_numbers(self):
        shared = nightly_scan._Throttle(4, processes=True)
        shared.set_allowed(2)
        allowed, working, _lock = shared.shared()
        self.assertEqual((allowed.value, working.value), (2, 0))


def _patch_poll(case):
    patcher = patch.object(loadwatch.VolumeGate, "POLL_SECONDS", 0.01)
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

        def lowered(top, processes=False):
            throttle = real_throttle(top, processes)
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

    def test_three_busy_minutes_lower_the_run_and_the_summary_says_so(self):
        hooks = []
        real_recorder = nightly_scan._new_recorder

        given = []

        def recorder(settings, load, active, on_server_sample=None, **kwargs):
            hooks.append(on_server_sample)
            given.append(kwargs)
            return real_recorder(settings, load, active, on_server_sample, **kwargs)

        real = nightly_scan._process_account
        fed = {"done": False}

        def spy(*args, **kwargs):
            if not fed["done"]:
                fed["done"] = True
                for _ in range(loadwatch.NIGHT_DOWN_SAMPLES):
                    hooks[0](sample(rtt=31.0))
            return real(*args, **kwargs)

        with patch.object(nightly_scan, "_new_recorder", side_effect=recorder), \
                patch.object(nightly_scan, "_process_account", side_effect=spy), \
                self.assertLogs("smvwp.loadwatch", "WARNING") as logs:
            summary = self._run(parallel_accounts=3)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual((summary.night_steps_down, summary.night_lowest), (1, 1))   # 3 -> 1
        self.assertIn("동시 볼륨 3 -> 1", "\n".join(logs.output))
        # 밤 판정의 NFS 왕복은 켠 계정이 올라탄 마운트에서만 (2026-12-10 - 남의 automount 는 싣지 않음)
        self.assertEqual(given[0]["account_paths"],
                         [account.path for account in self.config.accounts if account.enabled])

    def test_turned_off_or_daytime_there_is_no_guard(self):
        refuse = patch.object(nightly_scan, "_Throttle",
                              side_effect=AssertionError("안전장치를 세웠다"))
        self.config.settings.night_load_guard = False
        with refuse:
            summary = self._run(parallel_accounts=3)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertIsNone(summary.night_lowest)
        self.config.settings.night_load_guard = True
        self.config.settings.detail_scan_weekend_through = False
        with refuse, patch.object(loadwatch.DayGate, "POLL_SECONDS", 0.0):
            summary = self._run(now=datetime(2026, 11, 30, 12, 0))   # 월요일 낮
        self.assertTrue(summary.daytime)

    def test_a_guarded_night_still_gives_the_numbers_when_nothing_happened(self):
        summary = self._run(parallel_accounts=3)
        self.assertEqual((summary.night_steps_down, summary.night_lowest), (0, 3))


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


class ChildProcessTests(unittest.TestCase):
    """볼륨 묶음이 자식 프로세스로 돌 때 - 허용 수는 풀을 만들 때 넘긴 공유 값으로 본다."""

    # 계정 둘 (볼륨 따로), 파이썬 엔진. 이름으로 들여오면 pytest 가 그 시험들을 여기서 또 돈다.
    setUp = test_scan_load.ProcessScanTests.setUp

    def tearDown(self):
        nightly_scan._CHILD_THROTTLE = None

    def run_children(self, allowed, deadline_at=None):
        throttle = nightly_scan._Throttle(2)
        throttle.set_allowed(allowed)
        groups = [[account] for account in self.config.accounts]
        outcomes = []
        _patch_poll(self)
        # 같은 프로세스에서 돌리니 '부모가 살아 있나' 는 늘 그렇다고, 잠금은 이 실행 것이라고.
        with patch.object(concurrent.futures, "ProcessPoolExecutor", _FakePool), \
                patch.object(nightly_scan, "_child_logging"), \
                patch.object(nightly_scan.os, "getppid", side_effect=nightly_scan.os.getpid), \
                patch.object(nightly_scan.scan_lock, "read_lock",
                             return_value=type("L", (), {"run_id": "r1"})()):
            status = nightly_scan._run_groups_in_processes(
                self.data_dir, list(self.config.accounts), self.config.settings, "r1",
                deadline_at, lambda: False, outcomes,
                nightly_scan._ActiveCounter(), groups, throttle=throttle)
        return status, outcomes, throttle

    def test_the_children_get_the_shared_numbers(self):
        _status, outcomes, throttle = self.run_children(allowed=2)
        self.assertIs(_FakePool.seen["initializer"], nightly_scan._child_init)
        self.assertEqual(len(outcomes), 2)
        self.assertEqual(throttle.working.value, 0, "끝난 묶음은 차례를 내놓는다")

    def test_a_full_rest_holds_the_children_until_the_deadline(self):
        _status, outcomes, throttle = self.run_children(
            allowed=0, deadline_at=datetime.now() + timedelta(seconds=0.3))
        self.assertEqual(outcomes, [], "모두 쉼 - 아무 계정도 시작하지 않는다")
        self.assertEqual(throttle.working.value, 0)


if __name__ == "__main__":
    unittest.main()
