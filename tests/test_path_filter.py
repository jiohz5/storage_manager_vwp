"""경로 표 거르기 · 정렬 (`path_actions.PathTable`, 큰 파일 쪽).

2026-12-16 사용자 "큰 파일 · 큰 폴더 · run 폴더별 메뉴에서 각 칸이 오름차순 · 내림차순 등으로 정리되게,
특히 주인 칸은 눌러서 선택적으로 표기도 가능하게, 옆 메뉴 전반에 거르기 · 찾기 요소를 강화".
"""

import unittest
from unittest.mock import patch

from smvwp import i18n
from smvwp.qt.QtCore import Qt
from tests.test_gui_smoke import _app

ROWS = [
    ("/p/acct/LAYOUT/run_01/top.gds", "kim", 300),
    ("/p/acct/LAYOUT/run_02/top.oas", "lee", 500),
    ("/p/acct/SIM/run_01/wave.fsdb", "kim", 100),
    ("/p/acct/SIM/tmp/core.dump", "park", 900),
]


class FilterMatchTests(unittest.TestCase):
    def test_every_word_must_be_in_the_path_or_owner(self):
        from smvwp.gui.path_actions import filter_match

        self.assertTrue(filter_match("", "/a/b", "kim"))
        self.assertTrue(filter_match("layout KIM", "/p/LAYOUT/x", "kim"))
        self.assertFalse(filter_match("layout lee", "/p/LAYOUT/x", "kim"))

    def test_wildcards_match_the_whole_path_or_one_part(self):
        from smvwp.gui.path_actions import filter_match

        self.assertTrue(filter_match("*.gds", "/p/run_01/top.gds", "kim"))
        self.assertFalse(filter_match("*.gds", "/p/run_01/top.oas", "kim"))
        self.assertTrue(filter_match("run_0?", "/p/run_01/top.oas", "kim"))
        self.assertFalse(filter_match("run_1?", "/p/run_01/top.oas", "kim"))


class PathTableFilterTests(unittest.TestCase):
    def setUp(self):
        _app()
        i18n.set_language("ko")
        from smvwp.gui import path_actions, widgets
        from smvwp.qt.QtWidgets import QLabel, QTableWidgetItem

        self.table = widgets.read_only_table(headers=["경로", "주인", "크기"], stretch_column=0)
        self.table.setRowCount(len(ROWS))
        for row, (path, owner, size) in enumerate(ROWS):
            self.table.setItem(row, 0, path_actions.path_item(path, path))
            self.table.setItem(row, 1, QTableWidgetItem(owner))
            self.table.setItem(row, 2, widgets.NumericItem(str(size), size))
        self.table.setSortingEnabled(True)
        self.paths = path_actions.PathTable(self.table, 0, 1, title=lambda: "목록",
                                            file_stem=lambda: "smvwp_t_large", size_column=2)
        self.caption = QLabel()
        self.bar = self.paths.bar(self.caption)

    def tearDown(self):
        if self.paths.picker is not None:
            self.paths.picker.close()
        self.table.deleteLater()

    def shown(self):
        return [self.paths.path_at(row).rsplit("/", 1)[-1] for row in self.paths.shown_rows()]

    def test_typing_keeps_only_matching_rows(self):
        self.paths.filter_edit.setText("sim")
        self.paths.apply_filter()   # 치기를 멈춘 뒤 (`FILTER_DELAY_MS`)
        self.assertEqual(sorted(self.shown()), ["core.dump", "wave.fsdb"])
        self.assertIn("4줄 가운데 2줄", self.paths.filter_edit.toolTip())
        self.paths.filter_edit.clear()
        self.paths.apply_filter()
        self.assertEqual(len(self.shown()), 4)

    def test_picking_owners_keeps_their_rows_and_says_how_many_on_the_button(self):
        self.paths.set_owner_pick({"kim"})
        self.assertEqual(sorted(self.shown()), ["top.gds", "wave.fsdb"])
        self.assertEqual(self.paths.owner_btn.text(), "주인 1명만")
        self.paths.set_owner_pick(None)
        self.assertEqual(self.paths.owner_btn.text(), "주인 고르기")

    def test_hidden_rows_stay_with_their_content_when_sorted(self):
        self.paths.set_owner_pick({"kim", "park"})
        self.table.sortItems(2, Qt.DescendingOrder)
        self.assertEqual(self.shown(), ["core.dump", "top.gds", "wave.fsdb"])
        self.table.sortItems(2, Qt.AscendingOrder)
        self.assertEqual(self.shown(), ["wave.fsdb", "top.gds", "core.dump"])

    def test_clicking_the_owner_header_opens_the_picker_with_counts(self):
        self.table.horizontalHeader().sectionClicked.emit(1)
        picker = self.paths.picker
        self.assertIsNotNone(picker)
        rows = [picker.list.item(index).text() for index in range(picker.list.count())]
        self.assertEqual(rows[0], "kim  ·  2줄")
        self.assertEqual(len(rows), 3)
        picker.none_btn.click()
        self.assertEqual(self.shown(), [])
        picker.list.item(1).setCheckState(Qt.Checked)
        self.assertEqual(len(self.shown()), 1)
        picker.all_btn.click()
        self.assertIsNone(self.paths.owner_pick)
        self.assertEqual(len(self.shown()), 4)

    def test_other_headers_do_not_open_the_picker(self):
        self.table.horizontalHeader().sectionClicked.emit(2)
        self.assertIsNone(self.paths.picker)

    def test_the_list_and_the_owner_requests_use_only_the_rows_left(self):
        self.paths.set_owner_pick({"lee"})
        text = self.paths.report_text()
        self.assertIn("거른 것: 주인 lee - 4줄 가운데 1줄", text)
        self.assertIn("top.oas", text)
        self.assertNotIn("top.gds", text)
        self.assertEqual([owner for owner, _items in self.paths.owner_groups()], ["lee"])

    def test_new_rows_and_late_owners_are_filtered_too(self):
        from smvwp.qt.QtWidgets import QTableWidgetItem

        from smvwp.gui import path_actions

        dump = "/p/acct/SIM/tmp/core.dump"
        row = next(row for row in range(self.table.rowCount()) if self.paths.path_at(row) == dump)
        owner = self.table.item(row, 1)
        owner.setText("…")   # 아직 찾는 중 - 주인 칸은 경로를 들고 있다 (`start_owners`)
        owner.setData(path_actions.FULL_PATH_ROLE, dump)
        self.paths.set_owner_pick({"kim"})
        self.assertNotIn("core.dump", self.shown())
        self.paths._owner_pending = {dump: "kim"}
        self.paths.flush_owners()
        self.assertIn("core.dump", self.shown())
        row = self.table.rowCount()
        self.table.setSortingEnabled(False)
        self.table.insertRow(row)
        self.table.setItem(row, 0, path_actions.path_item("/p/acct/new.gds", "/p/acct/new.gds"))
        self.table.setItem(row, 2, QTableWidgetItem("1"))
        with patch.object(self.paths.owners, "known", return_value="lee"), \
                patch.object(self.paths.owners, "request"):
            self.paths.start_owners()
        self.assertNotIn("new.gds", self.shown())


