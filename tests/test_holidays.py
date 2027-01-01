"""공휴일도 주말처럼 이어 돈다 (2026-12-06 사용자 결정).

고른 날은 전날 22시부터 다음 날 06시까지 멈추지 않고 돈다 - 주말과 붙으면 한 덩어리,
한 덩어리는 한 밤 (같은 계정을 두 번 재지 않는다). 날짜는 계정관리 설정 '스캔 일정' 에서
고른다 (`detail_scan_holidays`). 예전에는 공휴일 낮을 그냥 놀렸다 - 큰 계정은 한 밤에 못
끝나 06시에 멈췄다 22시에 다시 이었다.

2026-12: 6일(일) 7(월) 8(화) 9(수) 10(목) 11(금) 12(토) 13(일) 14(월) ... 25(금)."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import i18n, nightly_scan, scan_overview
from smvwp import scan_window as sw
from tests.test_gui_smoke import _GuiCase, _app

WED = date(2026, 12, 9)
MON = date(2026, 12, 14)
FRI = date(2026, 12, 25)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute)


def off(*days, weekend=True):
    return sw.DaysOff(weekend=weekend, holidays=frozenset(days))


def old_weekend_block(now, start_hour=22, end_hour=6):
    """고치기 전의 주말 덩어리 - 공휴일이 없으면 똑같아야 한다."""

    friday = now.date() - timedelta(days=(now.weekday() - 4) % 7)
    opens = datetime.combine(friday, datetime.min.time()).replace(hour=start_hour)
    closes = datetime.combine(friday + timedelta(days=3), datetime.min.time()).replace(hour=end_hour)
    return (opens, closes) if opens <= now < closes else None


class BlockTests(unittest.TestCase):
    def test_a_wednesday_holiday_runs_from_tuesday_night_to_thursday_morning(self):
        days = off(WED)
        tue, thu = WED - timedelta(days=1), WED + timedelta(days=1)
        expected = (at(tue, 22), at(thu, 6))
        self.assertIsNone(sw.weekend_block(at(tue, 21, 59), 22, 6, days))
        for moment in (at(tue, 22), at(WED, 0), at(WED, 13), at(WED, 23), at(thu, 5, 59)):
            with self.subTest(moment=moment):
                self.assertEqual(sw.weekend_block(moment, 22, 6, days), expected)
                self.assertTrue(sw.is_within_window(moment, 22, 6, days))
        self.assertIsNone(sw.weekend_block(at(thu, 6), 22, 6, days))
        self.assertFalse(sw.is_within_window(at(thu, 13), 22, 6, days))

    def test_the_whole_holiday_is_one_night(self):
        days = off(WED)
        tue = WED - timedelta(days=1)
        names = {sw.night_key(moment, 22, 6, days) for moment in (at(tue, 23), at(WED, 3), at(WED, 13), at(WED, 23))}
        self.assertEqual(names, {"2026-12-10"})
        self.assertEqual(sw.cycle_key(at(WED, 13), 22, 6, days), "2026-12-10")
        self.assertEqual(sw.window_opened_at(at(WED, 13), 22, 6, days), at(tue, 22))
        self.assertEqual(sw.next_window_end(at(tue, 23), 6, days, 22), at(WED + timedelta(days=1), 6))

    def test_without_the_holiday_wednesday_daytime_is_not_in_the_window(self):
        self.assertFalse(sw.is_within_window(at(WED, 13), 22, 6, True))
        self.assertFalse(sw.is_within_window(at(WED, 13), 22, 6, off()))

    def test_a_monday_holiday_joins_the_weekend(self):
        days = off(MON)
        expected = (at(date(2026, 12, 11), 22), at(date(2026, 12, 15), 6))
        for moment in (at(date(2026, 12, 12), 12), at(MON, 12), at(date(2026, 12, 15), 5)):
            with self.subTest(moment=moment):
                self.assertEqual(sw.weekend_block(moment, 22, 6, days), expected)
        self.assertEqual(sw.night_key(at(MON, 12), 22, 6, days), "2026-12-15")

    def test_a_friday_holiday_joins_the_weekend_from_thursday_night(self):
        days = off(FRI)
        expected = (at(date(2026, 12, 24), 22), at(date(2026, 12, 28), 6))
        self.assertEqual(sw.weekend_block(at(FRI, 12), 22, 6, days), expected)
        self.assertEqual(sw.weekend_block(at(date(2026, 12, 27), 12), 22, 6, days), expected)

    def test_a_long_holiday_is_one_stretch(self):
        days = off(*(MON + timedelta(days=step) for step in range(5)))   # 월~금
        expected = (at(date(2026, 12, 11), 22), at(date(2026, 12, 21), 6))
        self.assertEqual(sw.weekend_block(at(date(2026, 12, 16), 12), 22, 6, days), expected)
        self.assertEqual(sw.describe(at(date(2026, 12, 16), 12), 22, 6, days),
                         i18n.t("scan.window_open_hours", hours="114"))

    def test_holidays_run_through_even_with_the_weekend_switch_off(self):
        days = off(MON, weekend=False)
        self.assertEqual(sw.weekend_block(at(MON, 12), 22, 6, days),
                         (at(date(2026, 12, 13), 22), at(date(2026, 12, 15), 6)))
        self.assertIsNone(sw.weekend_block(at(date(2026, 12, 12), 12), 22, 6, days))
        self.assertTrue(days)
        self.assertFalse(off(weekend=False))

    def test_a_working_day_between_holidays_still_stops_at_six(self):
        """화·목 공휴일 사이 수요일 - 수 06시에 멈췄다 22시에 다시 (22~06 이면 둘은 따로)."""

        tue, thu = WED - timedelta(days=1), WED + timedelta(days=1)
        days = off(tue, thu)
        self.assertEqual(sw.weekend_block(at(tue, 12), 22, 6, days), (at(tue - timedelta(days=1), 22), at(WED, 6)))
        self.assertIsNone(sw.weekend_block(at(WED, 12), 22, 6, days))
        self.assertEqual(sw.weekend_block(at(WED, 23), 22, 6, days), (at(WED, 22), at(date(2026, 12, 11), 6)))

    def test_overlapping_windows_merge_when_the_night_is_after_midnight(self):
        """01~06시 창이면 일하는 날 하루를 사이에 둔 두 덩어리가 겹친다 - 한 덩어리로."""

        days = off(date(2026, 12, 7), WED, weekend=False)   # 월 · 수
        block = sw.weekend_block(at(WED - timedelta(days=1), 3), 1, 6, days)
        self.assertEqual(block, (at(date(2026, 12, 6), 1), at(date(2026, 12, 10), 6)))

    def test_with_no_holidays_the_weekend_is_what_it_was(self):
        start = at(date(2026, 11, 30), 0)
        for step in range(21 * 24 * 2):
            moment = start + timedelta(minutes=30 * step)
            for flag in (True, off()):
                self.assertEqual(sw.weekend_block(moment, 22, 6, flag), old_weekend_block(moment),
                                 (moment, flag))
            self.assertIsNone(sw.weekend_block(moment, 22, 6, False))
            self.assertEqual(sw.weekend_block(moment), old_weekend_block(moment))


class EndsOnWeekendTests(unittest.TestCase):
    def test_inside_a_holiday_stretch_only_the_last_night_is_a_weekday_night(self):
        days = off(WED)
        self.assertTrue(sw.ends_on_weekend(at(WED - timedelta(days=1), 23), 6, days, 22))
        self.assertTrue(sw.ends_on_weekend(at(WED, 13), 6, days, 22))
        self.assertFalse(sw.ends_on_weekend(at(WED, 23), 6, days, 22))

    def test_a_night_ending_on_a_holiday_morning_is_a_weekend_night(self):
        """아침에 아무도 안 온다 - 세게 돌아도 된다 (`resolve_parallel_accounts`)."""

        tue = WED - timedelta(days=1)
        self.assertFalse(sw.ends_on_weekend(at(tue, 23), 6))
        self.assertTrue(sw.ends_on_weekend(at(tue, 23), 6, holidays={WED}))
        settings = config_module.Settings()
        settings.nightly_parallel_accounts = 2
        settings.weekend_parallel_accounts = 7
        settings.detail_scan_holidays = [WED.isoformat()]
        self.assertEqual(nightly_scan.resolve_parallel_accounts(at(tue, 23), settings), (7, True))
        # 2026-12-16 "주말은 밤낮없이 주말로" - 공휴일 하루 종일이 주말, 다음 날 0~6시만 평일 밤
        self.assertEqual(nightly_scan.resolve_parallel_accounts(at(WED, 13), settings), (7, True))
        self.assertEqual(nightly_scan.resolve_parallel_accounts(at(WED, 23), settings), (7, True))
        self.assertEqual(nightly_scan.resolve_parallel_accounts(at(WED + timedelta(days=1), 1), settings),
                         (2, False))


class SettingsTests(unittest.TestCase):
    def test_days_off_come_from_the_settings(self):
        settings = config_module.Settings()
        self.assertEqual(settings.detail_scan_holidays, [])
        settings.detail_scan_holidays = ["2026-12-25", "2027-01-01"]
        # 법정공휴일이 기본으로 더해진다 (2026-12-16) - 고른 날만 보려면 끈다
        self.assertTrue(settings.detail_scan_legal_holidays)
        self.assertIn(date(2026, 9, 25), sw.weekend_through(settings).holidays)    # 추석
        settings.detail_scan_legal_holidays = False
        days = sw.weekend_through(settings)
        self.assertEqual(days, sw.DaysOff(True, frozenset({FRI, date(2027, 1, 1)})))
        settings.detail_scan_weekend_through = False
        self.assertEqual(sw.weekend_through(settings).weekend, False)
        self.assertTrue(sw.weekend_through(settings))

    def test_old_or_fake_settings_have_none(self):
        self.assertFalse(sw.weekend_through(SimpleNamespace()))
        self.assertEqual(sw.weekend_through(SimpleNamespace(detail_scan_weekend_through=True)), sw.WEEKEND_ONLY)
        self.assertEqual(sw.parse_holidays(["2026-12-25", "bad", 3]), frozenset({FRI}))

    def test_saved_sorted_without_repeats_and_bad_dates_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            config = config_module.load_config(data_dir)
            config.settings.detail_scan_holidays = ["2027-01-01", "2026-12-25", "2026-12-25"]
            config_module.save_config(data_dir, config)
            loaded = config_module.load_config(data_dir)
            self.assertEqual(loaded.settings.detail_scan_holidays, ["2026-12-25", "2027-01-01"])

        for bad in (["2026-13-01"], ["12/25"], "2026-12-25", [20261225]):
            with self.subTest(bad=bad), self.assertRaises(config_module.ConfigError):
                config_module.holiday_list(bad)


class ScheduleTests(unittest.TestCase):
    """상세 스캔 현황의 밤 일정 (`scan_overview.windows`) 도 공휴일 덩어리를 한 밤으로."""

    def test_a_holiday_week_is_planned_as_one_stretch(self):
        days = off(WED)
        upcoming = scan_overview.windows(at(date(2026, 12, 7), 12), 22, 6, days)
        first = [next(upcoming) for _ in range(4)]
        self.assertEqual(first, [
            (at(date(2026, 12, 7), 22), at(date(2026, 12, 8), 6)),
            (at(date(2026, 12, 8), 22), at(date(2026, 12, 10), 6)),
            (at(date(2026, 12, 10), 22), at(date(2026, 12, 11), 6)),
            (at(date(2026, 12, 11), 22), at(date(2026, 12, 14), 6)),
        ])

    def test_inside_a_long_stretch_the_current_window_is_not_lost(self):
        """주말 앞뒤로 공휴일이 붙어 사흘보다 길면, 사흘 전부터 찾던 예전 코드는 지금 덩어리를 놓쳤다."""

        days = off(*(MON + timedelta(days=step) for step in range(5)))
        now = at(date(2026, 12, 16), 12)
        self.assertEqual(next(scan_overview.windows(now, 22, 6, days)), (now, at(date(2026, 12, 21), 6)))


class _PickerCase(_GuiCase):
    def setUp(self):
        super().setUp()
        i18n.set_language("ko")

    def picker(self, values=(), today=date(2026, 12, 6)):
        from smvwp.gui.holiday_picker import HolidayPicker

        picker = HolidayPicker(values, today=today)
        self.addCleanup(picker.deleteLater)
        return picker


class PickerTests(_PickerCase):
    def test_says_how_many_and_the_next_one(self):
        picker = self.picker(["2027-01-01", "2026-12-25", "2026-11-01"])
        self.assertEqual(picker.dates(), ["2026-11-01", "2026-12-25", "2027-01-01"])
        self.assertIn(i18n.t("accounts.holidays.summary", count=2, next="12/25(금)"), picker.button.text())
        self.assertIn("1/1(금)", picker.button.toolTip())
        self.assertIn(i18n.t("accounts.holidays.tip_past", count=1), picker.button.toolTip())

    def test_none_and_past_only(self):
        self.assertIn(i18n.t("accounts.holidays.none"), self.picker().button.text())
        self.assertIn(i18n.t("accounts.holidays.past_only", count=1),
                      self.picker(["2026-01-01"]).button.text())

    def test_clicking_a_day_in_the_calendar_adds_it_and_again_removes_it(self):
        from smvwp.qt.QtCore import QDate
        from smvwp.qt.QtGui import QFont

        picker = self.picker()
        seen = []
        picker.changed.connect(lambda: seen.append(picker.dates()))
        menu = picker.build_menu()
        self.addCleanup(menu.deleteLater)
        calendar = picker.calendar
        calendar.clicked.emit(QDate(2026, 12, 25))
        self.assertEqual(picker.dates(), ["2026-12-25"])
        self.assertEqual(calendar.dateTextFormat(QDate(2026, 12, 25)).fontWeight(), QFont.Bold)
        calendar.clicked.emit(QDate(2026, 12, 25))
        self.assertEqual(picker.dates(), [])
        self.assertNotEqual(calendar.dateTextFormat(QDate(2026, 12, 25)).fontWeight(), QFont.Bold)
        self.assertEqual(seen, [["2026-12-25"], []])

    def test_chosen_days_are_filled_and_the_others_are_not_transparent(self):
        """고른 날은 파랑 면 (커서가 있어도). 부품의 '바탕 투명' 이 달력까지 번져 날짜 칸이
        검게 나오던 것, 커서 칠이 고른 날의 면을 덮던 것."""

        import time

        from smvwp.qt.QtCore import QDate, Qt
        from smvwp.qt.QtWidgets import QTableView

        from smvwp.gui import theme

        picker = self.picker(["2026-12-25"])
        menu = picker.build_menu()
        self.addCleanup(menu.deleteLater)
        calendar = picker.calendar
        calendar.setSelectedDate(QDate(2026, 12, 25))
        view = calendar.findChild(QTableView)
        menu.setAttribute(Qt.WA_DontShowOnScreen)
        menu.show()
        self.addCleanup(menu.close)
        end = time.monotonic() + 0.3
        while time.monotonic() < end:
            _app().processEvents()
        image = view.viewport().grab().toImage()

        def color_at(day_text, row_from):
            model = view.model()
            for row in range(row_from, model.rowCount()):
                for column in range(model.columnCount()):
                    index = model.index(row, column)
                    if str(model.data(index)) == day_text:
                        # 칸 왼쪽 안 - 글자에 걸리지 않는 자리.
                        cell = view.visualRect(index)
                        return image.pixelColor(cell.left() + 4, cell.center().y()).name()
            self.fail(day_text)

        self.assertEqual(color_at("25", 1), theme.ACCENT_FILL)
        plain = color_at("10", 1)
        self.assertNotEqual(plain, "#000000")
        self.assertEqual(plain, theme.SURFACE_RAISED)

    def test_the_month_moves_with_real_clicks_whatever_was_clicked_before(self):
        """2027-01-02 "선택한 월을 이동할 수 없다" - 머리줄의 해를 누른 뒤에는 '다음 달' 누름이 삼켜졌다."""

        from smvwp.qt.QtCore import QDate, QPoint, Qt
        from smvwp.qt.QtTest import QTest
        from smvwp.qt.QtWidgets import QApplication, QLabel, QToolButton

        picker = self.picker(["2026-12-25"])
        menu = picker.build_menu()
        self.addCleanup(menu.close)
        menu.popup(QPoint(20, 20))
        _app().processEvents()
        seen = []
        picker.calendar.currentPageChanged.connect(lambda year, month: seen.append((year, month)))
        buttons = [button for button in menu.findChildren(QToolButton) if button.isVisible()]
        buttons.sort(key=lambda button: button.mapTo(menu, QPoint(0, 0)).x())
        self.assertEqual(len(buttons), 4)
        for index in (2, 2, 1, 3, 0):       # 다음 달 둘, 지난달, 다음 해, 지난해
            QTest.mouseClick(buttons[index], Qt.LeftButton)
            _app().processEvents()
            self.assertIs(QApplication.activePopupWidget(), menu, "머리줄은 아무 창도 띄우지 않는다")
        self.assertEqual(seen, [(2027, 1), (2027, 2), (2027, 1), (2028, 1), (2027, 1)])
        self.assertIn("2027년 1월", [label.text() for label in menu.findChildren(QLabel)])
        # 날을 고른 다음에도
        picker.calendar.clicked.emit(QDate(2027, 1, 29))
        QTest.mouseClick(buttons[2], Qt.LeftButton)
        self.assertEqual(seen[-1], (2027, 2))

    def test_it_opens_again_at_the_month_last_looked_at(self):
        from smvwp.qt.QtCore import QDate

        picker = self.picker(["2026-12-25"])
        menu = picker.build_menu()
        self.addCleanup(menu.close)
        self.assertEqual((picker.calendar.yearShown(), picker.calendar.monthShown()), (2026, 12), "처음은 다가오는 공휴일의 달")
        picker.calendar.setCurrentPage(2027, 5)
        picker.calendar.clicked.emit(QDate(2027, 5, 5))
        again = picker.build_menu()
        self.addCleanup(again.close)
        self.assertEqual((picker.calendar.yearShown(), picker.calendar.monthShown()), (2027, 5))

    def test_the_menu_lists_upcoming_days_to_remove_and_past_ones_together(self):
        picker = self.picker(["2026-01-01", "2026-12-25", "2027-01-01"])
        menu = picker.build_menu()
        self.addCleanup(menu.deleteLater)
        texts = [action.text() for action in menu.actions()]
        remove = i18n.t("accounts.holidays.remove_one", day="12/25(금)")
        self.assertIn(remove, texts)
        next(action for action in menu.actions() if action.text() == remove).trigger()
        self.assertEqual(picker.dates(), ["2026-01-01", "2027-01-01"])
        past = i18n.t("accounts.holidays.remove_past", count=1)
        self.assertIn(past, texts)
        next(action for action in menu.actions() if action.text() == past).trigger()
        self.assertEqual(picker.dates(), ["2027-01-01"])


class DialogTests(_GuiCase):
    def setUp(self):
        super().setUp()
        i18n.set_language("ko")
        from smvwp.gui.account_dialog import AccountDialog

        self.dialog = AccountDialog(self.data_dir, self.config)
        self.addCleanup(self.dialog.close)
        self.dialog.show()
        for _ in range(3):
            _app().processEvents()

    def test_the_schedule_card_has_the_holiday_picker(self):
        card = self.dialog.setting_cards["schedule"]
        self.assertTrue(card.isAncestorOf(self.dialog.holiday_picker))
        self.assertTrue(self.dialog.holiday_picker.isVisible())

    def test_picking_counts_as_a_change_and_revert_takes_it_back(self):
        self.dialog.holiday_picker.toggle(FRI)
        self.assertEqual(self.dialog.changed_settings(), ["accounts.holidays"])
        self.dialog.revert_button.click()
        self.assertEqual(self.dialog.holiday_picker.dates(), [])
        self.assertEqual(self.dialog.changed_settings(), [])

    def test_saving_writes_the_days(self):
        self.dialog.holiday_picker.toggle(FRI)
        self.dialog.holiday_picker.toggle(date(2027, 1, 1))
        with patch("smvwp.gui.account_dialog.QMessageBox"):
            self.dialog._save_and_close()
        self.assertEqual(config_module.load_config(self.data_dir).settings.detail_scan_holidays,
                         ["2026-12-25", "2027-01-01"])


if __name__ == "__main__":
    unittest.main()
