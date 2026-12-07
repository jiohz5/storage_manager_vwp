"""스캔 일정 - 앞으로 이레 동안 언제 세게 · 약하게 도나, crontab 줄 셋은 어떤가.

실기에서 나온 말 (2026-12-07): "크론탭 현황도 GUI 에서 볼 수 있게, 계획된 스캐닝 스케줄링도
상세 스캔에서 가시성 좋게". 예전에는 'cron: 수집·야간 스캔 모두 등록' 한 줄뿐이라 낮 줄이
빠졌는지, 밤 줄이 몇 시에 띄우는지, 주말·공휴일에 어떻게 도는지 아무 데도 안 보였다."""

import unittest
from datetime import datetime
from types import SimpleNamespace

from smvwp import config as config_module
from smvwp import cron_status, i18n, scan_plan
from tests.test_cron_status import COLLECTOR, NIGHTLY, _runner

DAYTIME = ("15 6-21 * * * nice -n 10 /py /app/smvwp_cli.py scan --daytime --data-dir /d "
           ">> /d/logs/daytime_scan_cron.log 2>&1 " + cron_status.DAYTIME_MARKER)
# 2026-12-07 은 월요일.
MONDAY_NOON = datetime(2026, 12, 7, 12, 0)


def read(*lines):
    return cron_status.read_status(_runner("\n".join(lines) + "\n"))


def settings(**changes):
    value = config_module.Settings()
    value.detail_scan_weekend_through = False
    for name, setting in changes.items():
        setattr(value, name, setting)
    return value


class CronEntryTests(unittest.TestCase):
    def test_each_line_says_its_state_schedule_and_command(self):
        status = read(COLLECTOR, "#" + NIGHTLY, DAYTIME)
        self.assertEqual(status.entry("collector").state, cron_status.ON)
        self.assertEqual(status.entry("collector").schedule, "*/15 * * * *")
        self.assertEqual(status.entry("collector").command, "smvwp_cli.py collect")
        night = status.entry("nightly")
        self.assertEqual((night.state, night.schedule), (cron_status.OFF, "0 22 * * *"))
        self.assertFalse(status.nightly, "꺼 둔 줄은 걸린 것이 아니다 (예전 그대로)")
        day = status.entry("daytime")
        self.assertEqual(day.command, "smvwp_cli.py scan --daytime", "nice · 경로 · 로그는 뺀다")

    def test_a_missing_line_and_an_unread_crontab_differ(self):
        self.assertEqual(read(COLLECTOR).entry("daytime").state, cron_status.MISSING)
        unknown = cron_status.read_status(_runner(exc=FileNotFoundError()))
        self.assertFalse(unknown.available)
        self.assertEqual(unknown.entries, {})

    def test_an_active_line_wins_over_a_commented_copy(self):
        status = read("# " + NIGHTLY, NIGHTLY)
        self.assertEqual(status.entry("nightly").state, cron_status.ON)

    def test_schedules_in_plain_words(self):
        self.assertEqual(cron_status.describe_schedule("*/15 * * * *"), "15분마다")
        self.assertEqual(cron_status.describe_schedule("0 22 * * *"), "매일 22:00")
        self.assertEqual(cron_status.describe_schedule("15 6-21 * * *"), "06~21시 매시 15분")
        self.assertEqual(cron_status.describe_schedule("0 22 * * 1-5"), "0 22 * * 1-5")
        self.assertEqual(cron_status.first_fire("15 6-21 * * *"), (6, 15))
        self.assertEqual(cron_status.first_fire("0 22 * * *"), (22, 0))
        self.assertIsNone(cron_status.first_fire("*/15 * * * *"))

    def test_the_setup_script_lines_read_back(self):
        """`setup_cron.csh` 가 거는 꼴 그대로 (`cron_setup`, 2026-12-08 부터 파이썬이 만든다) -
        일정이 바뀌면 화면 말도 맞는지."""

        from smvwp import cron_setup

        lines = cron_setup.desired_lines("/py", "/app", "/data", prefix="nice -n 10 ")
        status = read(*lines.values())
        self.assertEqual(status.entry("collector").schedule, "*/15 * * * *")
        self.assertEqual(cron_status.first_fire(status.entry("daytime").schedule), (6, 15))
        self.assertEqual(cron_status.first_fire(status.entry("nightly").schedule), (22, 0))


