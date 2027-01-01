"""홈 -> 계정 상세 -> 폴더 펼쳐 보기를 한 창 안에서 오간다 (2026-12-06 사용자 결정).

예전에는 계정 상세 · 폴더 펼쳐 보기 · 추세가 창 위의 창이었다. 겹겹이 쌓이던 것을 '앞 창을
닫고 다음 창' 으로 바꿨더니, 이번에는 폴더를 보다 계정 상세로 돌아갈 길이 없었다. 이제 셋은
큰 창 안의 쪽이고 화면 머리에 온 곳 이름(누르면 돌아감)과 '뒤로', Esc 도 뒤로."""

from __future__ import annotations

import time
from unittest.mock import patch

from smvwp.qt import sip
from smvwp.qt.QtCore import QEvent, QObject, Qt
from smvwp.qt.QtWidgets import QApplication, QDialog

from smvwp import i18n
from tests.test_gui_smoke import _GuiCase, _app

QUIET = (
    "smvwp.gui.account_detail_dialog.DetailReader.run_async",
    "smvwp.gui.tree_dialog._TreeLoader.run_async",
    "smvwp.gui.trend_dialog._HistoryReader.run_async",
)


def settle():
    for _ in range(3):
        _app().processEvents()


def flush_deletes():
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


class _PagesCase(_GuiCase):
    def setUp(self):
        super().setUp()
        i18n.set_language("ko")
        for target in QUIET:
            patcher = patch(target, return_value=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        from smvwp.gui.main_window import MainWindow

        self.window = MainWindow(self.data_dir, self.config)
        self.addCleanup(self.window.close)
        self.account = self.config.accounts[0]

    def current(self):
        return self.window.tabs.currentWidget()

    def open_detail(self):
        from smvwp.gui.account_detail_dialog import AccountDetailDialog

        self.window._open_account_detail_for(self.account.account_id)
        page = self.current()
        self.assertIsInstance(page, AccountDetailDialog)
        return page

    def open_tree_from(self, detail):
        from smvwp.gui.tree_dialog import TreeDialog

        detail.tree_btn.click()
        settle()
        page = self.current()
        self.assertIsInstance(page, TreeDialog)
        return page


class OpenAsPageTests(_PagesCase):
    def test_account_detail_is_a_page_not_a_window(self):
        with patch("smvwp.gui.account_detail_dialog.AccountDetailDialog.exec",
                   side_effect=AssertionError("창 위에 창")):
            page = self.open_detail()
        self.assertFalse(page.isWindow())
        self.assertIs(page.parentWidget().parentWidget(), self.window.tabs)
        header = self.window.page_header
        self.assertEqual(header.title.text(), page.windowTitle())
        self.assertIn(self.account.name, header.title.text())
        self.assertEqual(header.crumb.text(), i18n.t("tab.home") + "  ›")
        self.assertTrue(header.crumb.isVisibleTo(self.window))
        self.assertEqual(header.shown_actions(), [self.window.back_btn])
        self.assertEqual(self.window.back_btn.text(), i18n.t("common.back"))
        # 닫기 · 이름 줄은 화면 머리가 맡는다.
        self.assertFalse(page.close_btn.isVisibleTo(page))
        self.assertFalse(page.name_label.isVisibleTo(page))

    def test_double_clicking_a_home_row_opens_the_page(self):
        self.window._render_table({})
        settle()
        account_id = self.window._account_id_at_row(0)
        self.assertIsNotNone(account_id)
        self.window.table.cellDoubleClicked.emit(0, 0)
        self.assertEqual(getattr(self.current(), "_account_id", None), account_id)

    def test_the_guide_window_asks_and_the_page_opens_after_it(self):
        from smvwp.gui import account_detail_dialog as module

        self.window._open_requested(module.OPEN_ACCOUNT, self.account.account_id)
        settle()
        self.assertIsInstance(self.current(), module.AccountDetailDialog)


class BackTests(_PagesCase):
    def test_folder_view_stacks_on_the_detail_and_back_returns_to_it(self):
        detail = self.open_detail()
        tree = self.open_tree_from(detail)
        self.assertFalse(tree.isWindow())
        self.assertEqual(tree.account_combo.currentData(), self.account.account_id)
        # 계정 상세는 닫히지 않았다 - 뒤로 오면 그대로.
        self.assertEqual(self.window.page_header.crumb.text(), detail.windowTitle() + "  ›")
        self.assertGreaterEqual(self.window.tabs.indexOf(detail), 0)

        self.window.back_btn.click()
        self.assertIs(self.current(), detail)
        self.assertEqual(self.window.tabs.indexOf(tree), -1)
        self.assertEqual(self.window.page_header.crumb.text(), i18n.t("tab.home") + "  ›")

        self.window.back_btn.click()
        self.assertEqual(self.window.tabs.currentIndex(), 0)
        self.assertEqual(self.window.tabs.count(), 2)
        self.assertEqual(self.window.page_header.title.text(), i18n.t("tab.home"))
        self.assertFalse(self.window.back_btn.isVisibleTo(self.window))

    def test_the_crumb_and_escape_also_go_back(self):
        detail = self.open_detail()
        tree = self.open_tree_from(detail)
        self.window.page_header.crumb.click()
        self.assertIs(self.current(), detail)
        self.assertEqual(self.window.tabs.indexOf(tree), -1)
        detail.reject()   # Esc 가 부르는 것
        self.assertEqual(self.window.tabs.currentIndex(), 0)
        self.assertEqual(self.window.tabs.count(), 2)

    def test_trend_opens_as_a_page_too(self):
        from smvwp.gui.trend_dialog import TrendDialog

        detail = self.open_detail()
        detail.trend_btn.click()
        settle()
        self.assertIsInstance(self.current(), TrendDialog)
        self.window.back_btn.click()
        self.assertIs(self.current(), detail)

    def test_pages_left_behind_are_deleted(self):
        """치운 쪽이 남으면 테마를 바꿀 때마다 느려진다 (예전 시험 창 새기와 같은 일)."""

        detail = self.open_detail()
        tree = self.open_tree_from(detail)
        self.window.back_btn.click()
        self.window.back_btn.click()
        flush_deletes()
        self.assertTrue(sip.isdeleted(tree))
        self.assertTrue(sip.isdeleted(detail))

    def test_a_page_that_is_still_reading_waits(self):
        """폴더를 펼치다 말고 뒤로 가면 읽는 스레드가 아직 돈다 - 결과를 보내는 순간에 지우면 창이 통째로 죽을 수 있다."""

        from smvwp.gui import dialogs
        from smvwp.scheduler import ThreadWorker

        detail = self.open_detail()
        reader = detail.findChildren(ThreadWorker)[0]
        reader._running = True
        with patch.object(dialogs, "LINGER_MS", 1):
            self.window.back_btn.click()
        self.assertEqual(self.window.tabs.indexOf(detail), -1)
        flush_deletes()
        self.assertFalse(sip.isdeleted(detail), "읽는 중인데 지웠다")
        reader._running = False
        for _ in range(200):
            settle()
            flush_deletes()
            if sip.isdeleted(detail):
                break
            time.sleep(0.01)
        self.assertTrue(sip.isdeleted(detail))


class LeavingTests(_PagesCase):
    def test_the_sidebar_clears_the_stack(self):
        from smvwp.gui import shell

        detail = self.open_detail()
        self.open_tree_from(detail)
        self.window._on_sidebar_chosen(shell.SCAN, 0)
        self.assertIs(self.current(), self.window._scan_page)
        self.assertEqual(self.window.tabs.count(), 2)
        self.window._on_sidebar_chosen(shell.HOME, 0)
        self.assertEqual(self.window.page_header.title.text(), i18n.t("tab.home"))

    def test_see_in_detail_scan_leaves_the_page(self):
        detail = self.open_detail()
        detail.scan_btn.click()
        settle()
        self.assertIs(self.current(), self.window._scan_page)
        self.assertEqual(self.window.tabs.count(), 2)

    def test_the_folder_view_from_detail_scan_comes_back_there(self):
        from smvwp.gui.tree_dialog import TreeDialog

        self.window.tabs.setCurrentWidget(self.window._scan_page)
        with patch("smvwp.gui.tree_dialog.TreeDialog.exec", side_effect=AssertionError("창 위에 창")):
            self.window._scan_tab.tree_btn.click()
        settle()
        self.assertIsInstance(self.current(), TreeDialog)
        self.assertIn(self.window._page_name(self.window._scan_page), self.window.page_header.crumb.text())
        self.window.back_btn.click()
        self.assertIs(self.current(), self.window._scan_page)

    def test_changing_language_goes_back_to_where_it_started(self):
        detail = self.open_detail()
        self.open_tree_from(detail)
        try:
            self.window._change_language("en")
            self.assertEqual(self.window.tabs.currentIndex(), 0)
            self.assertEqual(self.window.tabs.count(), 2)
            self.assertEqual(self.window.back_btn.text(), "Back")
        finally:
            i18n.set_language("ko")

    def test_the_back_icon_follows_the_theme(self):
        from smvwp.gui import theme

        before = self.window.back_btn.icon().cacheKey()
        start = theme.mode()
        self.window._set_dark(start != theme.DARK)
        try:
            self.assertNotEqual(self.window.back_btn.icon().cacheKey(), before)
        finally:
            self.window._set_dark(start == theme.DARK)


    def test_changing_the_colours_does_not_tell_every_widget_over_and_over(self):
        """밝게 · 어둡게를 누르면 실기에서 1초 넘게 창이 멈췄다 (진단 코드 W-GTKZQ, 2026-12-30). 스타일을 입힌 채 갈아
        끼우면 색과 글꼴이 바뀌었다는 알림이 겹겹의 자식에게 되풀이해 내려간다 - 위젯 869개에 38,000번(0.37초), 비웠다
        입히면 9,700번(0.15초)."""

        from smvwp.gui import theme

        class Count(QObject):
            told = 0

            def eventFilter(self, _watched, event):
                self.told += event.type() in (QEvent.PaletteChange, QEvent.FontChange)
                return False

        app = _app()

        def straight():
            app.setPalette(theme.qpalette())
            app.setStyleSheet(theme.stylesheet(theme.arrow_images()))

        def told(name, change):
            theme.use(name)
            count = Count()
            app.installEventFilter(count)
            try:
                change()
            finally:
                app.removeEventFilter(count)
            return count.told

        start = theme.mode()
        self.addCleanup(theme.apply, app, start)
        app.processEvents()
        before = told(theme.DARK, straight)
        self.assertGreater(before, 1000)
        self.assertLess(told(theme.LIGHT, lambda: theme.restyle(app)), before / 2)


class StandaloneTests(_PagesCase):
    """큰 창 밖에서 쓰는 곳(시험 · 예전 길)은 그대로 창이다."""

    def test_a_detail_window_on_its_own_still_closes_when_it_asks(self):
        from smvwp.gui import account_detail_dialog as module

        dialog = module.AccountDetailDialog(self.data_dir, lambda: self.config, self.account.account_id)
        self.addCleanup(dialog.close)
        asked = []
        dialog.open_requested.connect(lambda kind, account_id: asked.append(kind))
        dialog._open_tree()
        self.assertEqual(asked, [module.OPEN_TREE])
        self.assertEqual(dialog.result(), QDialog.Accepted)   # 클래스에서 - PySide6 는 인스턴스로 못 꺼낸다
        self.assertTrue(dialog.close_btn.isVisibleTo(dialog))
        self.assertEqual(dialog.windowFlags() & Qt.Window, Qt.Window)
