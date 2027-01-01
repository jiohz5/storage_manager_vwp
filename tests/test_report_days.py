"""보고서 쪽 - 시안 v2 6단계 (점검 8 · 9).

- 점검 8: 보고서 시각이 `2026-12-02T20:35:30+00:00`(UTC) 꼴로 보였다 -> `12/03(목) 06:00`, 이 장비
  시각으로. 그러다 찾은 것 둘: 보고서 **파일 날짜**와 보고서 안의 **'YYMMDD 스캔' 이름**이 UTC 날짜를
  잘라 썼다 - 한국 새벽 6시에 만든 보고서가 전날 날짜로 저장되고, 새벽에 끝난 스캔이 전날 스캔으로
  불렸다 (화면 쪽 `formatting.scan_label` 은 이미 지역시간이었다).
- 점검 9: 가장 최근 보고서 하나만 보였다 -> 왼쪽에 날짜 목록, 날마다 그날 가장 무거운 등급의 점.
  점을 칠하려면 파일을 다 읽어야 해서 (NFS 위) 작업 스레드에서 읽는다.

시각 시험은 개발 PC 의 시간대에 기대지 않게 한국시간을 끼워 넣는다 (`formatting.to_local` 의 `tz`).
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from smvwp import formatting, i18n, reports, tiers
from tests.test_report_view import _ReportCase

KST = timezone(timedelta(hours=9))
# 한국 12/03(목) 06:00 = UTC 12/02 21:00.
MORNING_UTC = datetime(2026, 12, 2, 21, 0, tzinfo=timezone.utc)


def in_korea():
    real = formatting.to_local
    return patch("smvwp.formatting.to_local", lambda text, tz=None: real(text, tz or KST))


def daily_text(stamp: str, rows) -> str:
    """손으로 쓴 일간 보고서 - `rows` 는 `(이름, 등급)`."""

    lines = ["Storage Manager VWP - " + i18n.t("reports.daily"), stamp, "=" * 72, "",
             "계정          등급      용량     inode    quota    파일시스템", "-" * 72]
    for name, tier in rows:
        lines.append(f"{name:<13} {tiers.label(tier):<8} 50.0%    10.0%    -        nas01:/vol/{name}")
    lines += ["-" * 72, ""]
    return "\n".join(lines) + "\n"


class LocalTimeTests(_ReportCase):
    def test_day_and_minute_in_this_machines_time(self):
        with in_korea():
            self.assertEqual(formatting.local_day_minute_text(MORNING_UTC.isoformat()), "12/03(목) 06:00")
            i18n.set_language(i18n.ENGLISH)
            self.assertEqual(formatting.local_day_minute_text(MORNING_UTC.isoformat()), "Thu 12/03 06:00")
        self.assertEqual(formatting.local_day_minute_text(None), "-")

    def test_day_text(self):
        self.assertEqual(formatting.day_text(date(2026, 12, 6)), "12/06(일)")
        i18n.set_language(i18n.ENGLISH)
        self.assertEqual(formatting.day_text(date(2026, 12, 6)), "Sun 12/06")

    def test_scan_names_in_the_report_use_the_local_day(self):
        """새벽 5시 35분(한국)에 끝난 스캔은 그날 스캔이다 - UTC 날짜를 자르면 전날이 된다."""

        with in_korea():
            self.assertEqual(reports._scan_label("2026-12-02T20:35:30+00:00", 3), "261203")

    def test_the_report_file_is_named_by_the_local_day(self):
        with in_korea():
            reports.generate(self.data_dir, self.config, kinds=[reports.DAILY], now=MORNING_UTC)
            self.assertTrue(reports.report_path(self.data_dir, reports.DAILY, date(2026, 12, 3),
                                                i18n.KOREAN).exists())
            self.assertFalse(reports.report_path(self.data_dir, reports.DAILY, date(2026, 12, 2),
                                                 i18n.KOREAN).exists())
            # 만들었으니 같은 아침에 또 만들 일은 없다 (파일 이름과 같은 날을 본다).
            self.assertNotIn(reports.DAILY, reports.due_kinds(self.data_dir, self.config, MORNING_UTC))


class WeeklyDayTests(_ReportCase):
    """주간 보고서의 '그 요일' 도 이 장비의 날짜로 (2027-01-02).

    일간은 `local_day` 로 세면서 주간만 UTC 날짜를 봤다 - 월요일 주간이면 한국 월요일 0시 ~ 9시(UTC 로는 아직 일요일)
    에는 안 나오고, 아침 9시가 지나서야 생겼다."""

    MONDAY = datetime(2027, 1, 3, 21, 10, tzinfo=timezone.utc)      # 한국 2027-01-04(월) 06:10

    def setUp(self):
        super().setUp()
        self.config.settings.weekly_report_weekday = 0

    def test_monday_morning_is_monday(self):
        with in_korea():
            self.assertTrue(reports.should_build_weekly(self.config, self.MONDAY))
            self.assertFalse(reports.should_build_weekly(self.config, self.MONDAY + timedelta(days=1)))
            self.assertEqual(reports.last_weekly_due_date(self.config, self.MONDAY), date(2027, 1, 4))

    def test_it_is_due_on_monday_morning(self):
        with in_korea():
            reports.generate(self.data_dir, self.config, kinds=[reports.WEEKLY],
                             now=self.MONDAY - timedelta(days=7))
            self.assertNotIn(reports.WEEKLY, reports.due_kinds(self.data_dir, self.config,
                                                               self.MONDAY - timedelta(days=1)))
            self.assertIn(reports.WEEKLY, reports.due_kinds(self.data_dir, self.config, self.MONDAY))

    def test_old_reports_go_by_the_same_day(self):
        with in_korea():
            kept = reports.report_path(self.data_dir, reports.DAILY, date(2026, 12, 5), i18n.KOREAN)
            gone = reports.report_path(self.data_dir, reports.DAILY, date(2026, 12, 4), i18n.KOREAN)
            for path in (kept, gone):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x", encoding="utf-8")
            reports.prune_old_reports(self.data_dir, 30, self.MONDAY)      # 2027-01-04 의 30일 전 = 12/05
            self.assertEqual((kept.exists(), gone.exists()), (True, False))


class _DayCase(_ReportCase):
    """일간 보고서 셋 - 12/03 긴급, 12/02 정상, 11/30 경고 (파일 이름 날짜)."""

    DAYS = (
        (date(2026, 12, 3), "2026-12-02T21:00:00+00:00", ((("a1", tiers.EMERGENCY), ("a2", tiers.NORMAL)))),
        (date(2026, 12, 2), "2026-12-01T21:00:00+00:00", (("a1", tiers.NORMAL),)),
        (date(2026, 11, 30), "2026-11-29T21:00:00+00:00", (("a1", tiers.WARN), ("a2", tiers.NORMAL))),
    )

    def setUp(self):
        super().setUp()
        from tests.test_gui_smoke import _app

        _app()
        self.paths = {}
        for day, stamp, rows in self.DAYS:
            path = reports.report_path(self.data_dir, reports.DAILY, day, i18n.KOREAN)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(daily_text(stamp, rows), encoding="utf-8")
            self.paths[day] = path
        reports.latest_path(self.data_dir, reports.DAILY, i18n.KOREAN).write_text(
            daily_text(self.DAYS[0][1], self.DAYS[0][2]), encoding="utf-8")

    def dialog(self):
        from smvwp.gui.reports_dialog import ReportsDialog

        dialog = ReportsDialog(self.data_dir, self.config)
        self.addCleanup(dialog.close)
        return dialog

    def wait_for_dots(self, dialog, timeout=5.0):
        from tests.test_gui_smoke import _app

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not dialog.day_tiers_done():
            _app().processEvents()
            time.sleep(0.01)
        self.assertTrue(dialog.day_tiers_done(), "날짜 점을 다 칠하지 못했다")


class DayListTests(_DayCase):
    def test_report_days_are_newest_first(self):
        days = reports.report_days(self.data_dir, reports.DAILY, i18n.KOREAN)
        self.assertEqual([day for day, _path in days], [date(2026, 12, 3), date(2026, 12, 2), date(2026, 11, 30)])

    def test_the_list_shows_each_day(self):
        dialog = self.dialog()
        texts = [dialog.day_list.item(row).text() for row in range(dialog.day_list.count())]
        self.assertEqual(texts, ["12/03(목)", "12/02(수)", "11/30(월)"])
        self.assertEqual(dialog.day_list.currentRow(), 0)

    def test_picking_a_day_shows_that_report(self):
        dialog = self.dialog()
        dialog.day_list.setCurrentRow(2)
        self.assertEqual(dialog.viewer.toPlainText(), self.paths[date(2026, 11, 30)].read_text(encoding="utf-8"))
        self.assertIn(f"{tiers.label(tiers.WARN)} 1", dialog.band.chip_texts())

    def test_each_day_gets_a_dot_of_its_worst_tier(self):
        from smvwp.gui.reports_dialog import DAY_TIER_ROLE

        dialog = self.dialog()
        self.wait_for_dots(dialog)
        tiers_shown = [dialog.day_list.item(row).data(DAY_TIER_ROLE) for row in range(dialog.day_list.count())]
        self.assertEqual(tiers_shown, [tiers.EMERGENCY, tiers.NORMAL, tiers.WARN])
        self.assertIn(tiers.label(tiers.EMERGENCY), dialog.day_list.item(0).toolTip())

    def test_the_files_are_read_off_the_window_thread(self):
        from smvwp.gui import reports_dialog

        threads = []
        real = reports_dialog.day_tier

        def recording(path):
            threads.append(threading.current_thread() is threading.main_thread())
            return real(path)

        with patch("smvwp.gui.reports_dialog.day_tier", side_effect=recording):
            dialog = self.dialog()
            self.wait_for_dots(dialog)
        self.assertEqual(len(threads), 3)
        self.assertNotIn(True, threads, "화면 스레드에서 보고서 파일을 읽어 점을 칠했다")

    def test_the_band_time_is_local(self):
        with in_korea():
            dialog = self.dialog()
            self.assertEqual(dialog.band.value.text(), "12/03(목) 06:00")
        self.assertNotIn("+00:00", dialog.band.value.text())
        self.assertIn(i18n.t("reports.view.local_time"), dialog.band.sub.text())

    def test_a_kind_with_only_the_latest_file_still_shows_it(self):
        reports.latest_path(self.data_dir, reports.CLEANUP, i18n.KOREAN).write_text(
            "Storage Manager VWP - " + i18n.t("reports.cleanup") + "\n", encoding="utf-8")
        dialog = self.dialog()
        dialog.kind_buttons[reports.CLEANUP].click()
        self.assertEqual(dialog.day_list.count(), 1)
        self.assertEqual(dialog.day_list.item(0).text(), i18n.t("reports.view.latest"))
        self.assertIn(i18n.t("reports.cleanup"), dialog.viewer.toPlainText())

    def test_no_reports_leaves_the_list_empty(self):
        dialog = self.dialog()
        dialog.kind_buttons[reports.WEEKLY].click()
        self.assertEqual(dialog.day_list.count(), 0)
        self.assertEqual(dialog.viewer.toPlainText(), i18n.t("reports.none"))

    def test_english_has_no_key_leaks(self):
        i18n.set_language(i18n.ENGLISH)
        for day, stamp, rows in self.DAYS:
            path = reports.report_path(self.data_dir, reports.DAILY, day, i18n.ENGLISH)
            path.write_text(daily_text(stamp, rows), encoding="utf-8")
        dialog = self.dialog()
        texts = [dialog.day_list.item(row).text() for row in range(dialog.day_list.count())]
        texts += [dialog.band.sub.text(), dialog.band.value.text(), dialog.day_title.text()]
        self.assertEqual(texts[0], "Thu 12/03")
        for text in texts:
            self.assertNotIn("reports.", text)
