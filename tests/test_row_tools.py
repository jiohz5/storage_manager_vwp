"""표를 쓰는 쪽에서 본 사용성 넷 (2026-12-21 사용자 "모두 진행해").

1. 스캔 상태 띠 - 표가 있는 쪽에서는 한 줄로 접힌다 (현황 · 요약은 그대로). 펼침은 사람이 고정.
2. 줄 끝 동작 단추 - 마우스가 올라간 줄 끝에 터미널 · 경로 복사 (+ 표마다 더한 것). 우클릭 ·
   두 번 누르기를 모르는 사람도 보인다.
3. 큰 파일을 run 으로 묶어 보기 - run 하나가 한 줄 (합계 · 파일 수). 정리 부탁은 run 단위다.
4. 주인은 사람마다 늘 같은 색의 알약 - 두 번 누르면 사람별에서 그 사람.
"""

import unittest
from unittest.mock import patch

from smvwp import i18n
from tests.test_gui_smoke import _app, _GuiCase

ROOT = "/ifs/proj/acct"
RUN_A = ROOT + "/users/kim/model_v14/05_run_1215_case02"
RUN_B = ROOT + "/users/kim/model_v14/05_run_1215_case01"


def _files():
    from smvwp import large_files

    return large_files.build([
        (RUN_A + "/output/d3plot01", 6000, None, True),
        (RUN_A + "/output/d3plot03", 5000, None, True),
        (RUN_B + "/output/d3plot01", 4000, 3000, True),
        (ROOT + "/archive/old/full_vehicle.tar.gz", 3000, 3000, True),
    ], account_total_kb=40000)


class OwnerColourTests(unittest.TestCase):
    def test_a_person_always_gets_the_same_colour_from_the_fixed_order(self):
        from smvwp.gui import theme

        self.assertEqual(theme.owner_color("kim.jaehyun"), theme.owner_color("kim.jaehyun"))
        self.assertIn(theme.owner_color("kim.jaehyun"), theme.ACCOUNT_COLORS)
        colours = {theme.owner_color(name) for name in ("kim", "lee", "park", "choi", "jung", "kang")}
        self.assertGreater(len(colours), 2, "이름마다 색이 흩어진다")
        self.assertEqual(theme.owner_color(""), theme.ACCOUNT_OTHER)


class _TableCase(unittest.TestCase):
    def setUp(self):
        _app()
        i18n.set_language("ko")
        from smvwp.gui import path_actions, widgets
        from smvwp.qt.QtWidgets import QLabel

        self.path_actions = path_actions
        self.table = widgets.read_only_table(headers=["경로", "주인", "크기"], stretch_column=0)
        self.paths_list = [RUN_A + "/output/d3plot01", RUN_B + "/output/d3plot01"]
        self.table.setRowCount(len(self.paths_list))
        for row, path in enumerate(self.paths_list):
            self.table.setItem(row, 0, path_actions.path_item(path, path, is_file=True))
            self.table.setItem(row, 2, widgets.NumericItem(str(row), row))
        self.paths = path_actions.PathTable(self.table, 0, 1, title=lambda: "목록",
                                            file_stem=lambda: "smvwp_t", size_column=2)
        self.bar = self.paths.bar(QLabel())
        self.table.resize(700, 300)
        self.table.show()

    def tearDown(self):
        self.table.close()
        self.table.deleteLater()

    def fill_owners(self, names):
        from smvwp.gui import path_actions

        known = dict(zip(self.paths_list, names))
        with patch.object(self.paths.owners, "known", side_effect=lambda path: known.get(path)), \
                patch.object(self.paths.owners, "mtime", return_value=None), \
                patch.object(self.paths.owners, "request"), \
                patch.object(path_actions, "mark_gone_row"):
            self.paths.start_owners()


class OwnerChipTests(_TableCase):
    def test_owner_cells_are_drawn_as_chips_but_not_while_still_looking(self):
        from smvwp.gui import widgets

        self.fill_owners(["kim", None])
        self.assertTrue(self.table.item(0, 1).data(widgets.CellDelegate.OWNER_ROLE))
        drawn = []
        real = widgets.paint_owner
        with patch.object(widgets, "paint_owner", side_effect=lambda painter, rect, text, *rest: (
                drawn.append(text), real(painter, rect, text, *rest))[1]):
            self.table.viewport().grab()
        self.assertIn("kim", drawn)
        self.assertNotIn("…", drawn, "아직 찾는 중인 칸은 알약이 아니다")

    def test_double_clicking_an_owner_goes_to_that_person_not_to_a_terminal(self):
        self.fill_owners(["kim", "lee"])
        chosen = []
        self.paths.on_owner = chosen.append
        with patch.object(self.path_actions, "open_terminal") as terminal:
            self.paths._on_double_click(1, 1)
            self.assertEqual(chosen, ["lee"])
            terminal.assert_not_called()
            self.paths._on_double_click(0, 0)   # 경로 칸은 그대로 터미널
            terminal.assert_called_once()


    def test_the_table_does_not_keep_whoever_listens_for_owners_alive(self):
        """상세 스캔 탭의 메서드를 강하게 쥐면 탭을 놓아도 풀리지 않는다 (PySide6 - Qt 가 쥔 연결 ·
        줄 끝 단추가 표를 붙들고, 표가 탭을 붙든다)."""

        import gc
        import weakref

        class Listener:
            def __init__(self):
                self.got = []

            def chosen(self, name):
                self.got.append(name)

        listener = Listener()
        self.paths.on_owner = listener.chosen
        self.fill_owners(["kim", "lee"])
        self.paths._on_double_click(0, 1)
        self.assertEqual(listener.got, ["kim"])
        alive = weakref.ref(listener)
        del listener
        gc.collect()
        self.assertIsNone(alive())
        self.assertIsNone(self.paths.on_owner)
        with patch.object(self.path_actions, "open_terminal"):
            self.paths._on_double_click(0, 1)   # 받던 쪽이 없으면 조용히 터미널


