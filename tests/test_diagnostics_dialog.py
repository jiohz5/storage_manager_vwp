"""옆 메뉴 '진단' - 점검은 자식 프로세스가 하고 창은 결과만 (`gui.diagnostics_dialog`).

2026-12-16 실기 (PySide6): '진단' 을 누르자 창이 `Segmentation fault (core dumped)` 로 꺼졌다.
예전에는 화면 스레드에서 `run_diagnostics` 를 다 하고 (Qt 를 한 번 더 띄우는 자식 시험, NFS 위 DB
열기) 모달 `QMessageBox` 로 띄웠다. 리눅스 X · PySide6 6.9.3 으로는 재현되지 않아, 점검이 창을
해칠 길을 다 끊었다 - 창 프로세스는 점검을 하지 않고, 기다리지 않고, 모달도 아니다.
"""

import time
import unittest
from unittest.mock import patch

from smvwp import applog, diagnostics

from tests.test_gui_smoke import HAVE_QT, _GuiCase

if HAVE_QT:
    from smvwp.qt.QtWidgets import QApplication


def _wait(dialog, seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    # 스레드가 끝난 것과 결과가 창에 닿은 것은 다르다 - 알약이 바뀔 때까지 (2026-12-23, 리눅스에서 반쯤 실패).
    while (dialog.running() or dialog.state_chip.kind == "doing") and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()


class DiagnoseButtonTests(_GuiCase):
    def setUp(self):
        super().setUp()
        from smvwp.gui.main_window import MainWindow

        self.window = MainWindow(self.data_dir, self.config)
        self.addCleanup(self.window.close)
        self.child_calls = []

    def press(self, report):
        def child(data_dir, *args, **kwargs):
            self.child_calls.append(data_dir)
            return report

        def in_window(*args, **kwargs):  # 창 프로세스에서 점검하면 안 된다
            raise AssertionError("창 프로세스에서 run_diagnostics 를 불렀습니다")

        with patch.object(diagnostics, "run_in_child", child), \
                patch.object(diagnostics, "run_diagnostics", in_window):
            dialog = self.window._open_diagnostics()
            _wait(dialog)
        return dialog

    def test_the_checks_run_in_a_child_and_the_window_is_not_modal(self):
        dialog = self.press(diagnostics.ChildReport(True, "모듈 json: OK\n종합 결과: OK", 0, 1.2))
        self.addCleanup(dialog.close)
        self.assertEqual(self.child_calls, [self.data_dir])
        self.assertFalse(dialog.isModal())
        self.assertTrue(dialog.isVisible())
        self.assertIn("종합 결과: OK", dialog.body.toPlainText())
        self.assertEqual(dialog.state_chip.kind, "tier_normal")
        self.assertTrue(dialog.rerun_btn.isEnabled())

    def test_a_child_that_died_is_one_line_and_the_window_lives(self):
        dialog = self.press(diagnostics.ChildReport(
            None, "점검 프로세스가 비정상으로 끝났습니다: 신호 11 (SIGSEGV)", -11, 3.0))
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.state_chip.kind, "tier_emergency")
        self.assertIn("신호 11", dialog.text())

    def test_problems_are_counted_on_the_chip(self):
        dialog = self.press(diagnostics.ChildReport(
            False, "Python: 3.10.9 (필요: 3.12+) - FAIL\n화면 플러그인: 사용 불가 (x)\n종합 결과: FAIL", 1))
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.state_chip.kind, "tier_warn")
        self.assertIn("2", dialog.state_chip.text())

    def test_pressing_again_brings_the_same_window_and_checks_again(self):
        first = self.press(diagnostics.ChildReport(True, "종합 결과: OK", 0))
        self.addCleanup(first.close)
        first.close()
        again = self.press(diagnostics.ChildReport(True, "종합 결과: OK", 0))
        self.assertIs(again, first)
        self.assertTrue(again.isVisible())
        self.assertEqual(len(self.child_calls), 2)

    def test_it_names_its_own_screen_library_and_the_last_crash(self):
        crash = applog.read_crash(
            "# 창 시작 2026-12-16 14:03:11 판 2026.12.16.8 pid 1\nFatal Python error: Segmentation fault\n\n"
            "Current thread 0x1 (most recent call first):\n"
            '  File "/app/smvwp/gui/main_window.py", line 2572 in _open_diagnostics\n')
        with patch.object(applog, "last_seen_crash", lambda *args: crash):
            dialog = self.press(diagnostics.ChildReport(True, "종합 결과: OK", 0))
        self.addCleanup(dialog.close)
        from smvwp import qt

        self.assertIn(qt.BINDING, dialog.self_label.text())
        self.assertIn("main_window.py:2572 _open_diagnostics", dialog.crash_label.text())
        self.assertIn("Segmentation fault", dialog.text())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