class WeekTests(unittest.TestCase):
    cron = staticmethod(lambda: read(COLLECTOR, NIGHTLY, DAYTIME))

    def test_a_weekday_has_the_night_at_both_ends_and_the_gentle_day_between(self):
        week = scan_plan.plan_week(MONDAY_NOON, settings(), self.cron())
        self.assertEqual(len(week), 7)
        self.assertTrue(week[0].today)
        self.assertEqual(week[0].spans, [(0.0, 6.0, scan_plan.NIGHT), (6.25, 22.0, scan_plan.DAY),
                                         (22.0, 24.0, scan_plan.NIGHT)])

    def test_weekend_through_and_holidays_run_all_day(self):
        week = scan_plan.plan_week(MONDAY_NOON, settings(detail_scan_weekend_through=True,
                                                         detail_scan_holidays=["2026-12-09"]),
                                   self.cron())
        wednesday, saturday, sunday = week[2], week[5], week[6]
        for day in (wednesday, saturday, sunday):
            with self.subTest(day=day.day):
                self.assertTrue(day.off)
                self.assertEqual(day.spans, [(0.0, 24.0, scan_plan.NIGHT)])
        self.assertEqual(week[4].spans[-1], (22.0, 24.0, scan_plan.NIGHT), "금요일 밤부터")
        self.assertEqual(week[3].spans[-1], (22.0, 24.0, scan_plan.NIGHT), "공휴일 전날 밤부터")

    def test_no_daytime_without_its_cron_line_or_with_the_setting_off(self):
        for cron, chosen in ((read(COLLECTOR, NIGHTLY), settings()),
                             (self.cron(), settings(daytime_scan=False))):
            week = scan_plan.plan_week(MONDAY_NOON, chosen, cron)
            self.assertNotIn(scan_plan.DAY, week[0].kinds())

    def test_a_night_nothing_starts_is_marked(self):
        week = scan_plan.plan_week(MONDAY_NOON, settings(), read(COLLECTOR))
        self.assertEqual(set(week[0].kinds()), {scan_plan.NIGHT_MISSING})
        by_window = scan_plan.plan_week(MONDAY_NOON, settings(gui_auto_nightly_scan=True),
                                        read(COLLECTOR))
        self.assertIn(scan_plan.NIGHT, by_window[0].kinds())

    def test_an_unread_crontab_draws_the_settings(self):
        week = scan_plan.plan_week(MONDAY_NOON, settings(), None)
        self.assertEqual(week[0].kinds(), [scan_plan.NIGHT, scan_plan.DAY, scan_plan.NIGHT])

    def test_next_night_and_the_open_window(self):
        caption, value = scan_plan.change_text(MONDAY_NOON, settings())
        self.assertEqual((caption, value), ("다음 밤 스캔", "오늘 22:00 · 10시간 뒤"))
        caption, value = scan_plan.change_text(datetime(2026, 12, 7, 23, 30), settings())
        self.assertEqual((caption, value), ("밤 스캔 시간", "내일 06:00 까지 · 6시간 30분 남음"))
        _caption, value = scan_plan.change_text(
            datetime(2026, 12, 12, 10, 0), settings(detail_scan_weekend_through=True))
        self.assertIn("12/14(월) 06:00 까지 · 44시간 남음", value)
        self.assertEqual(scan_plan.left_text(3 * 86400), "3일")