class RowActionTests(_TableCase):
    def test_the_hovered_row_shows_buttons_at_its_end(self):
        self.fill_owners(["kim", "lee"])
        actions = self.paths.row_actions
        self.assertIsNotNone(actions, "읽기 표의 경로 표에는 줄 끝 단추가 있다")
        self.assertFalse(actions.isVisible())
        self.table.row_hover.set_row(1)
        self.assertTrue(actions.isVisible())
        self.assertEqual(actions.row, 1)
        viewport = self.table.viewport()
        self.assertGreater(actions.geometry().right(), viewport.width() - 40, "줄 끝에 선다")
        top = self.table.rowViewportPosition(1)
        self.assertTrue(top <= actions.geometry().center().y() <= top + self.table.rowHeight(1))
        self.table.row_hover.set_row(-1)
        self.assertFalse(actions.isVisible())

    def test_the_buttons_do_what_the_menu_does(self):
        from smvwp.qt.QtWidgets import QApplication

        self.fill_owners(["kim", "lee"])
        chosen, opened = [], []
        self.paths.on_owner = chosen.append
        self.paths.menu_actions.append((lambda: "run 안 보기", opened.append, lambda row: row == 0, "layers"))
        actions = self.paths.row_actions
        self.table.row_hover.set_row(1)
        self.assertFalse(actions.buttons["extra0"].isVisible(), "그 줄에 맞지 않는 표마다 동작은 숨는다")
        with patch.object(self.path_actions, "open_terminal") as terminal:
            actions.buttons["terminal"].click()
            terminal.assert_called_once_with(self.paths_list[1], True, self.table)
        actions.buttons["copy"].click()
        self.assertEqual(QApplication.clipboard().text(), self.paths_list[1])
        actions.buttons["owner"].click()
        self.assertEqual(chosen, ["lee"])
        self.assertIn("lee", actions.buttons["owner"].toolTip())
        self.table.row_hover.set_row(0)
        self.assertTrue(actions.buttons["extra0"].isVisible())
        actions.buttons["extra0"].click()
        self.assertEqual(opened, [0])

    def test_the_hover_follows_the_rows_when_the_table_scrolls_or_refills(self):
        hover = self.table.row_hover
        seen = []
        hover.changed.connect(seen.append)
        hover.set_row(1)
        self.table.setRowCount(0)   # 다시 채우는 중 - 커서가 표 밖이면 줄 강조도 없다
        self.assertEqual(seen[0], 1)
        self.assertEqual(self.table.property(hover.PROPERTY), -1)


class RunGroupTests(unittest.TestCase):
    def test_files_are_grouped_by_their_deepest_run_folder_or_else_their_folder(self):
        from smvwp import large_files

        groups = large_files.by_run(_files(), ROOT, 40000)
        self.assertEqual([group.path for group in groups], [RUN_A, RUN_B, ROOT + "/archive/old"])
        first = groups[0]
        self.assertTrue(first.is_run)
        self.assertEqual((first.files, first.size_kb, first.new_files), (2, 11000, 2))
        self.assertAlmostEqual(first.share_pct, 27.5)
        self.assertEqual(first.biggest, RUN_A + "/output/d3plot01")
        self.assertFalse(groups[2].is_run)

    def test_a_run_word_in_the_account_root_itself_does_not_group_everything(self):
        from smvwp import large_files

        root = "/ifs/old_run_area/acct"
        files = large_files.build([(root + "/a/x.dat", 10, None, True), (root + "/b/y.dat", 20, None, True)],
                                  account_total_kb=100)
        self.assertEqual(sorted(group.path for group in large_files.by_run(files, root, 100)),
                         [root + "/a", root + "/b"])


