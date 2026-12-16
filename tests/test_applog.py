"""창의 오류 기록 (`smvwp.applog`).

창의 표준 오류는 run.csh 를 띄운 터미널로만 나가서, 터미널을 닫으면 무엇이
잘못됐는지 남는 것이 없었다. 처리되지 않은 예외는 PyQt5 가 앱을 통째로 끝냈다.
"""

import ast
import logging
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import applog, qt


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(tmp.name) / "logs" / "gui-test.log"
        root = logging.getLogger()
        before = list(root.handlers)
        hooks = (sys.excepthook, threading.excepthook)

        def restore():
            # 붙인 처리기를 닫고 나서 지운다 - 열린 파일은 윈도우에서 못 지운다.
            for handler in list(root.handlers):
                if handler not in before:
                    root.removeHandler(handler)
                    handler.close()
            sys.excepthook, threading.excepthook = hooks
            tmp.cleanup()

        self.addCleanup(restore)

    def read(self) -> str:
        for handler in logging.getLogger().handlers:
            handler.flush()
        return self.path.read_text(encoding="utf-8") if self.path.exists() else ""


class LogToFileTests(_Case):
    def test_problems_are_kept_and_routine_is_not(self):
        applog.log_to_file(self.path)
        logging.getLogger("smvwp.sample").info("평소 일")
        logging.getLogger("smvwp.sample").warning("문제")
        text = self.read()
        self.assertIn("문제", text)
        self.assertNotIn("평소 일", text)

    def test_no_file_until_something_goes_wrong(self):
        applog.log_to_file(self.path)
        self.assertFalse(self.path.exists())

    def test_attaching_twice_writes_once(self):
        applog.log_to_file(self.path)
        applog.log_to_file(self.path)
        logging.getLogger("smvwp.sample").error("한 번만")
        self.assertEqual(self.read().count("한 번만"), 1)

    def test_size_is_capped(self):
        handler = applog.log_to_file(self.path)
        self.assertEqual(handler.maxBytes, applog.MAX_BYTES)
        self.assertEqual(handler.backupCount, applog.BACKUP_COUNT)

    def test_each_host_gets_its_own_file(self):
        """데이터 디렉터리는 NFS 에서 여러 장비가 함께 쓴다 - 한 파일에 덧붙이지 않는다."""

        with patch("smvwp.applog.socket.gethostname", return_value="node07.corp.example"):
            self.assertEqual(applog.gui_log_path(Path("data")).name, "gui-node07.log")


class KeepRunningTests(_Case):
    def test_uncaught_error_is_written_down(self):
        applog.log_to_file(self.path)
        applog.keep_running_on_errors()
        try:
            raise ValueError("슬롯에서 터짐")
        except ValueError:
            sys.excepthook(*sys.exc_info())
        text = self.read()
        self.assertIn("처리되지 않은 예외", text)
        self.assertIn("ValueError: 슬롯에서 터짐", text)

    def test_thread_error_is_written_down(self):
        applog.log_to_file(self.path)
        applog.keep_running_on_errors()

        def boom():
            raise RuntimeError("스레드에서 터짐")

        worker = threading.Thread(target=boom, name="smvwp-sample")
        worker.start()
        worker.join()
        text = self.read()
        self.assertIn("smvwp-sample", text)
        self.assertIn("RuntimeError: 스레드에서 터짐", text)


ROOT = Path(__file__).resolve().parent.parent

QT = qt.BINDING   # 고른 화면 라이브러리 (PyQt5 · PySide6), 없으면 None

SLOT_PROBE = """
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, {root!r})
from smvwp.qt.QtCore import QTimer
from smvwp.qt.QtWidgets import QApplication
app = QApplication([])
if {hook!r}:
    from smvwp import applog
    applog.keep_running_on_errors()
def broken():
    raise ValueError("slot failed")
def alive():
    print("ALIVE", flush=True)
    app.quit()
QTimer.singleShot(0, broken)
QTimer.singleShot(50, alive)
app.exec()
"""


