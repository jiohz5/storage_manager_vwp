"""표를 채운 뒤 줄은 한 번만 세우고, 사람이 고른 정렬은 지킨다 (2026-12-29 실기 `W-GTKZQ-6HWQ8`).

창이 `run 폴더별` 표의 `setSortingEnabled(True)` 에서 1초 넘게 멈췄다. 정렬을 켜면 Qt 가 지금 고른 칸으로 한 번
세우는데 바로 뒤에 `sortItems` 로 또 세웠다 - 줄 견주기가 파이썬(`NumericItem.__lt__`)이라 두 배가 그대로 든다.
또 새로 읽을 때마다 (백업 칸이 바뀌어도) 크기 순으로 돌아가 사람이 누른 정렬이 사라졌다.
"""

from __future__ import annotations

import random
import unittest
from unittest.mock import patch

from smvwp.qt.QtCore import Qt

from smvwp import i18n
from tests.test_gui_smoke import _app

GB = 1024 * 1024
ROWS = 60


def _run_rows(count=ROWS):
    dice = random.Random(3)
    rows = [{"path": f"/p/t{index % 7}/{dice.randrange(1000):03d}_run_{index}", "kb": dice.randrange(1, 900) * GB,
             "prev": dice.randrange(1, 900) * GB, "note": "", "files": dice.randrange(9999), "newest": None,
             "cold": None} for index in range(count)]
    return {"rows": sorted(rows, key=lambda row: -row["kb"]), "count": count, "kb": 1, "compared": True}


class RunTableTests(unittest.TestCase):
    def setUp(self):
        from smvwp.gui import scan_pages

        _app()
        i18n.set_language("ko")
        self.pages = scan_pages
        self.page = scan_pages.RunsPage()
        self.addCleanup(self.page.deleteLater)
        self.page.paths.start_owners = lambda *args, **kwargs: None
        self.page.resize(1100, 700)
        self.page.show()
        self.addCleanup(self.page.hide)

    def fill(self, runs=None):
        self.page.show_runs([("p", "/p", runs or _run_rows(), 10 ** 12)], "p")

    def column(self, column):
        table = self.page.table
        return [table.item(row, column)._value for row in range(table.rowCount())]

    def test_the_rows_are_sorted_once(self):
        moved = []      # 정렬은 C++ 라 직접 못 센다 - 표가 '차례가 바뀌었다' 고 알리는 수로
        self.page.table.model().layoutChanged.connect(lambda *args: moved.append(1))
        self.fill()
        self.assertEqual(len(moved), 1, "줄 세우기는 한 번")
        self.assertEqual(self.column(self.pages.RUN_SIZE), sorted(self.column(self.pages.RUN_SIZE), reverse=True))

    def test_the_widths_are_measured_once(self):
        from smvwp.gui import widgets

        self.fill()
        _app().processEvents()
        table, asked = self.page.table, []
        ways = {column: 1 for column in range(table.columnCount())}
        for column, _how in table.column_fit._folds:
            ways[column] += 1      # 접었을 때의 폭도 같이 재어 둔다
        real = {name: getattr(widgets.CellDelegate, name) for name in ("sizeHint", "natural_width")}

        def counting(name):
            return lambda delegate, *args: (asked.append(name), real[name](delegate, *args))[1]

        with patch.object(widgets.CellDelegate, "sizeHint", counting("sizeHint")), \
                patch.object(widgets.CellDelegate, "natural_width", counting("natural_width")):
            self.fill()
        self.assertTrue(asked)
        self.assertLessEqual(len(asked), widgets.CellDelegate.LONGEST * sum(ways.values()),
                             "칸마다 글이 가장 긴 몇 줄만, 한 번만 잰다")

    def test_a_sort_the_person_chose_survives_a_refresh(self):
        self.fill()
        table = self.page.table
        table.horizontalHeader().setSortIndicator(self.pages.RUN_FILES, Qt.AscendingOrder)
        self.assertEqual(self.column(self.pages.RUN_FILES), sorted(self.column(self.pages.RUN_FILES)))
        self.fill(_run_rows(ROWS + 5))
        self.assertEqual(table.horizontalHeader().sortIndicatorSection(), self.pages.RUN_FILES)
        self.assertEqual(self.column(self.pages.RUN_FILES), sorted(self.column(self.pages.RUN_FILES)))


class EveryTableTests(unittest.TestCase):
    def test_no_table_is_sorted_twice_in_a_row(self):
        """정렬을 켠 바로 다음 줄에서 또 세우지 않는다 - `widgets.sort_rows` 를 쓴다."""

        from pathlib import Path

        import smvwp.gui

        twice = []
        for path in Path(smvwp.gui.__file__).parent.glob("*.py"):
            lines = path.read_text(encoding="utf-8").splitlines()
            for number, (line, following) in enumerate(zip(lines, lines[1:]), 1):
                if "setSortingEnabled(True)" in line and ".sortItems(" in following:
                    twice.append(f"{path.name}:{number}")
        self.assertEqual(twice, [])

    def test_the_helper_uses_the_default_until_someone_picks(self):
        from smvwp.gui import widgets

        _app()
        table = widgets.read_only_table(2, stretch_column=0)
        self.addCleanup(table.deleteLater)

        def fill(values):
            table.setSortingEnabled(False)
            table.setRowCount(len(values))
            for row, value in enumerate(values):
                table.setItem(row, 0, widgets.NumericItem(str(value), value))
                table.setItem(row, 1, widgets.NumericItem(str(-value), -value))
            widgets.sort_rows(table, 0)
            return [table.item(row, 0)._value for row in range(table.rowCount())]

        self.assertEqual(fill([1, 3, 2]), [3, 2, 1])
        self.assertEqual(fill([4, 9, 5]), [9, 5, 4])
        table.horizontalHeader().setSortIndicator(0, Qt.AscendingOrder)
        self.assertEqual(fill([4, 9, 5]), [4, 5, 9], "사람이 바꾼 차례")
        table.horizontalHeader().setSortIndicator(0, Qt.DescendingOrder)
        self.assertEqual(fill([1, 7]), [7, 1])


if __name__ == "__main__":
    unittest.main()
