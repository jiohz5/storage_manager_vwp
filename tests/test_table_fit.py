"""표의 칸 폭 나누기와 단추 줄 접기 - 이름(경로)이 늘 읽히고, 접은 것은 사라지지 않는다 (2027-01 화면 점검).

1280 폭 창에서 큰 폴더 표의 이름 칸은 `…/` 만, run 표는 `…/…` 만 남았다 - 다른 칸이 먼저 제 폭을 다 가졌기 때문이다.
같은 창의 영어 화면에서는 실행 단추의 글이 양쪽에서 잘려 'accounts and scar' 였다.
"""

from __future__ import annotations

import unittest

from smvwp import i18n
from tests.test_gui_smoke import _app

NAME, SIZE, NOTE, OWNER = range(4)
GB = 1024 * 1024


def _settle():
    for _ in range(3):
        _app().processEvents()


class ColumnFitTests(unittest.TestCase):
    def setUp(self):
        from smvwp.gui import table_fit, widgets

        _app()
        i18n.set_language("ko")
        self.fit_module, self.widgets = table_fit, widgets

    def table(self, width, names=("PROJECT/LAYOUT/12_run_1224_final/CROSSCHECK", "lib/pdk"), **fit):
        """이름 · 크기(막대) · 알약 옆의 말 · 주인, 네 칸짜리 표."""

        from smvwp.qt.QtWidgets import QTableWidgetItem

        table = self.widgets.read_only_table(headers=["이름", "크기", "근거", "주인"], stretch_column=None)
        self.addCleanup(table.deleteLater)
        cells = self.widgets.CellDelegate(table)
        table.setItemDelegate(cells)
        fit = {"folds": [(SIZE, self.fit_module.BAR), (NOTE, self.fit_module.WORDS), (OWNER, self.fit_module.HIDE)],
               **fit}
        self.fit_module.ColumnFit(table, NAME, **fit)
        with self.widgets.TableHold(table):
            table.setRowCount(len(names))
            for row, name in enumerate(names):
                path = QTableWidgetItem(name)
                path.setData(cells.PATH_ROLE, True)
                table.setItem(row, NAME, path)
                size = self.widgets.NumericItem(f"{9 * 11 ** row}.0 GB", row)
                size.setData(cells.BAR_ROLE, (1.0 - row * 0.5, "accent"))
                table.setItem(row, SIZE, size)
                note = QTableWidgetItem("BACKUP 있음 78.8 GB - 백업 쪽에서 못 찾음")
                note.setData(cells.CHIP_ROLE, ("백업 계정에 없음", "tier_warn"))
                table.setItem(row, NOTE, note)
                owner = QTableWidgetItem(f"user{row}")
                owner.setData(cells.OWNER_ROLE, True)
                table.setItem(row, OWNER, owner)
        table.resize(width, 300)
        table.show()
        _settle()
        return table

    def need(self, table, column, how=""):
        cells, model = table.itemDelegate(), table.model()
        return max(cells.natural_width(model.index(row, column), table.font(), how) for row in range(table.rowCount()))

    def test_the_name_keeps_its_share_and_nothing_is_pushed_out_sideways(self):
        table = self.table(1400)
        whole = self.need(table, NAME)
        folds = []
        for width in range(1400, 440, -60):
            table.resize(width, 300)
            _settle()
            with self.subTest(width=width):
                self.assertGreaterEqual(table.columnWidth(NAME), min(260, whole))
                self.assertEqual(table.horizontalScrollBar().maximum(), 0)
                for column in (SIZE, NOTE, OWNER):
                    how = table.column_fit.folded.get(column, "")
                    if how != self.fit_module.HIDE:
                        self.assertGreaterEqual(table.columnWidth(column), self.need(table, column, how), column)
            folds.append(tuple(table.column_fit.folded))
        self.assertEqual(folds[0], ())
        self.assertEqual(folds[-1], (SIZE, NOTE, OWNER), "정한 차례로 - 막대, 말, 그다음이 칸")
        self.assertEqual(folds, sorted(folds, key=len), "좁아질수록 더 접을 뿐, 오락가락하지 않는다")

    def test_what_was_folded_comes_back_and_is_named_meanwhile(self):
        table = self.table(480)
        self.assertTrue(table.isColumnHidden(OWNER))
        self.assertIn("주인", table.horizontalHeaderItem(NAME).toolTip())
        table.resize(1300, 300)
        _settle()
        self.assertFalse(table.isColumnHidden(OWNER))
        self.assertEqual((table.column_fit.folded, table.horizontalHeaderItem(NAME).toolTip()), ({}, ""))
        self.assertEqual(table.itemDelegate().folds, {})

    def test_short_names_do_not_hold_more_than_they_need(self):
        """이름이 다 짧으면 260 을 붙잡지 않는다 - 다른 칸을 괜히 접는다."""

        table = self.table(560, names=("lib", "pdk"))
        self.assertNotIn(OWNER, table.column_fit.folded)

    def test_the_leftover_goes_to_the_bar_up_to_its_limit_then_to_the_name(self):
        table = self.table(1500, grow={SIZE: 300})
        self.assertEqual(table.columnWidth(SIZE), 300)
        self.assertEqual(sum(table.columnWidth(column) for column in range(4)), table.viewport().width())
        plain = self.table(1500)
        self.assertEqual(plain.columnWidth(SIZE), self.need(plain, SIZE))

    def test_a_long_text_column_has_a_ceiling(self):
        table = self.table(1500, most={NOTE: 200})
        self.assertEqual(table.columnWidth(NOTE), 200)

    def test_a_width_set_by_hand_stays(self):
        table = self.table(1200)
        table.horizontalHeader().resizeSection(SIZE, 333)
        _settle()
        self.assertEqual(table.columnWidth(SIZE), 333)
        table.resize(1250, 300)
        _settle()
        table.column_fit.now()
        self.assertEqual(table.columnWidth(SIZE), 333)
        self.assertEqual(sum(table.columnWidth(column) for column in range(4)), table.viewport().width())

    def test_a_column_the_page_left_out_is_not_a_folded_one(self):
        """줄마다 빈 칸 - 목록에도 없고 '접었다' 고 말하지도 않는다. 창을 넓혀도 돌아오지 않는다."""

        table = self.table(1300)
        table.column_fit.leave_out(NOTE, True)
        table.column_fit.now()
        _settle()
        self.assertTrue(table.isColumnHidden(NOTE))
        self.assertFalse(table.column_fit.hides(NOTE))
        self.assertEqual(table.horizontalHeaderItem(NAME).toolTip(), "")
        table.column_fit.leave_out(NOTE, False)
        table.column_fit.now()
        self.assertFalse(table.isColumnHidden(NOTE))

    def test_a_table_not_laid_out_yet_waits(self):
        table = self.table(120)
        self.assertEqual(table.column_fit.folded, {})
        table.resize(480, 300)
        _settle()
        self.assertIn(OWNER, table.column_fit.folded)

    def test_longer_headers_are_measured_again(self):
        """한국어 -> 영어 - 머리글이 길어지면 칸도 넓어진다."""

        table = self.table(1300)
        before = table.columnWidth(OWNER)
        table.setHorizontalHeaderLabels(["Name", "Size", "Why", "Somebody who owns the folder"])
        _settle()
        self.assertGreater(table.columnWidth(OWNER), before + 50)

    def test_every_bar_of_a_column_runs_on_the_same_track(self):
        """막대는 견주려고 세운다 - 글이 길다고 길이 짧으면 꽉 찬 `99.0 GB` 가 꽉 찬 `9.0 GB` 보다 짧았다."""

        from smvwp.qt.QtCore import QRectF

        table = self.table(1300)
        cells, model = table.itemDelegate(), table.model()
        tracks = {cells.bar_track(QRectF(0, 0, 300, 34), model.index(row, SIZE), table.item(row, SIZE).text(),
                                  table.font()).width() for row in range(2)}
        self.assertEqual(len(tracks), 1)
        self.assertGreater(tracks.pop(), 100)
        table.item(0, SIZE).setText("12,345,678.0 GB")
        self.assertEqual(len({cells.bar_track(QRectF(0, 0, 300, 34), model.index(row, SIZE), table.item(row, SIZE).text(),
                                              table.font()).width() for row in range(2)}), 1, "글이 바뀌면 다시 잰다")


