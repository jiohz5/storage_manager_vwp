"""경로 줄임은 폴더 조각 단위로 (`path_fit`, 2026-12-21).

사용자: "결과 전반에 path 생략이 시인성이 좋게 되었는지 점검". 표는 글자 가운데에서 줄였다 - 줄임표가 모델
이름 한가운데에 떨어져 (`2026_Q4_crash_an…new`) 어느 과제인지가 사라지고, 같은 모양의 줄이 무엇이 다른지
읽히지 않았다. 사람별 정리 대상은 계정 앞머리 (`/ifs/proj/design/<계정>/`) 를 줄마다 다 적었다. 요약의
살펴볼 것은 이름만 (`d3plot01`) 적어 run 이 다른 같은 이름이 구별되지 않았다.
"""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import i18n, path_fit
from tests.support import caption_shown

try:
    from smvwp.qt.QtWidgets import QApplication as _probe
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover
    HAVE_QT = False

DEEP = ("users/kim.jaehyun/2026_Q4_crash_analysis/model_v14_frontal_offset_new/"
        "05_run_20261215_case02/output/d3plot01")


def measure(text):
    return float(len(text))


class FitTests(unittest.TestCase):
    def test_a_path_that_fits_is_left_whole(self):
        parts = path_fit.fit(DEEP, len(DEEP), measure)
        self.assertEqual(path_fit.joined(parts), DEEP)

    def test_folders_are_dropped_whole_never_cut_in_the_middle(self):
        segments = DEEP.split("/")
        for room in range(len("…/d3plot01"), len(DEEP)):
            parts = path_fit.fit(DEEP, room, measure)
            self.assertLessEqual(path_fit.width(parts, measure), room, room)
            for part in parts:
                if part.kind in (path_fit.DIR, path_fit.RUN, path_fit.LEAF):
                    self.assertIn(part.text, segments, f"{room}: 조각이 잘렸다 {part.text!r}")

    def test_the_run_and_its_model_stay_before_the_other_folders(self):
        room = len("users/…/model_v14_frontal_offset_new/05_run_20261215_case02/…/d3plot01")
        shown = path_fit.joined(path_fit.fit(DEEP, room, measure))
        self.assertEqual(shown, "users/…/model_v14_frontal_offset_new/05_run_20261215_case02/…/d3plot01")
        kinds = {part.text: part.kind for part in path_fit.fit(DEEP, room, measure)}
        self.assertEqual(kinds["05_run_20261215_case02"], path_fit.RUN)
        self.assertEqual(kinds["d3plot01"], path_fit.LEAF)

    def test_very_narrow_keeps_only_the_name(self):
        self.assertEqual(path_fit.joined(path_fit.fit(DEEP, 12, measure)), "…/d3plot01")

    def test_absolute_and_single_names(self):
        self.assertEqual(path_fit.joined(path_fit.fit("/ifs/a/b/c.dat", 99, measure)), "/ifs/a/b/c.dat")
        self.assertEqual(path_fit.joined(path_fit.fit("/ifs/a/b/c.dat", 10, measure)), "/…/b/c.dat")
        self.assertEqual(path_fit.fit("users", 2, measure), [path_fit.Piece("users", path_fit.LEAF)])
        self.assertEqual(path_fit.fit("", 9, measure), [])

    def test_the_name_is_measured_in_the_bold_font(self):
        # 보통 글꼴이면 'a/b/name' 8 칸이 10 칸에 들지만, 이름이 굵어 (16) 앞을 덜어 낸다
        self.assertEqual(path_fit.joined(path_fit.fit("a/b/name", 10, measure)), "a/b/name")
        wide = path_fit.fit("a/b/name", 10, measure, strong=lambda text: 2.0 * len(text))
        self.assertEqual(path_fit.joined(wide), "…/name")


