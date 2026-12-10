"""펼침 목록(콤보 · 메뉴) 모양 (2026-12-08 실기).

둥근 테두리가 네모난 팝업 창 밖으로 삐져나와 보였고, 콤보 목록은 메뉴식으로 그려져 줄이
테두리 없는 흰 단추 더미(원색 파랑 · 모든 줄 굵게)처럼 보였다.
"""

from __future__ import annotations

import re
import unittest

try:
    from smvwp.qt.QtWidgets import QComboBox, QStyle, QStyleOptionComboBox, QStyledItemDelegate
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False


def _block(sheet: str, selector: str) -> str:
    """QSS 에서 `selector {` 로 시작하는 첫 덩어리의 안쪽."""

    found = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", sheet)
    return found.group(1) if found else ""


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class DropdownTests(unittest.TestCase):
    def setUp(self):
        from tests.test_gui_smoke import _app

        self.app = _app()

    def combo(self):
        combo = QComboBox()
        self.addCleanup(combo.deleteLater)
        combo.addItems(["가", "나", "다"])
        combo.ensurePolished()
        return combo

    def test_combo_rows_take_the_stylesheet(self):
        """QSS 의 `::item` (고른 줄 · 올린 줄 · 줄 높이) 은 QStyledItemDelegate 라야 듣는다."""

        self.assertIsInstance(self.combo().itemDelegate(), QStyledItemDelegate)

    def test_the_list_opens_below_as_a_list_not_as_a_menu(self):
        combo = self.combo()
        option = QStyleOptionComboBox()
        option.initFrom(combo)
        self.assertFalse(combo.style().styleHint(QStyle.SH_ComboBox_Popup, option, combo))

    def test_popup_frames_are_square_so_nothing_spills_past_the_line(self):
        sheet = self.app.styleSheet()
        for selector in ("QMenu", "QComboBox QAbstractItemView"):
            with self.subTest(selector=selector):
                block = _block(sheet, "\n" + selector)
                self.assertIn("border-radius: 0px", block, block)

    def test_rows_are_plain_and_the_chosen_one_is_soft(self):
        sheet = self.app.styleSheet()
        self.assertIn("min-height", _block(sheet, "QComboBox QAbstractItemView::item"))
        self.assertIn("background", _block(sheet, "QComboBox QAbstractItemView::item:selected"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
