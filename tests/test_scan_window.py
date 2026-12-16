import unittest
from datetime import datetime

from smvwp import config as config_module
from smvwp import nightly_scan, scan_window


class IsWithinWindowTests(unittest.TestCase):
    def test_before_midnight_inside_window(self):
        now = datetime(2026, 7, 31, 23, 0)
        self.assertTrue(scan_window.is_within_window(now))

    def test_after_midnight_inside_window(self):
        now = datetime(2026, 8, 1, 3, 0)
        self.assertTrue(scan_window.is_within_window(now))

    def test_exactly_at_start_hour_is_inside(self):
        now = datetime(2026, 7, 31, 22, 0)
        self.assertTrue(scan_window.is_within_window(now))

    def test_exactly_at_end_hour_is_outside(self):
        now = datetime(2026, 8, 1, 6, 0)
        self.assertFalse(scan_window.is_within_window(now))

    def test_daytime_outside_window(self):
        now = datetime(2026, 7, 31, 14, 30)
        self.assertFalse(scan_window.is_within_window(now))

    def test_custom_non_wrapping_window(self):
        now = datetime(2026, 7, 31, 10, 0)
        self.assertTrue(scan_window.is_within_window(now, start_hour=9, end_hour=17))
        self.assertFalse(scan_window.is_within_window(now, start_hour=18, end_hour=20))


class NextWindowEndTests(unittest.TestCase):
    def test_before_midnight_end_is_tomorrow(self):
        now = datetime(2026, 7, 31, 23, 0)
        end = scan_window.next_window_end(now)
        self.assertEqual(end, datetime(2026, 8, 1, 6, 0))

    def test_after_midnight_end_is_today(self):
        now = datetime(2026, 8, 1, 3, 0)
        end = scan_window.next_window_end(now)
        self.assertEqual(end, datetime(2026, 8, 1, 6, 0))

    def test_seconds_remaining_never_negative(self):
        # 정각 종료 시각 자체는 "다음 창"의 종료 시각(내일)까지 남은 시간을
        # 뜻하므로 0이 아니다 - 여기서는 음수가 절대 나오지 않는다는 것만
        # 확인한다 (창 안/밖 어디서든).
        for hour in range(24):
            now = datetime(2026, 8, 1, hour, 0)
            self.assertGreaterEqual(scan_window.seconds_remaining(now), 0.0)

    def test_seconds_remaining_positive_within_window(self):
        now = datetime(2026, 8, 1, 5, 30)
        remaining = scan_window.seconds_remaining(now)
        self.assertAlmostEqual(remaining, 1800, delta=1)


class DescribeTests(unittest.TestCase):
    def test_describe_mentions_window_state(self):
        inside = scan_window.describe(datetime(2026, 7, 31, 23, 0))
        outside = scan_window.describe(datetime(2026, 7, 31, 14, 0))
        self.assertIn("열림", inside)
        self.assertIn("분", inside)
        self.assertIn("아님", outside)

    def test_a_long_weekend_window_is_told_in_hours(self):
        """주말 덩어리는 이틀 넘게 열린다 - '약 1258분' 대신 '약 21시간'."""

        text = scan_window.describe(datetime(2026, 11, 29, 9, 0), weekend=True)
        self.assertIn("21시간", text)