class PlaceNameTests(unittest.TestCase):
    def test_the_run_rides_along_with_a_common_name(self):
        self.assertEqual(path_fit.place_name("/ifs/p/" + DEEP), "05_run_20261215_case02 … d3plot01")
        self.assertEqual(path_fit.place_name("/ifs/p/x/05_run_1/d3plot"), "05_run_1/d3plot")
        self.assertEqual(path_fit.place_name("/ifs/p/archive/final.tar.gz"), "archive/final.tar.gz")
        self.assertEqual(path_fit.place_name("solo"), "solo")


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class CellTests(unittest.TestCase):
    def setUp(self):
        from tests.test_gui_smoke import _app

        _app()
        i18n.set_language("ko")

    def test_a_path_cell_is_drawn_by_folder_pieces(self):
        from smvwp.gui import widgets
        from smvwp.qt.QtWidgets import QTableWidgetItem

        table = widgets.read_only_table(headers=["경로"])
        self.addCleanup(table.deleteLater)
        table.setRowCount(1)
        item = QTableWidgetItem(DEEP)
        item.setData(widgets.CellDelegate.PATH_ROLE, True)
        table.setItem(0, 0, item)
        table.resize(360, 120)
        table.horizontalHeader().setStretchLastSection(True)
        seen = []
        real = path_fit.fit
        with patch.object(path_fit, "fit", side_effect=lambda *args, **kwargs: seen.append(args[0])
                          or real(*args, **kwargs)):
            table.grab()
        self.assertIn(DEEP, seen)

    def test_long_tables_get_faint_row_lines_and_a_whole_row_hover(self):
        from smvwp.gui import widgets
        from smvwp.qt.QtCore import QEvent

        table = widgets.read_only_table(headers=["a", "b"])
        self.addCleanup(table.deleteLater)
        self.assertEqual(table.property("rowLines"), True, "가로선만 - 세로 격자는 없다")
        self.assertFalse(table.showGrid())
        hover = table.viewport().findChild(widgets.RowHover) or getattr(table, "row_hover", None)
        self.assertIsNotNone(hover)
        hover.set_row(2)
        self.assertEqual(table.property(widgets.RowHover.PROPERTY), 2)
        from smvwp.qt.QtCore import QPointF, Qt
        from smvwp.qt.QtGui import QMouseEvent

        table.setRowCount(5)
        table.resize(300, 260)
        move = QMouseEvent(QEvent.MouseMove, QPointF(5, table.rowViewportPosition(1) + 3),
                           Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        hover.eventFilter(table.viewport(), move)
        self.assertEqual(table.property(widgets.RowHover.PROPERTY), 1, "마우스가 올라간 줄")
        hover.eventFilter(table.viewport(), QEvent(QEvent.Leave))
        self.assertEqual(table.property(widgets.RowHover.PROPERTY), -1)
        short = widgets.read_only_table(headers=["a"], row_lines=False)
        self.addCleanup(short.deleteLater)
        self.assertNotEqual(short.property("rowLines"), True)

    def test_the_owner_page_shows_paths_under_the_account(self):
        from smvwp import people
        from smvwp.gui.people_page import SPOT_PATH, PeoplePage

        page = PeoplePage()
        self.addCleanup(page.deleteLater)
        root = "/ifs/proj/design/cae_engine"
        spot = people.Spot(people.KIND_DIR, root + "/users/kim/05_run_1/output", "cae_engine", 9 * 1024 ** 2)
        person = SimpleNamespace(name="kim", spots=[spot])
        with patch.object(page, "selected_person", return_value=person):
            page._root = root
            page._show_spots()
        cell = page.spots.item(0, SPOT_PATH)
        self.assertEqual(cell.text(), "users/kim/05_run_1/output")
        self.assertIn(root, caption_shown(page.spots_caption))

    def test_the_summary_names_the_run_of_a_common_file_name(self):
        from smvwp import scan_digest
        from smvwp.gui.summary_page import SummaryPage

        finding = SimpleNamespace(kind=scan_digest.FINDING_LARGE_FILE, account="cae",
                                  path="/ifs/p/users/kim/m/05_run_1215_case02/output/d3plot01",
                                  size_kb=6 * 1024 ** 2, delta_kb=None, compared=True, pct=2)
        self.assertIn("05_run_1215_case02 … d3plot01", SummaryPage._finding_text(finding))


if __name__ == "__main__":
    unittest.main()
