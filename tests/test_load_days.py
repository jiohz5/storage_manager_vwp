"""서버 부하를 날짜마다 따로 - 하루 한 줄, 시간마다 막대 (우리 스캔 · 다른 작업).

2026-12-30 사용자 "최근 며칠을 고르면 시간대만 한 번 나옴 그리고 차라리 선이나 막대로 보여줘야 알 듯 /
날짜 단위로 일 단위로 각각 보여야 맞고". 창은 7일을 골라도 7일을 섞은 시간대 표 하나만 보였다 - 어제 14시가 바빴는지,
어느 밤에 우리가 얼마나 썼는지 볼 수 없었다.

막대는 그 한 시간 전체의 평균이다. 스캔은 1분마다, 수집기는 15분마다 표본을 뜨므로 표본 수로 평균하면 24분 돈 스캔이
한 시간 내내 돈 것처럼 나온다 - 시간으로 섞는다."""

import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import config as config_module
from smvwp import i18n, loadreport, scan_store
from smvwp.scan_store import server_days
from tests.test_our_cpu import KST, night
from tests.test_server_samples import sample

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover - PyQt5 없는 환경
    HAVE_QT = False


class _Store(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.conn = scan_store.connect(self.data_dir)
        self.addCleanup(self.conn.close)
        self.now = datetime(2026, 12, 31, 10, 30, tzinfo=KST)

    def days(self, days=7):
        since = loadreport.range_start(days, now=self.now, tz=KST)
        return server_days.profile(self.conn, since, now=self.now, tz=KST).days


class DaysTests(_Store):
    """표본에서 날짜 × 시간으로."""

    def setUp(self):
        super().setUp()
        night(self.conn, old=False)        # 12-29 22:00 ~ 12-30 01:24 스캔, 수집기는 12-29 12시 ~ 12-30 06시

    def test_every_date_stands_on_its_own(self):
        days = {item.day: item for item in self.days()}
        self.assertEqual(sorted(days), [date(2026, 12, 29), date(2026, 12, 30), date(2026, 12, 31)])
        self.assertEqual(sorted(days[date(2026, 12, 29)].hours), list(range(12, 24)))
        self.assertEqual(sorted(days[date(2026, 12, 30)].hours), list(range(0, 6)))
        self.assertEqual(days[date(2026, 12, 31)].hours, {}, "표본 없는 오늘도 줄은 있다")

    def test_an_hour_the_scan_filled(self):
        ours, others = {item.day: item for item in self.days()}[date(2026, 12, 29)].hours[23].cpu()
        self.assertAlmostEqual(ours, 30.0, places=0)
        self.assertAlmostEqual(others, 8.0, places=0)

    def test_an_hour_the_scan_left_early_is_mixed_by_time(self):
        """01:24 에 끝난 스캔 - 표본 수로 섞으면 24벌 대 2벌이라 '한 시간의 92%' 로 나온다. 24분은 40% 다."""

        hour = {item.day: item for item in self.days()}[date(2026, 12, 30)].hours[1]
        self.assertAlmostEqual(hour.share, 0.4)
        ours, others = hour.cpu()
        self.assertAlmostEqual(ours, 12.0, places=0)       # 30% x 0.4
        self.assertAlmostEqual(others, 8.0, places=0)

    def test_an_hour_without_a_scan(self):
        hour = {item.day: item for item in self.days()}[date(2026, 12, 30)].hours[4]
        self.assertEqual(hour.share, 0.0)
        ours, others = hour.cpu()
        self.assertEqual(ours, 0.0)
        self.assertAlmostEqual(others, 8.0, places=1)

    def test_how_long_the_scan_ran_that_day(self):
        days = {item.day: item for item in self.days()}
        self.assertAlmostEqual(days[date(2026, 12, 29)].scan_seconds / 3600, 2.0, places=1)
        self.assertAlmostEqual(days[date(2026, 12, 30)].scan_seconds / 3600, 1.4, places=1)
        self.assertEqual(days[date(2026, 12, 31)].scan_seconds, 0.0)

    def test_the_rolled_days_say_the_same(self):
        def values(days):
            return [(item.day, hour, *(round(value, 6) for value in load.cpu()), round(load.share, 6))
                    for item in days for hour, load in sorted(item.hours.items())]

        before = values(self.days())
        self.assertGreater(server_days.roll_days(self.conn, now=self.now), 0)
        self.assertEqual(values(self.days()), before)

    def test_the_hour_now_counts_only_what_has_passed(self):
        """지금이 10:30 이고 10시부터 스캔이 돌면 30분 내내 돈 것이다 - 한 시간의 반이 아니다."""

        for minute in range(0, 30):
            item = sample(sampled_at=(self.now.replace(minute=minute)).astimezone(timezone.utc).isoformat(),
                          busy=12.0, ours_cpu=128.0)
            item.interval_seconds = 60.0
            scan_store.save_server_sample(self.conn, item, source=scan_store.SOURCE_SCAN, run_id="day", commit=False)
        before = sample(sampled_at=self.now.replace(minute=0).astimezone(timezone.utc).isoformat(), busy=9.0)
        before.scan_process_count = 0
        scan_store.save_server_sample(self.conn, before, source=scan_store.SOURCE_COLLECTOR, commit=False)
        self.conn.commit()
        self.assertAlmostEqual(self.days()[-1].hours[10].share, 1.0)

    def test_an_idle_day_between_is_still_there(self):
        late = sample(sampled_at=datetime(2026, 12, 26, 9, 0, tzinfo=KST).astimezone(timezone.utc).isoformat())
        late.scan_process_count = 0
        scan_store.save_server_sample(self.conn, late, source=scan_store.SOURCE_COLLECTOR)
        self.assertEqual([item.day.day for item in self.days()], [26, 27, 28, 29, 30, 31])


class HourAverageTests(_Store):
    """'시간대별' 의 기간 평균 - 날마다 같은 무게.

    표본 수로 평균하면 스캔이 1분마다 뜬 조용한 토요일 한 시간(60벌)이 15분마다 뜬 바쁜 평일 한 시간(4벌)을 열다섯 배로
    눌러, 평일 14시의 20% 가 5% 로 보였다."""

    def setUp(self):
        super().setUp()
        for minute in range(0, 60, 15):                       # 평일 (12-24 목) 14시 - 남이 20%
            item = sample(sampled_at=self.at(24, minute), busy=20.0, ours_cpu=0.0)
            item.scan_process_count = 0
            scan_store.save_server_sample(self.conn, item, source=scan_store.SOURCE_COLLECTOR, commit=False)
        for minute in range(60):                              # 토요일 (12-26) 14시 - 우리 30%, 남은 4%
            item = sample(sampled_at=self.at(26, minute), busy=34.0, ours_cpu=960.0)
            item.interval_seconds = 60.0
            scan_store.save_server_sample(self.conn, item, source=scan_store.SOURCE_SCAN, run_id="w", commit=False)
        self.conn.commit()
        self.since = loadreport.range_start(9, now=self.now, tz=KST)

    @staticmethod
    def at(day, minute):
        return datetime(2026, 12, day, 14, minute, tzinfo=KST).astimezone(timezone.utc).isoformat()

    def profile(self):
        return server_days.profile(self.conn, self.since, now=self.now, tz=KST)

    def test_a_scanned_saturday_does_not_outweigh_a_weekday(self):
        hour, = self.profile().hours
        self.assertAlmostEqual(hour.others_cpu.average, 12.0)          # (20 + 4) / 2
        self.assertAlmostEqual(hour.others_cpu.peak, 20.0)
        self.assertAlmostEqual(hour.ours_cpu.average, 30.0)            # 도는 동안
        self.assertEqual((hour.samples, hour.scan_samples), (64, 60))

    def test_the_rows_themselves_say_the_same(self):
        rows = scan_store.server_samples(self.conn, since=self.since, limit=10 ** 6)
        hour, = loadreport.hourly_profile(rows, tz=KST)
        self.assertAlmostEqual(hour.others_cpu.average, 12.0)
        self.assertAlmostEqual(hour.ours_cpu.average, 30.0)

    def test_the_quietest_hour_is_found_although_a_scan_ran_there_once(self):
        """주말 이어 돌기면 이레 안에 모든 시간대에 스캔이 한 번은 돈다 - '스캔이 전혀 없던 시간대' 를 찾으면 늘 비었다."""

        profile = self.profile()
        self.assertEqual(loadreport.quietest_hours(profile.hours), [])
        quiet, = loadreport.quietest_hours(profile.idle_hours)
        self.assertEqual(quiet.label, "14시")
        self.assertAlmostEqual(quiet.others_cpu.average, 20.0)         # 스캔이 없던 평일만


class RangeTests(unittest.TestCase):
    def test_seven_days_are_seven_dates(self):
        """'최근 7일' 은 오늘을 넣어 일곱 날짜 - 첫날도 0시부터 온전하게."""

        now = datetime(2026, 12, 30, 11, 30, tzinfo=KST)
        self.assertEqual(loadreport.range_start(7, now=now, tz=KST), "2026-12-23T15:00:00+00:00")
        self.assertEqual(loadreport.range_start(1, now=now, tz=KST), "2026-12-29T15:00:00+00:00")

    def test_the_scale_ends_on_a_round_number(self):
        for value, expected in ((0, 1), (0.4, 1), (2.6, 3), (7.0, 8), (21, 30), (38.2, 40), (43, 50), (61, 80),
                                (97, 100), (130_000, 200_000), (18_300, 20_000)):
            self.assertEqual(loadreport.round_scale(value), expected, value)


class OtherMeasureTests(_Store):
    """CPU 말고 NFS 요청 · I/O 대기."""

    def setUp(self):
        super().setUp()
        base = datetime(2026, 12, 30, 3, 0, tzinfo=KST)
        for minute in range(0, 30):
            item = sample(sampled_at=(base + timedelta(minutes=minute)).astimezone(timezone.utc).isoformat())
            item.interval_seconds, item.blocked_ours, item.blocked_others = 60.0, 4, 1
            with patch.object(type(item), "nfs_ops_per_second", 100_000.0):
                scan_store.save_server_sample(self.conn, item, source=scan_store.SOURCE_SCAN, run_id="n", commit=False)
        item = sample(sampled_at=(base + timedelta(minutes=45)).astimezone(timezone.utc).isoformat())
        item.scan_process_count, item.blocked_ours, item.blocked_others = 0, 0, 3
        with patch.object(type(item), "nfs_ops_per_second", 2_000.0):
            scan_store.save_server_sample(self.conn, item, source=scan_store.SOURCE_COLLECTOR, commit=False)
        self.conn.commit()
        self.hour = self.days()[0].hours[3]

    def test_requests_while_the_scan_ran_and_while_it_did_not(self):
        during, idle = self.hour.stack(loadreport.MEASURE_NFS)
        self.assertAlmostEqual(during, 50_000.0)
        self.assertAlmostEqual(idle, 1_000.0)

    def test_waiting_is_ours_and_theirs(self):
        ours, others = self.hour.stack(loadreport.MEASURE_WAIT)
        self.assertAlmostEqual(ours, 2.0)
        self.assertAlmostEqual(others, 2.0)

    def test_nothing_measured_is_not_zero(self):
        self.assertEqual(loadreport.HourLoad().stack(loadreport.MEASURE_NFS), (None, None))
        self.assertEqual(loadreport.HourLoad().stack(loadreport.MEASURE_CPU), (None, None))


class CommandTests(_Store):
    def test_the_terminal_lists_each_date(self):
        import argparse
        import contextlib
        import io

        import smvwp_cli

        base = datetime.now().astimezone().replace(minute=5, second=0, microsecond=0)
        for back in (0, 24, 48):
            item = sample(sampled_at=(base - timedelta(hours=back)).astimezone(timezone.utc).isoformat())
            item.scan_process_count = 0
            scan_store.save_server_sample(self.conn, item, source=scan_store.SOURCE_COLLECTOR)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = smvwp_cli.command_load(argparse.Namespace(data_dir=str(self.data_dir), days=7, by="cpu", limit=5))
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("[날짜별]", text)
        for back in (0, 24, 48):
            self.assertIn((base - timedelta(hours=back)).strftime("%m/%d"), text)

    def test_a_day_whose_cpu_could_not_be_read_does_not_stop_the_list(self):
        import argparse
        import contextlib
        import io

        import smvwp_cli

        base = datetime.now().astimezone().replace(minute=5, second=0, microsecond=0)
        for back, busy in ((0, 40.0), (24, None)):
            item = sample(sampled_at=(base - timedelta(hours=back)).astimezone(timezone.utc).isoformat())
            item.scan_process_count, item.cpu_busy_percent = 0, busy
            scan_store.save_server_sample(self.conn, item, source=scan_store.SOURCE_COLLECTOR)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = smvwp_cli.command_load(argparse.Namespace(data_dir=str(self.data_dir), days=7, by="cpu", limit=5))
        self.assertEqual(code, 0)
        lines = [line for line in out.getvalue().splitlines()
                 if line.strip().startswith((base - timedelta(hours=24)).strftime("%m/%d"))]
        self.assertEqual(len(lines), 1)
        self.assertIn("다른 작업 못 잼", lines[0])

    def test_the_terminal_says_our_share_of_each_hour(self):
        """'<- 우리 스캔 섞임' 은 주말 이어 돌기면 모든 줄에 붙었다 - 얼마인지를 적는다."""

        import argparse
        import contextlib
        import io

        import smvwp_cli

        night(self.conn, old=False)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            smvwp_cli.command_load(argparse.Namespace(data_dir=str(self.data_dir), days=30, by="cpu", limit=5))
        text = out.getvalue()
        self.assertNotIn("섞임", text)
        hours = {bucket.label: bucket for bucket in server_days.profile(
            self.conn, loadreport.range_start(30)).hours}
        ran = [label for label, bucket in hours.items() if bucket.ours_cpu.average is not None]
        self.assertTrue(ran)
        lines = {line.split()[0]: line.split() for line in text.split("[시간대별]")[1].split("[")[0].splitlines()
                 if line.split() and line.split()[0] in hours}
        for label, bucket in hours.items():
            ours = bucket.ours_cpu.average
            self.assertEqual(lines[label][3], "-" if ours is None else f"{ours:.1f}%", label)


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class ChartTests(_Store):
    def setUp(self):
        super().setUp()
        from tests.test_gui_smoke import _app

        _app()
        i18n.set_language("ko")
        night(self.conn, old=False)

    def chart(self, measure=None, window=None):
        from smvwp.gui.load_days import DayChart

        chart = DayChart()
        self.addCleanup(chart.deleteLater)
        chart.set_days(self.days(), now=self.now.replace(tzinfo=None), in_window=window, cpu_count=32)
        if measure:
            chart.set_measure(measure)
        chart.resize(1000, chart.height())
        return chart

    def test_one_row_a_date_newest_first(self):
        chart = self.chart()
        self.assertEqual([item.day for item in chart.days], [date(2026, 12, 31), date(2026, 12, 30), date(2026, 12, 29)])
        self.assertEqual(chart.height(), 3 * chart.SHORTEST)

    def test_every_date_is_on_one_scale(self):
        """날마다 눈금이 다르면 조용한 날과 바쁜 날이 같아 보인다."""

        chart = self.chart()
        self.assertEqual(chart.scale, 40)
        tall, short = chart.bar_rects(2, 23), chart.bar_rects(1, 4)
        self.assertGreater(tall[0].height(), 3 * short[1].height())
        self.assertIsNone(short[0], "스캔이 안 돈 시간에 우리 막대가 없다")

    def test_ours_stands_on_the_ground_and_others_on_top(self):
        ours, others = self.chart().bar_rects(2, 23)
        self.assertGreater(ours.top(), others.bottom())
        self.assertGreaterEqual(ours.top() - others.bottom(), 1.0, "두 막대가 붙어 하나로 보인다")

    def test_a_small_scan_is_still_visible(self):
        """0.3% 짜리 낮 스캔도 돌았다는 것은 보여야 한다."""

        moment = datetime(2026, 12, 30, 14, 0, tzinfo=KST)
        item = sample(sampled_at=moment.astimezone(timezone.utc).isoformat(), busy=20.0, ours_cpu=9.6)
        item.interval_seconds = 60.0
        scan_store.save_server_sample(self.conn, item, source=scan_store.SOURCE_SCAN, run_id="day")
        ours, _others = self.chart().bar_rects(1, 14)
        self.assertGreaterEqual(ours.height(), 2.0)

    def test_the_tip_says_what_the_bar_means(self):
        tip = self.chart().tip_of(1, 1)
        self.assertIn("12/30", tip)
        self.assertIn("01시", tip)
        self.assertIn("24분", tip)           # 돈 시간
        self.assertIn("30.0%", tip)          # 도는 동안
        self.assertIn("코어", tip)
        self.assertIn(i18n.t("load.days.tip.no_samples"), self.chart().tip_of(0, 5))

    def test_the_day_tip_sums_the_day(self):
        tip = self.chart().day_tip(2)
        self.assertIn("2.0", tip)
        self.assertIn("8.0%", tip)

    def test_the_rows_grow_into_the_room(self):
        """이레면 창에 다 들어온다 - 남는 자리를 비워 두지 않고 줄을 키운다. 석 달이면 굴린다."""

        chart = self.chart()
        small = chart.hour_rect(0, 0).height()
        chart.set_room(3 * 96)
        self.assertEqual(chart.height(), 3 * 96)
        self.assertGreater(chart.hour_rect(0, 0).height(), small)
        chart.set_room(5000)
        self.assertEqual(chart.height(), 3 * chart.TALLEST)
        chart.set_room(30)
        self.assertEqual(chart.height(), 3 * chart.SHORTEST)

    def test_the_scale_text_fits_its_column(self):
        from smvwp.qt.QtGui import QFont, QFontMetrics
        from smvwp.gui import theme
        from smvwp.gui.load_days import DayChart, value_text

        font = QFont(self.chart().font())
        font.setPixelSize(theme.FONT_CAPTION)
        for language in ("ko", "en"):
            i18n.set_language(language)
            self.addCleanup(i18n.set_language, "ko")
            for measure, value in ((loadreport.MEASURE_CPU, 100), (loadreport.MEASURE_NFS, 300_000),
                                   (loadreport.MEASURE_WAIT, 200)):
                width = QFontMetrics(font).horizontalAdvance(value_text(measure, value))
                self.assertLessEqual(width, DayChart.SCALE - 6, (language, measure))

    def test_where_the_pointer_is(self):
        chart = self.chart()
        middle = chart.hour_rect(1, 13).center()
        self.assertEqual(chart.at(middle.x(), middle.y()), (1, 13))
        self.assertEqual(chart.at(5, middle.y()), (1, None))
        self.assertEqual(chart.at(5, 10_000), (None, None))

    def test_it_paints_in_both_modes_and_every_measure(self):
        from smvwp.gui import paint_guard, theme

        self.addCleanup(theme.use, theme.DARK if theme.is_dark() else theme.LIGHT)
        before = set(paint_guard._reported)
        for mode in theme.MODES:
            theme.use(mode)
            for measure in loadreport.MEASURES:
                chart = self.chart(measure, window=lambda moment: moment.hour >= 22 or moment.hour < 6)
                chart.hover = (1, 3)
                self.assertFalse(chart.grab().isNull())
                self.assertFalse(chart.axis().grab().isNull())
        self.assertEqual(set(paint_guard._reported), before)

    def test_an_empty_chart_paints_too(self):
        from smvwp.gui.load_days import DayChart

        chart = DayChart()
        self.addCleanup(chart.deleteLater)
        chart.set_days([], now=datetime(2026, 12, 31))
        chart.resize(900, 100)
        self.assertFalse(chart.grab().isNull())
        self.assertEqual(chart.tip_of(0, 0), "")

    def test_the_two_colours_can_be_told_apart(self):
        """어두운 화면에서 앞서 쓰던 두 색(강조 · 흐린 글자)은 서로 거의 같았다."""

        from smvwp.gui import theme, widgets

        self.addCleanup(theme.use, theme.DARK if theme.is_dark() else theme.LIGHT)
        for mode in theme.MODES:
            theme.use(mode)
            ours, others = widgets.bar_color("ours"), widgets.bar_color("others")
            self.assertEqual(ours, theme.SCAN_DONE)
            self.assertGreaterEqual(_distance(ours, others), 15.0, mode)
            for color in (ours, others):
                for ground in (theme.BG, theme.SURFACE):
                    self.assertGreaterEqual(_contrast(color, ground), 3.0, (mode, color, ground))


def _contrast(first, second):
    from smvwp.gui import theme

    high, low = sorted((theme._luminance(first), theme._luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _distance(first, second):
    """OKLab 거리 x 100."""

    def lab(color):
        values = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in values]
        long = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
        mid = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
        short = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
        return (0.2104542553 * long + 0.7936177850 * mid - 0.0040720468 * short,
                1.9779984951 * long - 2.4285922050 * mid + 0.4505937099 * short,
                0.0259040371 * long + 0.7827717662 * mid - 0.8086757660 * short)

    return 100 * sum((a - b) ** 2 for a, b in zip(lab(first), lab(second))) ** 0.5


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class WindowTests(_Store):
    """창 - 날짜별이 먼저, 시간대별 표에서는 날을 고른다."""

    def setUp(self):
        super().setUp()
        from tests.test_gui_smoke import _app

        _app()
        i18n.set_language("ko")
        self.config = config_module.load_config(self.data_dir)
        self.today = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        for back, busy in ((1, 20.0), (2, 40.0)):
            for hour in (9, 14):
                moment = self.today - timedelta(days=back) + timedelta(hours=hour)
                item = sample(sampled_at=moment.astimezone(timezone.utc).isoformat(), busy=busy, ours_cpu=0.0)
                item.scan_process_count = 0
                scan_store.save_server_sample(self.conn, item, source=scan_store.SOURCE_COLLECTOR)

    def dialog(self):
        from smvwp.gui import load_dialog

        def run_here(reader, days, by):
            reader._run(days, by)
            return True

        for patcher in (patch.object(load_dialog._LoadReader, "run_async", autospec=True, side_effect=run_here),
                        patch("smvwp.gui.now_strip.NowReader.start", return_value=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        dialog = load_dialog.LoadDialog(self.data_dir, self.config)
        self.addCleanup(dialog.close)
        self.addCleanup(dialog._now_timer.stop)
        return dialog

    def test_it_opens_on_the_dates(self):
        dialog = self.dialog()
        self.assertEqual(dialog.range_combo.currentData(), 7)
        self.assertEqual(dialog.pages.current(), "days")
        self.assertEqual([item.day for item in dialog.day_chart.days],
                         [(self.today - timedelta(days=back)).date() for back in (0, 1, 2)])

    def test_the_hours_table_can_show_one_date(self):
        dialog = self.dialog()
        dialog.show_page("hours")
        self.assertEqual(dialog.day_combo.count(), 3)      # 기간 평균 + 표본이 있는 두 날
        both = dialog.hours_table.item(0, 2).text()
        self.assertEqual(both, "30.0%")                    # 두 날의 평균
        dialog.day_combo.setCurrentIndex(1)
        self.assertEqual(dialog.hours_table.item(0, 2).text(), "20.0%")
        dialog.day_combo.setCurrentIndex(2)
        self.assertEqual(dialog.hours_table.item(0, 2).text(), "40.0%")

    def test_a_date_pressed_in_the_chart_opens_its_table(self):
        dialog = self.dialog()
        dialog.day_chart.day_clicked.emit((self.today - timedelta(days=2)).date().isoformat())
        self.assertEqual(dialog.pages.current(), "hours")
        self.assertEqual(dialog.hours_table.item(0, 2).text(), "40.0%")

    def test_reading_again_keeps_the_date(self):
        dialog = self.dialog()
        dialog.day_chart.day_clicked.emit((self.today - timedelta(days=2)).date().isoformat())
        dialog._reload()
        self.assertEqual(dialog.hours_table.item(0, 2).text(), "40.0%")

    def test_the_line_on_top_names_the_quietest_hour(self):
        """남의 몫과 우리 몫은 알약에 있다 - 윗줄은 가장 한가한 때와 표본 수만 (같은 숫자를 두 번 적었다)."""

        for minute in (10, 20, 30, 40):
            for back in (1, 2):
                moment = self.today - timedelta(days=back) + timedelta(hours=4, minutes=minute)
                item = sample(sampled_at=moment.astimezone(timezone.utc).isoformat(), busy=2.0, ours_cpu=0.0)
                item.scan_process_count = 0
                scan_store.save_server_sample(self.conn, item, source=scan_store.SOURCE_COLLECTOR)
        text = self.dialog().summary.text()
        self.assertIn("04시", text)
        self.assertIn("12", text)                              # 표본 수
        self.assertNotIn("%", text)

    def test_the_line_on_top_without_a_quiet_hour(self):
        text = self.dialog().summary.text()                    # 시간대마다 두 벌뿐 - 고르기에는 모자라다
        self.assertEqual(text, i18n.t("load.summary", samples="4"))

    def test_the_measure_changes_the_legend(self):
        dialog = self.dialog()
        self.assertEqual([chip.text() for chip in dialog.day_legend],
                         [i18n.t("load.days.legend.ours"), i18n.t("load.days.legend.others")])
        dialog.measure_choice.chosen.emit(loadreport.MEASURE_NFS)
        self.assertEqual(dialog.day_chart.measure, loadreport.MEASURE_NFS)
        self.assertEqual([chip.text() for chip in dialog.day_legend],
                         [i18n.t("load.days.legend.during"), i18n.t("load.days.legend.idle")])

    def test_every_page_fits_a_1080_screen(self):
        dialog = self.dialog()
        for page in ("days", "hours", "jobs", "mounts"):
            dialog.show_page(page)
            self.assertLessEqual(dialog.minimumSizeHint().height(), 1000, page)


if __name__ == "__main__":
    unittest.main()
