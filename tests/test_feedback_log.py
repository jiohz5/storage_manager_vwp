"""오류 보고 - 창에서 난 경고·오류를 파일에 쌓고, 옆 메뉴 '진단' 아래에서 빨간 숫자로.

## 왜

피드백 코드(`[SM …]`)는 터미널에만 찍혔다. 창을 바탕 화면 아이콘으로 띄우거나 터미널을
닫으면 넘길 것이 남지 않았고, 창 안에서는 무엇이 몇 번 났는지 볼 곳이 없었다.

- 창이 붙이는 `feedback.FeedbackLog` 가 경고·오류(화면 멈춤도 경고다)를 센다.
- 같은 줄을 `<데이터>/logs/feedback-<호스트>.log` 에 쌓는다 - 창마다 머리줄 하나.
- 같은 자리의 되풀이는 1분에 한 번만 적고 센다 (5초마다 같은 경고가 숫자를 부풀리지 않게).
- 옆 메뉴 '진단' 바로 아래 '오류 보고' - 쌓이면 이름 오른쪽에 빨간 숫자.
- 누르면 전체 내용이 아니라 넘길 한 줄과 복사 단추만 (자세한 것은 파일에).
"""

import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import feedback


def record(level=logging.WARNING, msg="스캔 DB 가 잠겨 있습니다", args=(), name="smvwp.cycle",
           line=120, slow=False):
    item = logging.LogRecord(name, level, "/app/smvwp/cycle.py", line, msg, args, None)
    if slow:
        item.smvwp_slow = True
    return item


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FeedbackLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "logs" / "feedback-host.log"
        self.clock = Clock()
        self.log = feedback.FeedbackLog(self.path, clock=self.clock)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.log.close)

    def text(self):
        return self.path.read_text(encoding="utf-8")

    def test_warnings_and_errors_are_counted_and_written_with_their_code(self):
        self.log.handle(record())
        self.log.handle(record(logging.ERROR, "저장 실패", line=200))
        self.assertEqual(self.log.counts, {"W": 1, "E": 1})
        self.assertEqual(self.log.reported, 2)
        text = self.text()
        self.assertIn(f"[SM {feedback.code_for(record())}] 스캔 DB 가 잠겨 있습니다", text)
        self.assertIn("저장 실패", text)

    def test_the_detail_copy_keeps_numbers_times_and_whole_messages(self):
        """오류 보고의 '자세히 복사' (2026-12-16) - 한 줄이 떼는 숫자 · 시각 · 말, 되풀이까지 센 수."""

        long_message = "스캔 DB 가 잠겨 있습니다 " + "가" * 300
        self.log.handle(record(msg=long_message))
        self.clock.now += 10
        self.log.handle(record(msg=long_message))      # 1분 안 되풀이 - 줄에는 안 남지만 센다
        self.log.handle(record(logging.ERROR, "저장 실패 %s", args=("/data/a",), line=200))
        lines = feedback.detail_lines(self.log, "SM V1216.1 한 줄",
                                      [("부하 안전장치 7일", ["12-16 10:42:00 낮 멈춤 7x8"]), ("빈 절", [])])
        text = "\n".join(lines)
        self.assertTrue(lines[0].startswith("SM V"), lines[0])
        self.assertIn("오류 1 · 경고 2", lines[0])
        self.assertIn("한 줄: SM V1216.1 한 줄", text)
        self.assertIn(f"{feedback.code_for(record())} x2", text)
        self.assertIn("가" * 300, text, "말을 110자에서 자르지 않는다")
        self.assertIn("저장 실패 /data/a", text)
        self.assertIn("== 부하 안전장치 7일", text)
        self.assertNotIn("== 빈 절", text)
        self.assertLess(len(lines[1]), 200)

    def test_ordinary_lines_are_not_reported(self):
        self.log.handle(record(logging.INFO, "창 시작 뒤 홈까지 1.2초"))
        self.assertEqual(self.log.reported, 0)
        self.assertFalse(self.path.exists())

    def test_each_window_writes_one_head_line_with_its_version(self):
        self.log.handle(record())
        self.log.handle(record(line=121))
        head = [line for line in self.text().splitlines() if f"[SM V{feedback.version_code()}]" in line]
        self.assertEqual(len(head), 1)

    def test_a_repeat_within_a_minute_is_neither_written_nor_counted_again(self):
        self.log.handle(record())
        self.clock.now += 5
        self.log.handle(record())
        self.assertEqual(self.log.reported, 1)
        self.assertEqual(self.text().count("스캔 DB 가 잠겨"), 1)
        self.clock.now += feedback.REPEAT_SECONDS
        self.log.handle(record())
        self.assertEqual(self.log.reported, 2)
        self.assertIn("(+1)", self.text())

    def test_slow_ones_are_counted_apart(self):
        self.log.handle(record(msg="화면 멈춤 3.1초 - x", slow=True))
        self.log.handle(record(line=300))
        self.assertEqual(self.log.slow, 1)

    def test_listeners_hear_each_new_line(self):
        heard = []
        self.log.add_listener(lambda: heard.append(self.log.reported))
        self.log.handle(record())
        self.log.handle(record())   # 되풀이 - 새 줄이 아니다
        self.assertEqual(heard, [1])

    def test_the_hand_over_line_is_the_same_as_the_terminal_one(self):
        self.log.handle(record())
        text = feedback.hand_over_text(self.log)
        self.assertTrue(text.startswith(f"SM V{feedback.version_code()} W-"))
        self.assertTrue(text.endswith("Z-w1-e0"))

    def test_without_a_file_it_still_counts(self):
        log = feedback.FeedbackLog(None, clock=self.clock)
        log.handle(record())
        self.assertEqual(log.reported, 1)

    def test_a_file_it_cannot_write_does_not_stop_the_count(self):
        blocked = Path(self.tmp.name) / "blocked"
        blocked.write_text("not a folder", encoding="utf-8")
        log = feedback.FeedbackLog(blocked / "feedback.log", clock=self.clock)
        self.addCleanup(log.close)
        with patch.object(log, "handleError"):
            log.handle(record())
        self.assertEqual(log.reported, 1)

    def test_the_file_is_per_host_under_logs(self):
        with patch("socket.gethostname", return_value="cad07.corp"):
            path = feedback.log_path(Path("/data"))
        self.assertEqual(path, Path("/data") / "logs" / "feedback-cad07.log")


class AttachTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(feedback.detach_log)

    def test_attaching_twice_keeps_one_on_the_root_logger(self):
        path = Path(self.tmp.name) / "feedback.log"
        first = feedback.attach_log(path)
        second = feedback.attach_log(path)
        self.assertIs(first, second)
        self.assertIs(feedback.attached_log(), first)
        self.assertEqual(sum(1 for h in logging.getLogger().handlers if h is first), 1)
        logging.getLogger("smvwp.test_feedback_log").warning("붙인 뒤 경고")
        self.assertEqual(first.reported, 1)

    def test_detach_takes_it_off(self):
        log = feedback.attach_log(None)
        feedback.detach_log()
        self.assertNotIn(log, logging.getLogger().handlers)
        self.assertIsNone(feedback.attached_log())


class SlowMarkTests(unittest.TestCase):
    """화면 멈춤과 홈 읽기 느림은 '느림' 으로 따로 센다."""

    def test_a_stall_is_marked_slow(self):
        from smvwp.gui import stall_watch

        with self.assertLogs("smvwp.gui.stall_watch", logging.WARNING) as logs:
            stall_watch.StallWatch().report(2.5, "scan_tab.py:10")
        self.assertTrue(getattr(logs.records[0], "smvwp_slow", False))

    def test_a_slow_home_read_is_marked_slow(self):
        from smvwp import dashboard

        timer = dashboard._Steps(None)
        timer._started -= dashboard.SLOW_READ_SECONDS + 1
        with self.assertLogs("smvwp.dashboard", logging.WARNING) as logs:
            timer.finish()
        self.assertTrue(getattr(logs.records[0], "smvwp_slow", False))


class GuiAttachesItTests(unittest.TestCase):
    def test_the_window_entry_point_attaches_the_log_under_the_data_folder(self):
        import ast

        root = Path(__file__).resolve().parent.parent
        tree = ast.parse((root / "smvwp_cli.py").read_text(encoding="utf-8"))
        command_gui = next(node for node in ast.walk(tree)
                           if isinstance(node, ast.FunctionDef) and node.name == "command_gui")
        called = {
            node.func.attr for node in ast.walk(command_gui)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "feedback"
        }
        self.assertLessEqual({"attach_log", "log_path"}, called)


def _gui_case():
    from tests.test_gui_smoke import _GuiCase

    return _GuiCase


