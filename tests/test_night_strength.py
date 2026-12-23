"""설정한 세기로 밤을 도나 - 부하 시험 숫자로 하룻밤 · 연휴를 흉내 낸다 (2026-12-24).

사용자 "마지막 완료일이 전부 다 오래되었음 · 스캐닝 방식을 바꾼 게 멈춤에서 대응을 못 하는 건가 · 평일 밤 7x16 인데 너무
안 돌아". 판 .16.1 ~ .23.3 의 안전장치에 실기 부하 시험의 숫자를 그대로 먹이면 7x16 이 몇 분 만에 1x16 ~ 1x8 로
내려가 설정한 세기의 18 ~ 22% 로 돌았다 - 안전장치 자신의 시험은 모두 통과하는데도. 그래서 상태 하나하나가 아니라
밤 전체를 본다.

실기에서 잰 것은 부하 시험의 숫자까지다. 그 숫자로 밤이 이렇게 흘렀다는 것은 흉내이고, 실제 밤은 현황의 '세기마다 돈
시간' (`loadguard.usage`) 이 말한다."""

import logging
import random
import unittest

from smvwp import config as config_module
from smvwp import loadguard

SETTINGS = config_module.Settings()

# 세기 -> (왕복 ms, 초당 천 항목). 부하 시험 기록 (NEXT.md) 의 값, 재지 않은 칸은 사이값.
T1211 = (0.6, {(7, 16): (6.5, 104), (4, 16): (2.7, 83.5), (2, 16): (1.7, 45), (1, 16): (1.2, 23), (1, 8): (1.0, 13.9),
               (1, 4): (.9, 7.5), (1, 2): (.8, 4), (1, 1): (.7, 2)})
T1210 = (0.3, {(7, 16): (10, 69.3), (4, 16): (5.3, 59), (2, 16): (2.5, 33.3), (1, 16): (1.4, 23.1), (1, 8): (.9, 12.5),
               (1, 4): (.6, 7), (1, 2): (.5, 4), (1, 1): (.4, 2)})
T1214 = (0.6, {(7, 16): (1.3, 134), (4, 16): (1.1, 85), (2, 16): (.9, 45), (1, 16): (.8, 23), (1, 8): (.7, 13.9),
               (1, 4): (.7, 7.5), (1, 2): (.6, 4), (1, 1): (.6, 2)})
# 파일서버가 힘든 날 - 건 세기로는 문턱(20ms)을 훌쩍 넘고, 한 단계 낮추면 견딜 만하다
HARD = (1.0, {(7, 16): (35, 60), (4, 16): (12, 55), (2, 16): (5, 33), (1, 16): (3, 20), (1, 8): (2, 12),
              (1, 4): (1.6, 7), (1, 2): (1.3, 4), (1, 1): (1.1, 2)})


class _Clock:
    now = 0.0

    def __call__(self):
        return self.now


class Night:
    """10초마다 한 벌 - 남의 일(`others`)은 시각(초)을 받아 `{값: 수}` 로 얹는다."""

    def __init__(self, model, others=None, spikes=0.0, mode="night", daytime=False, day_hours=None, seed=1):
        self.base, self.table = model
        self.others = others or (lambda now: {})
        self.spikes = spikes
        self.random = random.Random(seed)
        self.clock = _Clock()
        self.waiting = 0       # 남의 배치가 D 대기로 남은 벌
        self.done = 0.0
        self.at = {}
        self.guard = loadguard.LoadGuard(7, 16, SETTINGS, mode=mode, daytime=daytime, clock=self.clock,
                                         day_hours=(lambda: day_hours(self.clock.now)) if day_hours else None)
        self.guard.set_reference([self.sample(None)], "start")

    def sample(self, level):
        """`level` 이 None 이면 우리가 선 동안."""

        if self.waiting:
            self.waiting -= 1
        elif self.random.random() < self.spikes:
            self.waiting = self.random.randint(2, 12)
        extra = self.others(self.clock.now)
        ours = 0.0 if level is None else (self.rtt(level) - self.base) * extra.get("scale", 1)
        return {"rtt": (self.base + ours + extra.get("rtt", 0.0)) * self.random.uniform(.85, 1.15),
                "rtt_ops": 200 if level is None else 50000, "queue": .05, "queue_ops": 5000,
                "blocked_others": extra.get("blocked", 0) + (self.random.randint(1, 2) if self.waiting else 0),
                "memory": extra.get("memory", 40), "others": extra.get("cpu", 10),
                "ours": 0 if level is None else 600, "cpu_count": 32}

    def rtt(self, level):
        return self.table.get(level, (self.base, 1.0))[0]

    def run(self, hours):
        for _ in range(int(hours * 360)):
            self.clock.now += loadguard.GUARD_SECONDS
            held = self.guard.state != loadguard.STATE_RUN
            level = None if held else self.guard.level
            name = loadguard.HELD if held else loadguard.label(level)
            self.at[name] = self.at.get(name, 0.0) + loadguard.GUARD_SECONDS / 3600
            if not held:
                self.done += self.table.get(level, (0, 1.0))[1] * loadguard.GUARD_SECONDS
            self.guard.observe(self.sample(level))
        self.hours = hours
        return self

    @property
    def share(self):
        """건 세기로 내내 돌았을 때의 몇 %."""

        return 100 * self.done / (self.table[(7, 16)][1] * self.hours * 3600)


