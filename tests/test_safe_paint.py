"""그리기 안의 예외가 창을 죽이지 않는다 (`smvwp.gui.paint_guard.safe_paint`).

2026-12-17 실기 (PySide6) - 지난밤 시간 막대의 눈금 셈이 AttributeError 를 냈는데, 그것이
`paintEvent` 안이라 PySide6 는 'Error calling Python override of QWidget::paintEvent()' 를 찍고 넘어갔고,
그 사이 열린 QPainter 가 닫히지 않아 'QPaintDevice: Cannot destroy paint device that is being painted'
뒤 세그폴트로 창이 꺼졌다 (PyQt5 는 같은 예외에 qFatal 로 끝낸다). 그리기 하나의 잘못이 창 전체를
죽이지 않게 - 모든 `paintEvent` 가 덮개를 쓴다.
"""

import ast
import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover - Qt 없는 환경
    HAVE_QT = False


def _decorated(node: ast.FunctionDef) -> bool:
    for decorator in node.decorator_list:
        name = decorator.attr if isinstance(decorator, ast.Attribute) else getattr(decorator, "id", "")
        if name == "safe_paint":
            return True
    return False


class EveryPaintEventIsGuardedTests(unittest.TestCase):
    def test_every_paint_event_wears_safe_paint(self):
        bare = []
        for path in sorted((ROOT / "smvwp").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == "paintEvent" and not _decorated(node):
                    bare.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno}")
        self.assertEqual(bare, [], "덮개(`@safe_paint`) 없는 paintEvent")


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class SafePaintTests(unittest.TestCase):
    def setUp(self):
        from tests.test_gui_smoke import _app

        _app()

    def broken_widget(self):
        from smvwp.gui.paint_guard import safe_paint
        from smvwp.qt.QtGui import QPainter
        from smvwp.qt.QtWidgets import QWidget

        painters = []

        class Broken(QWidget):
            calls = 0

            @safe_paint
            def paintEvent(self, _event):  # noqa: N802 - Qt 규약
                type(self).calls += 1
                painter = QPainter(self)
                painters.append(painter)
                raise AttributeError("그리다 틀림")

        widget = Broken()
        self.addCleanup(widget.deleteLater)
        widget.resize(60, 20)
        return widget, painters

    def test_an_error_while_painting_closes_the_painter_and_is_logged_once(self):
        widget, painters = self.broken_widget()
        with self.assertLogs("smvwp.gui.paint_guard", "ERROR") as logs:
            self.assertFalse(widget.grab().isNull())
            widget.grab()
        self.assertEqual(type(widget).calls, 2)
        self.assertEqual(len(logs.records), 1, "초에 수십 번 그린다 - 한 번만 남긴다")
        self.assertIn("Broken", logs.output[0])
        self.assertTrue(painters)
        self.assertFalse(any(painter.isActive() for painter in painters))

    def test_a_good_paint_is_left_alone(self):
        from smvwp.gui.paint_guard import safe_paint
        from smvwp.qt.QtGui import QColor, QPainter
        from smvwp.qt.QtWidgets import QWidget

        class Good(QWidget):
            @safe_paint
            def paintEvent(self, _event):  # noqa: N802 - Qt 규약
                painter = QPainter(self)
                painter.fillRect(self.rect(), QColor("#000000"))
                painter.end()

        widget = Good()
        self.addCleanup(widget.deleteLater)
        widget.resize(10, 10)
        self.assertEqual(widget.grab().toImage().pixelColor(5, 5).name(), "#000000")
        self.assertEqual(Good.paintEvent.__name__, "paintEvent")


if __name__ == "__main__":
    unittest.main()
