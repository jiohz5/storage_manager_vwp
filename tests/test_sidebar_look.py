"""옆 메뉴 그림 (2026-12-20) - 상세 스캔 쪽마다 아이콘 칸, 도구마다 색 칸, 묶음 이름 옆 구분선, 진행 고리.

사용자: "사이드바 메뉴가 심심해 좀 더 그래픽 요소 강화". 상세 스캔 열한 칸이 점과 글자뿐이었고, 도구는 흐린
선 아이콘뿐이었다. 높이는 그대로 (900 창에서 '오류 보고' 까지 굴리지 않고 보이게 - `NavItem` 독스트링).
"""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import i18n

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover - Qt 없는 환경
    HAVE_QT = False

TOOLS = [("load", "pulse"), ("trend", "trend"), ("search", "search"), ("data", "folder"),
         ("diagnose", "tool"), ("report", "warn")]


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class SidebarLookTests(unittest.TestCase):
    def setUp(self):
        from tests.test_gui_smoke import _app

        self.app = _app()
        i18n.set_language("ko")

    def sidebar(self):
        from smvwp.gui import shell
        from smvwp.gui.page_parts import TAB_KEYS

        side = shell.Sidebar(TAB_KEYS, TOOLS)
        side.retranslate()
        self.addCleanup(side.deleteLater)
        return side

    def test_every_scan_page_has_its_own_icon(self):
        from smvwp.gui import icons
        from smvwp.gui.page_parts import TAB_KEYS

        side = self.sidebar()
        names = [item.icon() for item in side.scan_items]
        self.assertEqual(len(set(names)), len(TAB_KEYS), f"쪽마다 다른 그림: {names}")
        for name in names:
            self.assertIn(name, icons.ICONS)
        self.assertEqual(side.scan_items[TAB_KEYS.index("scan.tab.large")].icon(), "file")
        self.assertEqual(side.scan_items[TAB_KEYS.index("scan.tab.owners")].icon(), "user")

    def test_tools_sit_in_tiles_of_their_own_colour(self):
        side = self.sidebar()
        hues = {name: item.hue_name() for name, item in side.tool_items.items()}
        self.assertEqual(len(set(hues.values())), len(hues), hues)
        self.assertEqual(hues["report"], "tier_alert", "오류 보고는 경보 색")

    def test_the_scan_head_draws_a_progress_ring(self):
        side = self.sidebar()
        side.scan_head.set_progress(37)
        self.assertEqual(side.scan_head.progress(), 37)
        side.scan_head.set_progress(None)
        self.assertIsNone(side.scan_head.progress())

    def test_group_names_carry_a_rule(self):
        from smvwp.gui import shell

        side = self.sidebar()
        for label in (side.glance_label, side.manage_label, side.tools_label):
            self.assertIsInstance(label, shell.GroupLabel)
            self.assertTrue(label.draws_rule())

    def test_the_sidebar_paints_in_both_themes_without_error(self):
        from smvwp.gui import paint_guard, theme

        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            side = self.sidebar()
            side.resize(252, 900)
            side.scan_head.set_progress(64)
            side.set_current("scan", 3)
            with patch.object(paint_guard.logger, "error") as error:
                image = side.grab()
            self.assertFalse(image.isNull())
            error.assert_not_called()

    def test_the_heights_stay_as_they_were(self):
        """900 창에서 '오류 보고' 까지 보이게 정한 높이 - 그림을 더해도 줄이 늘지 않는다. 도구 줄은 '못 읽은 곳 · 뺀 곳' 이 한 줄
        더 들어온 2026-12-29 에 26 에서 25 로, 하위 메뉴는
        '과제 이력' 이 들어온 2027-01-02 에 24 에서 22 로."""

        from smvwp.gui import shell

        self.assertEqual((shell.NavItem.HEIGHT, shell.SectionHead.HEIGHT, shell.SubItem.HEIGHT,
                          shell.ToolItem.HEIGHT), (34, 34, 22, 25))


if __name__ == "__main__":
    unittest.main()