@unittest.skipIf(QT is None, "화면 라이브러리 없음")
class SlotErrorTests(unittest.TestCase):
    """슬롯 하나의 예외에 창 전체가 꺼지지 않는다. 따로 띄운 프로세스에서 본다."""

    def run_probe(self, hook: bool):
        code = SLOT_PROBE.format(root=str(ROOT), hook=hook)
        return subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, timeout=120
        )

    def test_window_survives_an_error_in_a_slot(self):
        result = self.run_probe(True)
        self.assertIn("ALIVE", result.stdout)
        self.assertEqual(result.returncode, 0)

    def test_without_the_hook_pyqt_ends_the_app(self):
        """위 시험이 뜻을 갖는 근거. PyQt5 의 기본 동작이 바뀌면 여기서 드러난다.
        PySide6 는 걸지 않아도 traceback 만 찍고 이어 간다 - 그래도 훅은 걸어 기록을 남긴다."""

        result = self.run_probe(False)
        if QT == qt.PYSIDE6:
            self.assertIn("ALIVE", result.stdout)
            return
        self.assertNotIn("ALIVE", result.stdout)
        self.assertNotEqual(result.returncode, 0)


class GuiInstallsItTests(unittest.TestCase):
    def test_gui_entry_point_installs_both(self):
        tree = ast.parse((ROOT / "smvwp_cli.py").read_text(encoding="utf-8"))
        command_gui = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "command_gui"
        )
        called = {
            node.func.attr for node in ast.walk(command_gui)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "applog"
        }
        self.assertLessEqual({"log_to_file", "keep_running_on_errors"}, called)


# ---------------------------------------------------------------------------
# 세그폴트 - 죽은 자리 (`catch_crashes`, 2026-12-16 실기 '진단' 을 누르자 창이 꺼짐)
# ---------------------------------------------------------------------------

LINUX_DUMP = """# 창 시작 2026-12-16 14:03:11 판 2026.12.16.8 pid 4242
Fatal Python error: Segmentation fault

Thread 0x00007f1d2bfff640 (most recent call first):
  File "/usr/lib64/python3.12/threading.py", line 355 in wait
  File "/home/jioh/app/smvwp/gui/stall_watch.py", line 210 in _watch

Current thread 0x00007f1d3c6b4740 (most recent call first):
  File "/home/jioh/app/smvwp/gui/main_window.py", line 2572 in _open_diagnostics
  File "/home/jioh/app/smvwp/gui/main_window.py", line 851 in _open_tool
  File "/home/jioh/app/smvwp_cli.py", line 290 in command_gui

Extension modules: PySide6.QtCore (total: 3)
"""

# 일부러 죽는 자식 - 우리 코드 자리(`.../smvwp/<이름>.py`)에서 죽어야 그 자리를 짚는지 본다.
CRASHER = '''import faulthandler, sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from smvwp import applog
applog.catch_crashes(Path(sys.argv[1]), version="T1")


def boom():
    faulthandler._sigsegv()


boom()
'''


class CrashReadTests(unittest.TestCase):
    def test_the_dead_thread_is_the_current_one_and_only_our_lines_count(self):
        crash = applog.read_crash(LINUX_DUMP)
        self.assertEqual(crash.reason, "Segmentation fault")
        self.assertEqual((crash.started, crash.version), ("2026-12-16 14:03:11", "2026.12.16.8"))
        self.assertEqual(crash.frames[0], ("smvwp/gui/main_window.py", 2572, "_open_diagnostics"))
        self.assertEqual(crash.frames[-1], ("smvwp_cli.py", 290, "command_gui"))
        self.assertIn("main_window.py:2572 _open_diagnostics < main_window.py:851 _open_tool",
                      crash.text())

    def test_a_clean_run_has_no_crash(self):
        self.assertIsNone(applog.read_crash("# 창 시작 2026-12-16 09:00:00 판 X pid 1\n"))

    def test_outside_our_code_names_the_innermost_line(self):
        text = ("Fatal Python error: Aborted\n\nCurrent thread 0x1 (most recent call first):\n"
                '  File "/usr/lib64/python3.12/selectors.py", line 468 in select\n')
        crash = applog.read_crash(text)
        self.assertEqual(crash.frames, [])
        self.assertEqual(crash.where(), "selectors.py:468 select")


class CatchCrashTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log_dir = self.root / "data"
        # 시험 프로세스의 faulthandler (pytest 것) 는 건드리지 않는다 - 켜고 끄기는 가짜로.
        self.enabled = []
        self.addCleanup(applog.stop_catching, lambda: None)

    def catch(self):
        return applog.catch_crashes(self.log_dir, version="T2",
                                    enable=lambda **kwargs: self.enabled.append(kwargs))

    def test_a_real_segfault_leaves_where_and_the_next_start_reports_it(self):
        """자식이 정말 세그폴트로 죽는다 - 그 자리가 남고, 다음 시작이 경고 한 줄로 알린다."""

        script = self.root / "app" / "smvwp" / "crash_here.py"
        script.parent.mkdir(parents=True)
        script.write_text(CRASHER, encoding="utf-8")
        repo = str(Path(applog.__file__).resolve().parent.parent)
        done = subprocess.run([sys.executable, str(script), str(self.log_dir), repo],
                              capture_output=True, timeout=60)
        self.assertNotEqual(done.returncode, 0)
        dump = applog.crash_log_path(self.log_dir).read_text(encoding="utf-8")
        self.assertIn("Fatal Python error", dump)

        with self.assertLogs("smvwp.applog", "WARNING") as logs:
            crash = self.catch()
        self.assertEqual(crash.version, "T1")
        self.assertEqual(crash.frames[0][:3], ("smvwp/crash_here.py", 9, "boom"))
        self.assertIn(applog.CRASH_PREFIX, logs.output[0])
        self.assertIn("crash_here.py:9 boom", logs.output[0])
        # 알린 것은 옆으로 옮기고 (다시 알리지 않는다), 새 기록에는 이번 시작 줄만
        fresh = applog.crash_log_path(self.log_dir).read_text(encoding="utf-8")
        self.assertNotIn("Fatal Python error", fresh)
        self.assertIn("판 T2", fresh)
        self.assertEqual(applog.last_seen_crash().frames[0][2], "boom")
        self.assertEqual(len(self.enabled), 1)
        self.assertTrue(self.enabled[0]["all_threads"])

    def test_a_clean_last_run_says_nothing(self):
        self.catch()
        applog.stop_catching(lambda: None)
        with self.assertNoLogs("smvwp.applog", "WARNING"):
            self.assertIsNone(self.catch())
        self.assertIsNone(applog.last_seen_crash())

    def test_a_place_it_cannot_write_does_not_stop_the_window(self):
        self.log_dir.mkdir(parents=True)
        (self.log_dir / "logs").write_text("파일이라 폴더를 못 만든다", encoding="utf-8")
        with self.assertLogs("smvwp.applog", "WARNING"):
            self.assertIsNone(self.catch())
        self.assertEqual(self.enabled, [])


class GuiCatchesCrashesTests(unittest.TestCase):
    def test_gui_entry_point_turns_it_on(self):
        tree = ast.parse((ROOT / "smvwp_cli.py").read_text(encoding="utf-8"))
        command_gui = next(node for node in ast.walk(tree)
                           if isinstance(node, ast.FunctionDef) and node.name == "command_gui")
        called = {node.func.attr for node in ast.walk(command_gui)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and isinstance(node.func.value, ast.Name) and node.func.value.id == "applog"}
        self.assertIn("catch_crashes", called)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
