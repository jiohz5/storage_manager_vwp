"""알약 한 줄(`ChipRow`)과 크기 단위 알약이 요약 띠 · 숫자 카드까지 이어지는가 (2027-01-02).

알약 줄을 네 군데(숫자 카드 · 요약 띠 · 지금 줄 · 부하 시험)가 저마다 만들어, 좁을 때 어디는 잘리고 어디는
숨고 어디는 창을 넓혔다. 크기의 단위는 표에서만 알약이고 표 위의 큰 값에서는 글자였다."""

import unittest
from unittest.mock import patch

from tests.test_gui_smoke import HAVE_QT, _app

WIDE = [("하나하나하나하나", "soft", ""), ("둘둘둘둘둘둘", "done", "둘의 설명"), ("셋셋셋셋셋셋", "stale", "")]


@unittest.skipUnless(HAVE_QT, "GUI 바인딩이 없다")
class ChipRowTests(unittest.TestCase):
    def setUp(self):
        _app()

    def row(self, spare, width):
        from smvwp.gui.overview_widgets import ChipRow
        from smvwp.qt.QtWidgets import QWidget

        host = QWidget()           # 최상위 창이면 Qt 가 알약들의 폭만큼 창을 키운다
        self.addCleanup(host.close)
        host.resize(1000, 40)
        row = ChipRow(host, spare=spare)
        row.set_chips(WIDE)
        row.resize(width, 24)
        host.show()
        _app().processEvents()
        return row

    def shown(self, row):
        return [chip.text() for chip in row.chips if chip.isVisible()]

    def test_shrink_keeps_every_chip(self):
        row = self.row("shrink", 180)
        self.assertEqual(len(self.shown(row)), 3)
        self.assertLessEqual(row.chips[-1].geometry().right(), row.width())

    def test_drop_hides_from_the_back_and_says_so(self):
        row = self.row("drop", 180)
        self.assertEqual(self.shown(row), [WIDE[0][0]])
        self.assertEqual(row.chips[0].width(), row.chips[0].sizeHint().width(), "보이는 것은 줄이지 않는다")
        self.assertIn(WIDE[2][0], row.toolTip())
        row.resize(900, 24)
        _app().processEvents()
        self.assertEqual(len(self.shown(row)), 3)
        self.assertEqual(row.toolTip(), "")

    def test_keep_asks_for_the_whole_width(self):
        from smvwp.gui.overview_widgets import ChipRow

        row = ChipRow(spare="keep", spacing=4)
        self.addCleanup(row.close)
        row.set_chips(WIDE)
        self.assertGreaterEqual(row.minimumSizeHint().width(),
                                sum(chip.sizeHint().width() for chip in row.chips) + 8)

    def test_a_shortened_chip_tells_its_whole_text(self):
        from smvwp.gui import overview_widgets
        from smvwp.qt.QtCore import QEvent, QPoint
        from smvwp.qt.QtGui import QHelpEvent

        chip = overview_widgets.Chip("아주 길어서 줄어드는 알약", "soft")
        self.addCleanup(chip.close)
        chip.setToolTip("설명")
        chip.resize(50, 22)
        asked = QHelpEvent(QEvent.ToolTip, QPoint(3, 3), QPoint(3, 3))
        with patch.object(overview_widgets.QToolTip, "showText") as shown:
            chip.event(asked)
        self.assertEqual(shown.call_args[0][1], "아주 길어서 줄어드는 알약\n설명")
        self.assertEqual(chip.toolTip(), "설명")


@unittest.skipUnless(HAVE_QT, "GUI 바인딩이 없다")
class UnitsEverywhereTests(unittest.TestCase):
    """단위 알약의 색이 정말로 찍히는지 점으로 본다 - 밝은 화면 · 어두운 화면."""

    def setUp(self):
        from smvwp.gui import theme

        _app()
        self.addCleanup(lambda: (theme.use("light"), theme.restyle(_app())))

    def has_unit(self, label, kind):
        from smvwp.gui import theme
        from smvwp.qt.QtGui import QColor

        image = label.grab().toImage()
        want = QColor(theme.CHIPS[kind][0]).rgb()
        return any(image.pixel(x, y) == want for x in range(image.width()) for y in range(image.height()))

    def test_the_band_value_and_line(self):
        from smvwp.gui import theme
        from smvwp.gui.visuals import SummaryBand

        for look in ("light", "dark"):
            theme.use(look)
            theme.restyle(_app())
            band = SummaryBand()
            self.addCleanup(band.close)
            band.set_value("+18.0 GB", theme.CHANGE_UP)
            band.sub.setText("계정 전체 2.1 TB")
            band.resize(900, 90)
            band.show()
            _app().processEvents()
            self.assertTrue(self.has_unit(band.value, "unit_gb"), look)
            self.assertTrue(self.has_unit(band.sub, "unit_tb"), look)
            self.assertEqual(band.value.text(), "+18.0 GB")

    def test_the_card_value_and_detail(self):
        from smvwp.gui.widgets import StatCard

        card = StatCard("증감")
        self.addCleanup(card.close)
        card.show_value("+4.9 GB", "지금 1.3 TB")
        card.resize(320, 90)
        card.show()
        _app().processEvents()
        self.assertTrue(self.has_unit(card.value, "unit_gb"))
        self.assertTrue(self.has_unit(card.detail, "unit_tb"))

    def test_a_wrapped_detail_keeps_its_lines(self):
        """한 줄에 안 드는 설명은 접힌다 - 알약을 그리려고 줄이지 않는다."""

        from smvwp.gui.widgets import SizedLabel

        label = SizedLabel("지난 바퀴와 견주어 가장 많이 변한 폴더이고 지금은 이만큼 · 1.3 TB")
        self.addCleanup(label.close)
        label.setWordWrap(True)
        label.resize(150, label.heightForWidth(150))
        self.assertGreater(label.heightForWidth(150), 2 * label.fontMetrics().height())
        self.assertLess(label.minimumSizeHint().width(), 300)
        self.assertFalse(self.has_unit(label, "unit_tb"))


if __name__ == "__main__":
    unittest.main()