class SidebarReportTests(_gui_case()):
    def setUp(self):
        super().setUp()
        from smvwp.gui.main_window import MainWindow

        self.log = feedback.attach_log(None)
        self.addCleanup(feedback.detach_log)
        self.window = MainWindow(self.data_dir, self.config)
        self.addCleanup(self.window.close)

    def test_the_report_button_sits_right_under_diagnose(self):
        names = list(self.window.sidebar.tool_items)
        self.assertEqual(names[names.index("diagnose") + 1], "report")
        self.assertTrue(self.window.sidebar.tool_items["report"].text())

    def test_the_report_button_shows_without_scrolling_in_a_900_high_window(self):
        """1080 화면에서 위아래 패널·창 띠를 빼고도 남는 높이. 진단·오류 보고가 옆 메뉴를
        굴려야 보이면 빨간 숫자가 '눈에 띄게' 가 아니다."""

        from smvwp.qt.QtWidgets import QApplication, QScrollArea

        self.window.show()
        self.window.resize(1600, 900)
        QApplication.processEvents()
        scroll = self.window.sidebar.findChild(QScrollArea, "sidebarScroll")
        item = self.window.sidebar.tool_items["report"]
        bottom = item.mapTo(scroll.widget(), item.rect().bottomLeft()).y()
        self.assertLessEqual(bottom, scroll.viewport().height(),
                             f"오류 보고 아래 끝 {bottom}px, 보이는 높이 {scroll.viewport().height()}px")

    def test_a_red_count_appears_as_lines_pile_up(self):
        from smvwp.gui import theme

        item = self.window.sidebar.tool_items["report"]
        self.assertIsNone(item.badge())
        logging.getLogger("smvwp.test_feedback_log").warning("첫 경고")
        logging.getLogger("smvwp.test_feedback_log").error("둘째는 오류")
        from smvwp.qt.QtWidgets import QApplication

        QApplication.processEvents()
        self.assertEqual(item.badge(), ("2", "alarm"))
        self.assertIn("alarm", theme.CHIPS)
        self.assertIn("1", item.toolTip())

    def test_the_count_paints(self):
        logging.getLogger("smvwp.test_feedback_log").warning("그림 시험")
        from smvwp.qt.QtWidgets import QApplication

        QApplication.processEvents()
        item = self.window.sidebar.tool_items["report"]
        item.resize(220, item.HEIGHT)
        self.assertFalse(item.grab().isNull())

    def test_clicking_shows_only_the_line_to_hand_over_and_copies_it(self):
        from smvwp.qt.QtWidgets import QApplication

        from smvwp.gui.report_issue import ReportIssueDialog

        logging.getLogger("smvwp.test_feedback_log").warning("넘길 것")
        QApplication.processEvents()
        with patch.object(ReportIssueDialog, "exec", lambda self: 0):
            dialog = self.window._open_report_issue()
        self.assertEqual(dialog.line.text(), feedback.hand_over_text(self.log))
        dialog.copy_btn.click()
        self.assertEqual(QApplication.clipboard().text(), feedback.hand_over_text(self.log))
        self.assertNotIn("넘길 것", dialog.line.text())

    def test_the_detail_button_copies_more_than_the_line_with_the_guard_records(self):
        from smvwp import loadguard
        from smvwp.qt.QtWidgets import QApplication

        from smvwp.gui.report_issue import ReportIssueDialog

        journal = loadguard.Journal(self.data_dir, "r1", host="m1")
        journal.write({"kind": "hold", "mode": "day", "level": "7x8", "top": "7x8",
                       "reasons": ["NFS 왕복 3.2ms (쉴 때 0.6ms)"]})
        journal.write({"kind": "down", "mode": "day", "from": "7x8", "to": "4x8", "top": "7x8"})
        logging.getLogger("smvwp.test_feedback_log").warning("자세히 볼 것 %d", 42)
        QApplication.processEvents()
        with patch.object(ReportIssueDialog, "exec", lambda self: 0):
            dialog = self.window._open_report_issue()
        self.assertTrue(dialog.line.text().endswith(" Gd1-1-4x8"), dialog.line.text())
        decoded = feedback.decode(dialog.line.text(), {})
        self.assertTrue(any("멈춤 1번 · 낮춤 1번 · 가장 낮게 4x8" in line for line in decoded), decoded)
        dialog.detail_btn.click()
        copied = QApplication.clipboard().text()
        self.assertIn("자세히 볼 것 42", copied)
        self.assertIn("낮 멈춤 7x8 - NFS 왕복 3.2ms", copied)
        self.assertIn("낮 낮춤 7x8 -> 4x8", copied)
        self.assertGreater(len(copied.splitlines()), 4)
        self.assertIn(str(len(copied.splitlines())), dialog.detail_btn.text())

    def test_with_nothing_logged_it_says_there_is_nothing(self):
        from smvwp import i18n
        from smvwp.gui.report_issue import ReportIssueDialog

        with patch.object(ReportIssueDialog, "exec", lambda self: 0):
            dialog = self.window._open_report_issue()
        self.assertEqual(dialog.note.text(), i18n.t("report_issue.none"))


if __name__ == "__main__":
    unittest.main()