class ChipTests(unittest.TestCase):
    def chips(self, cron, chosen=None):
        return {key: (text, kind) for key, text, kind, _tip
                in scan_plan.cron_chips(cron, chosen or settings())}

    def test_three_lines_in_plain_words(self):
        chips = self.chips(read(COLLECTOR, NIGHTLY, DAYTIME))
        self.assertEqual(chips, {"collector": ("수집 15분마다", "done"),
                                 "nightly": ("밤 매일 22:00", "done"),
                                 "daytime": ("낮 06~21시 매시 15분", "done")})

    def test_missing_and_commented_out_lines_stand_out(self):
        chips = self.chips(read(COLLECTOR, "#" + DAYTIME))
        self.assertEqual(chips["nightly"], ("밤 없음", "tier_alert"))
        self.assertEqual(chips["daytime"], ("낮 꺼 둠", "tier_warn"))
        self.assertEqual(self.chips(read(COLLECTOR), settings(gui_auto_nightly_scan=True))["nightly"],
                         ("밤 창이 띄움", "soft"))

    def test_a_night_line_that_misses_the_window(self):
        late = self.chips(read(COLLECTOR, NIGHTLY.replace("0 22 ", "0 23 ", 1), DAYTIME))
        self.assertEqual(late["nightly"], ("밤 매일 23:00 · 창 22시", "tier_warn"))
        early = self.chips(read(COLLECTOR, NIGHTLY.replace("0 22 ", "0 21 ", 1), DAYTIME))
        self.assertEqual(early["nightly"][1], "tier_alert", "창 밖이면 시작하자마자 끝난다")

    def test_an_unread_crontab_is_one_soft_chip(self):
        unknown = cron_status.read_status(_runner(exc=FileNotFoundError()))
        self.assertEqual(list(self.chips(unknown).values()), [("cron 모름", "soft")])
        self.assertEqual(scan_plan.cron_chips(None, settings()), [])

    def test_the_crontab_lines_for_the_tip(self):
        text = scan_plan.crontab_text(read(COLLECTOR, "#" + NIGHTLY))
        self.assertIn("*/15 * * * *  smvwp_cli.py collect  (걸림)", text)
        self.assertIn("0 22 * * *  smvwp_cli.py scan  (꺼 둠 - 주석)", text)
        self.assertIn("낮  (없음)", text)

    def test_every_key_exists_in_both_languages(self):
        import re
        from pathlib import Path

        source = (Path(scan_plan.__file__).read_text(encoding="utf-8")
                  + Path(cron_status.__file__).read_text(encoding="utf-8"))
        keys = set(re.findall(r'i18n\.t\("((?:plan|cron)\.[\w.]+)"', source))
        keys |= {f"plan.kind.{kind}" for kind in scan_plan.KINDS}
        keys |= {f"plan.cron.{key}" for key in scan_plan.CHIP_KEYS}
        keys |= {f"plan.state.{state}" for state in (cron_status.ON, cron_status.OFF,
                                                    cron_status.MISSING)}
        keys |= {"plan.cron.late_tip", "plan.cron.outside_tip"}
        try:
            for language in ("ko", "en"):
                i18n.set_language(language)
                for key in sorted(keys):
                    with self.subTest(language=language, key=key):
                        self.assertNotEqual(i18n.t(key), key)
        finally:
            i18n.set_language("ko")


class ParallelTextTests(unittest.TestCase):
    def test_night_and_day_strength(self):
        chosen = SimpleNamespace(nightly_parallel_accounts=8, weekend_parallel_accounts=8,
                                 checkpoint_workers=8, daytime_parallel_volumes=1,
                                 daytime_walk_workers=2)
        self.assertEqual(scan_plan.parallel_text(chosen, True), "볼륨 8 × 8스레드")
        self.assertEqual(scan_plan.parallel_text(chosen, False), "볼륨 1 × 2스레드")
        chosen.weekend_parallel_accounts = 12
        self.assertEqual(scan_plan.parallel_text(chosen, True), "볼륨 8 × 8스레드 (주말 볼륨 12)")


if __name__ == "__main__":
    unittest.main()
