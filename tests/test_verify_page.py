"""검증별 화면 - 옆 메뉴 '검증별', 폴더마다 한 줄, 종류로 거르기, 결과 파일은 누를 때만 끝부분."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from smvwp.qt.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:  # pragma: no cover - Qt 없는 환경
    HAVE_QT = False

from smvwp import i18n
from tests.support import said

_APP = None


def _app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication([])
        from smvwp.gui import theme

        theme.apply(_APP)
    return _APP


def snapshot():
    return SimpleNamespace(accounts=[
        SimpleNamespace(account_id="a1", verify=[
            ["/p/LAYOUT/01_run_1201/drc/top.sum", "DRC", "result", 1, 1_765_000_100.0],
            ["/p/LAYOUT/01_run_1201/drc/drc_run.log", "DRC", "log", 4096, 1_765_000_000.0],
        ]),
        SimpleNamespace(account_id="a2", verify=[
            ["/q/run_2/lvs/lvs.log", "LVS", "log", 10, 1_765_100_000.0],
        ]),
        SimpleNamespace(account_id="a3"),   # 이 열쇠가 생기기 전의 요약
    ])


ACCOUNTS = [SimpleNamespace(account_id="a1", name="proj", path="/p"),
            SimpleNamespace(account_id="a2", name="other", path="/q"),
            SimpleNamespace(account_id="a3", name="old", path="/r")]


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class VerifyPageTests(unittest.TestCase):
    def setUp(self):
        _app()
        from smvwp.gui.verify_page import VerifyPage

        self.page = VerifyPage()
        self.addCleanup(self.page.deleteLater)

    def test_one_row_per_folder_newest_first_with_the_account(self):
        from smvwp.gui import verify_page as module

        self.page.show_runs(snapshot(), ACCOUNTS)
        table = self.page.table
        self.assertEqual(table.rowCount(), 2)
        self.assertEqual(table.item(0, module.V_KIND).text(), "LVS")
        self.assertEqual(table.item(0, module.V_ACCOUNT).text(), "other")
        self.assertEqual(table.item(1, module.V_FOLDER).text(), "LAYOUT/01_run_1201/drc")
        self.assertIn("drc_run.log", table.item(1, module.V_LOGS).text())
        self.assertIn("top.sum", table.item(1, module.V_RESULTS).text())
        self.assertEqual(table.item(0, module.V_RESULTS).text(), i18n.t("verify.no_result"))

    def test_the_chosen_account_only_without_the_account_column(self):
        """2026-12-17 "항상 모든 것은 선택한 계정 내에서" - 상세 스캔 탭은 고른 계정을 넘긴다."""

        from smvwp.gui import verify_page as module

        self.page.show_runs(snapshot(), ACCOUNTS, ACCOUNTS[0])
        table = self.page.table
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, module.V_KIND).text(), "DRC")
        self.assertTrue(table.isColumnHidden(module.V_ACCOUNT))
        self.assertEqual(self.page.band.sub.text(), "proj")
        self.page.show_runs(snapshot(), ACCOUNTS, ACCOUNTS[2])
        self.assertEqual(table.rowCount(), 0)
        self.assertEqual(said(self.page), i18n.t("verify.none"))

    def test_the_kind_filter_narrows_the_rows(self):
        self.page.show_runs(snapshot(), ACCOUNTS)
        combo = self.page.kind_combo
        self.assertEqual([combo.itemText(i) for i in range(combo.count())],
                         [i18n.t("verify.kind.all"), "DRC", "LVS"])
        combo.setCurrentIndex(combo.findData("DRC"))
        self.assertEqual(self.page.table.rowCount(), 1)
        # 새로 그려도 고른 종류는 그대로.
        self.page.show_runs(snapshot(), ACCOUNTS)
        self.assertEqual(combo.currentData(), "DRC")
        self.assertEqual(self.page.table.rowCount(), 1)

    def test_nothing_collected_says_why(self):
        self.page.show_runs(SimpleNamespace(accounts=[]), ACCOUNTS)
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertEqual(said(self.page), i18n.t("verify.none"))

    def test_showing_a_result_reads_only_the_newest_result_file(self):
        self.page.show_runs(snapshot(), ACCOUNTS)
        self.page.table.selectRow(1)
        self.assertTrue(self.page.open_btn.isEnabled())
        with patch("smvwp.gui.verify_page._TailReader.start") as start:
            self.page.open_selected()
        start.assert_called_once_with("/p/LAYOUT/01_run_1201/drc/top.sum")

    def test_the_reader_reports_a_file_it_cannot_read(self):
        from smvwp.gui.verify_page import TailDialog, _TailReader

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "top.lvs"
            path.write_bytes(b"CORRECT\n")
            reader = _TailReader()
            self.assertEqual(reader._work(str(path)), (str(path), "CORRECT\n", False, ""))
            missing = reader._work(str(Path(tmp) / "gone.lvs"))
        self.assertTrue(missing[3])
        dialog = TailDialog()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        with patch.object(dialog.reader, "start"):
            dialog.open_path(missing[0])
        dialog._shown(missing)
        self.assertIn("gone.lvs", dialog.head.text())
        self.assertIn(missing[3], dialog.head.text())
        self.assertEqual(dialog.text.toPlainText(), "")

    def test_a_slow_read_of_the_file_picked_before_does_not_cover_the_one_picked_now(self):
        """2026-12-13 검토 - 결과 보기를 잇달아 누르면 앞 파일의 읽기가 늦게 끝나 지금 고른 파일 자리에
        앞 파일의 끝부분이 보였다."""

        from smvwp.gui.verify_page import TailDialog

        dialog = TailDialog()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        with patch.object(dialog.reader, "start"):
            dialog.open_path("/p/a/top.sum")
            dialog.open_path("/p/b/top.sum")
        dialog.reader.finished.emit(("/p/a/top.sum", "A 의 끝", False, ""))
        self.assertEqual(dialog.text.toPlainText(), "")
        self.assertIn("/p/b/top.sum", dialog.head.text())
        dialog.reader.finished.emit(("/p/b/top.sum", "B 의 끝", False, ""))
        self.assertEqual(dialog.text.toPlainText(), "B 의 끝")
        self.assertIn("/p/b/top.sum", dialog.head.text())

    def test_a_read_file_is_shown_from_its_end(self):
        """PySide6 실기 2026-12-17 `[SM E-MTAW8-TG0A2-AE]` - 결과 보기가 `textCursor().End` 로 끝에 가려다
        AttributeError. PySide6 는 Qt enum 을 인스턴스로 꺼내지 못한다 (클래스로만). 위 시험은 신호를
        거쳐 불러 PySide6 가 예외를 찍고 넘겨 못 잡았다 - 여기서는 바로 부른다."""

        from smvwp.gui.verify_page import TailDialog

        dialog = TailDialog()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        text = "\n".join(f"줄 {number}" for number in range(300))
        with patch.object(dialog.reader, "start"):
            dialog.open_path("/p/a/top.sum")
        dialog._shown(("/p/a/top.sum", text, True, ""))
        self.assertEqual(dialog.text.toPlainText(), text)
        self.assertTrue(dialog.text.textCursor().atEnd())


if __name__ == "__main__":
    unittest.main()
