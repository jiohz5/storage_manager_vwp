"""부하 안전장치 (`loadguard`, 2026-12-16) - 걸린 부하가 잘못이다 싶으면 바로 멈추고, 지켜본 뒤 더 낮게 다시.

사용자 (2026-12-16): "현재의 부하 판단에 잘못 걸었다 싶으면 즉시 안전장치 발동해서 중지한다거나 중지해 놓고
모니터링 후 더 낮은 부하를 걸고 보고 체계까지 이어질 수 있나". 예전 장치는 1분 판정을 3분(밤) 기다렸고,
폴더 사이(5 · 15분)에서만 들었고, 부하 시험과 다른 절대 문턱으로 쟀다."""

import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import feedback, loadguard, loadwatch, nightly_scan, walker
from tests.test_scan_load import _ScanHarness

SETTINGS = config_module.Settings()


def quiet(rtt=0.5, ops=500, queue=0.05, blocked=0, memory=40.0, others=5.0, ours=0.0):
    return {"rtt": rtt, "rtt_ops": ops, "queue": queue, "queue_ops": ops, "blocked_others": blocked,
            "memory": memory, "others": others, "ours": ours, "cpu_count": 32}


def heavy(rtt=30.0, **kwargs):
    """밤 · 주말에도 걸리는 부하 (문턱 20ms 를 넘김). 낮 기준만 걸리는 것은 `rtt=3.0` 처럼 준다."""

    return quiet(rtt=rtt, ours=600.0, **kwargs)


class WorkingHoursTests(unittest.TestCase):
    def test_working_hours_are_the_hours_outside_the_usual_window(self):
        settings = config_module.Settings()
        settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour = 22, 6
        settings.detail_scan_weekend_through = True
        for when, working in ((datetime(2026, 12, 19, 10, 0), True),     # 토요일 낮
                              (datetime(2026, 12, 19, 23, 0), False),    # 토요일 밤
                              (datetime(2026, 12, 21, 3, 0), False),     # 월요일 새벽 (같은 구간)
                              (datetime(2026, 12, 21, 6, 30), True)):    # 월요일 아침
            self.assertEqual(nightly_scan.working_hours(settings, lambda when=when: when)(), working, when)


class NightGuardHoursTests(_ScanHarness, unittest.TestCase):
    def test_a_night_run_hands_the_guard_its_working_hours(self):
        seen = []
        real = loadguard.LoadGuard

        def spy(*args, **kwargs):
            seen.append(kwargs.get("day_hours"))
            return real(*args, **kwargs)

        with patch.object(nightly_scan.loadguard, "LoadGuard", side_effect=spy):
            self._run(now=datetime(2026, 12, 15, 23, 0))
        self.assertEqual(len(seen), 1)
        self.assertIsNotNone(seen[0], "밤 실행도 일하는 시각을 안다")
        self.assertFalse(seen[0](), "화요일 23시는 일하는 시각이 아니다")


class LadderTests(unittest.TestCase):
    def test_lanes_halve_first_then_threads(self):
        self.assertEqual([loadguard.label(step) for step in loadguard.ladder(7, 8)],
                         ["7x8", "4x8", "2x8", "1x8", "1x4", "1x2", "1x1"])
        self.assertEqual(loadguard.ladder(7, 16)[:2], [(7, 16), (4, 16)])
        self.assertEqual(loadguard.ladder(1, 1), [(1, 1)])
        self.assertEqual(loadguard.parse_label("4X8"), (4, 8))
        self.assertLess(loadguard.weight("2x8"), loadguard.weight("4x8"))


