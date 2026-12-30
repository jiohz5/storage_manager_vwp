"""크기를 색으로 - 단위 알약과 run 트리의 몫 열기 (2026-12-18).

사용자:
- "표현에서 항상 단위 GB · TB · MB 별 컬러 알약 아이콘을 적용해 둬, 눈에 띄게 단위가" - `1.2 TB` 와
  `1.2 GB` 는 글자로 한 자 차이라 훑을 때 같아 보였다.
- "우클릭 'run 안 보기' 는 'Run 디렉토리 트리구조로 살펴보기' 로 변경. 그 안에 용량별 색상
  하이라이트로 해 주고, 비중으로" - run 안 몫이 큰 폴더가 줄 색으로 보이게.
"""

from __future__ import annotations

import itertools
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import i18n

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover - Qt 없는 환경
    HAVE_QT = False

GB = 1024 * 1024

# 색약에게 보이는 색 (Machado 2009, 가장 심한 정도) - 선형 RGB 에 곱한다
EYES = {
    "보통": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "적색약": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "녹색약": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
    "청색약": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602), (0.004733, 0.691367, 0.303900)),
}


def _seen(colour, eye):
    """그 눈에 보이는 색의 OKLab x 100."""

    channels = [int(colour[at:at + 2], 16) / 255 for at in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    red, green, blue = (min(1.0, max(0.0, sum(a * b for a, b in zip(row, linear)))) for row in EYES[eye])
    cone = [value ** (1 / 3) for value in (
        0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue,
        0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue,
        0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue)]
    return [100 * sum(a * b for a, b in zip(row, cone)) for row in (
        (0.2104542553, 0.7936177850, -0.0040720468), (1.9779984951, -2.4285922050, 0.4505937099),
        (0.0259040371, 0.7827717662, -0.8086757660))]


def apart(one, other, eye="보통"):
    return sum((a - b) ** 2 for a, b in zip(_seen(one, eye), _seen(other, eye))) ** 0.5


class UnitSplitTests(unittest.TestCase):
    def test_size_texts_split_into_number_and_unit(self):
        from smvwp.gui import widgets

        for text, expected in (("3.2 TB", ("3.2", "TB")), ("512 KB", ("512", "KB")),
                               ("+1,024.0 GB", ("+1,024.0", "GB")), ("-307.2 MB", ("-307.2", "MB")),
                               ("2.0 PB", ("2.0", "PB"))):
            with self.subTest(text=text):
                self.assertEqual(widgets.unit_pieces(text), [expected])

    def test_other_texts_are_left_alone(self):
        from smvwp.gui import widgets

        for text in ("TB", "proj", "60%", "BACKUP 있음 100.0 GB · 백업 쪽 60.0 GB (60%)", "", None, 12):
            with self.subTest(text=text):
                self.assertIsNone(widgets.unit_pieces(text))

    def test_a_size_with_words_after_it_gives_every_unit(self):
        """현황의 잰 합계 칸 (2026-12-30) - 알약이 마지막 값(df)에만 붙어 정작 잰 합계가 묻혔다."""

        from smvwp.gui import widgets

        for text, expected in (
                ("22.0 TB · 그 뒤 +40.0 GB · df 16.1 TB",
                 [("22.0", "TB"), (" · 그 뒤 +40.0", "GB"), (" · df 16.1", "TB")]),
                ("900.0 GB · 그 뒤 변화 없음", [("900.0", "GB"), (" · 그 뒤 변화 없음", "")]),
                ("3.2 TB", [("3.2", "TB")]), ("지난번 +1.0 GB", [("지난번 +1.0", "GB")]),
                ("BACKUP 있음 100.0 GB · 백업 쪽 60.0 GB (60%)", None), ("proj", None), ("", None), (None, None)):
            with self.subTest(text=text):
                self.assertEqual(widgets.unit_pieces(text), expected)

    def test_every_unit_has_a_clearly_different_colour(self):
        """2026-12-29 사용자 "TB GB 등 단위가 색상이 비슷해서 좀 명확히 다른 색상으로" - 남보라 한 색조의 진하기로만 갈려
        KB 와 MB 는 거의 같은 색, MB 와 GB 도 이웃이었다. 색약에게도 갈려야 한다."""

        from smvwp.gui import theme, widgets

        for name, tokens in (("밝은 화면", theme.LIGHT_TOKENS), ("어두운 화면", theme.DARK_TOKENS)):
            colours = {unit: tokens["CHIPS"][kind][0] for unit, kind in widgets.UNIT_KINDS.items()}
            self.assertEqual(len(colours), 5)
            for one, other in itertools.combinations(colours, 2):
                for eye in EYES:
                    with self.subTest(theme=name, units=f"{one} {other}", eye=eye):
                        self.assertGreater(apart(colours[one], colours[other], eye), 15 if eye == "보통" else 10)

    def test_mb_gb_and_tb_each_have_their_own_hue(self):
        from smvwp.gui import theme

        for tokens in (theme.LIGHT_TOKENS, theme.DARK_TOKENS):
            hues = []
            for unit in ("unit_mb", "unit_gb", "unit_tb"):
                red, green, blue = (int(tokens["CHIPS"][unit][0][at:at + 2], 16) for at in (1, 3, 5))
                hues.append(max((red, "빨강 쪽"), (green, "초록 쪽"), (blue, "파랑 쪽"))[1])
            self.assertEqual(len(set(hues)), 3, hues)


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class UnitPillPaintTests(unittest.TestCase):
    def setUp(self):
        from tests.test_gui_smoke import _app

        _app()
        i18n.set_language("ko")

    def table(self, text):
        from smvwp.gui import widgets
        from smvwp.qt.QtWidgets import QTableWidgetItem

        table = widgets.read_only_table(1, stretch_column=None)
        self.addCleanup(table.close)
        table.setRowCount(1)
        item = QTableWidgetItem(text)
        table.setItem(0, 0, item)
        table.setColumnWidth(0, 200)
        table.resize(260, 80)
        return table

    def colours_in(self, table):
        from smvwp.qt.QtGui import QColor

        image = table.viewport().grab().toImage()
        rect = table.visualRect(table.model().index(0, 0))
        return {QColor(image.pixel(x, y)).name()
                for x in range(rect.left(), rect.right()) for y in range(rect.top(), rect.bottom())}

    def test_every_read_only_table_draws_size_units_as_pills(self):
        """표는 전부 `read_only_table` 로 만든다 - 거기 거는 칸 그리기가 단위 알약을 그린다."""

        from smvwp.gui import theme, widgets

        table = self.table("3.2 TB")
        self.assertIsInstance(table.itemDelegate(), widgets.UnitDelegate)
        self.assertIn(theme.CHIPS["unit_tb"][0], self.colours_in(table), "TB 알약 바탕이 칸에 없다")
        other = self.table("3.2 GB")
        self.assertNotIn(theme.CHIPS["unit_tb"][0], self.colours_in(other))
        self.assertIn(theme.CHIPS["unit_gb"][0], self.colours_in(other))

    def test_words_after_a_size_do_not_take_its_pill_away(self):
        from smvwp.gui import theme

        tera, giga = theme.CHIPS["unit_tb"][0], theme.CHIPS["unit_gb"][0]
        self.assertIn(tera, self.colours_in(self.table("3.2 TB · 그 뒤 변화 없음")))
        both = self.colours_in(self.table("3.2 TB · 그 뒤 +40.0 GB"))
        self.assertIn(tera, both)
        self.assertIn(giga, both)

    def test_plain_text_is_drawn_by_qt_as_before(self):
        from unittest.mock import patch

        from smvwp.gui import widgets

        table = self.table("proj")
        with patch.object(widgets.CellDelegate, "paint") as ours:
            table.viewport().grab()
        ours.assert_not_called()

    def test_the_column_is_wide_enough_for_the_pill(self):
        from smvwp.gui import widgets
        from smvwp.qt.QtGui import QFont, QFontMetrics
        from smvwp.qt.QtWidgets import QStyleOptionViewItem

        table = self.table("1,023.9 TB")
        option = QStyleOptionViewItem()
        option.font = table.font()
        index = table.model().index(0, 0)
        hint = table.itemDelegate().sizeHint(option, index).width()
        plain = QFontMetrics(QFont(table.font())).horizontalAdvance("1,023.9")
        self.assertGreaterEqual(hint, plain + widgets.UNIT_GAP + widgets.unit_width("TB", table.font()))
        text = "22.0 TB · 그 뒤 +40.0 GB · df 16.1 TB"
        hint = table.itemDelegate().sizeHint(option, self.table(text).model().index(0, 0)).width()
        self.assertGreaterEqual(hint, widgets.sized_width(widgets.unit_pieces(text), table.font()))


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class RunTreeTests(unittest.TestCase):
    ROWS = [
        {"path": "/p/t/01_run_a/sim", "size_kb": 400 * GB, "depth": 4, "file_count": 9,
         "newest_mtime": None, "cold_kb": None},
        {"path": "/p/t/01_run_a/work", "size_kb": 160 * GB, "depth": 4, "file_count": 9,
         "newest_mtime": None, "cold_kb": None},
        {"path": "/p/t/01_run_a/work/pnr", "size_kb": 40 * GB, "depth": 5, "file_count": 9,
         "newest_mtime": None, "cold_kb": None},
        {"path": "/p/t/01_run_a/log", "size_kb": 10 * GB, "depth": 4, "file_count": 9,
         "newest_mtime": None, "cold_kb": None},
    ]

    def setUp(self):
        from tests.test_gui_smoke import _app
        from smvwp.gui.scan_pages import RunsPage

        _app()
        i18n.set_language("ko")
        self.page = RunsPage()
        self.addCleanup(self.page.close)

    def test_the_menu_and_the_window_say_directory_tree(self):
        self.assertEqual(i18n.t("runs.inside.open"), "Run 디렉토리 트리구조로 살펴보기")
        self.page.enable_inside(True)
        self.assertEqual(self.page.inside_btn.text(), "Run 디렉토리 트리구조로 살펴보기")
        [(label, _call, _shown, _icon)] = self.page.paths.menu_actions
        self.assertEqual(label(), "Run 디렉토리 트리구조로 살펴보기")
        self.assertIn("트리구조", i18n.t("runs.inside.window"))

    def test_rows_are_coloured_by_their_share_of_the_run(self):
        from smvwp.gui import theme, widgets
        from smvwp.gui.scan_pages import IN_FOLDER, IN_SHARE, IN_SIZE, SHARE_LEVEL_ROLE
        from smvwp.qt.QtCore import Qt

        panel = self.page.inside
        panel.show_rows("/p/t/01_run_a", "t / 01_run_a", 800 * GB, self.ROWS, GB)
        tree = panel.tree
        sim, work, log = (tree.topLevelItem(index) for index in range(3))
        pnr = work.child(0)
        # 400/800 = 50% · 160/800 = 20% · 40/800 = 5% · 10/800 ≈ 1%
        self.assertEqual([item.data(IN_FOLDER, SHARE_LEVEL_ROLE) for item in (sim, work, pnr, log)],
                         [3, 2, 1, 0])
        self.assertEqual(sim.background(IN_SIZE).color().name(), theme.SHARE_HEAT[0][1])
        self.assertEqual(sim.background(IN_FOLDER).color().name(), theme.SHARE_HEAT[0][1], "줄 전체")
        self.assertEqual(pnr.background(IN_FOLDER).color().name(), theme.SHARE_HEAT[2][1])
        # PySide6 는 열거형이 0 과 같지 않다 - 클래스에서 읽는다
        self.assertEqual(log.background(IN_FOLDER).style(), Qt.NoBrush, "작은 몫은 칠하지 않는다")
        self.assertEqual(sim.data(IN_SHARE, widgets.CellDelegate.BAR_ROLE), (0.5, "share3"))
        self.assertEqual(widgets.bar_color("share3"), theme.SHARE_HEAT[0][2])
        self.assertEqual(sim.text(IN_SHARE), "50%")

    def test_the_legend_says_what_the_colours_mean(self):
        panel = self.page.inside
        self.assertEqual(panel.legend.text(), "run 안 몫")
        self.assertEqual([chip.text() for chip in panel.legend_chips], ["5%↑", "20%↑", "50%↑"])
        self.assertIn("진할수록", panel.legend_chips[0].toolTip())

    def test_bigger_shares_are_deeper_in_both_themes(self):
        from smvwp.qt.QtGui import QColor

        from smvwp.gui import theme

        light = [QColor(tint).lightness() for _floor, tint, _bar in theme.LIGHT_TOKENS["SHARE_HEAT"]]
        self.assertEqual(light, sorted(light), "밝은 화면 - 큰 몫이 더 어둡다(진하다)")
        dark = [QColor(tint).lightness() for _floor, tint, _bar in theme.DARK_TOKENS["SHARE_HEAT"]]
        self.assertEqual(dark, sorted(dark, reverse=True), "어두운 화면 - 큰 몫이 바탕에서 더 떠오른다")


if __name__ == "__main__":
    unittest.main()
