"""닫은 대화상자가 창에 쌓이지 않는가 (`gui/dialogs.py`, 2027-01-02).

본 창을 부모로 둔 대화상자는 닫아도 지워지지 않는다 - 숨은 채 본 창이 닫힐 때까지 남는다. 재 보니 계정 관리를 한 번
여닫을 때마다 위젯이 227개, 서버 부하 142개, 보고서 84개씩 쌓였다. 이 창은 며칠씩 켜 둔다.
"""

from __future__ import annotations

import ast
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.test_gui_smoke import HAVE_QT, _app, _GuiCase

GUI = Path(__file__).resolve().parents[1] / "smvwp" / "gui"


def _settle(seconds: float = 0.05) -> None:
    """밀린 일과 '나중에 지우기' 를 온 차례대로 다 처리한다 (지우기만 먼저 처리하면 진짜 창과 차례가 달라진다)."""

    from smvwp.qt.QtCore import QEvent
    from smvwp.qt.QtWidgets import QApplication

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _app().processEvents()
        QApplication.sendPostedEvents()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        time.sleep(0.002)


def _wait(done, timeout: float = 10.0) -> bool:
    """`done()` 이 참이 될 때까지 - 창의 읽는 스레드가 끝나야 지우므로 느린 장비에서는 오래 걸린다."""

    end = time.monotonic() + timeout
    while time.monotonic() < end:
        _settle(0.01)
        if done():
            return True
    return False


def _shown_and_closed(dialog) -> int:
    dialog.show()
    dialog.close()
    return 0