class CheckTests(unittest.TestCase):
    """한 벌을 쉴 때와 - 평일 낮은 부하 시험(`loadtest`)과 같은 기준, 밤 · 주말은 문턱을 넘길 때만 (2026-12-24)."""

    ref = loadguard.Reference(rtt=0.5, queue=0.05, blocked=0.0)

    def letters(self, sample, daytime=False, ref=None, **kwargs):
        return loadguard.check(sample, ref or self.ref, SETTINGS, daytime, **kwargs)[0]

    def test_a_quiet_sample_is_fine(self):
        for daytime in (False, True):
            self.assertEqual(self.letters(quiet(), daytime), "")

    def test_by_day_each_rise_has_its_letter(self):
        self.assertEqual(self.letters(heavy(rtt=1.6), True), "r", "쉴 때의 두 배 + 1ms")
        self.assertEqual(self.letters(heavy(rtt=1.4), True), "", "1ms 는 안 올랐다")
        self.assertEqual(self.letters(quiet(queue=1.2), True), "q")
        self.assertEqual(self.letters(quiet(blocked=1), True), "d")
        self.assertEqual(self.letters(quiet(memory=92.0), True), "m")
        self.assertEqual(self.letters(quiet(others=70.0), True), "o")

    def test_at_night_the_rise_the_scan_itself_makes_is_fine_until_the_limit(self):
        """7x16 은 걸기만 해도 왕복이 5 ~ 10ms 다 (부하 시험 T1210.5 · T1211.2 · T1213.8) - 낮 기준으로는 밤마다
        몇 분 만에 1x8 까지 내려갔다."""

        self.assertEqual(self.letters(heavy(rtt=10.0, queue=6.0, blocked=3)), "")
        self.assertEqual(self.letters(heavy(rtt=20.0)), "r")
        self.assertEqual(self.letters(quiet(queue=21.0)), "q")
        self.assertEqual(self.letters(quiet(blocked=4)), "d")
        self.assertEqual(self.letters(quiet(memory=92.0)), "m")
        self.assertEqual(self.letters(quiet(others=70.0)), "", "밤의 남 CPU 는 남의 배치")

    def test_at_night_what_was_already_slow_without_us_is_not_ours(self):
        busy = loadguard.Reference(rtt=25.0, queue=0.05, blocked=6.0, memory=93.0)
        self.assertEqual(self.letters(heavy(rtt=30.0, blocked=8, memory=94.0), ref=busy), "")
        self.assertEqual(self.letters(heavy(rtt=40.0, blocked=10, memory=95.0), ref=busy), "rdm")

    def test_a_stricter_daytime_limit_does_not_slow_the_night_but_a_looser_one_counts(self):
        strict, loose = config_module.Settings(), config_module.Settings()
        strict.daytime_max_nfs_rtt_ms, loose.daytime_max_nfs_rtt_ms = 5, 40
        self.assertEqual(loadguard.check(heavy(rtt=12.0), self.ref, strict, False)[0], "")
        self.assertEqual(loadguard.check(heavy(rtt=30.0), self.ref, loose, False)[0], "")
        self.assertEqual(loadguard.check(heavy(rtt=30.0), self.ref, strict, False)[0], "r")

    def test_a_few_ops_do_not_count_and_an_unknown_quiet_uses_the_limit(self):
        self.assertEqual(self.letters(heavy(rtt=30.0, ops=10)), "")
        unknown = loadguard.Reference()
        self.assertEqual(self.letters(heavy(rtt=5.0), True, unknown), "")
        self.assertEqual(self.letters(heavy(rtt=11.0), True, unknown), "r", "낮은 문턱 20ms 의 절반")
        self.assertEqual(self.letters(heavy(rtt=11.0), False, unknown), "")
        self.assertEqual(self.letters(heavy(rtt=21.0), False, unknown), "r")

    def test_by_day_a_server_that_is_always_a_bit_slow_is_not_blamed_on_us(self):
        """쉴 때도 11ms 인 서버 - 예전에는 문턱의 절반(10ms)만 보고 늘 걸려, 낮추고 낮춰도 끝이 없었다."""

        slow = loadguard.Reference(rtt=11.0, queue=0.05, blocked=5.0)
        self.assertEqual(self.letters(heavy(rtt=12.0, blocked=5), True, slow), "")
        self.assertEqual(self.letters(heavy(rtt=17.0), True, slow), "r")


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class GuardTests(unittest.TestCase):
    def guard(self, lanes=7, threads=8, daytime=False, journal=None, day_hours=None):
        self.levels = []
        self.clock = _Clock()
        guard = loadguard.LoadGuard(lanes, threads, SETTINGS, mode="day" if daytime else "night",
                                    daytime=daytime, on_level=lambda *level: self.levels.append(level),
                                    journal=journal, clock=self.clock, day_hours=day_hours)
        guard.set_reference([quiet()], "start")
        return guard

    def feed(self, guard, sample, times):
        for _ in range(times):
            self.clock.now += loadguard.GUARD_SECONDS
            guard.observe(sample)

    def hold_and_watch(self, guard, brake, after):
        self.feed(guard, brake, loadguard.BRAKE_SAMPLES)
        self.feed(guard, after, loadguard.SETTLE_SAMPLES + loadguard.MONITOR_SAMPLES)

    def kinds(self, guard):
        return [event["kind"] for event in guard.events]

    def test_thirty_seconds_over_stop_every_lane_at_once(self):
        guard = self.guard()
        self.feed(guard, heavy(), loadguard.BRAKE_SAMPLES - 1)
        self.assertEqual((guard.state, self.levels), (loadguard.STATE_RUN, []), "20초는 한 번 튄 것일 수 있다")
        with self.assertLogs("smvwp.loadguard", "WARNING") as logs:
            self.feed(guard, heavy(), 1)
        self.assertEqual(guard.state, loadguard.STATE_HOLD)
        self.assertEqual(self.levels, [(0, 8)], "갈래 0 - 모두 선다")
        self.assertIn(loadguard.HOLD_PREFIX, logs.output[0])
        self.assertIn("NFS 왕복 30.0ms (쉴 때 0.5ms)", logs.output[0])
        self.assertIn("멈춤", guard.note())
        self.assertEqual(guard.board()["state"], "hold")

    def test_a_night_run_in_working_hours_also_watches_others_cpu(self):
        """2026-12-20 사용자 "금 22시 ~ 월 06시는 평일 밤처럼 걸되, 주말 출근한 인원들의 실제 작업 부하가 느껴지면
        다시 세기를 낮추는 (주말 낮) 보험". 남 CPU 문턱은 낮 기준에만 있었다 - 밤 · 주말 실행도 사람이 일하는
        시각(평소 시간창 밖)엔 본다."""

        busy = quiet(others=75.0)    # 우리는 조용하고 남이 바쁨
        for working, held in ((False, False), (True, True)):
            guard = loadguard.LoadGuard(7, 16, SETTINGS, mode="weekend", daytime=False,
                                        day_hours=lambda working=working: working, clock=_Clock())
            guard.set_reference([quiet()], "start")
            for _ in range(loadguard.BRAKE_SAMPLES):
                guard.observe(busy)
            self.assertEqual(guard.state == loadguard.STATE_HOLD, held, f"일하는 시각 {working}")

    def test_a_calm_sample_starts_the_count_over(self):
        guard = self.guard()
        for _ in range(4):
            self.feed(guard, heavy(), 2)
            self.feed(guard, quiet(), 1)
        self.assertEqual(guard.holds, 0)

    def test_the_daytime_run_still_stops_at_what_others_would_feel(self):
        """밤 기준을 고친 것이 낮을 풀어 주지 않는다 (2026-12-13 결정 - 낮은 남이 느끼는 것이 안 오르는 만큼)."""

        for daytime, held in ((True, 1), (False, 0)):
            guard = self.guard(daytime=daytime)
            self.feed(guard, heavy(rtt=3.0), loadguard.BRAKE_SAMPLES * 4)
            self.assertGreaterEqual(guard.holds, held)
            self.assertEqual(guard.holds == 0, not daytime)

    def test_others_waiting_alone_needs_three_minutes_at_night(self):
        """남의 배치가 제 디스크를 기다리는 것은 흔하고 금방 지나간다."""

        guard = self.guard()
        for _ in range(5):
            self.feed(guard, quiet(blocked=9), loadguard.NIGHT_BLOCKED_SAMPLES - 1)
            self.feed(guard, quiet(), 1)
        self.assertEqual(guard.holds, 0)
        self.feed(guard, quiet(blocked=9), loadguard.NIGHT_BLOCKED_SAMPLES)
        self.assertEqual(guard.state, loadguard.STATE_HOLD)
        # 우리가 서도 그대로면 남의 것 - 같은 세기로, 그리고 그것이 새 바탕
        self.feed(guard, quiet(blocked=9), loadguard.SETTLE_SAMPLES + loadguard.MONITOR_SAMPLES)
        self.assertEqual(self.levels[-1], (7, 8))
        self.feed(guard, quiet(blocked=9), loadguard.NIGHT_BLOCKED_SAMPLES * 4)
        self.assertEqual(guard.holds, 1, "같은 것으로 다시 서지 않는다")

    def test_after_a_quiet_minute_without_us_it_runs_one_step_lower(self):
        guard = self.guard()
        with self.assertLogs("smvwp.loadguard", "WARNING") as logs:
            self.hold_and_watch(guard, heavy(), quiet())
        self.assertEqual(guard.state, loadguard.STATE_RUN)
        self.assertEqual(self.levels, [(0, 8), (4, 8)])
        self.assertEqual((guard.holds, guard.steps_down, guard.lowest_label()), (1, 1, "4x8"))
        self.assertAlmostEqual(guard.held_seconds, (loadguard.SETTLE_SAMPLES + loadguard.MONITOR_SAMPLES)
                               * loadguard.GUARD_SECONDS)
        self.assertTrue(any(loadguard.DOWN_PREFIX in line and "7x8 -> 4x8" in line for line in logs.output),
                        logs.output)
        self.assertEqual(guard.note(), "안전장치 4x8/7x8")
        # 다시 걸려도 다음 단계로 - 사다리를 한 칸씩
        self.hold_and_watch(guard, heavy(), quiet())
        self.assertEqual(guard.lowest_label(), "2x8")

    def test_when_the_quiet_minute_is_as_slow_it_was_not_us_and_the_level_stays(self):
        for daytime, brake, after in ((True, 3.0, 2.8), (False, 30.0, 28.0)):
            with self.subTest(daytime=daytime):
                guard = self.guard(daytime=daytime)
                self.hold_and_watch(guard, heavy(rtt=brake), quiet(rtt=after))
                self.assertEqual(self.levels, [(0, 8), (7, 8)], "남의 부하 - 같은 세기로 다시")
                self.assertEqual(guard.steps_down, 0)
                self.assertEqual(guard.events[-1]["kind"], loadguard.KIND_SAME)
                self.assertEqual(guard.ref.rtt, after, "쉴 때를 새로 잰 1분으로")

    def test_by_day_heavy_even_without_us_waits_until_it_eases(self):
        guard = self.guard(daytime=True)
        self.feed(guard, heavy(rtt=30.0), loadguard.BRAKE_SAMPLES)
        self.feed(guard, quiet(rtt=25.0), loadguard.SETTLE_SAMPLES + loadguard.MONITOR_SAMPLES)
        self.assertEqual(guard.state, loadguard.STATE_WAIT)
        self.assertEqual(self.levels, [(0, 8)], "선 채로")
        self.assertIn("남의 부하", guard.note())
        self.feed(guard, quiet(rtt=25.0), 30)
        self.assertEqual(self.kinds(guard), ["hold", "wait"], "기다림은 한 번만 알린다")
        self.feed(guard, quiet(rtt=0.6), loadguard.MONITOR_SAMPLES)
        self.assertEqual(guard.state, loadguard.STATE_RUN)
        self.assertEqual(self.levels[-1], (7, 8), "걸 때(30)가 우리 없던 때(25)와 비슷했다 - 우리 탓이 아니다")

    def test_by_day_it_does_not_stand_all_day_behind_others(self):
        """남이 온종일 바쁜 날 - 예전에는 잦아들 때까지 선 채로 하루가 갔다 (2026-12-23 사용자 "멈추고 냅두면 그대로
        전체 누락"). 10분 기다린 뒤 1x2 로 이어 가고, 잦아들면 멈추기 전 세기로 바로."""

        guard = self.guard(daytime=True)
        self.feed(guard, heavy(rtt=30.0), loadguard.BRAKE_SAMPLES)
        minutes = int(loadguard.WAIT_SECONDS / loadguard.GUARD_SECONDS)
        self.feed(guard, quiet(rtt=25.0), minutes - 1)
        self.assertEqual(guard.state, loadguard.STATE_WAIT)
        self.feed(guard, quiet(rtt=25.0), 1)
        self.assertEqual((guard.state, self.levels[-1]), (loadguard.STATE_RUN, (1, loadguard.ASIDE_THREADS_DAY)))
        self.assertTrue(guard.board()["aside"])
        self.assertIn("약하게", guard.note())
        self.feed(guard, quiet(rtt=25.5), 360)
        self.assertEqual(self.levels[-1], (1, 2), "남이 바쁜 한 시간 - 서지도 세지도 않게")
        self.assertEqual(guard.holds, 1)
        self.feed(guard, quiet(rtt=0.6), loadguard.EASE_SAMPLES)
        self.assertEqual(self.levels[-1], (7, 8))
        self.assertEqual(self.kinds(guard), ["hold", "wait", "aside", "up"])

    def test_people_at_work_on_a_weekend_slow_it_down_and_do_not_stop_it(self):
        """2026-12-20 사용자 "주말 출근한 인원들의 실제 작업 부하가 느껴지면 다시 세기를 **낮추는** 보험" - 판 .23.3 까지는
        낮추는 대신 남 CPU 가 떨어질 때까지 섰다."""

        guard = self.guard(threads=16, day_hours=lambda: True)
        self.hold_and_watch(guard, quiet(others=75.0), quiet(others=75.0))
        self.assertEqual((guard.state, self.levels[-1]), (loadguard.STATE_RUN, (1, loadguard.ASIDE_THREADS)))
        self.feed(guard, quiet(others=75.0), 720)
        self.assertEqual(guard.holds, 1, "두 시간 내내 약하게 이어 간다")
        self.feed(guard, quiet(others=20.0), loadguard.EASE_SAMPLES)
        self.assertEqual(self.levels[-1], (7, 16), "잦아들면 멈추기 전 세기로 바로")
        self.assertEqual(self.kinds(guard), ["hold", "aside", "up"])

    def test_our_own_load_while_others_are_busy_still_lowers_it(self):
        guard = self.guard(threads=16, day_hours=lambda: True)
        self.hold_and_watch(guard, quiet(others=75.0), quiet(others=75.0))
        self.hold_and_watch(guard, heavy(rtt=40.0, others=75.0), quiet(others=75.0))
        self.assertEqual(self.levels[-1], (1, 4))
        self.assertEqual(guard.lowest_label(), "1x4")

    def test_memory_stops_at_the_first_sample_and_comes_back_with_one_lane(self):
        guard = self.guard()
        self.feed(guard, quiet(memory=95.0), 1)
        self.assertEqual(guard.state, loadguard.STATE_HOLD)
        self.feed(guard, quiet(memory=95.0), loadguard.SETTLE_SAMPLES + loadguard.MONITOR_SAMPLES)
        self.assertEqual(self.levels[-1], (1, 8), "메모리는 쉴 때로 가를 수 없다 - 한 갈래까지 바로")
        self.feed(guard, quiet(memory=95.5), 60)
        self.assertEqual(guard.holds, 1, "우리가 서도 그대로인 메모리로 밤새 서고 걷기를 되풀이하지 않는다")
        self.feed(guard, quiet(memory=97.5), 1 + loadguard.SETTLE_SAMPLES + loadguard.MONITOR_SAMPLES)
        self.assertEqual(self.levels[-2:], [(0, 8), (1, 4)], "한 갈래에서도 더 오르면 한 단계 더")

    def test_memory_that_fell_below_and_rose_again_counts_anew(self):
        guard = self.guard()
        guard.set_reference([quiet(memory=95.0)], "start")
        self.feed(guard, quiet(memory=96.0), 5)
        self.assertEqual(guard.holds, 0, "걸기 전부터 차 있던 메모리")
        self.feed(guard, quiet(memory=50.0), 1)
        self.feed(guard, quiet(memory=91.0), 1)
        self.assertEqual(guard.state, loadguard.STATE_HOLD)

    def test_at_the_lowest_level_it_does_not_stop_and_go_all_night(self):
        """가장 낮은 1x1 에서도 걸리면 그것을 바탕으로 삼는다 - 예전에는 30초 걷고 70초 서기를 되풀이했다."""

        guard = self.guard(lanes=1, threads=1)
        self.hold_and_watch(guard, heavy(rtt=30.0), quiet(rtt=1.0))
        self.assertTrue(guard.events[-1]["bottom"])
        self.feed(guard, heavy(rtt=31.0), 90)
        self.assertEqual(guard.holds, 1)

    def test_a_slow_start_does_not_blind_the_night(self):
        """걸기 전 10초에 남의 느린 op 가 끼어 100ms 로 재졌다 - 문턱까지만 믿고, 1분을 재면 그것을 믿는다."""

        guard = self.guard()
        guard.set_reference([quiet(rtt=100.0)], "start")
        self.assertEqual(guard.ref.rtt, loadguard.NIGHT_RTT_MS)
        self.hold_and_watch(guard, heavy(rtt=90.0), quiet(rtt=80.0))
        self.assertEqual((guard.ref.rtt, self.levels[-1]), (80.0, (7, 8)))

    def test_one_spike_does_not_throw_away_the_calm_so_far(self):
        guard = self.guard()
        self.hold_and_watch(guard, heavy(), quiet())
        for _ in range(3):
            self.feed(guard, quiet(), 29)
            self.feed(guard, heavy(), 1)
        self.feed(guard, quiet(), 3 + 3 * loadguard.CALM_COST)
        self.assertEqual(guard.level, (7, 8), "튄 벌 셋은 3분을 늦출 뿐이다")

    def test_fifteen_calm_minutes_step_back_up_but_a_level_that_failed_twice_waits_an_hour(self):
        guard = self.guard()
        self.hold_and_watch(guard, heavy(), quiet())
        self.feed(guard, quiet(), loadguard.UP_SAMPLES - 1)
        self.assertEqual(guard.level, (4, 8), "15분은 아직")
        with self.assertLogs("smvwp.loadguard", "INFO") as logs:
            self.feed(guard, quiet(), 1)
        self.assertEqual(guard.level, (7, 8))
        self.assertIn(loadguard.UP_PREFIX, logs.output[-1])
        # 7x8 에서 또 걸려 낮춘다 - 한 시간에 두 번 낮춘 세기로는 그 한 시간 되돌리지 않는다
        self.hold_and_watch(guard, heavy(), quiet())
        self.feed(guard, quiet(), loadguard.UP_SAMPLES * 2)
        self.assertEqual(guard.level, (4, 8))
        self.assertEqual(self.kinds(guard).count(loadguard.KIND_CAP), 1)
        # 예전에는 실행이 끝날 때까지였다 - 80시간짜리 연휴 실행이 첫날 밤의 두 번으로 끝까지 묶였다
        self.feed(guard, quiet(), loadguard.UP_SAMPLES * 2)
        self.assertEqual(guard.level, (7, 8))

    def test_the_last_load_test_stands_in_when_the_quiet_rtt_was_not_measured(self):
        guard = loadguard.LoadGuard(7, 8, SETTINGS)
        guard.set_reference([quiet(ops=3)], "start",
                            fallback=loadguard.Reference(rtt=0.4, queue=0.02, blocked=0.0, where="test"))
        self.assertEqual((guard.ref.rtt, guard.ref.where), (0.4, "test"))
        guard.set_reference([quiet(rtt=0.9)], "start",
                            fallback=loadguard.Reference(rtt=0.4, where="test"))
        self.assertEqual(guard.ref.rtt, 0.9, "잰 것이 있으면 그것으로")

    def test_a_blind_guard_does_not_stand_until_morning(self):
        """세운 뒤 재는 쪽이 고장 났다 (/proc 를 못 읽음). 예전에는 다시 걸 근거가 없어 아침까지 모두 서 있었다."""

        guard = self.guard()
        self.feed(guard, heavy(), loadguard.BRAKE_SAMPLES)
        self.assertEqual(self.levels, [(0, 8)])
        steps = int(loadguard.BLIND_SECONDS / loadguard.GUARD_SECONDS)
        self.feed(guard, None, steps - 1)
        self.assertEqual(guard.state, loadguard.STATE_HOLD, "잠깐 못 읽은 것은 기다린다")
        self.feed(guard, None, 1)
        self.assertEqual((guard.state, self.levels[-1]), (loadguard.STATE_RUN, (4, 8)), "한 단계 낮춰 다시 건다")
        self.assertEqual(self.kinds(guard), [loadguard.KIND_HOLD, loadguard.KIND_DOWN])
        self.assertIn(loadguard.BLIND_REASON, loadguard.event_text(guard.events[-1]))
        self.feed(guard, None, 1000)
        self.assertEqual((guard.state, len(guard.events)), (loadguard.STATE_RUN, 2), "도는 동안은 그대로 둔다")
        self.feed(guard, heavy(), loadguard.BRAKE_SAMPLES)
        self.assertEqual(guard.state, loadguard.STATE_HOLD, "다시 보이면 다시 지킨다")

    def test_a_few_missing_samples_do_not_let_it_go_early(self):
        guard = self.guard()
        self.feed(guard, heavy(), loadguard.BRAKE_SAMPLES)
        for _ in range(loadguard.SETTLE_SAMPLES + loadguard.MONITOR_SAMPLES - 1):
            self.feed(guard, None, 5)
            self.feed(guard, quiet(), 1)
        self.assertEqual(guard.state, loadguard.STATE_HOLD)
        self.feed(guard, quiet(), 1)
        self.assertEqual((guard.state, self.kinds(guard)[-1]), (loadguard.STATE_RUN, loadguard.KIND_DOWN))

    def test_by_day_a_blind_wait_ends_too(self):
        guard = self.guard(daytime=True)
        self.hold_and_watch(guard, heavy(), heavy())
        self.assertEqual(guard.state, loadguard.STATE_WAIT)
        self.feed(guard, None, int(loadguard.BLIND_SECONDS / loadguard.GUARD_SECONDS))
        self.assertEqual(guard.state, loadguard.STATE_RUN)

    def test_every_change_goes_to_the_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = loadguard.Journal(Path(tmp), "r1", host="m1")
            guard = self.guard(daytime=True, journal=journal)
            self.hold_and_watch(guard, heavy(rtt=3.0), quiet())
            events = loadguard.read_events(Path(tmp))
        self.assertEqual([event["kind"] for event in events], ["hold", "down"])
        self.assertEqual({event["mode"] for event in events}, {"day"})
        self.assertEqual(events[1]["from"], "7x8")
        self.assertEqual(events[1]["values"]["ref_rtt"], 0.5)
        self.assertEqual(events[0]["host"], "m1")


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)

    def write(self, host, **event):
        loadguard.Journal(self.data_dir, "r1", host=host).write(event)

    def test_every_machine_writes_its_own_file_and_all_are_read_together(self):
        self.write("m1", kind="hold", mode="day", level="7x8", top="7x8")
        self.write("m2", kind="down", mode="night", top="7x16", **{"from": "7x16", "to": "4x16"})
        self.assertEqual(sorted(path.name for path in (self.data_dir / "logs").iterdir()),
                         ["loadguard-m1.jsonl", "loadguard-m2.jsonl"])
        events = loadguard.read_events(self.data_dir)
        self.assertEqual(len(events), 2)
        tallies = loadguard.tally(events)
        self.assertEqual((tallies["day"].holds, tallies["night"].downs, tallies["night"].lowest), (1, 1, "4x16"))
        self.assertEqual(loadguard.code_token(events), "Gd1-0-x Gn0-1-4x16")
        self.assertEqual(loadguard.code_token([]), "")

    def test_old_lines_and_broken_lines_are_left_out(self):
        path = loadguard.journal_path(self.data_dir, "m1")
        path.parent.mkdir(parents=True)
        old = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()
        path.write_text(json.dumps({"at": old, "kind": "hold"}) + "\n{broken\n", encoding="utf-8")
        self.write("m1", kind="hold", mode="night", level="4x8")
        self.assertEqual([event["kind"] for event in loadguard.read_events(self.data_dir)], ["hold"])

    def test_a_big_file_is_rolled_over_and_both_files_are_read(self):
        path = loadguard.journal_path(self.data_dir, "m1")
        with patch.object(loadguard, "JOURNAL_MAX_BYTES", 10):
            for level in ("7x8", "4x8", "2x8"):
                self.write("m1", kind="hold", mode="night", level=level)
        self.assertTrue(Path(str(path) + ".1").exists())
        self.assertEqual([event["level"] for event in loadguard.read_events(self.data_dir)], ["4x8", "2x8"],
                         "넘긴 파일 하나까지 - 그보다 옛것은 버린다")

    def test_one_line_says_when_what_and_the_numbers(self):
        event = {"at": "2026-12-16T01:42:00+00:00", "kind": "down", "mode": "day", "from": "7x8",
                 "to": "4x8", "reasons": ["NFS 왕복 3.2ms (쉴 때 0.6ms)"], "held": 70.0, "host": "m1",
                 "run_id": "", "values": {"rtt": 3.2, "ref_rtt": 0.6, "ops": 900}}
        text = loadguard.event_text(event)
        for part in ("낮 낮춤 7x8 -> 4x8", "NFS 왕복 3.2ms", "왕복 3.2/0.6", "op 900", "70초 쉼"):
            self.assertIn(part, text)
        self.assertTrue(text.endswith("[m1]"), text)

    def test_the_token_tells_the_day_from_the_night(self):
        """2026-12-29 실기 `G15-12-1x1` - 낮 스캔은 1x2 에서 한 번만 낮춰도 1x1 이라 흔한 일이고, 밤이 거기까지
        내려갔으면 큰일인데 한 줄로는 어느 쪽인지 알 수 없었다. 주말은 밤과 같은 규칙이다."""

        for _ in range(3):
            self.write("m1", kind="hold", mode="day", level="1x2", top="1x2")
            self.write("m1", kind="down", mode="day", top="1x2", **{"from": "1x2", "to": "1x1"})
        self.assertEqual(loadguard.code_token(loadguard.read_events(self.data_dir)), "Gd3-3-1x1")
        self.write("m1", kind="hold", mode="weekend", level="7x16", top="7x16")
        self.write("m1", kind="hold", mode="night", level="7x16", top="7x16")
        self.assertEqual(loadguard.code_token(loadguard.read_events(self.data_dir)), "Gd3-3-1x1 Gn2-0-x")
        lines = feedback.decode("SM V1229.5 Z-w3-e0 Gd3-3-1x1 Gn2-0-x", {})
        self.assertTrue(any("낮 스캔" in line and "멈춤 3번 · 낮춤 3번 · 가장 낮게 1x1" in line for line in lines), lines)
        self.assertTrue(any("밤 · 주말 스캔" in line and "멈춤 2번 · 낮춤 0번 · 낮춘 적 없음" in line
                            for line in lines), lines)
        self.assertFalse(any(": ?" in line for line in lines), lines)

    def test_the_feedback_decoder_reads_the_token(self):
        lines = feedback.decode("SM V1216.1 Z-w0-e0 G3-2-2x8", {})
        self.assertTrue(any("멈춤 3번 · 낮춤 2번 · 가장 낮게 2x8" in line for line in lines), lines)
        self.assertFalse(any(": ?" in line for line in lines), lines)
        lines = feedback.decode("SM V1216.1 Z-w0-e0 G1-0-x", {})
        self.assertTrue(any("낮춘 적 없음" in line for line in lines), lines)


