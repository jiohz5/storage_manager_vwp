"""빈 갈래가 다음 계정을 집는다 (`lane_queue` · `nightly_scan._run_lanes`, 2026-12-24).

사용자 "차례 전에 끝났다고 하는데 동일 파일서버라고 동시에 안 돌린 건가 · 평일 밤 7x16 인데 너무 안 돌아". 판 .23.3
까지는 실행을 시작할 때 계정을 갈래마다 미리 나눠, 큰 계정 뒤에 선 계정은 다른 갈래가 놀아도 '차례 전에 끝남' 이
됐다."""

import concurrent.futures
import multiprocessing
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import lane_queue, lock_log, loadwatch, nightly_scan


def account(name, volume):
    return config_module.Account(name=name, path=f"/{volume}/{name}", account_id=name)


def accounts(spec):
    """`"a:v1 b:v1 c:v2"` - 이 차례대로."""

    return [account(*item.split(":")) for item in spec.split()]


def volumes(items):
    return {item.account_id: item.path.split("/")[1] for item in items}


class QueueTests(unittest.TestCase):
    def queue(self, spec, per_volume=3):
        items = accounts(spec)
        return lane_queue.LaneQueue(items, volumes(items), per_volume)

    def names(self, queue, count):
        taken = [queue.take() for _ in range(count)]
        return [item.name if item is not None else None for item in taken]

    def test_other_volumes_first_then_the_same_volume_again(self):
        queue = self.queue("a1:v1 a2:v1 a3:v1 b1:v2 c1:v3")
        self.assertEqual(self.names(queue, 6), ["a1", "b1", "c1", "a2", "a3", None])

    def test_no_more_than_the_limit_on_one_volume_until_one_is_done(self):
        items = accounts("a1:v1 a2:v1 a3:v1 b1:v2")
        queue = lane_queue.LaneQueue(items, volumes(items), 2)
        self.assertEqual(self.names(queue, 4), ["a1", "b1", "a2", None])
        self.assertEqual(len(queue), 1, "줄에는 남아 있다")
        queue.done(items[0])
        self.assertEqual(self.names(queue, 1), ["a3"])

    def test_one_at_a_time_on_a_weekday(self):
        self.assertEqual(self.names(self.queue("a1:v1 a2:v1 b1:v2", 1), 3), ["a1", "b1", None])

    def test_an_account_days_behind_goes_before_yesterdays_even_on_a_busy_volume(self):
        """여드레째 못 끝낸 a1 ~ a4 가 한 볼륨, 어제 끝낸 b · c · d 는 빈 볼륨 - 볼륨만 보면 셋이 먼저 갈래를 받는다."""

        items = accounts("a1:v1 a2:v1 a3:v1 a4:v1 b:v2 c:v3 d:v4")
        queue = lane_queue.LaneQueue(items, volumes(items), 3, urgent={"a1", "a2", "a3", "a4"})
        self.assertEqual(self.names(queue, 5), ["a1", "a2", "a3", "b", "c"], "한 볼륨에 셋까지, 그다음 나머지")

    def test_among_the_overdue_the_longest_wait_goes_first_whatever_the_volume(self):
        """닷새 밀린 a3 와 이틀 밀린 b2 - b2 의 볼륨이 덜 바빠도 a3 부터."""

        items = accounts("a1:v1 a2:v1 b1:v2 a3:v1 b2:v2")
        queue = lane_queue.LaneQueue(items, volumes(items), 3, urgent={item.account_id for item in items})
        self.assertEqual(self.names(queue, 5), ["a1", "a2", "b1", "a3", "b2"])

    def test_put_back_returns_to_its_place_or_to_the_end(self):
        items = accounts("a:v1 b:v2 c:v3")
        queue = lane_queue.LaneQueue(items, volumes(items), 1)
        first = queue.take()
        queue.done(first)
        queue.put_back(first)
        self.assertEqual([item.name for item in queue.waiting()], ["a", "b", "c"])
        queue.take()
        queue.done(first)
        queue.put_back(first, last=True)
        self.assertEqual([item.name for item in queue.waiting()], ["b", "c", "a"])
        self.assertEqual([queue.turn(item) for item in items], [4, 2, 3])

    def test_an_account_on_an_unknown_volume_counts_as_its_own_volume(self):
        items = accounts("a:v1 b:v2")
        self.assertEqual(self.names(lane_queue.LaneQueue(items, {}, 1), 2), ["a", "b"])