class LargeByRunPageTests(unittest.TestCase):
    def setUp(self):
        _app()
        i18n.set_language("ko")
        from smvwp.gui.files_page import LargeFilesPage

        self.page = LargeFilesPage()
        self.page.resize(1200, 700)

    def tearDown(self):
        self.page.deleteLater()

    def show(self):
        from smvwp import path_check

        with patch.object(path_check, "is_gone", return_value=False), \
                patch.object(self.page.paths.owners, "request"):
            self.page.show_files(_files(), "acct", ROOT, 40000)

    def test_the_run_view_shows_one_row_per_run_with_its_total_and_count(self):
        from smvwp import formatting, path_check
        from smvwp.gui import files_page

        self.show()
        self.assertEqual(self.page.table.rowCount(), 4)
        with patch.object(path_check, "is_gone", return_value=False), \
                patch.object(self.page.paths.owners, "request"):
            self.page.mode.buttons["runs"].click()
        table = self.page.table
        self.assertEqual(table.rowCount(), 3)
        self.assertEqual(self.page.paths.path_at(0), RUN_A)
        self.assertFalse(self.page.paths.is_file_at(0), "터미널은 run 폴더에서")
        self.assertEqual(table.horizontalHeaderItem(files_page.LARGE_PATH).text(), i18n.t("large.col.group"))
        self.assertIn("2", table.item(0, files_page.LARGE_CHANGE).text())
        self.assertEqual(table.item(0, files_page.LARGE_SIZE).text(), formatting.format_kb(11000))
        self.assertIn("run", self.page.caption.text())

    def test_asking_for_a_runs_files_goes_back_to_files_filtered_to_that_run(self):
        from smvwp import path_check

        self.show()
        with patch.object(path_check, "is_gone", return_value=False), \
                patch.object(self.page.paths.owners, "request"):
            self.page.mode.buttons["runs"].click()
            row = next(row for row in range(self.page.table.rowCount())
                       if self.page.paths.path_at(row) == RUN_B)
            self.page.show_run_files(row)
        self.assertEqual(self.page.mode.current(), "files")
        self.page.paths.apply_filter()
        shown = [self.page.paths.path_at(row) for row in self.page.paths.shown_rows()]
        self.assertEqual(shown, [RUN_B + "/output/d3plot01"])
        self.assertIn("05_run_1215_case01/", self.page.paths.filter_edit.text())


class PersonJumpTests(unittest.TestCase):
    def test_choosing_an_owner_opens_people_with_that_person(self):
        _app()
        i18n.set_language("ko")
        from smvwp import people
        from smvwp.gui.people_page import PeoplePage

        page = PeoplePage()
        try:
            page.people = [people.Person(name="kim"), people.Person(name="lee")]
            with patch.object(people, "gather", return_value=(page.people, 0)):
                page.select_person("lee")
            self.assertEqual(page.selected_name(), "lee")
        finally:
            page.deleteLater()


class StatusStripTests(_GuiCase):
    def setUp(self):
        super().setUp()
        i18n.set_language("ko")
        from smvwp.gui.scan_tab import ScanTab

        self.tab = ScanTab(self.data_dir, lambda: self.config)
        self.tab.resize(1400, 900)
        self.tab.show()

    def tearDown(self):
        self.tab.shutdown()
        self.tab.close()
        super().tearDown()

    def test_table_pages_fold_the_status_card_to_one_line(self):
        from smvwp.gui.page_parts import TAB_LARGE, TAB_OVERVIEW, TAB_SUMMARY

        tab = self.tab
        for index in (TAB_OVERVIEW, TAB_SUMMARY):
            tab.show_page(index)
            self.assertTrue(tab.status_card.details.isVisibleTo(tab), "현황 · 요약은 다 보인다")
            self.assertFalse(tab.status_card.toggle.isVisibleTo(tab))
        full = tab.status_card.sizeHint().height()
        tab.show_page(TAB_LARGE)
        self.assertFalse(tab.status_card.details.isVisibleTo(tab))
        self.assertTrue(tab.status_card.toggle.isVisibleTo(tab))
        self.assertTrue(tab.status_card.compact_speed.isVisibleTo(tab), "지금 쓰는 세기는 한 줄 안에")
        self.assertTrue(tab.status_card.compact_speed.text())
        self.assertLess(tab.status_card.sizeHint().height(), full - 30)

    def test_opening_the_details_stays_open_across_table_pages_until_folded(self):
        from smvwp.gui.page_parts import TAB_DIRS, TAB_LARGE, TAB_OVERVIEW

        tab = self.tab
        tab.show_page(TAB_LARGE)
        tab.status_card.toggle.click()
        self.assertTrue(tab.status_card.details.isVisibleTo(tab))
        tab.show_page(TAB_DIRS)
        self.assertTrue(tab.status_card.details.isVisibleTo(tab), "사람이 펼친 것은 그대로")
        tab.status_card.toggle.click()
        self.assertFalse(tab.status_card.details.isVisibleTo(tab))
        tab.show_page(TAB_OVERVIEW)
        self.assertTrue(tab.status_card.details.isVisibleTo(tab))

    def test_an_owner_chosen_on_a_table_opens_the_people_page(self):
        from smvwp.gui.page_parts import TAB_LARGE, TAB_OWNERS

        tab = self.tab
        tab.show_page(TAB_LARGE)
        self.assertIsNotNone(tab.large_page.paths.on_owner)
        with patch.object(tab.owners_page, "select_person") as select:
            tab.large_page.paths.on_owner("kim")
        self.assertEqual(tab.current_page(), TAB_OWNERS)
        select.assert_called_once_with("kim")