class LargeFilesSortTests(unittest.TestCase):
    """큰 파일 표도 칸마다 정렬 - 처음은 큰 순, 사람이 고른 정렬은 다시 채워도 그대로."""

    def setUp(self):
        _app()
        i18n.set_language("ko")
        from smvwp.gui.scan_pages import LargeFilesPage

        self.page = LargeFilesPage()
        self.page.resize(1200, 700)

    def tearDown(self):
        self.page.deleteLater()

    def files(self):
        from smvwp import large_files

        # a 는 100 늘고, b 는 목록에 새로 올랐고 (크기 전부가 는 몫), c 는 600 늘었다
        return large_files.build([("/p/acct/a.gds", 900, 800, True), ("/p/acct/b.gds", 500, None, True),
                                  ("/p/acct/c.gds", 700, 100, True)], account_total_kb=10000)

    def names(self):
        table = self.page.table
        return [self.page.paths.path_at(row).rsplit("/", 1)[-1] for row in range(table.rowCount())]

    def test_sorting_is_on_and_starts_biggest_first(self):
        from smvwp import path_check
        from smvwp.gui import scan_pages

        with patch.object(path_check, "is_gone", return_value=False), \
                patch.object(self.page.paths.owners, "request"):
            self.page.show_files(self.files(), "acct", "/p/acct", 10000)
        self.assertTrue(self.page.table.isSortingEnabled())
        self.assertEqual(self.names(), ["a.gds", "c.gds", "b.gds"])
        # 변화 칸으로 - 새로 오른 b 는 크기 전부(500)가 는 몫, c 는 600, a 는 100
        self.page.table.sortItems(scan_pages.LARGE_CHANGE, Qt.DescendingOrder)
        self.assertEqual(self.names(), ["c.gds", "b.gds", "a.gds"])
        with patch.object(path_check, "is_gone", return_value=False), \
                patch.object(self.page.paths.owners, "request"):
            self.page.show_files(self.files(), "acct", "/p/acct", 10000)
        self.assertEqual(self.names(), ["c.gds", "b.gds", "a.gds"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