class RunLanesTests(unittest.TestCase):
    """갈래를 스레드로 흉내 낸다 - `jobs[이름]` 이 그 계정을 잰다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)
        self.lock = threading.Lock()
        self.started, self.finished = [], []
        self.now = {}
        self.most = {}
        for target, name, value in ((nightly_scan, "LANE_POLL_SECONDS", 0.01),):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(nightly_scan.paths, "volume_key",
                               side_effect=lambda path, source=None: Path(path).parts[1])
        patcher.start()
        self.addCleanup(patcher.stop)

    def outcome(self, item, status="done", busy=False):
        return nightly_scan.AccountOutcome(item.account_id, item.name, status, 1, busy=busy)

    def run_lanes(self, spec, lanes=2, per_volume=3, jobs=None, throttle=None, stop=lambda: False,
                  deadline=lambda: False, settled=None):
        items = accounts(spec)
        outcomes = []

        def work(lane, turn, item):
            volume = item.path.split("/")[1]
            with self.lock:
                self.started.append((item.name, lane, turn))
                for key in ("", volume):
                    self.now[key] = self.now.get(key, 0) + 1
                    self.most[key] = max(self.most.get(key, 0), self.now[key])
            try:
                result = (jobs or {}).get(item.name, self.outcome)(item)
            finally:
                with self.lock:
                    self.finished.append(item.name)
                    for key in ("", volume):
                        self.now[key] -= 1
            return result

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            status = nightly_scan._run_lanes(
                self.data_dir, items, lanes, per_volume,
                lambda lane, turn, item: pool.submit(work, lane, turn, item), stop, deadline, outcomes,
                throttle, settled)
        return status, outcomes

    def names(self, outcomes):
        return [outcome.account_name for outcome in outcomes]

    def kinds(self):
        return [event["kind"] for event in lock_log.read(self.data_dir)]

    def test_accounts_behind_a_big_one_run_in_the_free_lane(self):
        """예전 나누기로는 [big, s2, s4] · [s1, s3] - big 이 밤을 다 쓰면 s2 · s4 는 차례를 못 받았다."""

        others = threading.Event()

        def big(item):
            self.assertTrue(others.wait(20), "big 이 끝나야만 뒤 계정이 시작하면 여기서 멈춘다")
            time.sleep(0.2)
            return self.outcome(item)

        def last(item):
            others.set()
            return self.outcome(item)

        status, outcomes = self.run_lanes("big:v1 s1:v2 s2:v1 s3:v2 s4:v1", lanes=2, jobs={"big": big, "s4": last})
        self.assertEqual(status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(self.names(outcomes)[-1], "big", "뒤의 넷이 big 이 도는 동안 다 돌았다")
        self.assertEqual({lane for name, lane, _turn in self.started if name != "big"}, {1})

    def test_no_more_than_the_limit_run_together_on_one_volume(self):
        def slow(item):
            time.sleep(0.05)
            return self.outcome(item)

        names = "a1:v1 a2:v1 a3:v1 a4:v1 b1:v2"
        status, outcomes = self.run_lanes(names, lanes=5, per_volume=2,
                                          jobs={item.name: slow for item in accounts(names)})
        self.assertEqual((status, len(outcomes)), (nightly_scan.STATUS_COMPLETED, 5))
        self.assertLessEqual(self.most["v1"], 2)

    def test_lowered_lanes_start_no_new_account(self):
        """안전장치가 한 갈래로 줄인 동안 - 시작만 하고 서 있는 계정을 만들지 않는다."""

        throttle = nightly_scan._Throttle(3)
        throttle.set_allowed(1)

        def slow(item):
            time.sleep(0.03)
            return self.outcome(item)

        status, outcomes = self.run_lanes("a:v1 b:v2 c:v3", lanes=3, throttle=throttle,
                                          jobs={"a": slow, "b": slow, "c": slow})
        self.assertEqual((status, self.most[""]), (nightly_scan.STATUS_COMPLETED, 1))
        self.assertEqual(self.names(outcomes), ["a", "b", "c"], "급한 것부터 하나씩")

    def test_while_everything_is_held_nothing_starts_and_it_goes_on_afterwards(self):
        throttle = nightly_scan._Throttle(2)
        throttle.set_allowed(0)
        timer = threading.Timer(0.2, lambda: throttle.set_allowed(2))
        timer.start()
        self.addCleanup(timer.cancel)
        began = time.monotonic()
        status, outcomes = self.run_lanes("a:v1 b:v2", throttle=throttle)
        self.assertGreaterEqual(time.monotonic() - began, 0.15)
        self.assertEqual((status, len(outcomes)), (nightly_scan.STATUS_COMPLETED, 2))

    def test_a_locked_account_is_measured_again_while_the_lane_takes_others(self):
        tries = {"a": 0}

        def locked_once(item):
            tries["a"] += 1
            return self.outcome(item, "error", busy=True) if tries["a"] == 1 else self.outcome(item)

        with patch.object(nightly_scan, "LOCK_ROUND_WAITS", (0.05, 0.05)):
            status, outcomes = self.run_lanes("a:v1 b:v2 c:v3", lanes=1, jobs={"a": locked_once})
        self.assertEqual(status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(self.names(outcomes), ["b", "c", "a"])
        self.assertEqual(self.kinds(), [lock_log.AGAIN, lock_log.RECOVERED])

    def test_an_account_that_stays_locked_is_left_and_said_so(self):
        locked = lambda item: self.outcome(item, "error", busy=True)  # noqa: E731
        with patch.object(nightly_scan, "LOCK_ROUND_WAITS", (0.0, 0.0)):
            _status, outcomes = self.run_lanes("a:v1 b:v2", jobs={"a": locked})
        self.assertEqual([name for name, _lane, _turn in self.started].count("a"), 3)
        self.assertEqual(sorted(self.names(outcomes)), ["a", "b"], "결과는 계정마다 하나")
        self.assertEqual(self.kinds()[-1], lock_log.LEFT)

    def test_a_window_that_closes_before_the_retry_keeps_the_failed_result(self):
        over = {"now": False}

        def locked(item):
            over["now"] = True
            return self.outcome(item, "error", busy=True)

        with patch.object(nightly_scan, "LOCK_ROUND_WAITS", (60.0, 60.0)):
            status, outcomes = self.run_lanes("a:v1 b:v1", lanes=1, jobs={"a": locked}, deadline=lambda: over["now"])
        self.assertEqual((status, self.names(outcomes)), (nightly_scan.STATUS_PAUSED, ["a"]))
        self.assertEqual(self.kinds(), [lock_log.LEFT])

    def test_a_dying_lane_costs_only_its_own_account(self):
        seen = []

        def dies(item):
            raise concurrent.futures.process.BrokenProcessPool("자식이 갑자기 끝남")

        with self.assertLogs("smvwp.nightly_scan", "WARNING"):
            status, outcomes = self.run_lanes("a:v1 b:v2 c:v1", jobs={"a": dies},
                                              settled=lambda lane, item, exc: seen.append((item.name, exc is None)))
        self.assertEqual(status, nightly_scan.STATUS_PAUSED)
        self.assertEqual(sorted(self.names(outcomes)), ["b", "c"])
        self.assertEqual([name for name, _lane, _turn in self.started].count("a"), 2, "맨 뒤에 한 번 더")
        self.assertEqual(sorted(seen), [("a", False), ("a", False), ("b", True), ("c", True)])

    def test_a_lane_that_cannot_start_does_not_end_the_run(self):
        items = accounts("a:v1 b:v2")
        outcomes, tried = [], []
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            def launch(lane, turn, item):
                tried.append(item.name)
                if tried.count("a") == 1 and item.name == "a":
                    raise OSError("Resource temporarily unavailable")
                return pool.submit(self.outcome, item)

            with self.assertLogs("smvwp.nightly_scan", "WARNING"):
                status = nightly_scan._run_lanes(self.data_dir, items, 2, 1, launch, lambda: False, lambda: False,
                                                 outcomes)
        self.assertEqual((status, sorted(self.names(outcomes))), (nightly_scan.STATUS_COMPLETED, ["a", "b"]))

    def test_a_stop_request_starts_nothing_more(self):
        stop = {"now": False}

        def ask_to_stop(item):
            stop["now"] = True
            return self.outcome(item, nightly_scan.DRAIN_INTERRUPTED)

        status, outcomes = self.run_lanes("a:v1 b:v1", lanes=1, jobs={"a": ask_to_stop}, stop=lambda: stop["now"])
        self.assertEqual((status, self.names(outcomes)), (nightly_scan.STATUS_STOPPED, ["a"]))


def _hold_a_turn_and_die(allowed, turns, threads, lane, turn, die, answers):
    """자식 프로세스에서 - 차례를 받고, `die` 면 내놓지 않고 죽는다 (메모리 부족 kill 처럼)."""

    nightly_scan._child_init(allowed, turns, threads)
    end = time.monotonic() + 3
    gate = loadwatch.VolumeGate("계정", *nightly_scan._CHILD_THROTTLE[:2], lane, turn, lambda: False,
                                lambda: time.monotonic() > end, threads=nightly_scan._CHILD_THROTTLE[2])
    answers.put(gate.permit())
    answers.close()
    answers.join_thread()
    if die:
        os._exit(9)
    gate.release()


class DeadProcessTests(unittest.TestCase):
    def test_a_killed_process_leaves_its_turn_to_the_next_one(self):
        """실제 프로세스로 - 판 .23.3 까지는 죽은 갈래가 쥔 수가 남아 새로 띄운 갈래가 0스레드를 받았다."""

        context = multiprocessing.get_context("spawn")
        throttle = nightly_scan._Throttle(2, processes=True, threads=8)
        throttle.set_allowed(1)
        answers = context.Queue()
        got = []
        for lane, die in ((0, True), (1, False)):
            process = context.Process(target=_hold_a_turn_and_die,
                                      args=(*throttle.shared(), lane, lane + 1, die, answers))
            process.start()
            got.append(answers.get(timeout=60))
            process.join(60)
            if die:
                self.assertEqual((process.exitcode, throttle.busy()), (9, 1), "쥔 채로 죽었다")
                throttle.clear(lane)
        self.assertEqual(got, [8, 8])
        self.assertEqual(throttle.busy(), 0)


if __name__ == "__main__":
    unittest.main()