class WeekendNightTests(unittest.TestCase):
    """주말 밤 판정 - 날짜가 아니라 **끝나는 아침**으로 정한다.

    야간 스캔은 자정을 넘어가므로 "오늘이 주말인가"는 틀린 질문이다. 스캔이
    만든 부하는 밤새 쌓였다가 그 아침에 출근하는 사람에게 청구된다.
    """

    # 2026-08-20(목) ~ 08-24(월)
    THURSDAY, FRIDAY, SATURDAY, SUNDAY, MONDAY = 20, 21, 22, 23, 24

    def _ends_on_weekend(self, day, hour):
        return scan_window.ends_on_weekend(datetime(2026, 8, day, hour, 0))

    def test_friday_night_counts_as_weekend(self):
        """금요일 22:00 -> 토요일 06:00. 토요일 아침은 한산하다."""

        self.assertTrue(self._ends_on_weekend(self.FRIDAY, 22))
        self.assertTrue(self._ends_on_weekend(self.FRIDAY, 23))

    def test_saturday_after_midnight_is_still_the_friday_night(self):
        """토요일 02:00은 금요일 밤의 뒷부분이고, 여전히 토요일 아침에 끝난다."""

        self.assertTrue(self._ends_on_weekend(self.SATURDAY, 2))

    def test_saturday_night_counts_as_weekend(self):
        """토요일 22:00 -> 일요일 06:00."""

        self.assertTrue(self._ends_on_weekend(self.SATURDAY, 22))
        self.assertTrue(self._ends_on_weekend(self.SUNDAY, 3))

    def test_sunday_night_is_a_weekday_night(self):
        """일요일 22:00 -> 월요일 06:00. 월요일 아침엔 전원이 출근한다.

        이것이 이 판정의 존재 이유다 - '오늘이 주말인가'로 하면 가장 붐비는
        월요일 아침 직전에 가장 세게 돌게 된다."""

        self.assertFalse(self._ends_on_weekend(self.SUNDAY, 22))
        self.assertFalse(self._ends_on_weekend(self.MONDAY, 3))

    def test_thursday_night_is_a_weekday_night(self):
        self.assertFalse(self._ends_on_weekend(self.THURSDAY, 23))
        self.assertFalse(self._ends_on_weekend(self.FRIDAY, 3))

    def test_matches_the_actual_stop_time(self):
        """판정 기준은 스캔이 실제로 멈추는 시각과 언제나 같아야 한다."""

        for day in range(17, 25):
            for hour in (22, 23, 0, 3, 5):
                now = datetime(2026, 8, day, hour, 0)
                with self.subTest(day=day, hour=hour):
                    self.assertEqual(
                        scan_window.ends_on_weekend(now),
                        scan_window.next_window_end(now).weekday() in (5, 6),
                    )


class WeekendThroughTests(unittest.TestCase):
    """주말에는 금요일 22시부터 월요일 06시까지 쭉 돈다 - 한 덩어리의 '밤'.

    2026-11-27 이 금요일이다."""

    FRI_NIGHT = datetime(2026, 11, 27, 23, 0)
    SAT_DAY = datetime(2026, 11, 28, 14, 0)
    SUN_DAY = datetime(2026, 11, 29, 15, 0)
    MON_EARLY = datetime(2026, 11, 30, 3, 0)
    MON_END = datetime(2026, 11, 30, 6, 0)

    def test_the_weekend_daytime_is_inside(self):
        for moment in (self.SAT_DAY, self.SUN_DAY):
            self.assertTrue(scan_window.is_within_window(moment, weekend=True))
            self.assertFalse(scan_window.is_within_window(moment))
        self.assertFalse(scan_window.is_within_window(self.MON_END, weekend=True))
        self.assertFalse(scan_window.is_within_window(datetime(2026, 11, 27, 21, 0), weekend=True))
        self.assertFalse(scan_window.is_within_window(datetime(2026, 11, 25, 14, 0), weekend=True))

    def test_it_is_one_night_with_one_name(self):
        """같은 밤으로 봐야 한 주말에 같은 계정을 두 번 재지 않는다 (지난 비교가 '몇 시간 전' 이 된다)."""

        keys = {scan_window.night_key(moment, weekend=True)
                for moment in (self.FRI_NIGHT, self.SAT_DAY, self.SUN_DAY, self.MON_EARLY)}
        self.assertEqual(keys, {"2026-11-30"})

    def test_it_ends_on_monday_morning_and_opened_on_friday(self):
        end = scan_window.next_window_end(self.FRI_NIGHT, weekend=True)
        self.assertEqual(end, self.MON_END)
        self.assertEqual(scan_window.next_window_end(self.FRI_NIGHT), datetime(2026, 11, 28, 6, 0))
        self.assertEqual(scan_window.window_opened_at(self.SUN_DAY, weekend=True),
                         datetime(2026, 11, 27, 22, 0))
        self.assertEqual(scan_window.seconds_remaining(self.SUN_DAY, weekend=True),
                         (self.MON_END - self.SUN_DAY).total_seconds())

    def test_weekdays_are_unchanged(self):
        wednesday = datetime(2026, 11, 25, 23, 0)
        self.assertEqual(scan_window.next_window_end(wednesday, weekend=True), datetime(2026, 11, 26, 6, 0))
        self.assertEqual(scan_window.night_key(wednesday, weekend=True), "2026-11-26")

    def test_the_last_night_still_counts_as_a_weekday_night(self):
        """일요일 밤은 월요일 아침에 사람이 앉는다 - 그 몫은 평일 밤처럼."""

        self.assertTrue(scan_window.ends_on_weekend(self.SAT_DAY, weekend=True))
        self.assertFalse(scan_window.ends_on_weekend(datetime(2026, 11, 29, 23, 0), weekend=True))

    def test_the_scan_stops_on_monday_not_saturday(self):
        settings = config_module.Settings()
        self.assertTrue(settings.detail_scan_weekend_through)
        stop = nightly_scan._deadline(settings, self.FRI_NIGHT, False, lambda: self.SUN_DAY)
        self.assertFalse(stop())
        stop = nightly_scan._deadline(settings, self.FRI_NIGHT, False, lambda: self.MON_END)
        self.assertTrue(stop())
        settings.detail_scan_weekend_through = False
        stop = nightly_scan._deadline(settings, self.FRI_NIGHT, False, lambda: self.SAT_DAY)
        self.assertTrue(stop())

    def test_a_run_may_start_on_saturday_afternoon(self):
        settings = config_module.Settings()
        self.assertTrue(scan_window.is_within_window(
            self.SAT_DAY, settings.detail_scan_window_start_hour,
            settings.detail_scan_window_end_hour, weekend=settings.detail_scan_weekend_through))


