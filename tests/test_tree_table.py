"""나무 표(폴더 펼쳐 보기 · run 안 보기 · 데이터 폴더)와 고정폭 글 창 - 표와 같은 꾸밈, 안 잘리는 칸 (2027-01).

셋이 저마다 `QTreeWidget` 을 만들어 꾸밈이 하나도 없었다 - 각진 테두리에 회색 바탕, 18px 줄이라 증감 막대가 글자
위 취소선처럼 보였고, 칸 폭에 안쪽 여백이 안 들어가 파일 수가 '1,899,…' 로, 어떤 단위 알약은 글자로 남았다.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

try:
    from smvwp.qt import QtWidgets
except ImportError:  # pragma: no cover
    QtWidgets = None

HAVE_QT = QtWidgets is not None
GUI = Path(__file__).resolve().parent.parent / "smvwp" / "gui"
GB = 1024 * 1024


def _app():
    from tests.test_gui_smoke import _app as shared

    return shared()


def rows_of(tree):
    """보이는 줄 모두 (펼친 만큼)."""

    found, item = [], tree.topLevelItem(0)
    while item is not None:
        found.append(item)
        item = tree.itemBelow(item)
    return found


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class TreeTableTests(unittest.TestCase):
    def setUp(self):
        self.app = _app()

    def check(self, tree, values):
        """`values` 칸들의 글이 (알약 · 막대 몫까지) 칸 안에 통째로 들고, 줄이 눌리지 않는다."""

        for _ in range(3):
            self.app.processEvents()
        rows = rows_of(tree)
        self.assertTrue(rows)
        for item in rows:
            height = tree.visualItemRect(item).height()
            self.assertGreaterEqual(height, 26, "줄이 눌려 막대가 글자에 겹친다")
            for column in values:
                need = tree.sizeHintForIndex(tree.indexFromItem(item, column)).width()
                self.assertGreaterEqual(tree.columnWidth(column), need, (item.text(column), column))

    def test_the_folders_inside_a_run(self):
        from smvwp.gui import runs_page

        panel = runs_page.RunInsidePanel()
        self.addCleanup(panel.deleteLater)
        panel.resize(900, 420)
        panel.show()
        rows = [dict(path=f"/u/a/PMU/02_run/{name}", size_kb=kb, file_count=files, cold_kb=0,
                     newest_mtime=1.7e9, depth=4)
                for name, kb, files in (("CROSSCHECK", 783 * GB, 1899123), ("input", 105 * GB, 92141),
                                        ("input/lib", 26 * GB, 45607))]
        panel.show_rows("/u/a/PMU/02_run", "PMU / 02_run", 1300 * GB, rows, GB)
        self.check(panel.tree, (runs_page.IN_SIZE, runs_page.IN_SHARE, runs_page.IN_FILES, runs_page.IN_TOUCHED))

    def test_the_tint_of_a_heavy_folder_is_drawn(self):
        """run 안 몫이 큰 줄은 진한 바탕 (2026-12-18 사용자 "용량별 색상 하이라이트로") - QSS 로 칸을 꾸미면
        Qt 가 줄 바탕을 무시한다."""

        from smvwp.gui import runs_page, widgets

        panel = runs_page.RunInsidePanel()
        self.addCleanup(panel.deleteLater)
        panel.resize(900, 420)
        panel.show()
        rows = [dict(path=f"/u/a/run/{name}", size_kb=kb, file_count=10, cold_kb=0, newest_mtime=1.7e9, depth=4)
                for name, kb in (("heavy", 783 * GB), ("light", 2 * GB))]
        panel.show_rows("/u/a/run", "run", 1300 * GB, rows, GB)
        self.app.processEvents()
        picture = panel.tree.viewport().grab().toImage()
        for item, level in zip(rows_of(panel.tree), (3, 0)):
            spot = panel.tree.visualItemRect(item)
            drawn = picture.pixelColor(spot.right() - 3, spot.top() + 3).name()
            tint = widgets.share_tint(level) if level else None
            (self.assertEqual if level else self.assertNotEqual)(drawn, (tint or widgets.share_tint(3)).lower())

    def test_every_tree_is_made_in_one_place(self):
        makers = [path.name for path in sorted(GUI.glob("*.py"))
                  if re.search(r"\bQTreeWidget\(", path.read_text(encoding="utf-8"))]
        self.assertEqual(makers, ["widgets.py"], "나무 표는 `widgets.read_only_tree` 로")

    def test_the_theme_dresses_trees_like_tables(self):
        from smvwp.gui import theme

        sheet = theme.stylesheet({})
        for rule in (r"QTableWidget, QTreeWidget, QListWidget \{", r"QTreeWidget::item \{[^}]*padding"):
            self.assertTrue(re.search(rule, sheet), rule)


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class FixedTextTests(unittest.TestCase):
    """띄어쓰기로 칸을 맞춘 글 - 한글 한 자는 두 칸이다."""

    def setUp(self):
        self.app = _app()

    def test_a_korean_letter_takes_exactly_two_cells(self):
        from smvwp.qt.QtGui import QTextCursor
        from smvwp.gui import widgets

        view = QtWidgets.QPlainTextEdit()
        self.addCleanup(view.deleteLater)
        widgets.dress_fixed(view)
        # 이 장비에 고정폭 글꼴이 없어도 '0' 끼리는 폭이 같다.
        view.setPlainText("0000000000|\n가나00나00|\n가나다라마|")
        view.resize(500, 200)
        view.show()
        self.app.processEvents()
        ends = []
        for number in range(3):
            block = view.document().findBlockByNumber(number)
            cursor = QTextCursor(block)
            cursor.setPosition(block.position() + len(block.text()) - 1)
            ends.append(view.cursorRect(cursor).x())
        self.assertLessEqual(max(ends) - min(ends), 1, ends)

    def test_the_views_that_line_up_columns_all_use_it(self):
        for name, attribute in (("path_actions.py", "self.text"), ("reports_dialog.py", "self.viewer"),
                                ("diagnostics_dialog.py", "self.body")):
            text = (GUI / name).read_text(encoding="utf-8")
            self.assertIn(f"widgets.dress_fixed({attribute})", text, name)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
