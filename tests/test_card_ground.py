"""카드 위에 얹은 것은 제 바탕을 칠하지 않는다 - 회색(어두운 화면에서는 검은) 네모가 뜨지 않는다 (2027-01 화면 점검)."""

import re
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from smvwp import i18n
from tests.support import boxes_on
from tests.test_gui_smoke import _app, _GuiCase

GUI = Path(__file__).resolve().parent.parent / "smvwp" / "gui"


class _Case(_GuiCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(i18n.set_language, i18n.DEFAULT_LANGUAGE)

    def on_card(self, *widgets, width=420, height=220):
        from smvwp.qt.QtWidgets import QFrame, QVBoxLayout

        card = QFrame()
        self.addCleanup(card.deleteLater)
        card.setObjectName("card")
        box = QVBoxLayout(card)
        box.setContentsMargins(24, 24, 24, 24)
        for widget in widgets:
            box.addWidget(widget)
        card.resize(width, height)
        card.show()
        for _turn in range(4):
            _app().processEvents()
        return card

    def both_looks(self):
        from smvwp.gui import theme

        def back_to_light():
            theme.use(theme.LIGHT)
            theme.restyle(_app())

        self.addCleanup(back_to_light)
        for look in (theme.LIGHT, theme.DARK):
            theme.use(look)
            theme.restyle(_app())
            yield look


class PartsOnACardTests(_Case):
    def test_small_controls_show_the_card_through(self):
        from smvwp.qt.QtWidgets import QCheckBox, QRadioButton, QToolButton

        for look in self.both_looks():
            button = QToolButton()
            button.setText("자세히")
            parts = [QCheckBox("줄어든 것도"), QRadioButton("이레"), button]
            with self.subTest(look=look):
                self.assertEqual(boxes_on(self.on_card(*parts)), [])

    def test_a_scroll_area_shows_the_card_through(self):
        """안에 직접 그리는 위젯을 담아도 - `setWidget` 이 그 위젯에 바탕을 칠하게 한다."""

        from smvwp.gui import widgets
        from smvwp.gui.overview_widgets import RunTimeline
        from smvwp.qt.QtWidgets import QLabel, QVBoxLayout, QWidget

        for look in self.both_looks():
            tall = QWidget()
            box = QVBoxLayout(tall)
            for at in range(30):
                box.addWidget(QLabel(f"줄 {at}"))
            for inner in (RunTimeline(), tall):
                with self.subTest(look=look, inner=type(inner).__name__):
                    self.assertEqual(boxes_on(self.on_card(widgets.clear_scroll(inner))), [])

    def test_the_corner_between_two_scroll_bars_too(self):
        from smvwp.gui import theme, widgets
        from smvwp.qt.QtGui import QColor
        from smvwp.qt.QtWidgets import QWidget

        for look in self.both_looks():
            wide = QWidget()
            wide.setFixedSize(900, 900)
            area = widgets.clear_scroll(wide, sideways=True)
            card = self.on_card(area)
            image = card.grab().toImage()
            at = area.mapTo(card, area.rect().bottomRight())
            with self.subTest(look=look):
                self.assertNotEqual(image.pixel(at.x() - 4, at.y() - 4), QColor(theme.BG).rgb())

    def test_scroll_areas_are_made_in_one_place(self):
        """여덟 곳이 꾸밈 글 한 줄을 베껴 쓰고, 둘은 빠뜨려 바탕이 칠해졌다."""

        hand_made = [f"{path.name}:{number}" for path in sorted(GUI.glob("*.py")) if path.name != "widgets.py"
                     for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                     if re.search(r"\bQScrollArea\(\)", line)]
        self.assertEqual(hand_made, [])


class NightStripTests(_Case):
    def test_the_summary_strip_is_not_a_grey_band(self):
        """요약의 '지난밤' 줄 - 그림 뒤가 통째로 회색 띠였다."""

        from smvwp.gui.summary_page import SummaryPage

        for look in self.both_looks():
            page = SummaryPage()
            card = self.on_card(page, width=1100, height=700)
            start = datetime(2027, 1, 4, 22)
            page.night_line.set_story(start, start + timedelta(hours=8), 2, [])
            page.night_box.setVisible(True)
            page.night_scroll.setVisible(True)
            for _turn in range(4):
                _app().processEvents()
            with self.subTest(look=look):
                self.assertEqual(boxes_on(card), [])


if __name__ == "__main__":
    unittest.main()