class NightStrengthTests(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def test_a_normal_night_and_a_long_weekend_run_as_set(self):
        """실기 부하 시험 셋 x 남의 잔 일 (없음 · 가끔 · 자주) x 평일 밤 · 연휴 80시간. 판 .23.3 은 18 ~ 22% 였다."""

        for name, model in (("T1211.2", T1211), ("T1210.5", T1210), ("T1214.2", T1214)):
            for spikes in (0.0, 0.01, 0.03):
                for hours, mode in ((8, "night"), (80, "weekend")):
                    with self.subTest(model=name, spikes=spikes, mode=mode):
                        night = Night(model, spikes=spikes, mode=mode).run(hours)
                        self.assertGreater(night.share, 95.0, night.at)

    def test_a_filer_that_cannot_take_it_settles_one_step_lower(self):
        """정말 과한 날에는 듣는다 - 문턱을 넘긴 채로 밤을 보내지 않고, 한 단계 아래에서 대부분을 돈다."""

        night = Night(HARD).run(8)
        self.assertGreater(night.guard.holds, 1)
        self.assertGreater(night.at["4x16"], 6.0, night.at)
        self.assertLess(night.at["7x16"], 1.0, "넘긴 채로는 30초씩만")
        self.assertLess(night.at[loadguard.HELD], 1.0)

    def test_after_the_bad_hour_the_long_weekend_goes_back_to_full(self):
        """첫 두 시간만 파일서버가 힘들다 (우리가 올리는 왕복이 다섯 배) - 그 두 시간이 80시간을 묶지 않는다. 판 .23.3
        은 두 번 낮춘 세기로는 실행이 끝날 때까지 돌아가지 않았다."""

        night = Night(T1211, others=lambda now: {"scale": 5} if now < 7200 else {}, mode="weekend").run(80)
        self.assertGreater(night.guard.steps_down, 1)
        self.assertEqual(night.guard.level, (7, 16))
        self.assertGreater(night.share, 95.0, night.at)

    def test_others_heavy_batch_at_night_does_not_stop_us(self):
        """남의 배치가 두 시간 왕복을 25ms 로 올렸다 - 우리가 서도 그대로니 우리 탓이 아니다."""

        batch = lambda now: {"rtt": 25.0, "blocked": 6} if 7200 <= now < 14400 else {}  # noqa: E731
        night = Night(T1211, others=batch).run(8)
        self.assertGreater(night.share, 90.0, night.at)

    def test_people_at_work_on_a_holiday_get_the_machine_and_the_rest_runs_as_set(self):
        """연휴 80시간 - 사흘 낮 09 ~ 18시에 출근한 사람들의 CPU 75%. 그동안 약하게, 나머지는 그대로."""

        hour = lambda now: (22 + now / 3600) % 24  # noqa: E731
        at_work = lambda now: {"cpu": 75} if 9 <= hour(now) < 18 else {}  # noqa: E731
        night = Night(T1211, others=at_work, mode="weekend", day_hours=lambda now: 6 <= hour(now) < 22).run(80)
        weak, held = night.at["1x8"], night.at.get(loadguard.HELD, 0.0)
        self.assertAlmostEqual(weak, 27.0, delta=1.0, msg="사흘 x 9시간")
        self.assertLess(held, 0.5, "서서 기다리지 않는다 - 판 .23.3 은 이 27시간을 통째로 섰다")
        self.assertGreater(night.at["7x16"], 50.0)

    def test_full_memory_that_is_not_ours_costs_an_hour_not_the_night(self):
        full = lambda now: {"memory": 93} if now >= 1800 else {}  # noqa: E731
        night = Night(T1211, others=full).run(8)
        self.assertGreater(night.share, 75.0, night.at)

    def test_a_busy_weekday_still_gets_a_little_done(self):
        """평일 낮 실행 - 남이 온종일 왕복을 25ms 로 올려 두면 10분 기다린 뒤 1x2 로 이어 간다."""

        day = Night(T1211, others=lambda now: {"rtt": 25.0} if now >= 600 else {}, mode="day", daytime=True).run(9)
        self.assertGreater(day.at.get("1x2", 0.0), 8.0, day.at)
        self.assertLess(day.at[loadguard.HELD], 0.6)


if __name__ == "__main__":
    unittest.main()