class _Meter:
    def __init__(self, samples=(), available=True, nfs=True):
        self.samples = list(samples)
        self._available = available
        self._nfs = nfs
        self.count = 0

    def available(self):
        return self._available

    def watches_nfs(self):
        return self._nfs

    def prime(self):
        pass

    def sample(self):
        self.count += 1
        if self.samples:
            return self.samples.pop(0)
        return quiet()


class GuardLoopTests(unittest.TestCase):
    def test_no_proc_or_no_nfs_mount_means_no_waiting_before_the_scan(self):
        for meter in (_Meter(available=False), _Meter([quiet(rtt=None, ops=0)], nfs=False)):
            loop = loadguard.GuardLoop(loadguard.LoadGuard(2, 2, SETTINGS), meter)
            started = time.monotonic()
            loop.baseline(seconds=30.0, fallback=loadguard.Reference(rtt=0.4, where="test"))
            self.assertLess(time.monotonic() - started, 5.0)
            self.assertEqual(loop.guard.ref.where, "test")

    def test_the_loop_feeds_the_guard_and_stops_quickly(self):
        meter = _Meter([heavy()] * 3)
        guard = loadguard.LoadGuard(2, 2, SETTINGS)
        guard.set_reference([quiet()])
        seen = []
        loop = loadguard.GuardLoop(guard, meter, interval=0.01, on_sample=lambda current: seen.append(current.state))
        loop.start()
        deadline = time.monotonic() + 5
        while guard.holds == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        loop.stop()
        self.assertEqual(guard.holds, 1)
        self.assertIn(loadguard.STATE_HOLD, seen)


    def test_a_meter_that_fails_or_never_answers_counts_as_nothing_seen(self):
        """재는 쪽의 예외도, 돌아오지 않는 것도 '못 봤다' 다 - 안전장치 스레드가 거기 서면 아무도 다시 걸지 못한다."""

        gate = threading.Event()
        self.addCleanup(gate.set)

        def fails():
            raise OSError("mountstats 를 못 읽음")

        for name, sample in (("예외", fails), ("답 없음", lambda: gate.wait(30))):
            with self.subTest(name), patch.object(loadguard, "SAMPLE_SECONDS", 0.05, create=True), \
                    patch.object(loadguard, "BLIND_SECONDS", 0.2, create=True):
                meter = _Meter([heavy()] * loadguard.BRAKE_SAMPLES)
                guard = loadguard.LoadGuard(2, 2, SETTINGS)
                guard.set_reference([quiet()])
                loop = loadguard.GuardLoop(guard, meter, interval=0.01)
                for _ in range(loadguard.BRAKE_SAMPLES):
                    loop.tick()
                self.assertEqual(guard.state, loadguard.STATE_HOLD)
                meter.sample = sample
                before = threading.active_count()
                loop.start()
                deadline = time.monotonic() + 10
                while guard.state != loadguard.STATE_RUN and time.monotonic() < deadline:
                    time.sleep(0.01)
                time.sleep(0.3)
                extra = threading.active_count() - before
                loop.stop()
                self.assertEqual(guard.state, loadguard.STATE_RUN)
                self.assertLessEqual(extra, 2, "안 돌아오는 것을 벌마다 하나씩 쌓지 않는다")