class FoldRowTests(unittest.TestCase):
    def setUp(self):
        from smvwp.gui.fold_row import FoldingButton, FoldRow
        from smvwp.gui.widgets import ElidedLabel

        _app()
        self.row = FoldRow(keep=120)
        self.addCleanup(self.row.deleteLater)
        self.note = ElidedLabel("run 폴더 13개 · 일부만 읽은 곳 2곳")
        self.row.addWidget(self.note, 1)
        self.buttons = [FoldingButton(icon, text) for icon, text in
                        (("users", "Pick owners"), ("list", "View list"), ("play", "Choose accounts and scan now"))]
        self.buttons[1].setToolTip("목록을 글로 봅니다")
        for button in self.buttons:
            self.row.addWidget(button)
        self.row.fold_first(self.buttons[1], self.buttons[0])

    def at(self, width):
        self.row.resize(width, 40)
        self.row.show()
        _settle()
        return [button.is_folded() for button in self.buttons]

    def test_no_text_is_ever_cut(self):
        for width in range(900, 260, -40):
            self.at(width)
            with self.subTest(width=width):
                for button in self.buttons:
                    self.assertGreaterEqual(button.width(), button.sizeHint().width())
                right = max(button.geometry().right() for button in self.buttons)
                self.assertLess(right, self.row.width(), "줄 밖으로 나가지 않는다")

    def test_folds_in_the_given_order_and_back(self):
        self.assertEqual(self.at(900), [False, False, False])
        states = [self.at(width) for width in range(900, 260, -20)]
        seen = [state for at, state in enumerate(states) if not at or state != states[at - 1]]
        self.assertEqual(seen, [[False, False, False], [False, True, False], [True, True, False], [True, True, True]])
        self.assertEqual(self.at(900), [False, False, False])

    def test_a_folded_button_still_says_its_name(self):
        self.at(280)
        button = self.buttons[1]
        self.assertTrue(button.is_folded() and not button.icon().isNull())
        self.assertEqual((button.text(), button.accessibleName()), ("View list", "View list"))
        self.assertEqual(button.toolTip(), "View list\n\n목록을 글로 봅니다")
        self.at(900)
        self.assertTrue(button.icon().isNull())
        self.assertEqual(button.toolTip(), "목록을 글로 봅니다")

    def test_a_longer_name_or_a_shown_button_refits(self):
        self.buttons[2].hide()
        self.at(470)
        self.assertEqual([button.is_folded() for button in self.buttons[:2]], [False, False])
        self.buttons[2].show()
        _settle()
        self.assertTrue(self.buttons[1].is_folded())
        self.assertLess(self.buttons[2].geometry().right(), self.row.width())

    def test_the_row_lets_the_window_shrink(self):
        self.assertLess(self.row.minimumSizeHint().width(), 400)


if __name__ == "__main__":
    unittest.main()
