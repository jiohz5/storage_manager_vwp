"""경로 우클릭 '여기서 터미널 열기' - 뜨자마자 꺼지면 다음 방법으로, 다 안 되면 까닭을 보여 준다.

2026-12-17 실기 - 다른 파이썬 프로그램에서 run.csh 를 걸어 두고 띄우면 우클릭 터미널 열기가 아무
말 없이 안 떴다. 그렇게 띄운 앱은 그 프로그램의 환경 변수(LD_LIBRARY_PATH, GSETTINGS_SCHEMA_DIR 등)를
물려받고, mate-terminal 은 GTK 라 그것 때문에 뜨자마자 꺼질 수 있다. 예전에는 Popen 만 되면 성공으로
봤고 오류 출력은 버렸다.
"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover - Qt 없는 환경
    HAVE_QT = False

MATE = ["/usr/bin/mate-terminal", "--working-directory=/user/abc/p", "--disable-factory"]
SCHEMA_GONE = (b"(mate-terminal:4242): GLib-GIO-ERROR **: 13:31:02.123: "
               b"Settings schema 'org.mate.terminal.global' is not installed\n")


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class TerminalEnvTests(unittest.TestCase):
    def test_the_apps_own_lib_folders_leave_the_terminals_ld_library_path(self):
        from smvwp.gui import path_actions

        own = ["/app/lib", "/home/u/.storage_manager_vwp/lib"]
        env = path_actions.terminal_env(
            {"LD_LIBRARY_PATH": "/app/lib:/home/u/.storage_manager_vwp/lib:/eda/lib", "HOME": "/home/u"},
            own)
        self.assertEqual(env["LD_LIBRARY_PATH"], "/eda/lib", "사람이 둔 자리는 그대로")
        self.assertEqual(env["HOME"], "/home/u")
        env = path_actions.terminal_env({"LD_LIBRARY_PATH": "/app/lib"}, own)
        self.assertNotIn("LD_LIBRARY_PATH", env)
        self.assertEqual(path_actions.terminal_env({"LD_LIBRARY_PATH": "/eda/lib"}, own),
                         {"LD_LIBRARY_PATH": "/eda/lib"})

    def test_inherited_suspects_are_named_and_scrubbed(self):
        from smvwp.gui import path_actions

        env = {"GSETTINGS_SCHEMA_DIR": "/opt/conda/share/glib-2.0/schemas",
               "XDG_DATA_DIRS": "/opt/conda/share", "HOME": "/home/u", "DISPLAY": ":0"}
        self.assertEqual(path_actions.env_suspects(env), ["GSETTINGS_SCHEMA_DIR", "XDG_DATA_DIRS"])
        clean = path_actions.scrubbed_env(env)
        self.assertNotIn("GSETTINGS_SCHEMA_DIR", clean)
        self.assertEqual(clean["XDG_DATA_DIRS"], "/opt/conda/share:/usr/local/share:/usr/share")
        self.assertEqual((clean["HOME"], clean["DISPLAY"]), ("/home/u", ":0"))
        self.assertEqual(path_actions.env_suspects({"XDG_DATA_DIRS": "/usr/share", "HOME": "/h"}), [])

    def test_the_project_group_is_tried_first_and_the_scrubbed_env_follows_it(self):
        from smvwp import i18n
        from smvwp.gui import path_actions

        with patch("shutil.which", lambda name: "/usr/bin/sg" if name == "sg" else None):
            order = path_actions.terminal_attempts(
                MATE, "abc", {"GSETTINGS_SCHEMA_DIR": "/opt/x", "HOME": "/home/u"})
        note = " · " + i18n.t("paths.terminal.clean_env")
        self.assertEqual([name for *_rest, name in order],
                         ["sg abc", "sg abc" + note, "mate-terminal", "mate-terminal" + note])
        self.assertEqual([argv[0] for argv, *_rest in order],
                         ["/usr/bin/sg", "/usr/bin/sg", MATE[0], MATE[0]])
        self.assertIn("GSETTINGS_SCHEMA_DIR", order[0][2])
        self.assertNotIn("GSETTINGS_SCHEMA_DIR", order[1][2])
        with patch("shutil.which", lambda name: None):
            order = path_actions.terminal_attempts(MATE, None, {"HOME": "/home/u"})
        self.assertEqual([name for *_rest, name in order], ["mate-terminal"], "수상한 것이 없으면 한 번")


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class TerminalLaunchTests(unittest.TestCase):
    """가짜 Popen - 차례마다 `(끝 코드, 오류 출력)`. 끝 코드 None 은 떠 있는 것."""

    def setUp(self):
        from tests.test_gui_smoke import _app

        _app()
        self.calls = []

    def popen(self, plan):
        def fake(argv, **kwargs):
            code, err = plan[min(len(self.calls), len(plan) - 1)]
            self.calls.append((argv, kwargs))
            if err:
                kwargs["stderr"].write(err)
            return SimpleNamespace(stdin=None, poll=lambda: code)

        return fake

    def launch(self, plan, extra_env, group=None):
        """`open_terminal` 을 가짜 Popen 으로 - 지켜보기를 끝까지 돌린 `TerminalLaunch`."""

        from smvwp.gui import path_actions

        with patch.dict(os.environ, extra_env):
            for name in path_actions.TERMINAL_SUSPECT_ENV + ("XDG_DATA_DIRS",):
                if name not in extra_env:
                    os.environ.pop(name, None)
            with patch.object(path_actions, "terminal_command", lambda folder: list(MATE)), \
                    patch.object(path_actions, "path_group", lambda path: group), \
                    patch("shutil.which", lambda name: "/usr/bin/sg" if name == "sg" else None), \
                    patch("subprocess.Popen", self.popen(plan)), patch("smvwp.usage_log.note"):
                launch = path_actions.open_terminal("/user/abc/p", False)
                for _ in range(10):
                    if launch.done:
                        break
                    launch.started_at -= 60   # 지켜보는 시간이 지났다
                    launch.check()
        return launch

    def test_a_terminal_that_dies_at_once_is_opened_again_without_the_inherited_env(self):
        with patch("smvwp.gui.path_actions.QMessageBox.information") as told, \
                self.assertLogs("smvwp.gui.path_actions", "WARNING") as logs:
            launch = self.launch([(5, SCHEMA_GONE), (None, b"")],
                                 {"GSETTINGS_SCHEMA_DIR": "/opt/conda/share/glib-2.0/schemas"})
        self.assertTrue(launch.opened)
        told.assert_not_called()
        self.assertEqual(len(self.calls), 2)
        self.assertIn("GSETTINGS_SCHEMA_DIR", self.calls[0][1]["env"])
        self.assertNotIn("GSETTINGS_SCHEMA_DIR", self.calls[1][1]["env"])
        self.assertIn("is not installed", launch.failures[0][2])
        self.assertIn("is not installed", "\n".join(logs.output))

    def test_a_failing_project_group_falls_back_to_a_plain_terminal(self):
        """예전에는 sg 가 실행만 되면 끝이었다 - 그룹 암호를 묻다 꺼져도 다음이 없었다."""

        with patch("smvwp.gui.path_actions.QMessageBox.information") as told, \
                self.assertLogs("smvwp.gui.path_actions", "WARNING"):
            launch = self.launch([(1, b"sg: failed to crypt password with previous salt\n"), (None, b"")],
                                 {}, group="abc")
        self.assertTrue(launch.opened)
        told.assert_not_called()
        self.assertEqual([argv[0] for argv, _ in self.calls], ["/usr/bin/sg", MATE[0]])

    def test_when_every_way_dies_the_reason_the_suspects_and_the_folder_are_shown(self):
        from smvwp.qt.QtWidgets import QApplication

        dead = b"mate-terminal: symbol lookup error: /opt/x/lib/libgtk-3.so.0: undefined symbol: g_foo\n"
        with patch("smvwp.gui.path_actions.QMessageBox.information") as told, \
                self.assertLogs("smvwp.gui.path_actions", "ERROR") as logs:
            launch = self.launch([(127, dead)], {"LD_LIBRARY_PATH": "/opt/x/lib"})
        self.assertFalse(launch.opened)
        self.assertEqual(len(self.calls), 2, "그대로 한 번, 물려받은 것을 빼고 한 번")
        told.assert_called_once()
        message = told.call_args[0][2]
        for piece in ("undefined symbol", "127", "LD_LIBRARY_PATH", "/user/abc/p"):
            self.assertIn(piece, message)
        self.assertEqual(QApplication.clipboard().text(), "/user/abc/p")
        self.assertTrue(any("ERROR" in line for line in logs.output))

    def test_a_terminal_that_stays_up_is_left_alone(self):
        with patch("smvwp.gui.path_actions.QMessageBox.information") as told:
            launch = self.launch([(None, b"")], {"GSETTINGS_SCHEMA_DIR": "/opt/x"})
        self.assertTrue(launch.opened)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(launch.failures, [])
        told.assert_not_called()
        self.assertIsNone(launch.errors, "오류 출력 파일은 닫았다")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