def _tree(root: Path, width=2, depth=2, files=300):
    def make(path: Path, level: int):
        path.mkdir(parents=True, exist_ok=True)
        for index in range(files):
            (path / f"f{index}").write_bytes(b"x")
        if level < depth:
            for index in range(width):
                make(path / f"d{index}", level + 1)

    make(root, 0)


class WalkerHoldTests(unittest.TestCase):
    """걷는 중에 '몇 스레드?' 를 1초마다 - 0 이면 그 자리에 서고, 풀리면 이어 걷는다."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name) / "acct"
        _tree(cls.root)
        cls.expected = walker.walk_tree(str(cls.root), max_depth=2, workers=4)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        for name, value in (("HOLD_CHECK_SECONDS", 0.02), ("PARK_SECONDS", 0.005)):
            patcher = patch.object(walker, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_stop_parks_the_walk_and_it_resumes_where_it_was(self):
        started = time.monotonic()
        hold = lambda: 0 if time.monotonic() - started < 0.6 else loadwatch.ALL_THREADS  # noqa: E731
        outcome = walker.walk_tree(str(self.root), max_depth=2, workers=4, hold=hold)
        self.assertTrue(outcome.completed)
        self.assertGreaterEqual(time.monotonic() - started, 0.5)
        self.assertEqual(sorted(outcome.entries), sorted(self.expected.entries), "선 것 때문에 값이 바뀌지 않는다")
        self.assertEqual(outcome.file_count, self.expected.file_count)

    def test_the_folder_budget_does_not_run_while_everything_stands(self):
        started = time.monotonic()
        hold = lambda: 0 if time.monotonic() - started < 0.8 else loadwatch.ALL_THREADS  # noqa: E731
        outcome = walker.walk_tree(str(self.root), timeout_seconds=0.5, max_depth=2, workers=2, hold=hold)
        self.assertTrue(outcome.completed, "선 0.8초는 예산 0.5초에서 빠진다")
        self.assertFalse(outcome.timed_out)

    def test_only_the_allowed_threads_read(self):
        busy = {"now": 0, "most": 0}
        lock = threading.Lock()
        real = os.scandir

        class Counted:
            def __init__(self, path):
                self._inner = real(path)

            def __enter__(self):
                with lock:
                    busy["now"] += 1
                    busy["most"] = max(busy["most"], busy["now"])
                time.sleep(0.01)
                return self._inner.__enter__()

            def __exit__(self, *exc):
                with lock:
                    busy["now"] -= 1
                return self._inner.__exit__(*exc)

        with patch.object(walker.os, "scandir", Counted):
            outcome = walker.walk_tree(str(self.root), max_depth=2, workers=4, hold=lambda: 1)
        self.assertTrue(outcome.completed, "선 스레드들은 동료가 다 걸으면 나온다")
        self.assertEqual(busy["most"], 1)

    def test_giving_up_while_parked_ends_the_walk_unfinished(self):
        started = time.monotonic()
        hold = lambda: 0 if time.monotonic() - started < 0.2 else walker.HOLD_GIVE_UP  # noqa: E731
        outcome = walker.walk_tree(str(self.root), max_depth=2, workers=3, hold=hold)
        self.assertFalse(outcome.completed)
        self.assertLess(time.monotonic() - started, 5.0)


class UsageTests(unittest.TestCase):
    """세기마다 돈 시간 (`usage`) - "평일 밤 7x16 인데 너무 안 돌아" 에 기록으로 답한다."""

    start = datetime(2026, 12, 22, 13, 0, tzinfo=timezone.utc)

    def events(self, *steps, run_id="r1"):
        return [{"_at": self.start + timedelta(minutes=minute), "run_id": run_id, "top": "7x16", "kind": kind, **fields}
                for minute, kind, fields in steps]

    def test_time_at_each_level_from_the_records(self):
        events = self.events(
            (10, "hold", {"level": "7x16"}), (12, "down", {"from": "7x16", "to": "4x16"}),
            (20, "hold", {"level": "4x16"}), (22, "down", {"from": "4x16", "to": "2x16"}),
            (60, "cap", {"to": "4x16", "level": "2x16"}), (82, "up", {"from": "2x16", "to": "4x16"}))
        usage = loadguard.usage(events + self.events((5, "hold", {}), run_id="다른 실행"), "r1", self.start,
                                self.start + timedelta(minutes=100))
        minutes = {name: round(spent / 60) for name, spent in usage.seconds.items()}
        self.assertEqual(minutes, {"7x16": 10, "held": 4, "4x16": 8 + 18, "2x16": 60})
        self.assertEqual((usage.top, round(usage.full_share, 2)), ("7x16", 0.10))
        self.assertEqual((round(usage.held / 60), round(usage.lowered / 60)), (4, 86))
        self.assertEqual(usage.longest_lowered(), "2x16")

    def test_no_record_means_it_ran_as_set_all_the_way(self):
        usage = loadguard.usage([], "r1", self.start, self.start + timedelta(hours=8), top="7x16")
        self.assertEqual((usage.full_share, usage.held, usage.longest_lowered()), (1.0, 0.0, ""))

    def test_runs_add_up(self):
        total = loadguard.Usage()
        total.add(loadguard.usage([], "r1", self.start, self.start + timedelta(hours=6), top="7x16"))
        total.add(loadguard.usage(self.events((0, "hold", {})), "r1", self.start, self.start + timedelta(hours=2)))
        self.assertEqual((total.runs, total.total / 3600, total.full_share), (2, 8.0, 0.75))


class PermitTests(unittest.TestCase):
    def test_permit_says_how_many_threads_or_zero_or_give_up(self):
        throttle = nightly_scan._Throttle(1, threads=8)
        late = {"now": False}
        gate = throttle.gate("a", lambda: False, lambda: late["now"])
        self.assertEqual(gate.permit(), 8)
        throttle.set_level(1, 4)
        self.assertEqual(gate.permit(), 4)
        throttle.set_level(0, 4)
        self.assertEqual(gate.permit(), 0, "차례를 잃었다 - 그 자리에 선다")
        late["now"] = True
        self.assertEqual(gate.permit(), loadwatch.GIVE_UP)
        late["now"] = False
        throttle.set_level(1, 2)
        self.assertEqual(gate.permit(), 2)
        self.assertEqual(gate.pauses, 1)

    def test_processes_share_the_numbers(self):
        shared = nightly_scan._Throttle(4, processes=True, threads=8)
        shared.set_level(2, 4)
        allowed, turns, threads = shared.shared()
        self.assertEqual((allowed.value, list(turns), threads.value), (2, [0, 0, 0, 0], 4))


class GuardedRunTests(_ScanHarness, unittest.TestCase):
    """세 볼륨, 스레드로 - 실제 스캔에 안전장치가 서고, 걸리면 멈추고 낮춰 끝까지 간다."""

    def setUp(self):
        super().setUp()
        self.config.settings.scan_in_processes = False
        for target, name, value in ((loadwatch.VolumeGate, "POLL_SECONDS", 0.01),
                                    (loadguard, "GUARD_SECONDS", 0.01)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_with(self, meter, **kwargs):
        real = nightly_scan._process_account
        first = {"done": False}

        def spy(*args, **inner):
            if not first["done"]:
                first["done"] = True
                deadline = time.monotonic() + 10
                while meter.samples and time.monotonic() < deadline:
                    time.sleep(0.01)
                time.sleep(0.2)
            return real(*args, **inner)

        with patch.object(nightly_scan, "_new_guard_meter", return_value=meter) as made, \
                patch.object(nightly_scan, "_process_account", side_effect=spy):
            summary = self._run(**kwargs)
        self.made = made
        return summary

    def test_a_heavy_half_minute_stops_lowers_and_the_run_still_finishes(self):
        meter = _Meter([quiet()] + [heavy()] * 3 + [quiet()] * 8)
        # 되돌림은 따로 본다 - 0.01초 한 벌이면 90벌이 0.9초라, 전체 시험 부하에서 낮춘 뒤 계정을
        # 마치는 데 그보다 오래 걸리면 한 단계 되돌려 'up' 이 끼었다 (2026-12-16)
        with patch.object(loadguard, "UP_SAMPLES", 10 ** 6), \
                self.assertLogs("smvwp.loadguard", "WARNING") as logs:
            summary = self.run_with(meter, parallel_accounts=3)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(len(summary.accounts), 3)
        self.assertEqual((summary.guard_holds, summary.guard_steps_down), (1, 1))
        self.assertEqual((summary.guard_top, summary.guard_lowest), ("3x1", "2x1"))
        self.assertGreater(summary.guard_held_seconds, 0)
        text = "\n".join(logs.output)
        self.assertIn(loadguard.HOLD_PREFIX, text)
        self.assertIn(loadguard.DOWN_PREFIX + "밤 3x1 -> 2x1", text)
        events = loadguard.read_events(self.data_dir)
        self.assertEqual([event["kind"] for event in events], ["hold", "down"])
        self.assertEqual(events[0]["run_id"], summary.run_id)
        # 계정이 올라탄 마운트만 본다
        self.assertEqual(self.made.call_args[0][0],
                         [account.path for account in self.config.accounts if account.enabled])

    def test_turned_off_at_night_there_is_no_guard_but_by_day_there_always_is(self):
        self.config.settings.night_load_guard = False
        with patch.object(nightly_scan, "_new_guard_meter",
                          side_effect=AssertionError("안전장치를 세웠다")):
            summary = self._run(parallel_accounts=3)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(summary.guard_top, "")
        self.config.settings.detail_scan_weekend_through = False
        meter = _Meter()
        summary = self.run_with(meter, now=datetime(2026, 11, 30, 12, 0))   # 월요일 낮
        self.assertTrue(summary.daytime)
        self.assertTrue(summary.guard_top, "낮은 설정과 상관없이 선다")

    def test_a_guarded_night_still_gives_the_numbers_when_nothing_happened(self):
        summary = self.run_with(_Meter(), parallel_accounts=3)
        self.assertEqual((summary.guard_holds, summary.guard_steps_down), (0, 0))
        self.assertEqual((summary.guard_top, summary.guard_lowest), ("3x1", "3x1"))
        self.assertEqual(loadguard.read_events(self.data_dir), [], "한 일이 없으면 기록도 없다")


class ReportTests(unittest.TestCase):
    """보고 - 진행 보기 알약과 터미널 끝 줄."""

    def test_the_progress_view_says_stopped_waiting_or_lowered(self):
        from smvwp.gui.now_strip import guard_chips

        self.assertEqual(guard_chips({}), [])
        self.assertEqual(guard_chips({"state": "run", "level": "7x8", "top": "7x8"}), [], "처음 세기면 없다")
        board = {"state": "hold", "level": "7x8", "top": "7x8", "reason": "NFS 왕복 3.0ms (쉴 때 0.5ms)",
                 "since": "2026-12-16T01:00:00+00:00", "holds": 1, "lowest": "7x8"}
        (text, kind, tip), = guard_chips(board)
        self.assertEqual(kind, "tier_alert")
        self.assertIn("7x8", text)
        self.assertIn("NFS 왕복 3.0ms (쉴 때 0.5ms)", tip)
        self.assertEqual(guard_chips(dict(board, state="wait"))[0][1], "tier_alert")
        (text, kind, _tip), = guard_chips(dict(board, state="run", level="4x8"))
        self.assertEqual((text, kind), ("안전장치 4x8/7x8", "tier_warn"))

    def test_the_terminal_line_at_the_end_tells_the_stops_and_the_steps(self):
        import contextlib
        import io as text_io
        from types import SimpleNamespace

        import smvwp_cli

        summary = nightly_scan.RunSummary(started=True, status=nightly_scan.STATUS_COMPLETED, run_id="r1",
                                          parallel_accounts=7, daytime=True, guard_holds=2,
                                          guard_held_seconds=150.0, guard_steps_down=1, guard_lowest="4x8",
                                          guard_top="7x8")
        args = SimpleNamespace(data_dir="d", stop=False, status=False, engine=None, daytime=False, now=True,
                               wait_lock=None, full=False, parallel=None, account=[])
        out = text_io.StringIO()
        with patch.object(smvwp_cli, "_resolve_or_fail", return_value=Path("d")), \
                patch.object(smvwp_cli.config_module, "load_config", return_value=config_module.AppConfig(SETTINGS, [])), \
                patch.object(smvwp_cli, "scan_logging"), \
                patch.object(nightly_scan, "run_nightly_scan", return_value=summary), \
                contextlib.redirect_stdout(out):
            smvwp_cli.command_scan(args)
        self.assertIn("낮 방식 · 부하 안전장치 2번 멈춤 (2분 쉼) · 1번 낮춤 (7x8 -> 가장 낮게 4x8)", out.getvalue())


class DayProcessesTests(_ScanHarness, unittest.TestCase):
    """낮도 볼륨 묶음을 프로세스로 - 부하 시험이 잰 갈래(프로세스)와 같은 것을 건다."""

    def test_a_day_runs_its_volumes_in_processes(self):
        self.config.settings.scan_in_processes = True
        # 시계 · 목록을 넣으면 시험용으로 한 프로세스에 묶이니 넣지 않고 낮이라고만 한다
        with patch.object(nightly_scan, "_is_daytime", return_value=True), \
                patch.object(nightly_scan, "_scan_under_lock",
                             return_value=(nightly_scan.STATUS_COMPLETED, [], 1)) as under:
            summary = nightly_scan.run_nightly_scan(self.data_dir, self.config, bypass_window=True,
                                                    baseline_warmup_seconds=0.0)
        self.assertTrue(summary.daytime)
        self.assertTrue(under.call_args.kwargs["in_processes"],
                        "예전에는 낮이면 늘 한 프로세스의 스레드였다 (GIL - 코어 하나)")


if __name__ == "__main__":
    unittest.main()