class WeekendScheduleTests(unittest.TestCase):
    def test_the_schedule_sees_one_long_weekend_window(self):
        from smvwp import scan_overview

        upcoming = scan_overview.windows(datetime(2026, 11, 28, 14, 0), 22, 6, weekend=True)
        self.assertEqual(next(upcoming), (datetime(2026, 11, 28, 14, 0), datetime(2026, 11, 30, 6, 0)))
        self.assertEqual(next(upcoming), (datetime(2026, 11, 30, 22, 0), datetime(2026, 12, 1, 6, 0)))
        plain = scan_overview.windows(datetime(2026, 11, 28, 14, 0), 22, 6)
        self.assertEqual(next(plain), (datetime(2026, 11, 28, 22, 0), datetime(2026, 11, 29, 6, 0)))

    def test_the_window_opens_itself_on_saturday(self):
        from smvwp import auto_scan

        settings = config_module.Settings()
        settings.gui_auto_nightly_scan = True
        saturday = datetime(2026, 11, 28, 14, 0)
        self.assertTrue(auto_scan.should_start(saturday, settings, False, None))
        self.assertFalse(auto_scan.should_start(saturday, settings, False, "2026-11-30"),
                         "금요일 밤에 시작한 주말이면 다시 시작하지 않는다")


class ParallelResolutionTests(unittest.TestCase):
    """설정값 두 개(평일/주말) 중 어느 것을 쓸지."""

    def setUp(self):
        self.settings = config_module.Settings()
        self.settings.nightly_parallel_accounts = 1
        self.settings.weekend_parallel_accounts = 4

    def test_weekday_night_uses_the_weekday_value(self):
        value, weekend = nightly_scan.resolve_parallel_accounts(
            datetime(2026, 8, 24, 23, 0), self.settings  # 월요일 밤
        )
        self.assertEqual((value, weekend), (1, False))

    def test_weekend_night_uses_the_weekend_value(self):
        value, weekend = nightly_scan.resolve_parallel_accounts(
            datetime(2026, 8, 21, 23, 0), self.settings  # 금요일 밤
        )
        self.assertEqual((value, weekend), (4, True))

    def test_daytime_runs_stay_conservative_when_the_weekend_is_not_scanned_through(self):
        """주말 이어 돌기를 끈 토요일 낮에 손으로 돌리는 것은 진단 경로다.

        그 시간에 자리에 있는 사람은 지금 일하고 있는 사람이므로, 주말이라고
        세게 돌면 안 된다. 필요하면 --parallel로 의도를 밝히면 된다."""

        self.settings.detail_scan_weekend_through = False
        value, weekend = nightly_scan.resolve_parallel_accounts(
            datetime(2026, 8, 22, 14, 0), self.settings  # 토요일 오후
        )
        self.assertEqual((value, weekend), (1, False))

    def test_a_weekend_scanned_through_is_weekend_day_and_night(self):
        """2026-12-16 사용자 "주말은 밤낮없이 주말로". 예전에는 22~06시만 봐서 토요일 오후에 이어 도는 스캔이
        평일 밤 값이었다. 일요일 밤도 주말, 월요일 0~6시만 평일 밤."""

        for moment in (datetime(2026, 8, 22, 14, 0), datetime(2026, 8, 23, 10, 0), datetime(2026, 8, 23, 23, 0)):
            self.assertEqual(nightly_scan.resolve_parallel_accounts(moment, self.settings), (4, True), moment)
        self.assertEqual(nightly_scan.resolve_parallel_accounts(datetime(2026, 8, 24, 1, 0), self.settings),
                         (1, False))


if __name__ == "__main__":
    unittest.main()
