"""지금 없는 파일 · 폴더의 줄 - '없어짐' 으로 적고 취소선, 맨 아래, 합계에서 빼기 (2026-12-18).

사용자: "파일이나 폴더가 지금 기준으로 삭제되거나 정리되면 취소선을 그어 주든가 해서, 마지막 수정 - ·
주인 없음 상태의 것을 유효하지 않은 데이터로 판단하여 리스트에서 구분해 줄 것".

예전에는 표가 주인을 찾다 없는 경로를 보면 주인 칸만 '없음', 마지막 수정 '-' 로 두고 다른 줄과 섞어
남겼다 - '없어짐' 으로 맨 아래에 두고 합계에서 빼는 것은 새로고침의 확인(`path_check.recheck`)을 거친
것뿐이었다. 이제 주인 찾기도 같은 기억에 적고, 그 줄에 취소선을 긋는다.
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import i18n, path_check

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover - Qt 없는 환경
    HAVE_QT = False

TB = 1024 ** 3


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class GoneRowTests(unittest.TestCase):
    def setUp(self):
        from tests.test_gui_smoke import _app
        from smvwp.gui import path_actions
        from smvwp.gui.scan_pages import LargeFilesPage

        _app()
        i18n.set_language("ko")
        path_actions.OwnerLookup._known.clear()
        path_actions.OwnerLookup._mtimes.clear()
        path_check.forget_all()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.here = self.root / "here.bin"
        self.here.write_bytes(b"x")
        self.gone = self.root / "gone.bin"
        self.page = LargeFilesPage()
        self.page.retranslate()
        self.addCleanup(self.page.close)

    def show(self, measured_at=None):
        from smvwp import large_files

        rows = [(str(self.gone), 5 * TB, 5 * TB), (str(self.here), 3 * TB, 3 * TB)]
        self.page.show_files(large_files.build(rows, 10 * TB), "proj", str(self.root), 10 * TB,
                             measured_at=measured_at)

    def wait_owners(self):
        from tests.test_gui_smoke import _app
        from smvwp.gui.scan_pages import LARGE_OWNER

        table = self.page.table
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            _app().processEvents()
            texts = [table.item(row, LARGE_OWNER).text() for row in range(table.rowCount())]
            if "…" not in texts:
                self.page.paths.flush_owners()
                return
            time.sleep(0.02)
        self.fail("주인 칸이 채워지지 않았다")

    def row_of(self, path):
        return next(row for row in range(self.page.table.rowCount()) if self.page.paths.path_at(row) == str(path))

    def test_finding_a_missing_owner_remembers_the_path_as_gone(self):
        self.show()
        self.wait_owners()
        self.assertTrue(path_check.is_gone(str(self.gone)), "주인 찾기가 본 '없음' 도 기억한다")
        self.assertFalse(path_check.is_gone(str(self.here)))

    def test_the_gone_row_is_struck_through_and_says_so(self):
        from smvwp.gui import path_actions, theme
        from smvwp.gui.scan_pages import LARGE_AGE, LARGE_OWNER, LARGE_PATH, LARGE_SIZE

        self.show()
        self.wait_owners()
        table = self.page.table
        row = self.row_of(self.gone)
        self.assertEqual(table.item(row, LARGE_OWNER).text(), "없어짐")
        for column in (LARGE_PATH, LARGE_SIZE, LARGE_OWNER, LARGE_AGE):
            with self.subTest(column=column):
                item = table.item(row, column)
                self.assertTrue(item.font().strikeOut())
                self.assertTrue(item.data(path_actions.GONE_ROLE))
                self.assertEqual(item.foreground().color().name(), theme.TEXT_FAINT)
        self.assertIn("지금 없음", table.item(row, LARGE_PATH).toolTip())
        live = self.row_of(self.here)
        self.assertFalse(table.item(live, LARGE_PATH).font().strikeOut())
        self.assertIsNone(table.item(live, LARGE_PATH).data(path_actions.GONE_ROLE))

    def test_drawn_again_the_gone_row_goes_last_and_out_of_the_total(self):
        """다시 그리면 (화면은 기억의 판이 바뀌면 다시 그린다) 새로고침에서 본 것과 같게."""

        from smvwp.gui.scan_pages import LARGE_PATH, LARGE_SIZE

        version = path_check.version()
        self.show()
        self.wait_owners()
        self.assertGreater(path_check.version(), version, "화면이 다시 그릴 때를 안다")
        self.show(measured_at="2020-01-01T00:00:00+00:00")
        table = self.page.table
        last = table.rowCount() - 1
        self.assertEqual(self.page.paths.path_at(last), str(self.gone))
        self.assertEqual(table.item(last, LARGE_SIZE).text(), "없어짐")
        self.assertTrue(table.item(last, LARGE_PATH).font().strikeOut(), "다시 그려도 취소선")

    def test_owner_picker_can_hide_the_gone_rows(self):
        self.show()
        self.wait_owners()
        owners = dict(self.page.paths.owner_counts())
        self.assertEqual(owners.get("없어짐"), 1)
        self.page.paths.set_owner_pick([name for name in owners if name != "없어짐"])
        self.assertTrue(self.page.table.isRowHidden(self.row_of(self.gone)))

    def test_a_path_that_came_back_is_no_longer_struck(self):
        from smvwp.gui import path_actions
        from smvwp.gui.scan_pages import LARGE_PATH

        self.show()
        self.wait_owners()
        row = self.row_of(self.gone)
        path_actions.mark_gone_row(self.page.table, row, False)
        item = self.page.table.item(row, LARGE_PATH)
        self.assertFalse(item.font().strikeOut())
        self.assertNotIn("지금 없음", item.toolTip())


class LookupRecordsTests(unittest.TestCase):
    def test_unreadable_is_not_gone(self):
        """권한 · NFS 오류는 모른다 - 없어졌다고 하면 사람이 잘못 안다."""

        from smvwp.gui import path_actions

        path_actions.OwnerLookup._known.clear()
        path_check.forget_all()
        with patch("smvwp.gui.path_actions.os.lstat", side_effect=PermissionError("막힘")):
            path_actions.OwnerLookup._work(path_actions.OwnerLookup.__new__(path_actions.OwnerLookup), ["/x/y"])
        self.assertFalse(path_check.is_gone("/x/y"))
        self.assertEqual(path_actions.OwnerLookup._known["/x/y"], "?")


if __name__ == "__main__":
    unittest.main()