class WindowTests(_GuiCase):
    def setUp(self):
        super().setUp()
        from smvwp.gui import dialogs
        from smvwp.gui.main_window import MainWindow

        patcher = patch.object(dialogs, "LINGER_MS", 1)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.window = MainWindow(self.data_dir, self.config)
        self.addCleanup(self.window.close)

    def dialogs_in_the_window(self) -> list:
        from smvwp.qt.QtWidgets import QDialog

        return sorted(type(dialog).__name__ for dialog in self.window.findChildren(QDialog))

    def test_no_dialog_stays_in_the_window_after_it_is_closed(self):
        from smvwp.qt.QtWidgets import QDialog

        before = self.dialogs_in_the_window()
        openers = ("_open_account_dialog", "_open_reports_dialog", "_open_load_dialog", "_open_trend_dialog",
                   "_open_data_dialog", "_open_report_issue")
        with patch.object(QDialog, "exec", _shown_and_closed):
            for name in openers:
                with self.subTest(name):
                    getattr(self.window, name)()
                    self.assertTrue(_wait(lambda: self.dialogs_in_the_window() == before),
                                    f"남음: {self.dialogs_in_the_window()}")

    def test_the_scan_tabs_dialogs_go_too(self):
        from smvwp.qt.QtWidgets import QDialog

        before = self.dialogs_in_the_window()
        tab = self.window._scan_tab
        with patch.object(QDialog, "exec", _shown_and_closed):
            for call in (tab._open_scan_progress, tab._open_speed, lambda: tab._pick_accounts(False)):
                call()
                self.assertTrue(_wait(lambda: self.dialogs_in_the_window() == before),
                                f"남음: {self.dialogs_in_the_window()}")


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class RunTests(unittest.TestCase):
    def setUp(self):
        _app()
        from smvwp.gui import dialogs
        from smvwp.qt.QtWidgets import QWidget

        self.dialogs = dialogs
        patcher = patch.object(dialogs, "LINGER_MS", 1)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.owner = QWidget()
        self.addCleanup(self.owner.deleteLater)

    def dialog(self):
        from smvwp.qt.QtWidgets import QDialog, QLineEdit

        dialog = QDialog(self.owner)
        dialog.edit = QLineEdit("고른 것", dialog)
        dialog.saved = True
        return dialog

    def gone(self, widget) -> bool:
        from smvwp.qt import sip

        return sip.isdeleted(widget)

    def test_the_answer_comes_back_and_the_dialog_can_still_be_read(self):
        """부른 쪽은 닫힌 창에서 고른 것을 꺼내 간다 (`PickScanDialog.picked`, `LoadDialog.speed_changed`)."""

        dialog = self.dialog()
        with patch.object(type(dialog), "exec", lambda _self: 1):
            self.assertEqual(self.dialogs.run(dialog), 1)
        self.assertEqual(dialog.edit.text(), "고른 것")
        _settle()
        self.assertTrue(self.gone(dialog))
        self.assertTrue(dialog.saved)

    def test_it_waits_for_a_reader_that_is_still_running(self):
        """읽는 스레드가 아직 도는데 지우면, 스레드가 신호를 보내는 순간과 겹칠 수 있다."""

        from smvwp.scheduler import ThreadWorker

        dialog = self.dialog()
        reader = ThreadWorker(dialog)
        reader._running = True
        with patch.object(type(dialog), "exec", lambda _self: 0):
            self.dialogs.run(dialog)
        _settle()
        self.assertFalse(self.gone(dialog), "아직 읽는 중인데 지웠다")
        reader._running = False
        _settle()
        self.assertTrue(self.gone(dialog))

    def test_it_waits_until_the_result_has_been_sent(self):
        """일은 끝났는데 결과 신호는 아직 안 나간 틈 - 그사이에 지우면 지운 창에 결과가 닿는다 (2027-01-02, 이 파일을
        되풀이하다 열 번에 한 번꼴로 시험이 통째로 꺼졌다)."""

        from smvwp import scheduler

        class Reader(scheduler.ThreadWorker):
            def _work(self):
                return "읽은 것"

        ready, go = threading.Event(), threading.Event()
        sending = scheduler.emit_safely

        def slow(*args):
            ready.set()
            go.wait(10)
            sending(*args)

        dialog, got = self.dialog(), []
        reader = Reader(dialog)
        reader.finished.connect(got.append)
        with patch.object(scheduler, "emit_safely", slow), \
                patch.object(type(dialog), "exec", lambda _self: 0):
            reader.start()
            self.assertTrue(ready.wait(10))
            self.dialogs.run(dialog)
            _settle()
            self.assertFalse(self.gone(dialog), "결과가 나가기 전에 지웠다")
            go.set()
            self.assertTrue(_wait(lambda: self.gone(dialog)))
        self.assertEqual(got, ["읽은 것"])

    def test_an_error_inside_still_puts_it_away(self):
        dialog = self.dialog()

        def broken(_self):
            raise RuntimeError("안에서 터짐")

        with patch.object(type(dialog), "exec", broken), self.assertRaises(RuntimeError):
            self.dialogs.run(dialog)
        _settle()
        self.assertTrue(self.gone(dialog))

    def test_a_stand_in_from_a_test_is_left_alone(self):
        fake = MagicMock()
        fake.exec.return_value = 7
        self.assertEqual(self.dialogs.run(fake), 7)
        fake.deleteLater.assert_not_called()

    def test_a_menu_is_put_away_after_the_choice(self):
        from smvwp.qt.QtCore import QPoint
        from smvwp.qt.QtWidgets import QMenu

        class Menu(QMenu):
            """PySide6 의 `QMenu.exec` 는 클래스에서 바꿔 끼워도 진짜가 불린다 (정적 메서드와 이름이 같아 따로 찾는다) -
            진짜 메뉴가 떠서 CI 가 30분을 기다렸다 (2027-01-02)."""

            def exec(self, _at):
                return action

        menu = Menu(self.owner)
        action = menu.addAction("복사")
        self.assertIs(self.dialogs.pop_up(menu, QPoint(1, 1)), action)
        _settle()
        self.assertTrue(self.gone(menu))

    def test_every_dialog_and_menu_goes_through_here(self):
        """새 창을 만들 때 잊지 않게 - `exec` 를 직접 부르는 곳은 `dialogs.py` 뿐 (`super().exec()` 는 빼고)."""

        found = []
        for path in sorted(GUI.glob("*.py")):
            if path.name == "dialogs.py":
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "exec"):
                    continue
                owner = node.func.value
                if isinstance(owner, ast.Call) and isinstance(owner.func, ast.Name) and owner.func.id == "super":
                    continue
                found.append(f"{path.name}:{node.lineno}")
        self.assertEqual(found, [], "dialogs.run · dialogs.pop_up 으로 띄우세요")

    def test_a_readers_result_goes_to_a_method_not_to_a_lambda(self):
        """받는 쪽이 메서드면 창이 사라진 뒤 온 결과는 Qt 가 버린다. lambda 는 그것을 모르고 지운 위젯을 만진다 -
        '추세' 창이 그랬다 (오류 보고에 빨간 숫자가 올라간다)."""

        found = []
        for path in sorted(GUI.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "connect" and node.args and isinstance(node.args[0], ast.Lambda)):
                    continue
                signal = node.func.value
                from_a_reader = (isinstance(signal, ast.Attribute) and signal.attr in ("finished", "failed", "progress",
                                                                                      "measured", "event", "found")
                                 and isinstance(signal.value, ast.Attribute))
                touches_self = any(isinstance(part, ast.Name) and part.id == "self"
                                   for part in ast.walk(node.args[0].body))
                if from_a_reader and touches_self:
                    found.append(f"{path.name}:{node.lineno}")
        self.assertEqual(found, [], "읽는 작업자의 신호는 메서드로 받으세요")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
