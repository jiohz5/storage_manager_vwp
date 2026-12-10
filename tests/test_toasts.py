"""토스트 · 쪽 바꿈 - 시안 v2 7단계.

새로고침을 누르면 아래 상태 줄의 글자만 바뀌었다 - 눈이 안 가는 곳이라 끝났는지 모르고 또
눌렀다. 보고서 '지금 생성' 도 창 아래 작은 글자 한 줄이었다. 이제 끝나면 오른쪽 아래에 몇 초
뜨는 알림 (누른 사람에게만 - 15분마다 도는 수집은 조용히). 쪽을 바꾸면 새 쪽이 짧게 떠오르고,
끝나면 흐림 효과를 뗀다 (큰 표에 효과가 남으면 그릴 때마다 한 번 더 그린다).
`STORAGE_MANAGER_MOTION=off` 면 움직임 없이 바로 (원격 화면에서는 움직임이 오히려 느리다).
"""

from __future__ import annotations

import os
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from smvwp import i18n, reports, store
from tests.test_gui_smoke import _GuiCase, _app
from tests.test_report_view import _ReportCase


def settle(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not condition():
        _app().processEvents()
        time.sleep(0.01)
    return condition()


class ToastTests(unittest.TestCase):
    def setUp(self):
        _app()
        from smvwp.qt.QtWidgets import QWidget

        from smvwp.gui.shell import Toast

        self.host = QWidget()
        self.host.resize(800, 600)
        self.host.show()
        self.toast = Toast(self.host)

    def tearDown(self):
        self.host.close()
        self.host.deleteLater()

    def corner_gap(self):
        geometry = self.toast.geometry()
        return (self.host.width() - geometry.right() - 1, self.host.height() - geometry.bottom() - 1)

    def test_hidden_until_asked(self):
        self.assertTrue(self.toast.isHidden())

    def test_it_sits_in_the_bottom_right_corner(self):
        self.toast.show_text("df 를 지금 다시 읽었습니다")
        self.assertTrue(self.toast.isVisible())
        self.assertEqual(self.corner_gap(), (self.toast.MARGIN, self.toast.MARGIN))
        self.assertEqual(self.toast.text(), "df 를 지금 다시 읽었습니다")

    def test_it_follows_the_corner_when_the_window_resizes(self):
        self.toast.show_text("x")
        self.host.resize(1000, 700)
        _app().processEvents()
        self.assertEqual(self.corner_gap(), (self.toast.MARGIN, self.toast.MARGIN))

    def test_it_goes_away_by_itself(self):
        from smvwp.gui.shell import Toast

        with patch.object(Toast, "SHOW_MS", 50):
            self.toast.show_text("x")
        self.assertTrue(settle(lambda: self.toast.isHidden()), "알림이 저절로 사라지지 않았다")

    def test_the_close_button_closes_it(self):
        self.toast.show_text("x")
        self.toast.close_button.click()
        self.assertTrue(settle(lambda: self.toast.isHidden()))

    def test_a_new_message_replaces_the_old(self):
        self.toast.show_text("a")
        self.toast.show_text("b")
        self.assertEqual(self.toast.text(), "b")
        self.assertTrue(self.toast.isVisible())

    def test_motion_off_shows_and_hides_at_once(self):
        with patch.dict(os.environ, {"STORAGE_MANAGER_MOTION": "off"}):
            self.toast.show_text("x")
            self.assertEqual(self.toast.graphicsEffect().opacity(), 1.0)
            self.toast.dismiss()
            self.assertTrue(self.toast.isHidden())


class RefreshToastTests(_GuiCase):
    def setUp(self):
        super().setUp()
        from smvwp.gui.main_window import MainWindow

        self.window = MainWindow(self.data_dir, self.config)

    def tearDown(self):
        self.window.close()
        super().tearDown()

    def records(self, failed=0):
        now = datetime.now(timezone.utc).isoformat()
        return [store.SampleRecord(account_id=account.account_id, collected_at=now, ok=index >= failed)
                for index, account in enumerate(self.config.accounts)]

    def press_refresh(self):
        with patch.object(self.window._scheduler, "trigger_now", return_value=True):
            self.window._trigger_now()

    def test_pressing_refresh_ends_with_a_toast(self):
        self.press_refresh()
        records = self.records()
        self.window._on_collection_finished(records)
        toast = self.window.toast
        self.assertFalse(toast.isHidden())
        self.assertIn(str(len(records)), toast.text())

    def test_it_says_how_many_could_not_be_read(self):
        self.press_refresh()
        self.window._on_collection_finished(self.records(failed=1))
        self.assertIn(i18n.t("toast.refresh_failed_some", failed=1), self.window.toast.text())

    def test_the_regular_collection_stays_quiet(self):
        self.window._on_collection_finished(self.records())
        self.assertTrue(self.window.toast.isHidden())

    def test_a_failed_refresh_says_so(self):
        self.press_refresh()
        self.window._on_collection_failed("df timed out")
        self.assertFalse(self.window.toast.isHidden())
        self.assertIn("df timed out", self.window.toast.text())

    def test_only_the_press_it_answers(self):
        """누른 새로고침에 한 번 - 그 뒤 정기 수집은 다시 조용하다."""

        self.press_refresh()
        self.window._on_collection_finished(self.records())
        self.window.toast.hide()
        self.window._on_collection_finished(self.records())
        self.assertTrue(self.window.toast.isHidden())


class PageFadeTests(_GuiCase):
    def setUp(self):
        super().setUp()
        from smvwp.gui.main_window import MainWindow

        self.window = MainWindow(self.data_dir, self.config)
        self.window.show()
        _app().processEvents()

    def tearDown(self):
        self.window.close()
        super().tearDown()

    def test_the_new_page_fades_in_and_the_effect_is_removed(self):
        from smvwp.gui import shell

        self.window._on_sidebar_chosen(shell.SCAN, 0)
        page = self.window.tabs.currentWidget()
        self.assertIsNotNone(page.graphicsEffect(), "쪽을 바꿨는데 떠오르지 않았다")
        self.assertTrue(settle(lambda: not self.window.page_fade.running()))
        self.assertIsNone(page.graphicsEffect(), "끝난 뒤에도 흐림 효과가 붙어 있다")

    def test_motion_off_switches_at_once(self):
        from smvwp.gui import shell

        with patch.dict(os.environ, {"STORAGE_MANAGER_MOTION": "off"}):
            self.window._on_sidebar_chosen(shell.SCAN, 0)
        self.assertIsNone(self.window.tabs.currentWidget().graphicsEffect())


class ReportToastTests(_ReportCase):
    def test_making_a_report_ends_with_a_toast(self):
        _app()
        from smvwp.gui.reports_dialog import ReportsDialog

        dialog = ReportsDialog(self.data_dir, self.config)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog._generate()
        self.assertFalse(dialog.toast.isHidden())
        made = reports.report_days(self.data_dir, reports.DAILY, i18n.get_language())[0][1]
        self.assertIn(made.name, dialog.toast.text())
        self.assertIn(i18n.t("reports.daily"), dialog.toast.text())


if __name__ == "__main__":
    unittest.main()
